import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { Icon } from "../icons";
import { translate, useT } from "../i18n";
import { reasonLabel, type Tone } from "../labels";
import { Code, Failure, Loaded, Table } from "../parts";
import { Confirm } from "../studioActions";
import { StageBadge } from "../StageProgress";
import { ownerOnly } from "./AiConnections";
import { SectionCard } from "./SectionCard";

type Client = Schemas["EditorialClient"];
type Submission = Schemas["SubmissionView"];

/** The most the API gives in one page; older ones are still in the Studio list. */
const SHOWN = 100;
const ADDRESS = `${window.location.origin}/api`;

const STATUS: Record<Submission["status"], [string, Tone]> = {
  in_production: ["Diproduksi", "busy"],
  waiting_owner: ["Menunggu Anda", "warn"],
  blocked: ["Tertahan", "warn"],
  failed: ["Gagal", "bad"],
  closed: ["Ditutup", "plain"],
  finished: ["Selesai", "good"],
};

function nextStep(item: Submission): string {
  switch (item.next_step.code) {
    case "wait":
      return translate("Tidak perlu tindakan. Studio sedang mengerjakannya.");
    case "owner_visual":
      return translate("Visual ini belum ada: {names}. Lampirkan atau minta di halaman videonya.", {
        names: item.waiting_visuals.join(", "),
      });
    case "owner_recover":
      return item.reason_code
        ? translate("Berhenti karena: {reason}. Buka videonya untuk mencoba lagi.", {
            reason: reasonLabel(item.reason_code),
          })
        : translate("Produksi berhenti. Buka videonya untuk mencoba lagi.");
    case "owner_publish":
      return translate("Videonya siap. Putuskan publikasinya di halaman video.");
    case "closed":
      return translate("Videonya ditutup. Kiriman baru membuat video baru.");
    case "none":
      return translate("Produksinya selesai.");
  }
}

/** What the sender said about itself. */
function sourceText({ agent, agent_version, model, reference }: Record<string, string>) {
  const name = [agent, agent_version].filter(Boolean).join(" ");
  return [name, model, reference].filter(Boolean).join(" · ");
}

export function CopyButton({ text, label }: { text: string; label: string }) {
  const t = useT();
  const [result, setResult] = useState<"copied" | "failed">();
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setResult("copied");
    } catch {
      // No clipboard on a plain HTTP page: the text beside the button selects in one click.
      setResult("failed");
    }
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button type="button" variant="outline" aria-label={label} onClick={() => void copy()}>
        {t("Salin")}
      </Button>
      <span role="status" className={result === "failed" ? "text-warn" : "text-good"}>
        {result === "copied" && t("Tersalin.")}
        {result === "failed" && t("Tidak bisa menyalin otomatis. Klik teksnya, lalu salin sendiri.")}
      </span>
    </span>
  );
}

/** The new token, shown until the owner says it is stored. The server cannot show it again. */
function NewToken({ created, onDone }: { created: Schemas["EditorialClientToken"]; onDone: () => void }) {
  const t = useT();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), [created]);
  return (
    <div className="panel border-warn-border! bg-warn-surface! mb-4">
      <h3 ref={heading} tabIndex={-1} className="mt-0">
        {t("Token untuk {name}", { name: created.name })}
      </h3>
      <p>
        {t("Token ini hanya tampil sekali. Simpan sekarang di tempat rahasia milik agen itu, jangan di repository.")}
      </p>
      <dl className="facts">
        <dt>{t("Alamat API")}</dt>
        <dd>
          <code className="select-all" translate="no">{ADDRESS}</code>
        </dd>
        <dt>{t("Token klien")}</dt>
        <dd>
          <code className="select-all break-all" translate="no">{created.token}</code>
        </dd>
      </dl>
      <div className="actions">
        <CopyButton text={created.token} label={t("Salin token")} />
        <Button type="button" onClick={onDone}>
          {t("Sudah saya simpan")}
        </Button>
      </div>
    </div>
  );
}

/** Whether this host lets outside agents in: the API asks for a token, a closed ingress says 404. */
async function opened(): Promise<boolean> {
  const { response } = await api.GET("/v1/studio/editorial/capabilities");
  return response.status === 401 || response.ok;
}

/** Outside agents that may send finished editorial packages, and what became of each package. */
export function EditorialClients() {
  const t = useT();
  const clients = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/editorial-clients")), []),
    false,
  );
  const submissions = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/submissions", { params: { query: { limit: SHOWN } } })),
      [],
    ),
  );
  const open = useResource(opened, false);
  const [name, setName] = useState("");
  const [created, setCreated] = useState<Schemas["EditorialClientToken"]>();
  const [note, setNote] = useState<string>();
  const [error, setError] = useState<Error>();
  const [busy, setBusy] = useState(false);
  const field = useRef<HTMLInputElement>(null);

  async function act(run: () => Promise<void>) {
    setBusy(true);
    setError(undefined);
    setNote(undefined);
    try {
      await run();
      clients.reload();
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  function create(event: FormEvent) {
    event.preventDefault();
    // The server owns the rule for a name; this only spares the owner its spelling.
    const wanted = name.trim().toLowerCase().replace(/\s+/g, "-");
    if (busy || !wanted) return;
    void act(async () => {
      setCreated(await unwrap(api.POST("/v1/owner/studio/editorial-clients", { body: { name: wanted } })));
      setName("");
    });
  }

  function revoke(client: Client) {
    void act(async () => {
      await unwrap(
        api.DELETE("/v1/owner/studio/editorial-clients/{name}", {
          params: { path: { name: client.name } },
        }),
      );
      setCreated((old) => (old?.name === client.name ? undefined : old));
      setNote(t("Token {name} dicabut.", { name: client.name }));
      field.current?.focus();
    });
  }

  if (ownerOnly(clients.error)) {
    return (
      <SectionCard icon="lock" title={t("Agen editorial luar")}>
        <p className="muted m-0">{t("Hanya pemilik yang bisa melihat dan mengatur agen editorial luar.")}</p>
      </SectionCard>
    );
  }
  return (
    <>
      <SectionCard icon="key" title={t("Agen editorial luar")}>
        <p className="muted mt-0">
          {t("Agen di komputer lain bisa mengirim paket naskah yang sudah jadi. Studio memeriksanya, lalu langsung memproduksi videonya. Token ini tidak membuka bagian lain.")}{" "}
          <a href="https://github.com/udienz/video-engines/blob/main/docs/architecture/editorial-submission.md">
            {t("Panduan untuk agen")}
          </a>
        </p>
        {open.data === false && (
          <p className="text-warn font-bold" role="status">
            {t("Alamat yang sedang Anda buka tidak menerima kiriman agen luar. Token tetap bisa dibuat; agen memakainya lewat alamat yang membuka rute ini, misalnya LAN atau WireGuard.")}
          </p>
        )}
        {created && (
          <NewToken
            created={created}
            onDone={() => {
              setCreated(undefined);
              field.current?.focus();
            }}
          />
        )}
        <Loaded resource={clients} what={t("daftar agen")}>
          {(items) => (
            <Table
              cards
              caption={t("Agen editorial luar")}
              columns={[t("Nama"), t("Status"), t("Kiriman"), t("Dibuat"), t("Tindakan")]}
              empty={t("Belum ada agen. Beri nama di bawah untuk membuat tokennya.")}
              rows={items.map((client) => ({
                key: client.name,
                cells: [
                  <strong translate="no">{client.name}</strong>,
                  <span className={`badge ${client.active ? "good" : "plain"}`}>
                    {client.active ? t("Aktif") : t("Dicabut")}
                  </span>,
                  client.last_submission_at
                    ? t("{count}, terakhir {time}", {
                        count: client.submissions,
                        time: when(client.last_submission_at),
                      })
                    : t("Belum ada"),
                  when(client.created_at),
                  client.active ? (
                    <Confirm
                      label={t("Cabut")}
                      question={t("{name} langsung tidak bisa mengirim lagi. Videonya tetap ada.", {
                        name: client.name,
                      })}
                      confirmLabel={t("Ya, cabut")}
                      disabled={busy}
                      onConfirm={() => revoke(client)}
                    />
                  ) : (
                    <span className="muted">{t("Pakai nama yang sama untuk token baru.")}</span>
                  ),
                ],
              }))}
            />
          )}
        </Loaded>
        <form className="stack mt-4" onSubmit={create}>
          <div className="field max-w-md">
            <label htmlFor="editorial-client">{t("Nama agen baru")}</label>
            <Input
              id="editorial-client"
              ref={field}
              value={name}
              autoComplete="off"
              spellCheck={false}
              aria-describedby="editorial-client-help"
              onChange={(event) => setName(event.target.value)}
            />
            <span id="editorial-client-help" className="muted">
              {t("Huruf kecil, angka, dan tanda hubung, misalnya codex-laptop. Nama ini tercatat di tiap kirimannya.")}
            </span>
          </div>
          {error &&
            (ownerOnly(error) ? (
              <p className="failure m-0" role="alert">
                {t("Hanya pemilik yang bisa membuat atau mencabut token.")}
              </p>
            ) : error instanceof ApiError && error.code === "studio.client_exists" ? (
              <p className="failure m-0" role="alert">
                {t("Nama ini sudah dipakai. Pilih nama lain, atau cabut dulu agen itu.")}
              </p>
            ) : (
              <Failure error={error} />
            ))}
          {note && (
            <p className="text-good m-0 font-bold" role="status">
              {note}
            </p>
          )}
          <div className="mt-3">
            <Button type="submit" variant="outline" disabled={busy || !name.trim()}>
              <Icon name="plus" size={16} /> {t("Buat token")}
            </Button>
          </div>
        </form>
      </SectionCard>

      <SectionCard icon="inbox" title={t("Kiriman dari agen luar")}>
        <Loaded resource={submissions} what={t("daftar kiriman")}>
          {(items) => (
            <Table
              cards
              caption={t("Kiriman dari agen luar")}
              columns={[t("Video"), t("Status"), t("Langkah berikutnya"), t("Pengirim"), t("Diterima")]}
              empty={t("Belum ada kiriman. Kiriman yang ditolak tidak disimpan; alasannya dijawab langsung ke agennya.")}
              rows={items.map((item) => ({ key: item.submission_id, cells: submissionCells(item) }))}
            />
          )}
        </Loaded>
      </SectionCard>
    </>
  );

  function submissionCells(item: Submission) {
    const [label, tone] = STATUS[item.status];
    const said = sourceText(item.source);
    return [
      <span className="block">
        <a href={`#/studio/${encodeURIComponent(item.video_id)}`}>
          <strong>{item.title}</strong>
        </a>
        <span className="block text-sm text-muted-foreground">
          <Code>{item.video_id}</Code>
        </span>
      </span>,
      // The stage already says its state; the word alone is for a Video that has none any more.
      item.progress && item.status !== "closed" ? (
        <StageBadge progress={item.progress} />
      ) : (
        <span className={`badge ${tone}`}>{t(label)}</span>
      ),
      <span className="block max-w-80 whitespace-normal">{nextStep(item)}</span>,
      <span className="block md:min-w-44">
        <span translate="no">{item.client}</span>
        {said && (
          <span className="block max-w-64 whitespace-normal break-words text-sm text-muted-foreground">
            {t("menurut pengirim: {source}", { source: said })}
          </span>
        )}
      </span>,
      when(item.submitted_at),
    ];
  }
}
