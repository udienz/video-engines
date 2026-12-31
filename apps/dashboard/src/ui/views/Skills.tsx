import { useCallback, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, unwrap, type Schemas } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { useT } from "../i18n";
import { requirementRecovery, skillFindingText } from "../labels";
import { Code, Failure, Loaded } from "../parts";
import { Confirm } from "../studioActions";
import { useAct } from "../useAct";
import { SectionCard } from "./SectionCard";

type Summary = Schemas["SkillSummary"];

function base64Of(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

/** Create from SKILL.md text, or import from a GitHub URL or a .zip/.md file. */
function CreateOrImport({ reload }: { reload: () => void }) {
  const t = useT();
  const [name, setName] = useState("");
  const [skillMd, setSkillMd] = useState("");
  const [url, setUrl] = useState("");
  const ids = [useId(), useId(), useId()];
  const { busy, error, run } = useAct(reload);
  const create = (event: FormEvent) => {
    event.preventDefault();
    void run(() =>
      unwrap(
        api.POST("/v1/owner/skills", {
          body: { name: name.trim() || null, skill_md: skillMd },
        }),
      ),
    );
  };
  const importUrl = (event: FormEvent) => {
    event.preventDefault();
    void run(() =>
      unwrap(api.POST("/v1/owner/skills/import", { body: { url: url.trim() } })),
    );
  };
  const importFile = (file: File | undefined) => {
    if (!file) return;
    if (file.name.toLowerCase().endsWith(".md")) {
      void file.text().then((text) =>
        run(() =>
          unwrap(api.POST("/v1/owner/skills/import", { body: { skill_md: text } })),
        ),
      );
      return;
    }
    void base64Of(file).then((zip_base64) =>
      run(() =>
        unwrap(api.POST("/v1/owner/skills/import", { body: { zip_base64 } })),
      ),
    );
  };
  return (
    <SectionCard
      icon="plus"
      title={t("Tambah skill")}
      note={t("Setiap perubahan menyimpan versi baru. Skill divalidasi otomatis saat disimpan, dan versi yang lolos langsung aktif.")}
    >
      <form className="stack" onSubmit={create}>
        <div className="field">
          <label htmlFor={ids[0]}>{t("Nama skill (opsional bila ada di SKILL.md)")}</label>
          <Input
            id={ids[0]}
            value={name}
            onChange={(e) => setName(e.target.value)}
            pattern="[a-z][a-z0-9-]{1,63}"
          />
        </div>
        <div className="field">
          <label htmlFor={ids[1]}>{t("Isi SKILL.md")}</label>
          <textarea
            id={ids[1]}
            className="min-h-40 w-full font-mono"
            value={skillMd}
            onChange={(e) => setSkillMd(e.target.value)}
          />
        </div>
        <div className="actions">
          <Button type="submit" disabled={busy || !skillMd.trim()}>
            {t("Simpan skill")}
          </Button>
        </div>
      </form>
      <form className="stack" onSubmit={importUrl}>
        <div className="field">
          <label htmlFor={ids[2]}>{t("Impor dari URL GitHub")}</label>
          <Input
            id={ids[2]}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://github.com/owner/repo/tree/main/skills/name"
          />
        </div>
        <div className="actions">
          <Button type="submit" variant="outline" disabled={busy || !url.trim()}>
            {t("Impor")}
          </Button>
          <label className="muted flex min-w-0 flex-wrap items-center gap-2">
            {t("atau pilih berkas .zip / SKILL.md")}
            <input
              type="file"
              accept=".zip,.md"
              disabled={busy}
              onChange={(e) => importFile(e.target.files?.[0])}
            />
          </label>
        </div>
      </form>
      {error && <Failure error={error} />}
    </SectionCard>
  );
}

function Detail({ name }: { name: string }) {
  const t = useT();
  const detail = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/skills/{name}", { params: { path: { name } } })),
      [name],
    ),
    false,
  );
  const [edited, setEdited] = useState<string>();
  const editId = useId();
  const { busy, error, run } = useAct(detail.reload);
  return (
    <Loaded resource={detail} what={t("skill")}>
      {(item) => {
        const files = item.files ?? [];
        const versions = item.versions ?? [];
        const rejected = versions.find((version) =>
          version.version > (item.current_version ?? 0) && version.status === "failed",
        );
        const skillMd = files.find((file) => file.path === "SKILL.md")?.content ?? "";
        const writable = item.origin === "custom" && !item.removed;
        const path = { params: { path: { name } } };
        const save = () =>
          void run(() =>
            unwrap(
              api.PUT("/v1/owner/skills/{name}", {
                ...path,
                body: {
                  skill_md: edited ?? skillMd,
                  files: files
                    .filter((file) => file.path !== "SKILL.md")
                    .map((file) => ({ path: file.path, content: file.content })),
                },
              }),
            ),
          );
        return (
          <>
            <p className="m-0">
              {item.description || <span className="muted">{t("Tanpa deskripsi")}</span>}
            </p>
            <p className="muted m-0 text-sm">
              {item.protected ? t("Skill sistem, dikelola bundel runner.") : null}{" "}
              {item.current_version ? `${t("Versi")} ${item.current_version}` : null}{" "}
              {item.digest ? (
                <>
                  <Code>{item.digest.slice(0, 12)}</Code>
                </>
              ) : null}{" "}
              {item.status === "validated" ? t("Tervalidasi") : t("Belum valid")}
              {item.removed ? t(", dihapus") : item.enabled ? t(", aktif") : null}
            </p>
            {!item.protected && item.status === "validated" && !item.user_invocable && (
              <p className="muted m-0 text-sm">
                {t(
                  "Skill internal tidak muncul di daftar pilihan Studio.",
                )}
              </p>
            )}
            {item.readiness && (
              <div role="status" className="stack">
                <p className="m-0 text-sm">
                  <strong>
                    {item.readiness.ready ? t("Siap dipakai") : t("Belum siap dipakai")}
                  </strong>{" "}
                  <span className="muted">
                    {Object.entries(item.readiness.checks)
                      .map(([check, state]) => `${check}: ${state}`)
                      .join(" · ")}
                  </span>
                </p>
                {item.readiness.requirements.length > 0 && (
                  <ul className="m-0 grid list-none gap-1 p-0 text-sm">
                    {item.readiness.requirements.map((requirement) => (
                      <li key={requirement.name}>
                        <Code>{requirement.name}</Code>{" "}
                        <span className="muted">
                          {requirement.status === "ok"
                            ? t("tersedia")
                            : t("belum tersedia")}{" "}
                          — {requirement.detail}
                        </span>
                        {requirement.recovery ? (
                          <span className="muted">
                            {" "}
                            · {requirementRecovery(requirement.kind, requirement.name)}
                          </span>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                )}
                {(item.readiness.assets ?? []).length > 0 && (
                  <ul className="m-0 grid list-none gap-1 p-0 text-sm">
                    {(item.readiness.assets ?? []).map((asset) => (
                      <li key={asset.slug}>
                        <Code>
                          asset:{asset.slug}
                        </Code>{" "}
                        <span className="muted">
                          {asset.status === "ok"
                            ? `v${asset.version} ${asset.format ?? ""} ${asset.license ?? ""}`
                            : t("belum tersedia")}
                          {(asset.used_by ?? []).length > 1
                            ? ` · ${t("Dipakai bersama")}: ${(asset.used_by ?? []).join(", ")}`
                            : ""}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
                {item.readiness.recovery.map((entry, index) => (
                  <p key={index} className="m-0 text-sm">
                    <Code>{entry.code}</Code> {skillFindingText(entry.code, entry.message)}
                  </p>
                ))}
              </div>
            )}
            {files.filter((file) => file.path !== "SKILL.md").length > 0 && (
              <ul className="m-0 grid list-none gap-1 p-0 text-sm">
                {files
                  .filter((file) => file.path !== "SKILL.md")
                  .map((file) => (
                    <li key={file.path}>
                      <Code>{file.path}</Code>{" "}
                      <span className="muted">
                        {file.bytes} {t("bita")}
                      </span>
                    </li>
                  ))}
              </ul>
            )}
            {writable && (
              <>
                <div className="field">
                  <label htmlFor={editId}>{t("Ubah SKILL.md")}</label>
                  <textarea
                    id={editId}
                    className="min-h-40 w-full font-mono"
                    value={edited ?? skillMd}
                    onChange={(e) => setEdited(e.target.value)}
                  />
                </div>
                <div className="actions">
                  <Button type="button" disabled={busy || edited === undefined} onClick={save}>
                    {t("Simpan versi baru")}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    disabled={busy}
                    onClick={() =>
                      void run(() =>
                        unwrap(api.POST("/v1/owner/skills/{name}/validate", path)),
                      )
                    }
                  >
                    {t("Validasi")}
                  </Button>
                  {item.enabled ? (
                    <Button
                      type="button"
                      variant="outline"
                      disabled={busy}
                      onClick={() =>
                        void run(() =>
                          unwrap(api.POST("/v1/owner/skills/{name}/disable", path)),
                        )
                      }
                    >
                      {t("Nonaktifkan")}
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      disabled={busy || item.status !== "validated"}
                      onClick={() =>
                        void run(() =>
                          unwrap(api.POST("/v1/owner/skills/{name}/enable", path)),
                        )
                      }
                    >
                      {t("Aktifkan")}
                    </Button>
                  )}
                  {item.source.kind === "url" ? (
                    <Button
                      type="button"
                      variant="outline"
                      disabled={busy}
                      onClick={() =>
                        void run(() =>
                          unwrap(api.POST("/v1/owner/skills/{name}/update", path)),
                        )
                      }
                    >
                      {t("Perbarui dari sumber")}
                    </Button>
                  ) : null}
                  <Confirm
                    label={t("Hapus skill")}
                    question={t("Hapus skill ini? Video yang sudah memakai versinya tetap bisa jalan.")}
                    confirmLabel={t("Hapus")}
                    disabled={busy}
                    onConfirm={() =>
                      void run(() =>
                        unwrap(api.DELETE("/v1/owner/skills/{name}", path)),
                      )
                    }
                  />
                </div>
              </>
            )}
            {error && <Failure error={error} />}
            {rejected && item.current_version && (
              <div role="status">
                <p>{t("Versi {version} gagal diperiksa. Versi {current} tetap dipakai.", {
                  version: rejected.version, current: item.current_version,
                })}</p>
                {rejected.findings.map((finding, index) => (
                  <p key={index}>
                    <Code>{finding.code}</Code> {skillFindingText(finding.code, finding.message)}
                  </p>
                ))}
              </div>
            )}
            {versions.length > 0 && (
              <ul className="m-0 grid list-none gap-1 p-0">
                {versions.map((version) => (
                  <li key={version.version} className="flex flex-wrap items-center gap-2 text-sm">
                    <strong>{t("Versi")} {version.version}</strong>
                    <span className="muted">{when(version.created_at)}</span>
                    <span>{version.status === "validated" ? t("Tervalidasi") : t("Gagal validasi")}</span>
                    <Code>{version.skill_md_sha256.slice(0, 12)}</Code>
                    {version.version === item.current_version ? (
                      <span className="muted">{t("(dipakai)")}</span>
                    ) : (
                      writable &&
                      !item.removed && (
                        <Confirm
                          label={t("Kembalikan ke versi ini")}
                          question={t("Pakai versi {version} sebagai versi aktif?", {
                            version: version.version,
                          })}
                          confirmLabel={t("Kembalikan")}
                          disabled={busy || version.status !== "validated"}
                          onConfirm={() =>
                            void run(() =>
                              unwrap(
                                api.POST("/v1/owner/skills/{name}/rollback", {
                                  ...path,
                                  body: { version: version.version },
                                }),
                              ),
                            )
                          }
                        />
                      )
                    )}
                  </li>
                ))}
              </ul>
            )}
            {versions
              .find((version) => version.version === item.current_version)
              ?.findings.map((finding, index) => (
                <p key={index} className="m-0 text-sm">
                  <Code>{finding.code}</Code> {skillFindingText(finding.code, finding.message)}
                </p>
              ))}
          </>
        );
      }}
    </Loaded>
  );
}

/** Check the skills repository now; the server also checks on its own every few minutes. */
function SyncNow({ reload }: { reload: () => void }) {
  const t = useT();
  const status = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/skills/sync/status")), []),
    false,
  );
  const { busy, error, run } = useAct(() => {
    status.reload();
    reload();
  });
  return (
    <Loaded resource={status} what={t("status sinkron skill")}>
      {(info: { enabled?: unknown; url?: unknown; last?: unknown }) =>
        info.enabled ? (
          <div className="flex flex-wrap items-baseline gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() =>
                void run(() => unwrap(api.POST("/v1/owner/skills/sync")))
              }
            >
              {t("Sinkronkan sekarang")}
            </Button>
            <span className="muted text-sm">
              {t("Diperbarui otomatis dari")} <Code>{String(info.url)}</Code>
              {(info.last as { ok?: boolean } | null)?.ok === false
                ? ` ${t("(cek terakhir gagal, versi lama tetap dipakai)")}`
                : ""}
            </span>
            {error && <Failure error={error} />}
          </div>
        ) : null
      }
    </Loaded>
  );
}

export function Skills() {
  const t = useT();
  const list = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/skills")), []),
    false,
  );
  const [selected, setSelected] = useState<string>();
  return (
    <SectionCard
      icon="layers"
      title={t("Skill agen")}
      note={t("Skill kustom yang dipilih di Studio dan Scheduler diambil dari daftar ini. Skill sistem dari bundel runner tidak bisa diubah atau dihapus.")}
    >
      <Loaded resource={list} what={t("daftar skill")}>
        {(items: Summary[]) => (
          <div className="stack">
            <ul className="m-0 grid list-none gap-1 p-0">
              {items.map((item) => (
                <li key={item.name} className="flex flex-wrap items-baseline gap-2">
                  <Button
                    type="button"
                    variant={selected === item.name ? "default" : "outline"}
                    aria-pressed={selected === item.name}
                    className="h-auto max-w-full min-w-0 text-left break-all whitespace-normal"
                    onClick={() => setSelected(item.name)}
                  >
                    <Code>{item.name}</Code>
                  </Button>
                  <span className="muted text-sm">
                    {item.origin === "system" ? t("sistem") : t("kustom")}
                    {item.current_version ? ` v${item.current_version}` : ""}
                    {item.removed
                      ? t(", dihapus")
                      : item.enabled
                        ? t(", aktif")
                        : t(", nonaktif")}
                    {item.user_invocable ? "" : t(", internal")}
                  </span>
                </li>
              ))}
            </ul>
            {selected && <Detail key={selected} name={selected} />}
          </div>
        )}
      </Loaded>
      <SyncNow reload={list.reload} />
      <CreateOrImport reload={list.reload} />
    </SectionCard>
  );
}
