#!/usr/bin/env python3
"""Klien layanan footage Video Engines: minta foto dan klip video stok, tunggu hasilnya, ambil berkas kandidat.

Kontrak: `footage-request.v1` dan `footage-result.v1` di udienz/video-engines
(docs/architecture/footage-service-contract.md). Engines yang mencari, mengunduh, dan menyimpan
kandidat Pexels dan Pixabay dengan kunci dari dashboard-nya; editorial tidak lagi memegang kunci
itu. Modul ini hanya meminta dan membaca. Menilai apakah gambar cocok dengan shot adalah tugas
editorial (#63), bukan modul ini.

Alamat dan token sama dengan pengiriman handoff (VE_INTAKE_URL, VE_TOKEN_FILE, VE_CA_FILE).
"""

from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.request
from datetime import date
from typing import Callable

import plan_visuals
import submit_handoff
import visual_plan as vp

# Nama lisensi engines (huruf kecil) dan nama lisensi di config/visual-planner.json.
LICENSE_NAMES = {"pexels-license": "PEXELS-LICENSE", "pixabay-content-license": "PIXABAY-LICENSE"}
PROVIDER_LABELS = {"pexels": "Pexels", "pixabay": "Pixabay"}
DEFAULT_PROVIDERS = ("pixabay", "pexels")  # Pexels menghentikan penerbitan kunci baru, jadi Pixabay dulu
DONE = ("done", "partial", "failed")
MAX_QUERIES = 5
MAX_ITEMS = 50
MAX_PHOTO_BYTES = 8 * 1024 * 1024
MAX_VIDEO_BYTES = 40 * 1024 * 1024  # batas satu klip di bundel versi 3
MAX_FILE_BYTES = MAX_VIDEO_BYTES  # pembacaan terbesar; batas per jenis diperiksa di fetch
ITEM_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


class EngineError(Exception):
    pass


class EngineItemFailed(OSError):
    """Satu shot gagal di engines (kode `footage.*`). Shot itu memakai fallback-nya seperti biasa."""


def orientation(plan: dict) -> str:
    if plan["height"] > plan["width"]:
        return "portrait"
    return "landscape" if plan["width"] > plan["height"] else "square"


def wanted_shots(plan: dict) -> list[dict]:
    """Shot yang boleh diminta dari stok. Bukti dan visual data tidak pernah dari stok."""
    return [
        shot
        for _, shot in vp.shots_of(plan)
        if shot["kind"] in vp.FOOTAGE_KINDS
        and shot["asset"]["status"] == "planned"
        and not shot["evidence_required"]
        and not shot["asset"].get("claim_ref")
    ]


def build_request(plan: dict, package_id: str, revision: str, round_: int, cfg: dict,
                  providers: tuple[str, ...] = DEFAULT_PROVIDERS, clips: bool = False) -> dict | None:
    """Dokumen `footage-request` untuk shot footage ilustratif, atau None bila tidak ada.

    Dengan `clips`, shot yang direncanakan video diminta sebagai klip (bundel versi 3). Tanpa itu
    semuanya dicari sebagai foto, seperti sebelumnya."""
    allowed = {name for name, upper in LICENSE_NAMES.items()
               if upper in {x.upper() for x in cfg["footage"]["allowed_licenses"]}}
    if not allowed:
        raise EngineError("config/visual-planner.json tidak mengizinkan lisensi Pexels atau Pixabay")
    items = []
    for shot in wanted_shots(plan):
        if not ITEM_ID.fullmatch(shot["id"]):
            raise EngineError(f"ID shot {shot['id']!r} tidak boleh dikirim ke engines")
        queries = (shot["asset"].get("search") or {}).get("queries") or [
            " ".join(plan_visuals.keywords(shot["purpose"])[:5])
        ]
        queries = [q[:200] for q in queries if q.strip()][:MAX_QUERIES]
        if not queries:
            continue
        items.append({
            "id": shot["id"],
            "media_type": "video" if clips and shot["asset"].get("media_type") == "video" else "photo",
            "queries": queries,
            "licenses": sorted(allowed),
            "orientation": orientation(plan),
            "providers": list(providers),
        })
    if not items:
        return None
    return {"schema_version": 1, "package_id": package_id, "package_revision": revision,
            "round": round_, "items": items}


class EngineClient:
    def __init__(self, base: str, token: str, context: ssl.SSLContext | None = None,
                 send: Callable = submit_handoff.request, fetch_bytes: Callable | None = None,
                 sleep: Callable[[float], None] = time.sleep, poll_seconds: float = 5.0,
                 timeout_seconds: float = 900.0):
        self.base, self.token, self.context = base.rstrip("/"), token, context
        self.send, self.sleep = send, sleep
        self.fetch_bytes = fetch_bytes or self._fetch_bytes
        self.poll_seconds, self.timeout_seconds = poll_seconds, timeout_seconds

    def _json(self, method: str, path: str, document: dict | None = None) -> dict:
        payload = json.dumps(document).encode() if document is not None else None
        try:
            status, text = self.send(method, f"{self.base}{path}", self.token, lambda: payload,
                                     {"Content-Type": "application/json"} if payload else {}, self.context)
        except submit_handoff.SubmitError as exc:
            raise EngineError(str(exc)) from None
        if status not in (200, 202):
            raise EngineError(f"{method} {path}: HTTP {status}: {text[:500]}")
        try:
            return json.loads(text)
        except ValueError:
            raise EngineError(f"{method} {path}: jawaban bukan JSON") from None

    def _fetch_bytes(self, path: str) -> tuple[bytes, str]:
        # The ingress refuses the default Python-urllib agent (Cloudflare error 1010), as it does for every other call here.
        request = urllib.request.Request(
            f"{self.base}{path}", headers={"Authorization": f"Bearer {self.token}", "User-Agent": submit_handoff.USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=60, context=self.context) as reply:  # noqa: S310
                data = reply.read(MAX_FILE_BYTES + 1)
                return data, reply.headers.get_content_type()
        except urllib.error.HTTPError as exc:
            raise EngineError(f"GET {path}: HTTP {exc.code}") from None
        except OSError as exc:
            raise EngineError(f"GET {path}: {exc}") from None

    def request(self, document: dict) -> dict:
        """Kirim permintaan lalu tunggu sampai engines selesai. Mengembalikan `footage-result`.

        Engines menerima paling banyak MAX_ITEMS shot per permintaan, jadi shot yang lebih banyak dikirim
        berurutan dalam beberapa permintaan dan `items`-nya digabung."""
        items = document["items"]
        results = [self._request_one({**document, "items": items[i:i + MAX_ITEMS]})
                   for i in range(0, len(items), MAX_ITEMS)]
        return {**results[-1], "items": [item for result in results for item in result["items"]]}

    def _request_one(self, document: dict) -> dict:
        result = self._json("POST", "/v1/footage/requests", document)
        deadline = time.monotonic() + self.timeout_seconds
        while result["status"] not in DONE:
            if time.monotonic() >= deadline:
                raise EngineError(f"permintaan {result['request_id']} belum selesai setelah {self.timeout_seconds:.0f} detik")
            self.sleep(self.poll_seconds)
            result = self._json("GET", f"/v1/footage/requests/{result['request_id']}")
        return result

    def fetch(self, sha256: str, media_type: str = "photo") -> tuple[bytes, str]:
        data, content_type = self.fetch_bytes(f"/v1/footage/candidates/{sha256}")
        limit = MAX_VIDEO_BYTES if media_type == "video" else MAX_PHOTO_BYTES
        if len(data) > limit:
            raise EngineError(f"kandidat {sha256} lebih besar dari {limit} byte")
        return data, content_type


def candidate_of(item_candidate: dict, rank: int, today: str | None = None) -> dict:
    """Kandidat engines menjadi kandidat discover_footage (verify dan store memakainya)."""
    provider = item_candidate["provider"]
    label = PROVIDER_LABELS[provider]
    sha = item_candidate["sha256"]
    video = item_candidate.get("media_type") == "video"
    return {
        "id": f"{provider}-{sha[:16]}",
        "media_type": "video" if video else "photo",
        "engine_sha256": sha,
        "source_url": item_candidate["source_url"],
        "holder": item_candidate["author"],
        "license": LICENSE_NAMES.get(item_candidate["license"], item_candidate["license"].upper()),
        "commercial_use": True,  # lisensi Pexels dan Pixabay mengizinkannya; verify tetap memeriksa daftar izin
        "access_date": today or date.today().isoformat(),
        "attribution": f"{'Video' if video else 'Foto'} oleh {item_candidate['author']} di {label}",
        "rights_note": "periksa izin orang atau properti yang tampak di media",
        "tags": [],
        "score": max(1, 4 - rank),
        "provider": f"engine:{provider}",
        "mime_type": item_candidate["mime_type"],
        "width": item_candidate["width"],
        "height": item_candidate["height"],
        "size_bytes": item_candidate["size_bytes"],
        **({"duration_seconds": item_candidate["duration_seconds"]} if video else {}),
    }


class EngineProvider:
    """Hasil satu permintaan engines, dibaca discover_footage per shot (`search_shot`).

    Hasil engines terikat ke shot, bukan ke kueri, jadi `search` kosong: kueri yang sama pada shot
    lain (mis. bukti) tidak boleh mendapat foto stok.
    """

    name = "engine"

    def __init__(self, result: dict, today: str | None = None):
        self.by_shot: dict[str, list[dict]] = {}
        self.failures: dict[str, dict] = {}
        self.reported: set[str] = set()
        for item in result["items"]:
            if item["state"] == "found":
                self.by_shot[item["id"]] = [candidate_of(c, rank, today) for rank, c in enumerate(item["candidates"], 1)]
            elif item["state"] == "failed":
                self.failures[item["id"]] = item["error"]
            else:
                self.failures[item["id"]] = {"code": "footage.pending", "message": "engines belum selesai"}

    def search(self, query: str, media_type: str | None = None) -> list[dict]:
        return []

    def search_shot(self, shot: dict, query: str, media_type: str | None = None) -> list[dict]:
        if media_type not in ("photo", "video"):
            return []
        failure = self.failures.get(shot["id"])
        if failure and shot["id"] not in self.reported:
            self.reported.add(shot["id"])  # dilaporkan sekali, bukan tiap kueri
            raise EngineItemFailed(f"{failure['code']}: {failure['message']}")
        return [c for c in self.by_shot.get(shot["id"], []) if c["media_type"] == media_type]
