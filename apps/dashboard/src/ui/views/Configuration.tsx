import { useCallback, useId, useState, type FormEvent } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { useResource, useRoute } from "../hooks";
import { Badge, Failure, Loaded, Panel, Table } from "../parts";

type Destination = Schemas["DestinationOut"];

const PLATFORMS: Record<string, string> = { youtube: "YouTube", instagram: "Instagram Reels", tiktok: "TikTok" };

/** Run a write, then reload. The error stays on screen until the next attempt. */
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

/** A write-only field: the value is sent once and never shown again. */
function SecretForm({
  label,
  present,
  save,
  clear,
}: {
  label: string;
  present: boolean;
  save: (value: string) => Promise<unknown>;
  clear: () => Promise<unknown>;
}) {
  const [value, setValue] = useState("");
  const [open, setOpen] = useState(false);
  const field = useId();
  const { run, busy, error } = useAction(() => setOpen(false));

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (await run(() => save(value.trim()))) setValue("");
  }

  if (!open) {
    return (
      <>
        <button type="button" aria-label={`${present ? "Ganti" : "Isi"} ${label}`} onClick={() => setOpen(true)}>
          {present ? "Ganti" : "Isi"}
        </button>
        {present && (
          <button
            type="button"
            aria-label={`Hapus ${label}`}
            disabled={busy}
            onClick={() => void run(clear)}
          >
            Hapus
          </button>
        )}
        {error && <Failure error={error} />}
      </>
    );
  }
  return (
    <form className="reason" onSubmit={submit} onKeyDown={(e) => e.key === "Escape" && setOpen(false)}>
      <label htmlFor={field}>{label}</label>
      <input
        id={field}
        type="password"
        autoComplete="off"
        required
        value={value}
        onChange={(e) => setValue(e.target.value)}
      />
      <button type="submit" disabled={busy || value.trim() === ""}>
        Simpan
      </button>
      <button type="button" onClick={() => setOpen(false)}>
        Batal
      </button>
      <p className="muted">Nilai ini tidak akan ditampilkan lagi setelah disimpan.</p>
      {error && <Failure error={error} />}
    </form>
  );
}

function NewDestination({ done }: { done: () => void }) {
  const [form, setForm] = useState({ id: "", platform: "youtube", brand_id: "", label: "" });
  const ids = { id: useId(), platform: useId(), brand: useId(), label: useId() };
  const { run, busy, error } = useAction(done);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const body = { ...form, platform: form.platform as Destination["platform"] };
    if (await run(() => unwrap(api.POST("/v1/owner/destinations", { body })))) {
      setForm({ id: "", platform: form.platform, brand_id: "", label: "" });
    }
  }

  return (
    <form className="reason" onSubmit={submit} aria-label="Tambah destination">
      <label htmlFor={ids.id}>ID</label>
      <input
        id={ids.id}
        required
        pattern="[a-z][a-z0-9_\-]{0,62}"
        title="Huruf kecil, angka, - dan _"
        value={form.id}
        onChange={(e) => setForm({ ...form, id: e.target.value })}
      />
      <label htmlFor={ids.platform}>Platform</label>
      <select
        id={ids.platform}
        value={form.platform}
        onChange={(e) => setForm({ ...form, platform: e.target.value })}
      >
        {Object.entries(PLATFORMS).map(([value, name]) => (
          <option key={value} value={value}>
            {name}
          </option>
        ))}
      </select>
      <label htmlFor={ids.brand}>Brand</label>
      <input
        id={ids.brand}
        required
        pattern="[a-z][a-z0-9_\-]{0,62}"
        title="Sama dengan brand_id di editorial, misalnya science"
        value={form.brand_id}
        onChange={(e) => setForm({ ...form, brand_id: e.target.value })}
      />
      <label htmlFor={ids.label}>Nama tampilan</label>
      <input
        id={ids.label}
        required
        maxLength={80}
        value={form.label}
        onChange={(e) => setForm({ ...form, label: e.target.value })}
      />
      <button type="submit" disabled={busy}>
        Tambah
      </button>
      {error && <Failure error={error} />}
    </form>
  );
}

const DEFAULT_FLAGS = [
  ["embeddable", "Boleh di-embed"],
  ["public_stats_viewable", "Statistik publik terlihat"],
  ["contains_synthetic_media", "Memuat media sintetis (AI)"],
  ["made_for_kids", "Dibuat untuk anak"],
] as const;

const asText = (value: string | boolean | undefined) =>
  value === undefined ? "" : typeof value === "boolean" ? (value ? "ya" : "tidak") : value;

/** Values for what the editorial handoff leaves empty. A field left blank here is not sent. */
function DefaultsForm({ item, reload }: { item: Destination; reload: () => void }) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      ["license", ...DEFAULT_FLAGS.map(([key]) => key)].map((key) => [key, asText(item.defaults[key])]),
    ),
  );
  const prefix = useId();
  const { run, busy, error } = useAction(reload);
  const body = Object.fromEntries(
    Object.entries(values).map(([key, value]) => [
      key,
      value === "" ? null : key === "license" ? value : value === "ya",
    ]),
  );
  return (
    <details>
      <summary aria-label={`Default ${item.id}`}>Default</summary>
      <form
        className="reason"
        onSubmit={(e) => {
          e.preventDefault();
          void run(() =>
            unwrap(
              api.PATCH("/v1/owner/destinations/{destination_id}", {
                params: { path: { destination_id: item.id } },
                body: { defaults: body },
              }),
            ),
          );
        }}
      >
        <p className="muted">
          Dipakai bila handoff editorial tidak mengisi field itu. Kosong berarti tidak dikirim, jadi
          platform memakai defaultnya sendiri.
        </p>
        <label htmlFor={`${prefix}-license`}>Lisensi</label>
        <select
          id={`${prefix}-license`}
          value={values.license}
          onChange={(e) => setValues({ ...values, license: e.target.value })}
        >
          <option value="">Tidak dikirim</option>
          <option value="standard">Standar platform</option>
          <option value="creative_commons">Creative Commons</option>
        </select>
        {DEFAULT_FLAGS.map(([key, label]) => (
          <span key={key}>
            <label htmlFor={`${prefix}-${key}`}>{label}</label>
            <select
              id={`${prefix}-${key}`}
              value={values[key]}
              onChange={(e) => setValues({ ...values, [key]: e.target.value })}
            >
              <option value="">Tidak dikirim</option>
              <option value="ya">Ya</option>
              <option value="tidak">Tidak</option>
            </select>
          </span>
        ))}
        <button type="submit" disabled={busy}>
          Simpan default {item.id}
        </button>
        {error && <Failure error={error} />}
      </form>
    </details>
  );
}

function ConnectButton({ item }: { item: Destination }) {
  const { run, busy, error } = useAction(() => undefined);
  if (item.platform !== "youtube") return null;
  return (
    <>
      <button
        type="button"
        aria-label={`Sambungkan ${item.id} ke Google`}
        disabled={busy}
        onClick={() =>
          void run(async () => {
            const reply = await unwrap(
              api.POST("/v1/owner/destinations/{destination_id}/connect", {
                params: { path: { destination_id: item.id } },
              }),
            );
            window.location.assign(reply.authorization_url);
          })
        }
      >
        Sambungkan
      </button>
      {error && <Failure error={error} />}
    </>
  );
}

function DestinationRow({ item, reload }: { item: Destination; reload: () => void }) {
  const { run, busy, error } = useAction(reload);
  return [
    <code key="id">{item.id}</code>,
    PLATFORMS[item.platform] ?? item.platform,
    <code key="brand">{item.brand_id}</code>,
    item.label,
    <Badge key="state" value={item.readiness} />,
    <span key="actions" className="actions">
      <button
        type="button"
        aria-label={`${item.enabled ? "Nonaktifkan" : "Aktifkan"} ${item.id}`}
        disabled={busy}
        onClick={() =>
          void run(() =>
            unwrap(
              api.PATCH("/v1/owner/destinations/{destination_id}", {
                params: { path: { destination_id: item.id } },
                body: { enabled: !item.enabled },
              }),
            ),
          )
        }
      >
        {item.enabled ? "Nonaktifkan" : "Aktifkan"}
      </button>
      <ConnectButton item={item} />
      <DefaultsForm item={item} reload={reload} />
      <SecretForm
        label={`kredensial ${item.id}`}
        present={item.credential_updated_at != null}
        save={(value) =>
          unwrap(
            api.PUT("/v1/owner/destinations/{destination_id}/credential", {
              params: { path: { destination_id: item.id } },
              body: { value },
            }),
          ).then(reload)
        }
        clear={() =>
          unwrap(
            api.DELETE("/v1/owner/destinations/{destination_id}/credential", {
              params: { path: { destination_id: item.id } },
            }),
          ).then(reload)
        }
      />
      {error && <Failure error={error} />}
    </span>,
  ];
}

const CONNECT_RESULT: Record<string, [string, "good" | "bad"]> = {
  "oauth-berhasil": ["Akun Google tersambung. Kredensial tujuan sudah tersimpan.", "good"],
  "oauth-gagal": ["Penyambungan gagal atau kedaluwarsa. Coba lagi dari awal.", "bad"],
  "oauth-ditolak": ["Izin di Google tidak diberikan, jadi tidak ada yang disimpan.", "bad"],
};

export function Destinations() {
  const outcome = CONNECT_RESULT[useRoute()[1] ?? ""];
  const list = useResource(useCallback(() => unwrap(api.GET("/v1/owner/destinations")), []), false);
  const vault = useResource(useCallback(() => unwrap(api.GET("/v1/owner/vault")), []), false);
  return (
    <Panel
      icon="gear"
      title="Tujuan publikasi"
      note="Satu destination per platform dan brand. Persetujuan butuh destination yang aktif dan punya kredensial."
    >
      {outcome && (
        <p className={outcome[1] === "good" ? "muted" : "failure"} role="status">
          {outcome[0]}
        </p>
      )}
      {vault.data && !vault.data.available && (
        <p className="failure" role="alert">
          Kunci enkripsi belum dipasang di server (<code>ve_credential_key</code>), jadi kredensial
          belum bisa disimpan. Jalankan <code>make secrets</code> lalu mulai ulang layanan.
        </p>
      )}
      <Loaded resource={list} what="destination">
        {(items) => (
          <>
            <Table
              caption="Tujuan publikasi"
              columns={["ID", "Platform", "Brand", "Nama", "Status", "Aksi"]}
              empty="Belum ada destination."
              rows={items.map((item) => ({
                key: item.id,
                cells: DestinationRow({ item, reload: list.reload }),
              }))}
            />
            <NewDestination done={list.reload} />
          </>
        )}
      </Loaded>
    </Panel>
  );
}

const FRESHNESS: Record<string, [string, string]> = {
  current: ["Terbaru", "good"],
  stale: ["Kedaluwarsa: nilai berubah sesudahnya", "warn"],
  never: ["Belum", "warn"],
};

function Copies({ item, reload }: { item: Schemas["CredentialState"]; reload: () => void }) {
  const { run, busy, error } = useAction(reload);
  if (!item.present || item.file_copy == null || item.outside_copy == null) return null;
  const [fileText, fileTone] = FRESHNESS[item.file_copy] ?? ["", "plain"];
  const [outsideText, outsideTone] = FRESHNESS[item.outside_copy] ?? ["", "plain"];
  return (
    <div>
      <p>
        Salinan file di server: <span className={`badge ${fileTone}`}>{fileText}</span>. Tulis dengan{" "}
        <code>make restic-password</code>.
      </p>
      <p>
        Salinan di luar server: <span className={`badge ${outsideTone}`}>{outsideText}</span>
      </p>
      <button
        type="button"
        disabled={busy}
        onClick={() =>
          void run(() =>
            unwrap(
              api.POST("/v1/owner/credentials/{name}/confirm", {
                params: { path: { name: item.name } },
              }),
            ),
          )
        }
      >
        Saya sudah menyimpan salinan di luar server
      </button>
      {error && <Failure error={error} />}
    </div>
  );
}

export function ServiceCredentials() {
  const list = useResource(useCallback(() => unwrap(api.GET("/v1/owner/credentials")), []), false);
  return (
    <Panel
      icon="gear"
      title="Kredensial layanan"
      note="Hanya ditulis. Setelah disimpan, nilainya tidak bisa dilihat lagi."
    >
      <Loaded resource={list} what="kredensial">
        {(items) => (
          <Table
            caption="Kredensial layanan"
            columns={["Kredensial", "Status", "Aksi"]}
            empty="Tidak ada kredensial yang bisa diatur."
            rows={items.map((item) => ({
              key: item.name,
              cells: [
                item.label,
                <Badge key="s" value={item.present ? "ready" : "credential_missing"} />,
                <span key="a">
                <SecretForm
                  label={item.label}
                  present={item.present}
                  save={(value) =>
                    unwrap(
                      api.PUT("/v1/owner/credentials/{name}", {
                        params: { path: { name: item.name } },
                        body: { value },
                      }),
                    ).then(list.reload)
                  }
                  clear={() =>
                    unwrap(
                      api.DELETE("/v1/owner/credentials/{name}", {
                        params: { path: { name: item.name } },
                      }),
                    ).then(list.reload)
                  }
                />
                <Copies item={item} reload={list.reload} />
                </span>,
              ],
            }))}
          />
        )}
      </Loaded>
    </Panel>
  );
}

function SettingRow({ item, reload }: { item: Schemas["ManagedSetting"]; reload: () => void }) {
  const [value, setValue] = useState(item.stored ?? "");
  const field = useId();
  const { run, busy, error } = useAction(reload);
  const send = (next: string | null) =>
    run(() =>
      unwrap(
        api.PUT("/v1/owner/managed-settings/{key}", {
          params: { path: { key: item.key } },
          body: { value: next },
        }),
      ),
    );
  return (
    <form
      className="reason"
      onSubmit={(e) => {
        e.preventDefault();
        void send(value.trim() || null);
      }}
    >
      <label htmlFor={field}>{item.description}</label>
      <input
        id={field}
        value={value}
        placeholder={item.environment ?? ""}
        title={item.hint}
        onChange={(e) => setValue(e.target.value)}
      />
      <button type="submit" disabled={busy}>
        Simpan
      </button>
      {item.stored != null && (
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            setValue("");
            void send(null);
          }}
        >
          Pakai nilai server
        </button>
      )}
      <p className="muted">
        Berlaku: <code>{item.effective ?? "(kosong)"}</code>
        {item.stored == null ? " (dari konfigurasi server)" : " (dari dashboard)"}. {item.hint}.
      </p>
      {error && <Failure error={error} />}
    </form>
  );
}

export function ManagedSettings() {
  const list = useResource(useCallback(() => unwrap(api.GET("/v1/owner/managed-settings")), []), false);
  return (
    <Loaded resource={list} what="pengaturan">
      {(items) => {
        const groups = [...new Set(items.map((item) => item.group))];
        return (
          <>
            {groups.map((group) => (
              <Panel
                key={group}
                icon="gear"
                title={`Pengaturan: ${group}`}
                note="Nilai dari dashboard mengalahkan konfigurasi server. Kosongkan untuk kembali ke nilai server."
              >
                {items
                  .filter((item) => item.group === group)
                  .map((item) => (
                    <SettingRow
                      key={`${item.key}:${item.stored ?? ""}`}
                      item={item}
                      reload={list.reload}
                    />
                  ))}
              </Panel>
            ))}
          </>
        );
      }}
    </Loaded>
  );
}
