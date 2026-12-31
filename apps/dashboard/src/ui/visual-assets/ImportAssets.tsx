import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { translate } from "../i18n";
import { Code, Failure, Panel } from "../parts";
import { when } from "../format";
import { useAct } from "../useAct";
import {
  batchStateLabel,
  contentTypeOf,
  sha256Of,
  uploadObject,
  useOnce,
  type Batch,
  type BatchItem,
  type ImportItem,
  type ImportManifest,
  type Preflight,
} from "./api";
import { Facts, VaBadge } from "./parts";

/** One licence the server knows, as the acquisition options list it. */
type License = { id: string; reusable: boolean; selectable: boolean };

/** Items refused by a limit the owner sets on the settings page. */
const LIMIT_REFUSALS: Record<string, string> = {
  "file.too_large": "Berkas lebih besar dari batas {limit} MB.",
  "visual.url_too_large": "Berkas di alamat itu lebih besar dari batas.",
  "texture.too_large": "Tekstur model ini {pixels} piksel, sedangkan batasnya {limit} piksel.",
};

function batchTone(status: string) {
  if (status === "succeeded") return "good";
  if (status === "failed") return "bad";
  if (status === "partial") return "warn";
  if (status === "cancelled") return "plain";
  return "busy";
}

function itemTone(state: string) {
  if (state === "succeeded") return "good";
  if (state === "failed") return "bad";
  if (state === "quarantined") return "bad";
  if (state === "cancelled") return "plain";
  return "busy";
}

/** One imported item: what happened to it, and the error a person can act on. */
function ItemRow({ item }: { item: BatchItem }) {
  return (
    <li className="grid gap-1">
      <div className="va-row">
        <strong>{item.name}</strong>
        <Code>{item.item_key}</Code>
        <VaBadge label={batchStateLabel(item.state)} tone={itemTone(item.state)} />
        {item.quarantined && <VaBadge label={translate("Karantina")} tone="bad" />}
        {item.attempts > 0 && (
          <span className="muted">{translate("{count} percobaan ulang", { count: item.attempts })}</span>
        )}
        <span className="spacer" />
        <span className="muted">{when(item.updated_at)}</span>
      </div>
      {item.error_code && (
        <p className="failure" role="alert">
          {item.error_code === "visual.url_is_page" ? (
            <>
              {translate("Alamat ini halaman web, bukan berkas. Untuk halaman, pakai Ambil Sumber; atau beri alamat unduhan berkasnya langsung.")}{" "}
              <a href="#/visual-assets/acquire">{translate("Ambil Sumber")}</a>
            </>
          ) : LIMIT_REFUSALS[item.error_code] ? (
            <>
              {translate(LIMIT_REFUSALS[item.error_code], {
                limit: String(item.error_detail?.limit_mb ?? item.error_detail?.limit ?? ""),
                pixels: String(item.error_detail?.pixels ?? ""),
              })}{" "}
              <a href="#/visual-assets/settings">{translate("Ubah batasnya")}</a>
            </>
          ) : (
            String(item.error_detail?.message ?? "")
          )}{" "}
          <Code>{item.error_code}</Code>
          {item.error_detail && Object.keys(item.error_detail).length > 0 && (
            <details>
              <summary>{translate("Rincian teknis")}</summary>
              <Code>{JSON.stringify(item.error_detail)}</Code>
            </details>
          )}
        </p>
      )}
      <div className="va-row">
        {item.asset_id && (
          <a href={`#/visual-assets/assets/${item.asset_id}`}>
            {item.version_id ? translate("Buka aset & versi") : translate("Buka aset")}
          </a>
        )}
        {!item.asset_id && <span className="muted">{translate("Belum menjadi aset.")}</span>}
      </div>
    </li>
  );
}

function BatchView({ batch, changed }: { batch: Batch; changed: () => void }) {
  const { busy, error, run } = useAct(changed);
  return (
    <div className="grid gap-2">
      <div className="va-row">
        <strong>Batch {batch.id.slice(0, 8)}</strong>
        <VaBadge label={batchStateLabel(batch.status)} tone={batchTone(batch.status)} />
        <span className="muted">
          {translate("{succeeded}/{total} berhasil · {failed} gagal · diperbarui {when}", {
            succeeded: batch.succeeded,
            total: batch.total,
            failed: batch.failed,
            when: when(batch.updated_at),
          })}
        </span>
      </div>
      <ul className="va-list">
        {(batch.items ?? []).map((item) => (
          <ItemRow key={item.id} item={item} />
        ))}
      </ul>
      <div className="actions">
        <Button
          variant="outline"
          disabled={busy || batch.failed === 0}
          onClick={() =>
            void run(() =>
              unwrap(
                api.POST("/v1/owner/visual-assets/work/imports/{batch_id}/retry", {
                  params: { path: { batch_id: batch.id } },
                }),
              ),
            )
          }
        >
          {translate("Ulangi item yang gagal")}
        </Button>
        <Button
          variant="outline"
          disabled={busy || !["queued", "running", "partial"].includes(batch.status)}
          onClick={() =>
            void run(() =>
              unwrap(
                api.POST("/v1/owner/visual-assets/work/imports/{batch_id}/cancel", {
                  params: { path: { batch_id: batch.id } },
                }),
              ),
            )
          }
        >
          {translate("Batalkan sisa batch")}
        </Button>
        <Button variant="outline" disabled={busy} onClick={changed}>
          {translate("Segarkan")}
        </Button>
      </div>
      {error && <Failure error={error} onRetry={changed} />}
    </div>
  );
}

/** The API's own preflight, shown before anything is queued. */
export function PreflightReport({ result }: { result: Preflight }) {
  return (
    <div className="grid gap-1">
      <p className={result.ok ? "" : "failure"} role={result.ok ? undefined : "alert"}>
        {result.ok
          ? translate("Preflight bersih: semua item bisa diimpor.")
          : translate("Preflight menemukan masalah.")}
      </p>
      {(result.issues ?? []).length > 0 && (
        <ul className="va-checks">
          {(result.issues ?? []).map((issue, index) => (
            <li key={`${issue.code}-${index}`} className="bad">
              <strong>{issue.code}</strong> {issue.message}
              {issue.item_key ? translate(" (item {key})", { key: issue.item_key }) : ""}
              {issue.field ? ` · ${issue.field}` : ""}
            </li>
          ))}
        </ul>
      )}
      {result.items.length > 0 && (
        <ul className="va-checks">
          {result.items.map((item) => (
            <li key={item.item_key} className={item.ok ? "good" : "warn"}>
              <strong>{item.item_key}</strong> {item.ok ? translate("siap") : translate("perlu diperbaiki")}
              {item.existing_version_id ? translate(" · sudah ada sebagai versi terdaftar") : ""}
            </li>
          ))}
        </ul>
      )}
      {Object.keys(result.limits ?? {}).length > 0 && (
        <Facts
          rows={Object.entries(result.limits ?? {}).map(([key, value]) => [
            key,
            <Code key={key}>{String(value)}</Code>,
          ])}
        />
      )}
    </div>
  );
}

/** Start one batch from a manifest; the same Idempotency-Key returns the same batch. */
function useStartBatch(onStarted: (batch: Batch) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const start = async (manifest: ImportManifest) => {
    setBusy(true);
    setError(undefined);
    try {
      const batch = await unwrap(
        api.POST("/v1/owner/visual-assets/work/imports", {
          params: { header: { "Idempotency-Key": crypto.randomUUID() } },
          body: manifest,
        }),
      );
      onStarted(batch);
      return true;
    } catch (caught) {
      setError(caught as Error);
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, start };
}

function partKey(name: string) {
  const stem = name.replace(/\.[^.]+$/, "").toLowerCase();
  const safe = stem.replace(/[^a-z0-9_.-]+/g, "-").replace(/^[^a-z0-9]+/, "").slice(0, 64);
  return safe || `item-${Date.now().toString(36)}`;
}

/** One file from this computer, uploaded under its own hash, then queued as one item. */
function SingleUpload({ onStarted }: { onStarted: (batch: Batch) => void }) {
  const ids = { key: useId(), name: useId(), category: useId(), creator: useId(), license: useId(), attribution: useId(), tags: useId(), file: useId(), url: useId() };
  const [kind, setKind] = useState<"upload" | "url">("upload");
  const [file, setFile] = useState<File>();
  const [url, setUrl] = useState("");
  const [itemKey, setItemKey] = useState("");
  const [name, setName] = useState("");
  const [category, setCategory] = useState("prop");
  const [creator, setCreator] = useState("");
  const [license, setLicense] = useState("");
  const [attribution, setAttribution] = useState("");
  const [tags, setTags] = useState("");
  const [progress, setProgress] = useState<string>();
  const [preflight, setPreflight] = useState<Preflight>();
  const [manifest, setManifest] = useState<ImportManifest>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const { busy: starting, error: startError, start } = useStartBatch(onStarted);
  const options = useOnce(
    useCallback(() => unwrap(api.GET("/v1/owner/visual-assets/acquisitions/options")), []),
  );
  const licenses = ((options.data?.licenses ?? []) as License[]).filter((option) => option.selectable);

  function pickFile(next: File | undefined) {
    setFile(next);
    setPreflight(undefined);
    if (!next) return;
    const stem = next.name.replace(/\.[^.]+$/, "");
    if (!itemKey) setItemKey(partKey(next.name));
    if (!name) setName(stem);
  }

  async function build(): Promise<ImportManifest | undefined> {
    if (kind === "upload" && !file) {
      setError(new Error(translate("Pilih berkas yang akan diimpor.")));
      return undefined;
    }
    if (kind === "url" && !url.trim()) {
      setError(new Error(translate("Isi alamat sumber.")));
      return undefined;
    }
    setError(undefined);
    setBusy(true);
    try {
      let source: ImportItem["source"];
      let format: string | undefined;
      if (kind === "upload" && file) {
        format = file.name.split(".").pop()?.toLowerCase();
        setProgress(translate("Menghitung sha256…"));
        const sha256 = await sha256Of(file);
        setProgress(translate("Mengunggah berkas…"));
        const uploaded = await uploadObject(file, sha256, contentTypeOf(file.name, format ?? "bin"));
        source = { kind: "upload", artifact_id: uploaded.artifact_id, sha256: uploaded.sha256, expected_sha256: uploaded.sha256, expected_bytes: uploaded.bytes };
      } else {
        // Only the file name can carry an extension; a page address has none to declare.
        format = /\/[^/]+\.([a-z0-9]{1,8})(?:[?#]|$)/i.exec(url.trim().replace(/^https:\/\/[^/]*/i, ""))?.[1]?.toLowerCase();
        source = { kind: "url", url: url.trim() };
      }
      const item: ImportItem = {
        item_key: itemKey || partKey(name || (file?.name ?? "item")),
        name: name || itemKey || translate("Tanpa nama"),
        category,
        tags: tags
          .split(",")
          .map((tag) => tag.trim())
          .filter(Boolean),
        format: format,
        source,
        creator: creator || undefined,
        license_id: license || undefined,
        attribution: attribution || undefined,
        preview: false,
      };
      const next: ImportManifest = { schema_version: 1, preview: false, items: [item] };
      setManifest(next);
      setProgress(translate("Preflight…"));
      const report = await unwrap(api.POST("/v1/owner/visual-assets/work/imports/preflight", { body: next }));
      setPreflight(report);
      return next;
    } catch (caught) {
      setError(caught as Error);
      setManifest(undefined);
      return undefined;
    } finally {
      setProgress(undefined);
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-2">
      <form
        className="va-form"
        onSubmit={(event) => {
          event.preventDefault();
          void build();
        }}
      >
        <label>
          <span>{translate("Sumber")}</span>
          <NativeSelect value={kind} onChange={(event) => setKind(event.target.value as "upload" | "url")}>
            <option value="upload">{translate("Berkas dari komputer")}</option>
            <option value="url">{translate("URL (HTTPS)")}</option>
          </NativeSelect>
        </label>
        {kind === "upload" ? (
          <label className="wide">
            <span>{translate("Berkas")}</span>
            <input
              id={ids.file}
              type="file"
              accept="image/png,image/webp,image/jpeg,image/svg+xml,model/gltf-binary,model/gltf+json"
              onChange={(event) => pickFile(event.target.files?.[0])}
            />
          </label>
        ) : (
          <label className="wide">
            <span>{translate("Alamat sumber")}</span>
            <Input
              id={ids.url}
              type="url"
              inputMode="url"
              placeholder="https://…"
              value={url}
              onChange={(event) => {
                setUrl(event.target.value);
                setPreflight(undefined);
              }}
            />
          </label>
        )}
        <label>
          <span>{translate("Kunci item")}</span>
          <Input id={ids.key} value={itemKey} maxLength={64} onChange={(event) => setItemKey(event.target.value)} />
        </label>
        <label>
          <span>{translate("Nama")}</span>
          <Input id={ids.name} value={name} maxLength={200} onChange={(event) => setName(event.target.value)} />
        </label>
        <label>
          <span>{translate("Kategori")}</span>
          <Input id={ids.category} value={category} maxLength={64} onChange={(event) => setCategory(event.target.value)} />
        </label>
        <label>
          <span>{translate("Pencipta")}</span>
          <Input id={ids.creator} value={creator} maxLength={512} onChange={(event) => setCreator(event.target.value)} />
        </label>
        <label>
          <span>{translate("Lisensi")}</span>
          <NativeSelect id={ids.license} value={license} onChange={(event) => setLicense(event.target.value)}>
            <option value="">{translate("Belum diketahui")}</option>
            {licenses.map((option) => (
              <option key={option.id} value={option.id}>
                {option.reusable
                  ? option.id
                  : translate("{license} (tidak bisa dipakai produksi)", { license: option.id })}
              </option>
            ))}
          </NativeSelect>
        </label>
        <label className="wide">
          <span>{translate("Atribusi (teks yang wajib ditampilkan)")}</span>
          <Input
            id={ids.attribution}
            value={attribution}
            maxLength={2048}
            onChange={(event) => setAttribution(event.target.value)}
          />
        </label>
        <label className="wide">
          <span>{translate("Tag (pisahkan dengan koma)")}</span>
          <Input id={ids.tags} value={tags} onChange={(event) => setTags(event.target.value)} />
        </label>
        <div className="wide actions">
          <Button type="submit" disabled={busy || starting || !options.data}>
            {busy ? translate("Menyiapkan…") : translate("Preflight")}
          </Button>
          {progress && <span role="status">{progress}</span>}
          {manifest && preflight && (
            <Button
              type="button"
              disabled={starting || !preflight.ok}
              onClick={() => {
                if (manifest) void start(manifest);
              }}
            >
              {starting ? translate("Mengantrekan…") : translate("Mulai impor")}
            </Button>
          )}
        </div>
      </form>
      {options.error && <Failure error={options.error} onRetry={options.reload} />}
      {error && <Failure error={error} onRetry={() => void build()} />}
      {startError && <Failure error={startError} />}
      {preflight && <PreflightReport result={preflight} />}
    </div>
  );
}

/** A manifest written by hand: the batch form, for many items at once. */
function ManifestImport({ onStarted }: { onStarted: (batch: Batch) => void }) {
  const field = useId();
  const [text, setText] = useState("");
  const [parsed, setParsed] = useState<ImportManifest>();
  const [preflight, setPreflight] = useState<Preflight>();
  const [error, setError] = useState<Error>();
  const { busy: starting, error: startError, start } = useStartBatch(onStarted);

  async function check() {
    setError(undefined);
    setPreflight(undefined);
    setParsed(undefined);
    try {
      const value = JSON.parse(text) as ImportManifest;
      setParsed(value);
      setPreflight(await unwrap(api.POST("/v1/owner/visual-assets/work/imports/preflight", { body: value })));
    } catch (caught) {
      setError(caught as Error);
    }
  }

  return (
    <div className="grid gap-2">
      <form
        className="va-form"
        onSubmit={(event) => {
          event.preventDefault();
          void check();
        }}
      >
        <label className="wide">
          <span>{translate("Manifest JSON (schema_version 1)")}</span>
          <Textarea
            id={field}
            rows={10}
            value={text}
            spellCheck={false}
            placeholder={`{
  "schema_version": 1,
  "items": [
    {
      "item_key": "lampion",
      "name": "Lampion Kertas",
      "category": "prop",
      "format": "png",
      "creator": "studio",
      "license_id": "CC0-1.0",
      "source": { "kind": "upload", "sha256": "<sha256>" }
    }
  ]
}`}
            onChange={(event) => setText(event.target.value)}
          />
        </label>
        <div className="wide actions">
          <Button type="submit" disabled={starting || !text.trim()}>
            {translate("Preflight manifest")}
          </Button>
          {parsed && preflight && (
            <Button
              type="button"
              disabled={starting || !preflight.ok}
              onClick={() => void start(parsed)}
            >
              {starting ? translate("Mengantrekan…") : translate("Mulai impor batch")}
            </Button>
          )}
        </div>
      </form>
      {error && <Failure error={error} onRetry={() => void check()} />}
      {startError && <Failure error={startError} />}
      {preflight && <PreflightReport result={preflight} />}
    </div>
  );
}

export function ImportAssets() {
  const [query, setQuery] = useHashQuery();
  const batchId = query.get("batch") ?? undefined;
  const [started, setStarted] = useState<Batch>();
  const batch = useOnce(
    useCallback(
      () =>
        batchId
          ? unwrap(
              api.GET("/v1/owner/visual-assets/work/imports/{batch_id}", {
                params: { path: { batch_id: batchId } },
              }),
            )
          : Promise.resolve(undefined),
      [batchId],
    ),
  );
  const history = useOnce(
    useCallback(() => unwrap(api.GET("/v1/owner/visual-assets/work/imports")), []),
  );
  const shown = batch.data ?? started;
  const reload = () => {
    batch.reload();
    history.reload();
  };

  return (
    <div className="grid gap-3">
      <Panel
        icon="plus"
        title={translate("Impor berkas")}
        note={translate(
          "Satu aset dari komputer atau URL. Berkas diunggah lebih dulu, lalu preflight memeriksanya sebelum diantrekan.",
        )}
      >
        <SingleUpload
          onStarted={(next) => {
            setStarted(next);
            setQuery({ batch: next.id });
            history.reload();
          }}
        />
      </Panel>

      <Panel
        icon="doc"
        title={translate("Batch lewat manifest")}
        note={translate(
          "Banyak item sekaligus. Preflight memeriksa kunci, sumber, dan duplikat sebelum satu pun dibaca.",
        )}
      >
        <ManifestImport
          onStarted={(next) => {
            setStarted(next);
            setQuery({ batch: next.id });
            history.reload();
          }}
        />
      </Panel>

      {shown && (
        <Panel
          icon="list"
          title={translate("Progres batch")}
          note={translate("Setiap item punya keadaan sendiri; yang gagal bisa diulang sendiri.")}
        >
          <BatchView batch={shown} changed={reload} />
        </Panel>
      )}

      <Panel
        icon="clock"
        title={translate("Riwayat batch")}
        note={translate("Batch terakhir beserta hasil per itemnya.")}
      >
        {history.error && <Failure error={history.error} onRetry={history.reload} />}
        {history.data && history.data.items.length === 0 && (
          <p className="empty">{translate("Belum ada batch impor.")}</p>
        )}
        {history.data && history.data.items.length > 0 && (
          <ul className="va-list">
            {history.data.items.map((item) => (
              <li key={item.id} className="va-row">
                <strong>Batch {item.id.slice(0, 8)}</strong>
                <VaBadge label={batchStateLabel(item.status)} tone={batchTone(item.status)} />
                <span className="muted">
                  {translate("{succeeded}/{total} berhasil · {failed} gagal · {when}", {
                    succeeded: item.succeeded,
                    total: item.total,
                    failed: item.failed,
                    when: when(item.created_at),
                  })}
                </span>
                <span className="spacer" />
                <Button variant="outline" type="button" onClick={() => setQuery({ batch: item.id })}>
                  {translate("Lihat")}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
