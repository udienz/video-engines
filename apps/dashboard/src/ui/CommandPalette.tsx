import { useEffect, useMemo, useState, type KeyboardEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { api, unwrap } from "../api/client";
import { useT } from "./i18n";
import { Icon } from "./icons";
import { SECTIONS } from "./sections";
import { TABS } from "./views/Settings";

type Result = { href: string; label: string; kind: string };
/** How many of each kind are asked for and shown. */
const LIMIT = 5;
const DEBOUNCE_MS = 250;

const matches = (text: string, q: string) => text.toLowerCase().includes(q.toLowerCase());

/**
 * What the account's own endpoints answer for the text. A source the role may not read, or that
 * fails, leaves its results out; the others still show.
 */
async function search(q: string, kinds: Record<string, string>): Promise<Result[]> {
  const sources: Promise<Result[]>[] = [
    unwrap(api.GET("/v1/owner/studio/videos", { params: { query: { q, page_size: LIMIT } } })).then((r) =>
      r.items.map((row) => ({ href: `#/studio/${row.video_id}`, label: row.title, kind: kinds.video })),
    ),
    unwrap(api.GET("/v1/owner/inventory", { params: { query: { q, page_size: LIMIT } } })).then((r) =>
      r.items.map((row) => ({
        href: `#/inventaris/${row.package_id}/${row.package_revision}`,
        label: row.title ? `${row.title} (${row.package_id})` : row.package_id,
        kind: kinds.package,
      })),
    ),
    unwrap(api.GET("/v1/owner/visual-assets", { params: { query: { q, limit: LIMIT } } })).then((r) =>
      r.items.map((row) => ({ href: `#/visual-assets/assets/${row.id}`, label: row.name, kind: kinds.asset })),
    ),
    unwrap(api.GET("/v1/owner/studio/production-skills")).then((skills) =>
      skills
        .filter((skill) => matches(`${skill.name} ${skill.description}`, q))
        .slice(0, LIMIT)
        .map((skill) => ({ href: "#/pengaturan/skill", label: skill.name, kind: kinds.skill })),
    ),
    unwrap(api.GET("/v1/owner/studio/schedules")).then((r) =>
      r.items
        .filter((item) => matches(item.schedule_key, q))
        .slice(0, LIMIT)
        .map((item) => ({ href: "#/pengaturan/publikasi", label: item.schedule_key, kind: kinds.schedule })),
    ),
  ];
  const answered = await Promise.allSettled(sources);
  return answered.flatMap((answer) => (answer.status === "fulfilled" ? answer.value : []));
}

/** Arrow keys move between the box and the results. */
function walk(event: KeyboardEvent<HTMLElement>) {
  if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
  event.preventDefault();
  const stops = [...event.currentTarget.querySelectorAll<HTMLElement>("input, a")];
  const at = stops.indexOf(document.activeElement as HTMLElement);
  const next = at + (event.key === "ArrowDown" ? 1 : -1);
  stops[(next + stops.length) % stops.length]?.focus();
}

/** Ctrl+K or Cmd+K, or the button: go to a page, or find a video, package, asset, skill or schedule. */
export function CommandPalette() {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [found, setFound] = useState<{ q: string; results: Result[] }>({ q: "", results: [] });
  const q = text.trim();
  const remote = q.length >= 2;

  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setOpen((was) => !was);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!open || !remote) return;
    let stale = false;
    const timer = window.setTimeout(() => {
      const kinds = {
        video: t("Video"),
        package: t("Paket"),
        asset: t("Aset"),
        skill: t("Skill"),
        schedule: t("Jadwal"),
      };
      void search(q, kinds).then((results) => {
        if (!stale) setFound({ q, results });
      });
    }, DEBOUNCE_MS);
    return () => {
      stale = true;
      window.clearTimeout(timer);
    };
  }, [open, remote, q, t]);

  const pages = useMemo<Result[]>(
    () => [
      { href: "#/studio/baru", label: t("Buat Video"), kind: t("Tindakan") },
      ...SECTIONS.map(([id, label]) => ({ href: `#/${id}`, label: t(label), kind: t("Menu") })),
      ...TABS.map(([id, label]) => ({ href: `#/pengaturan/${id}`, label: t(label), kind: t("Pengaturan") })),
    ],
    [t],
  );
  const searching = remote && found.q !== q;
  const results = [
    ...pages.filter((page) => matches(page.label, q)),
    ...(remote && found.q === q ? found.results : []),
  ];

  const close = () => {
    setOpen(false);
    setText("");
  };

  return (
    <Sheet open={open} onOpenChange={(next) => (next ? setOpen(true) : close())}>
      <SheetTrigger asChild>
        <Button variant="outline" className="min-h-11 rounded-full bg-card" aria-keyshortcuts="Control+K Meta+K">
          <Icon name="search" size={18} /> {t("Cari")}
        </Button>
      </SheetTrigger>
      <SheetContent side="top" aria-describedby={undefined} className="max-h-[80vh] gap-3 p-4" onKeyDown={walk}>
        <SheetTitle>{t("Cari di Video Engines")}</SheetTitle>
        <form
          role="search"
          onSubmit={(event) => {
            event.preventDefault();
            if (!results.length) return;
            window.location.hash = results[0].href;
            close();
          }}
        >
          <Input
            type="search"
            autoFocus
            aria-label={t("Cari menu, video, aset, skill, atau jadwal")}
            placeholder={t("Cari menu, video, aset, skill, atau jadwal")}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        </form>
        <p className="muted m-0" role="status">
          {searching ? t("Mencari…") : results.length === 0 ? t("Tidak ada hasil. Coba kata lain.") : ""}
        </p>
        <ul className="m-0 list-none overflow-y-auto p-0">
          {results.map((result) => (
            <li key={`${result.kind}-${result.href}-${result.label}`}>
              <a
                href={result.href}
                onClick={close}
                className="flex min-h-11 items-center justify-between gap-3 rounded-lg px-3 text-foreground no-underline hover:bg-muted focus-visible:bg-muted"
              >
                <span className="min-w-0 truncate">{result.label}</span>
                <span className="flex-none text-sm text-muted-foreground">{result.kind}</span>
              </a>
            </li>
          ))}
        </ul>
      </SheetContent>
    </Sheet>
  );
}
