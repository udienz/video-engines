#!/usr/bin/env python3
"""Provider footage daring untuk discover_footage.py: Openverse, Wikimedia Commons, NASA.

Pexels dan Pixabay tidak ada di sini lagi: layanan footage engines yang memanggilnya dengan kunci dari
dashboard (footage_engine.py). Kunci mereka tidak lagi dibaca dari environment editorial.

Tiap provider punya `name` dan `search(query, media_type) -> [kandidat]`, dengan kandidat berbentuk
sama seperti LocalFolderProvider ditambah `download_url`. Pemanggilan jaringan lewat `fetch` yang bisa
diganti, sehingga tes berjalan tanpa jaringan.

Bentuk respons Openverse, Wikimedia Commons, dan NASA diperiksa langsung pada 2026-12-05 (contoh di
tests/fixtures/footage/).

Yang tidak dilakukan modul ini: memutuskan boleh tidaknya sebuah kandidat dipakai. Itu tugas
discover_footage.verify (lisensi, atribusi, provenance).
"""

from __future__ import annotations

import ipaddress
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from typing import Any, Callable

USER_AGENT = "video-editorial-footage-discovery/0.1"  # nama generik, tanpa data pribadi
PER_PAGE = 8
COMMONS_WIDTH = 1920  # one of the thumbnail sizes Wikimedia keeps ready (https://w.wiki/GHai)
Fetch = Callable[[str, dict | None], Any]


def fetch_json(url: str, headers: dict | None = None, timeout: int = 30) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (https saja, lihat safe_url)
        return json.loads(response.read(8 * 1024 * 1024))


RETRY_STATUS = (429, 503)
RETRY_DELAYS = (5, 15, 45)  # detik; Retry-After dari server menang, paling lama 60


def download(url: str, limit: int, timeout: int = 60, sleep=time.sleep) -> tuple[bytes, str]:
    """Unduh satu berkas dengan batas ukuran. Mengembalikan (isi, content-type). HTTP 429 dan 503
    (Wikimedia membatasi laju) diulang sampai tiga kali dengan jeda."""
    checked = safe_url(url)
    if not checked:
        raise OSError(f"alamat unduhan tidak aman: {url!r}")
    request = urllib.request.Request(checked, headers={"User-Agent": USER_AGENT})
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                declared = response.headers.get("Content-Length")
                if declared and declared.isdigit() and int(declared) > limit:
                    raise OSError(f"berkas lebih besar dari {limit} byte (Content-Length {declared})")
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise OSError(f"berkas lebih besar dari {limit} byte")
                return data, response.headers.get_content_type()
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRY_STATUS or attempt == len(RETRY_DELAYS):
                raise
            header = exc.headers.get("Retry-After") if exc.headers else None
            wait = min(int(header), 60) if header and header.isdigit() else RETRY_DELAYS[attempt]
            sleep(wait)
    raise AssertionError("tidak tercapai")


def safe_url(url: str) -> str | None:
    """Alamat unduhan yang boleh dipakai: https, bukan localhost, bukan alamat IP. Alamat diambil dari
    respons provider (data luar), jadi tidak dipercaya begitu saja. http dari provider dinaikkan ke https."""
    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme == "http":
        parts = parts._replace(scheme="https")
    host = parts.hostname or ""
    if parts.scheme != "https" or not host or host == "localhost" or host.endswith(".local"):
        return None
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    return urllib.parse.urlunsplit(parts._replace(path=urllib.parse.quote(parts.path, safe="/%~@:+,;=")))


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"\w+", text.lower()) if len(t) >= 3}


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", text).strip("-")[:80]


def _strip_html(text: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def _about(text: str = "", place: str = "", taken: str = "") -> dict[str, str]:
    """What the source says about the picture, short enough to print for every candidate."""
    given = {"shows": _strip_html(text)[:300], "place": _strip_html(place)[:200], "taken": _strip_html(taken)[:40]}
    return {key: value for key, value in given.items() if value}


def _candidate(provider: str, ident: str, media: str, query: str, text: str, download_url: str,
               source_url: str, holder: str, license_: str, attribution: str, rights_note: str,
               tags: list[str] | None = None, **extra: Any) -> dict:
    overlap = len(_tokens(query) & _tokens(text))
    return {
        "id": f"{provider}-{_slug(ident)}",
        "media_type": media,
        "download_url": safe_url(download_url) or download_url,  # tidak aman tetap dibawa, verify yang menolak
        "source_url": source_url,
        "holder": holder,
        "license": license_,
        "commercial_use": True,
        "access_date": date.today().isoformat(),
        "attribution": attribution,
        "rights_note": rights_note,
        "tags": tags or [],
        "score": max(1, overlap),
        "provider": provider,
        **extra,
    }


PEOPLE_NOTE = "periksa izin orang atau properti yang tampak di media"


def _cc(code: str, version: str) -> str:
    """Kode lisensi Openverse (by, by-sa, cc0, pdm) menjadi nama baku."""
    code = code.lower()
    if code == "cc0":
        return "CC0"
    if code == "pdm":
        return "PUBLIC-DOMAIN"
    return f"CC-{code.upper()}-{version}" if version else f"CC-{code.upper()}"


class Openverse:
    """Hanya foto: Openverse tidak punya video. Tanpa kunci, dengan batas laju untuk pemanggil anonim."""

    name = "openverse"

    def __init__(self, fetch: Fetch = fetch_json):
        self.fetch = fetch

    def search(self, query: str, media_type: str | None = None) -> list[dict]:
        if media_type == "video":
            return []
        url = (f"https://api.openverse.org/v1/images/?q={urllib.parse.quote(query)}"
               f"&license_type=commercial&mature=false&page_size={PER_PAGE}")
        out = []
        for r in self.fetch(url, None).get("results", []):
            if not r.get("url"):
                continue
            tags = [t["name"] for t in r.get("tags") or [] if t.get("name")]
            out.append(_candidate("openverse", r["id"], "photo", query, f"{r.get('title', '')} {' '.join(tags)}", r["url"],
                                  r.get("foreign_landing_url") or r.get("detail_url", ""), r.get("creator") or "",
                                  _cc(r.get("license", ""), r.get("license_version", "")), r.get("attribution", ""),
                                  PEOPLE_NOTE, tags, provider_source=r.get("source", ""),
                                  about=_about(f"{r.get('title') or ''}; tags: {', '.join(tags[:12])}")))
        return out


def _commons_license(short: str) -> str:
    low = short.lower().strip()
    if low in ("cc0", "cc0 1.0"):
        return "CC0"
    if "public domain" in low or low == "pd":
        return "PUBLIC-DOMAIN"
    match = re.fullmatch(r"cc[- ](by(?:-sa|-nc|-nd|-nc-sa|-nc-nd)?)[- ]([\d.]+)", low)
    if match:
        return f"CC-{match[1].upper()}-{match[2]}"
    return re.sub(r"[^A-Z0-9.]+", "-", short.upper()).strip("-") or "TIDAK-DIKETAHUI"


class WikimediaCommons:
    name = "wikimedia"

    def __init__(self, fetch: Fetch = fetch_json):
        self.fetch = fetch

    def search(self, query: str, media_type: str | None = None) -> list[dict]:
        url = ("https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrnamespace=6"
               f"&gsrlimit={PER_PAGE}&gsrsearch={urllib.parse.quote(query)}"
               f"&prop=imageinfo&iiprop=url%7Cextmetadata%7Cmime%7Csize&iiurlwidth={COMMONS_WIDTH}&format=json")
        out = []
        reply = self.fetch(url, None)
        if reply.get("error"):  # sent with HTTP 200, e.g. cirrussearch-too-busy-error
            raise OSError(f"Wikimedia: {reply['error'].get('code', 'error')}")
        for page in (reply.get("query") or {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            mime, meta = info.get("mime", ""), info.get("extmetadata") or {}
            media = "photo" if mime.startswith("image/") else "video" if mime.startswith("video/") else None
            if not media or (media_type and media != media_type) or not info.get("url"):
                continue
            value = lambda key, meta=meta: _strip_html((meta.get(key) or {}).get("value"))  # noqa: E731
            artist, short = value("Artist"), value("LicenseShortName")
            title = page.get("title", "").removeprefix("File:")
            # Coordinates are rare, but the categories usually name the town or the country.
            spot = ", ".join(filter(None, (value("GPSLatitude"), value("GPSLongitude"))))
            about = _about(value("ImageDescription"), "; ".join(filter(None, (spot, value("Categories").replace("|", ", ")))),
                           value("DateTimeOriginal"))
            # Originals are throttled and often too large; the renderer needs no more than this.
            address = (info.get("thumburl") if media == "photo" else None) or info["url"]
            out.append(_candidate("wikimedia", title, media, query, title, address,
                                  info.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(page['title'])}",
                                  artist, _commons_license(short), f"{artist} / Wikimedia Commons, {short}".strip(" /,"),
                                  PEOPLE_NOTE, mime=mime, size=info.get("size"), about=about,
                                  flags=[] if value("Restrictions") == "" else [f"pembatasan: {value('Restrictions')}"]))
        return out


class Nasa:
    """NASA Image and Video Library. Umumnya bukan materi berhak cipta, tetapi sebagian milik pihak ketiga,
    dan tidak boleh menyiratkan dukungan NASA. Butir bertanda hak cipta ditolak oleh verify (flags)."""

    name = "nasa"

    def __init__(self, fetch: Fetch = fetch_json):
        self.fetch = fetch

    def search(self, query: str, media_type: str | None = None) -> list[dict]:
        wanted = {"photo": "image", "video": "video"}.get(media_type or "", "image,video")
        data = self.fetch(f"https://images-api.nasa.gov/search?q={urllib.parse.quote(query)}&media_type={wanted}&page_size={PER_PAGE}", None)
        out = []
        for item in (data.get("collection") or {}).get("items", []):
            meta = (item.get("data") or [{}])[0]
            nasa_id, kind = meta.get("nasa_id"), meta.get("media_type")
            if not nasa_id or kind not in ("image", "video"):
                continue
            if kind == "image":
                link = next((l for l in item.get("links", []) if l.get("render") == "image" and l.get("href")), None)
                download = link["href"] if link else None
            else:
                download = self._video_file(item.get("href"))
            if not download:
                continue
            text = f"{meta.get('title', '')} {meta.get('description', '')}"
            credit = meta.get("secondary_creator") or (meta.get("photographer") if meta.get("photographer") not in (None, "NA") else "")
            flags = ["teks menyebut hak cipta"] if re.search(r"copyright|©|\(c\)", text, re.I) else []
            out.append(_candidate("nasa", nasa_id, "photo" if kind == "image" else "video", query,
                                  f"{text} {' '.join(meta.get('keywords') or [])}", download,
                                  f"https://images.nasa.gov/details/{urllib.parse.quote(nasa_id)}",
                                  f"NASA{', ' + credit if credit else ''}", "NASA-MEDIA",
                                  f"Image Credit: NASA{', ' + credit if credit else ''} ({nasa_id})",
                                  PEOPLE_NOTE + "; tidak boleh menyiratkan dukungan NASA",
                                  meta.get("keywords") or [], flags=flags,
                                  about=_about(text, meta.get("location") or "", (meta.get("date_created") or "")[:10])))
        return out

    def _video_file(self, collection_url: str | None) -> str | None:
        """Berkas MP4 terbaik dari daftar berkas butir video; ukuran menengah, bukan aslinya."""
        if not collection_url or not safe_url(collection_url):
            return None
        try:
            files = self.fetch(safe_url(collection_url) or "", None)
        except OSError:
            return None
        mp4 = [f for f in files if isinstance(f, str) and f.lower().endswith(".mp4")]
        for suffix in ("~large.mp4", "~medium.mp4", "~mobile.mp4"):
            for f in mp4:
                if f.endswith(suffix):
                    return f
        return None


NAMES = ("openverse", "wikimedia", "nasa")
VIA_ENGINE = ("pexels", "pixabay")


def providers_from_names(names: list[str], fetch: Fetch = fetch_json) -> tuple[list, list[str]]:
    """Provider tanpa kunci yang diminta. 'all' berarti semuanya. Pexels dan Pixabay lewat --engine."""
    selected = NAMES if "all" in names else tuple(names)
    providers = []
    for name in selected:
        if name in VIA_ENGINE:
            raise ValueError(f"{name} dipanggil engines, bukan editorial: pakai --engine")
        if name not in NAMES:
            raise ValueError(f"provider {name!r} tidak dikenal; pilih {list(NAMES)} atau all")
        providers.append({"openverse": Openverse, "wikimedia": WikimediaCommons, "nasa": Nasa}[name](fetch))
    return providers, []
