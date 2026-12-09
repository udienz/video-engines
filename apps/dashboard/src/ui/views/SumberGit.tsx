import { useCallback, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { recent } from "../format";
import { useResource } from "../hooks";
import { Icon } from "../icons";
import { Code, Failure, Loaded } from "../parts";

type Source = Schemas["SourceOut"];

const KINDS: Record<string, string> = { https_token: "Token HTTPS", ssh_key: "Kunci SSH" };
const RESULTS: Record<string, string> = { ok: "Berhasil", failed: "Gagal", running: "Berjalan" };

/** Run a write, keep its error on screen, and reload when it succeeds. */
function useAction(done: () => void) {
  const [error, setError] = useState<Error>();
  const [busy, setBusy] = useState(false);
  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setError(undefined);
    try {
      await action();
      done();
      return true;
    } catch (caught) {
      setError(caught as Error);
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { run, busy, error };
}

function interval(seconds: number | null): string {
  if (seconds === null) return "Hanya manual";
  return seconds % 3600 === 0 ? `Tiap ${seconds / 3600} jam` : `Tiap ${Math.round(seconds / 60)} menit`;
}

/** The credential of one source: write-only, so the form never shows what is stored. */
function CredentialForm({ source, reload }: { source: Source; reload: () => void }) {
  const [kind, setKind] = useState(source.credential?.kind ?? "https_token");
  const [value, setValue] = useState("");
  const [label, setLabel] = useState(source.credential?.owner_label ?? "");
  const ids = [useId(), useId(), useId()];
  const { run, busy, error } = useAction(reload);

  async function save(event: FormEvent) {
    event.preventDefault();
    const saved = await run(() =>
      unwrap(
        api.PUT("/v1/owner/inventory/sources/{source_id}/credential", {
          params: { path: { source_id: source.id } },
          body: { kind: kind as "https_token" | "ssh_key", value, owner_label: label.trim() || null },
        }),
      ),
    );
    if (saved) setValue("");
  }

  return (
    <form className="source-form" onSubmit={save}>
      <label htmlFor={ids[0]}>Jenis kredensial</label>
      <NativeSelect id={ids[0]} value={kind} onChange={(e) => setKind(e.target.value)}>
        {Object.entries(KINDS).map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </NativeSelect>
      <label htmlFor={ids[1]}>{kind === "ssh_key" ? "Kunci privat SSH" : "Token akses"}</label>
      {kind === "ssh_key" ? (
        <textarea
          id={ids[1]}
          className="secret-area"
          required
          spellCheck={false}
          autoComplete="off"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      ) : (
        <Input
          id={ids[1]}
          type="password"
          autoComplete="new-password"
          spellCheck={false}
          required
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      )}
      <label htmlFor={ids[2]}>Pemilik kredensial (opsional)</label>
      <Input id={ids[2]} maxLength={64} value={label} onChange={(e) => setLabel(e.target.value)} />
      <div className="actions">
        <Button type="submit" disabled={busy}>
          {busy ? "Menyimpan…" : source.credential ? "Ganti kredensial" : "Simpan kredensial"}
        </Button>
        {source.credential && (
          <Button
            variant="danger"
            type="button"
            disabled={busy}
            onClick={() =>
              void run(() =>
                unwrap(
                  api.DELETE("/v1/owner/inventory/sources/{source_id}/credential", {
                    params: { path: { source_id: source.id } },
                  }),
                ),
              )
            }
          >
            <Icon name="trash" size={16} /> Hapus kredensial
          </Button>
        )}
      </div>
      <p className="muted">Nilai ini dienkripsi dan tidak akan ditampilkan lagi setelah disimpan.</p>
      {error && <Failure error={error} />}
    </form>
  );
}

function SourceCard({ source, reload }: { source: Source; reload: () => void }) {
  const [open, setOpen] = useState(false);
  const { run, busy, error } = useAction(reload);
  const last = source.last_run;
  const id = { path: { source_id: source.id } };

  return (
    <li className="source-card">
      <header>
        <h3>{source.name}</h3>
        <span className={`badge ${source.enabled ? "good" : "plain"}`}>{source.enabled ? "Aktif" : "Dimatikan"}</span>
      </header>
      <p>
        <Code>{source.url}</Code> · cabang <Code>{source.branch}</Code>
      </p>
      <dl className="source-facts">
        <div>
          <dt>Jadwal</dt>
          <dd>
            {interval(source.interval_seconds)}
            {source.next_run_at && <small className="block">Berikutnya {recent(source.next_run_at)}</small>}
          </dd>
        </div>
        <div>
          <dt>Kredensial</dt>
          <dd>
            {source.credential
              ? `${KINDS[source.credential.kind] ?? source.credential.kind}${source.credential.owner_label ? `, ${source.credential.owner_label}` : ""}`
              : "Belum diisi (hanya untuk sumber publik)"}
          </dd>
        </div>
        <div>
          <dt>Sinkron terakhir</dt>
          <dd>
            {last ? (
              <>
                {RESULTS[last.result] ?? last.result}, {recent(last.started_at)}
                {last.found !== null && (
                  <small className="block">
                    {last.found} berkas ditemukan, {last.registered ?? 0} didaftarkan
                  </small>
                )}
                {last.reason_code && <small className="block"><Code>{last.reason_code}</Code></small>}
              </>
            ) : (
              "Belum pernah"
            )}
            {source.sync_requested_at && <small className="block">Sinkron manual menunggu giliran</small>}
          </dd>
        </div>
      </dl>
      <div className="actions">
        <Button
          disabled={busy || !!source.sync_requested_at}
          onClick={() => void run(() => unwrap(api.POST("/v1/owner/inventory/sources/{source_id}/sync", { params: id })))}
        >
          <Icon name="play" size={16} /> Sinkronkan sekarang
        </Button>
        <Button variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
          <Icon name="key" size={16} /> Kredensial
        </Button>
        <Button
          variant="outline"
          disabled={busy}
          onClick={() =>
            void run(() =>
              unwrap(
                api.PATCH("/v1/owner/inventory/sources/{source_id}", {
                  params: id,
                  body: { enabled: !source.enabled },
                }),
              ),
            )
          }
        >
          {source.enabled ? "Matikan" : "Aktifkan"}
        </Button>
        <Button
          variant="danger"
          disabled={busy}
          onClick={() => {
            if (window.confirm(`Hapus sumber ${source.name}? Item yang sudah masuk inventaris tetap ada.`))
              void run(() => unwrap(api.DELETE("/v1/owner/inventory/sources/{source_id}", { params: id })));
          }}
        >
          <Icon name="trash" size={16} /> Hapus
        </Button>
      </div>
      {error && <Failure error={error} />}
      {open && <CredentialForm source={source} reload={reload} />}
    </li>
  );
}

function AddSource({ reload }: { reload: () => void }) {
  const [form, setForm] = useState({ name: "", url: "", branch: "main", hours: "6", hostKeys: "" });
  const ids = [useId(), useId(), useId(), useId(), useId()];
  const { run, busy, error } = useAction(reload);
  const ssh = !form.url.startsWith("https://") && form.url !== "";
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm({ ...form, [key]: e.target.value });

  async function submit(event: FormEvent) {
    event.preventDefault();
    const hours = Number(form.hours);
    const saved = await run(() =>
      unwrap(
        api.POST("/v1/owner/inventory/sources", {
          body: {
            name: form.name.trim(),
            url: form.url.trim(),
            branch: form.branch.trim() || "main",
            layout: "video_editorial",
            enabled: true,
            interval_seconds: hours > 0 ? Math.round(hours * 3600) : null,
            host_keys: ssh ? form.hostKeys : null,
          },
        }),
      ),
    );
    if (saved) setForm({ name: "", url: "", branch: "main", hours: "6", hostKeys: "" });
  }

  return (
    <form className="source-form" onSubmit={submit}>
      <h3>Tambah sumber</h3>
      <label htmlFor={ids[0]}>Nama</label>
      <Input id={ids[0]} required maxLength={64} value={form.name} onChange={set("name")} />
      <label htmlFor={ids[1]}>Alamat repositori</label>
      <Input
        id={ids[1]}
        required
        placeholder="https://github.com/organisasi/repositori.git"
        value={form.url}
        onChange={set("url")}
      />
      <label htmlFor={ids[2]}>Cabang</label>
      <Input id={ids[2]} required value={form.branch} onChange={set("branch")} />
      <label htmlFor={ids[3]}>Sinkron otomatis tiap berapa jam (0 = hanya manual)</label>
      <Input id={ids[3]} type="number" min="0" step="0.5" value={form.hours} onChange={set("hours")} />
      {ssh && (
        <>
          <label htmlFor={ids[4]}>Kunci host SSH (format known_hosts)</label>
          <textarea
            id={ids[4]}
            className="secret-area"
            required
            spellCheck={false}
            value={form.hostKeys}
            onChange={set("hostKeys")}
          />
        </>
      )}
      <p className="muted">Kredensial diisi setelah sumber dibuat, lewat tombol Kredensial pada sumbernya.</p>
      <Button type="submit" disabled={busy}>
        <Icon name="plus" size={16} /> {busy ? "Menyimpan…" : "Tambah sumber"}
      </Button>
      {error && <Failure error={error} />}
    </form>
  );
}

export function SumberGit() {
  const load = useCallback(() => unwrap(api.GET("/v1/owner/inventory/sources")), []);
  const sources = useResource(load);
  return (
    <>
      <Loaded resource={sources} what="sumber Git">
        {(list) =>
          list.length === 0 ? (
            <p>Belum ada sumber. Tambahkan repositori Git di bawah untuk mulai mengisi inventaris dari isinya.</p>
          ) : (
            <ul className="source-list">
              {list.map((source) => (
                <SourceCard key={source.id} source={source} reload={sources.reload} />
              ))}
            </ul>
          )
        }
      </Loaded>
      <AddSource reload={sources.reload} />
    </>
  );
}
