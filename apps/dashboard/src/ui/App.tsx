import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Sheet, SheetClose, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { TooltipProvider } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { api, ApiError, openSession, SIGNED_OUT, unwrap, type Schemas } from "../api/client";
import { CommandPalette } from "./CommandPalette";
import { resetViews } from "./useView";
import { loadShell, resetShell, saveShell, useShell } from "./shellPrefs";
import { parseHash, useHashQuery, useResource, useRoute, type Resource } from "./hooks";
import { HEADINGS, pageTitle } from "./headings";
import { Icon } from "./icons";
import { BELOW_DESKTOP, PHONE, useMedia } from "./media";
import { setLocale, useLocale } from "./preferences";
import { translate, useT } from "./i18n";
import { Code, ErrorBoundary, Failure } from "./parts";
import { AccountMenu, Brand, SidebarBody, SidebarButton } from "./Sidebar";
import { ThemeToggle } from "./ThemeToggle";
import { useTheme } from "./theme";
import { Artifacts } from "./views/Artifacts";
import { FirstOwner } from "./FirstOwner";
import { Audit } from "./views/Audit";
import { VisualAssets } from "./visual-assets/VisualAssets";
import { Graph } from "./views/Graph";
import { Job } from "./views/Job";
import { Jobs } from "./views/Jobs";
import { Inventaris } from "./views/Inventaris";
import { InventarisItem } from "./views/InventarisItem";
import { InventarisVideo, InventarisVideos } from "./views/InventarisVideo";
import { Review } from "./views/Review";
import { Ringkasan } from "./views/Ringkasan";
import { Settings } from "./views/Settings";
import { StudioCalendar } from "./views/StudioCalendar";
import { StudioCreate } from "./views/StudioCreate";
import { StudioList } from "./views/StudioList";
import { StudioVideo } from "./views/StudioVideo";
import { Task } from "./views/Task";
import { Workers } from "./views/Workers";

function View({ route, summary }: { route: string[]; summary: Resource<Schemas["Summary"]> }) {
  const [section = "ringkasan", first, second] = route;
  switch (section) {
    case "ringkasan":
      return <Ringkasan summary={summary} />;
    case "jobs":
      return first ? <Job id={first} /> : <Jobs />;
    case "tasks":
      // Without an id the Shell is already replacing the address with the job list.
      return first ? <Task id={first} /> : null;
    case "graph":
      return <Graph id={first} />;
    case "inventaris":
      if (first === "video") {
        return second ? <InventarisVideo videoId={decodeURIComponent(second)} /> : <InventarisVideos />;
      }
      return first && second ? (
        <InventarisItem packageId={decodeURIComponent(first)} revision={decodeURIComponent(second)} />
      ) : (
        <Inventaris />
      );
    case "studio":
      if (first === "baru") return <StudioCreate />;
      return first ? <StudioVideo videoId={decodeURIComponent(first)} /> : <StudioList />;
    case "kalender":
      return <StudioCalendar />;
    case "workers":
      return <Workers />;
    case "artifacts":
      return <Artifacts />;
    case "qc":
      // Studio Videos are reviewed on their Terbit tab; this queue keeps the Git Videos.
      return <Review chosen={first} studio={false} />;
    case "audit":
      return (
        <Audit
          key={`${first}/${second}`}
          entityType={first}
          entityId={second && decodeURIComponent(second)}
        />
      );
    case "visual-assets":
      return <VisualAssets route={route} />;
    case "pengaturan":
      return <Settings />;
    default:
      return (
        <p>
          {translate("Halaman tidak ditemukan.")} <a href="#/ringkasan">{translate("Ke Ringkasan")}</a>
        </p>
      );
  }
}

/** The control plane is healthy only when everything the API can see says so. */
function health(summary: Resource<Schemas["Summary"]>): [string, "good" | "warn" | "bad" | "neutral"] {
  if (summary.error) return [translate("API tidak terjangkau"), "bad"];
  if (!summary.data) return [translate("Memeriksa sistem"), "neutral"];
  const { orchestrator_active, storage_ready } = summary.data;
  return orchestrator_active && storage_ready
    ? [translate("Sistem sehat"), "good"]
    : [translate("Sistem bermasalah"), "warn"];
}

const SIDEBAR_KEY = "ve.sidebar";
/** Where the owner asked to go before signing in. Kept in this tab only. */
const RETURN_KEY = "ve.returnTo";
/** Pages whose second address segment is the id of the thing shown. */
const ID_PAGES = new Set(["jobs", "tasks", "graph", "qc", "visual-assets"]);


/**
 * Whether the sidebar is folded to icons. Until the owner chooses, tablets start folded and wider
 * screens open. The choice is kept on the account, with a copy in this browser.
 */
function useFoldedSidebar(): [boolean, () => void] {
  const narrow = useMedia(BELOW_DESKTOP);
  const [chosen, setChosen] = useState(() => {
    try {
      return window.localStorage.getItem(SIDEBAR_KEY);
    } catch {
      return null;
    }
  });
  const stored = useShell().sidebar ?? chosen;
  const folded = stored === null ? narrow : stored === "folded";
  const toggle = () => {
    const next = folded ? "open" : "folded";
    saveShell({ sidebar: next });
    setChosen(next);
    try {
      window.localStorage.setItem(SIDEBAR_KEY, next);
    } catch {
      // Storage is blocked: the choice lasts until the page reloads.
    }
  };
  return [folded, toggle];
}

function Health({ summary }: { summary: Resource<Schemas["Summary"]> }) {
  const [text, tone] = health(summary);
  const data = summary.data;
  const causes = [
    data && !data.orchestrator_active && translate("Orchestrator diam"),
    data && !data.storage_ready && translate("Artifact store tidak siap"),
  ].filter(Boolean);
  return (
    <p
      className={cn(
        "m-0 flex min-h-11 flex-wrap items-center gap-x-2 rounded-full border px-4 py-1 text-sm font-bold",
        tone === "good" && "border-good-border bg-good-surface text-good",
        tone === "warn" && "border-warn-border bg-warn-surface text-warn",
        tone === "bad" && "border-bad-border bg-bad-surface text-bad",
        tone === "neutral" && "border-border bg-muted text-muted-foreground",
      )}
      role="status"
    >
      <Icon name={tone === "good" ? "check" : tone === "neutral" ? "spinner" : "warning"} size={18} />
      <span>{text}</span>
      {causes.map((cause) => (
        <span key={String(cause)} className="font-medium">
          {cause}
        </span>
      ))}
    </p>
  );
}

function Shell({
  owner,
  role,
  signOut,
  environment,
}: {
  owner: string;
  role: string;
  signOut: () => void;
  environment?: Schemas["OwnerEnvironment"];
}) {
  const route = useRoute();
  const path = route.join("/");
  const main = useRef<HTMLElement>(null);
  const shown = useRef(route);
  const section = route[0] ?? "ringkasan";
  const selected = section === "tasks" ? "jobs" : section;
  const t = useT();
  const locale = useLocale();
  const rawHeading = HEADINGS[section] ?? ["Video Engines", ""];
  const [title, subtitle] = [t(rawHeading[0]), t(rawHeading[1])];
  const summary = useResource(useCallback(() => unwrap(api.GET("/v1/owner/summary")), []));
  // The QC menu holds only Git Videos' outputs; it is hidden while there are none.
  const gitReviews = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/reviews", { params: { query: { limit: 1, studio: false } } })), []),
  );
  // Inventory holds only handoffs from outside senders and the old Git catalogue; hidden while empty.
  const inventory = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/inventory", { params: { query: { page: 1, page_size: 1 } } })), []),
  );
  const chosenHidden = useShell().hidden_menu;
  const hidden = new Set(chosenHidden);
  if (section !== "qc" && gitReviews.data?.items.length === 0) hidden.add("qc");
  if (section !== "inventaris" && inventory.data?.items.length === 0) hidden.add("inventaris");
  const phone = useMedia(PHONE);
  const [folded, toggleSidebar] = useFoldedSidebar();
  // The drawer is open for the page it was opened on, so going to another page closes it.
  const [openAt, setOpenAt] = useState<string>();
  const menuOpen = phone && openAt === path;
  const rail = !phone && folded;

  // After navigation, continue from the new content, not from the link that was pressed.
  // Not while a field has focus (a filter that changed the address), and not when only the id of
  // the same page changed: the owner is still working in the same place.
  useEffect(() => {
    const before = shown.current;
    shown.current = route;
    if (before.join("/") === path) return;
    const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName ?? "");
    const sameId = before[0] === route[0] && before.length > 1 && route.length > 1 && ID_PAGES.has(route[0]);
    if (!typing && !sameId) main.current?.focus();
  }, [route, path]);

  useEffect(() => {
    document.title = pageTitle(section, environment);
  }, [section, environment, locale]);

  // "#/tasks" has no page of its own; replace it so Back does not return to it.
  useEffect(() => {
    if (section === "tasks" && route.length === 1) window.location.replace("#/jobs");
  }, [section, route.length]);

  return (
    <TooltipProvider delayDuration={100}>
      <div
        className={cn(
          "app min-h-screen",
          !phone && "grid gap-0 p-3.5",
          !phone && (folded ? "folded grid-cols-[4.75rem_minmax(0,1fr)]" : "grid-cols-[17rem_minmax(0,1fr)]"),
          menuOpen && "menu-open",
        )}
      >
        <button
          type="button"
          className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-card focus:p-3"
          onClick={() => main.current?.focus()}
        >
          {translate("Lewati ke konten")}
        </button>
        {phone ? (
          <aside className="sidebar m-2.5 mb-0 flex items-center justify-between gap-2 rounded-2xl bg-sidebar p-2.5 text-sidebar-foreground">
            <Brand folded={false} environment={environment} />
            <Sheet open={menuOpen} onOpenChange={(open) => setOpenAt(open ? path : undefined)}>
              <SheetTrigger asChild>
                <SidebarButton label="Menu" icon="menu" />
              </SheetTrigger>
              <SheetContent
                side="left"
                showCloseButton={false}
                aria-describedby={undefined}
                className="sidebar w-[min(19rem,86vw)] gap-0 overflow-y-auto overscroll-contain rounded-r-2xl border-0 bg-sidebar p-3.5 text-sidebar-foreground"
              >
                <SheetTitle className="sr-only">{t("Menu")}</SheetTitle>
                <SidebarBody
                  selected={selected}
                  hidden={hidden}
                  folded={false}
                  environment={environment}
                  owner={owner}
                  role={role}
                  signOut={signOut}
                  corner={
                    <SheetClose asChild>
                      <SidebarButton label={t("Tutup menu")} icon="close" />
                    </SheetClose>
                  }
                />
              </SheetContent>
            </Sheet>
          </aside>
        ) : (
          <aside
            className={cn(
              "sidebar sticky top-3.5 h-[calc(100vh-1.75rem)] overflow-y-auto rounded-2xl bg-sidebar py-5 text-sidebar-foreground",
              folded ? "px-2.5" : "px-3.5",
            )}
          >
            <SidebarBody
              selected={selected}
              hidden={hidden}
              folded={folded}
              environment={environment}
              owner={owner}
              role={role}
              signOut={signOut}
              corner={
                folded ? undefined : (
                  <SidebarButton label={t("Ciutkan sidebar")} icon="collapse" onClick={toggleSidebar} />
                )
              }
              bottom={
                folded ? (
                  <SidebarButton label={t("Tampilkan menu")} icon="expand" onClick={toggleSidebar} />
                ) : undefined
              }
            />
          </aside>
        )}
        <div className={cn("min-w-0", phone ? "p-3" : "py-1 pr-1 pl-5 xl:pl-8")}>
          <header className="mb-5 flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 flex-1 basis-72">
              <h1 className="max-md:text-2xl">{title}</h1>
              <p className="m-0 text-muted-foreground">{subtitle}</p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <EnvironmentBadge environment={environment} />
              <Health summary={summary} />
              <CommandPalette />
              <ThemeToggle />
              {rail && <AccountMenu owner={owner} role={role} signOut={signOut} compact />}
            </div>
          </header>
          <main ref={main} tabIndex={-1} className="min-w-0">
            <ErrorBoundary resetKey={route.join("/")}>
              <View route={route} summary={summary} />
            </ErrorBoundary>
          </main>
        </div>
      </div>
    </TooltipProvider>
  );
}

function EnvironmentBadge({ environment }: { environment?: Schemas["OwnerEnvironment"] }) {
  if (!environment || environment.production) return null;
  return (
    <p className="m-0 flex min-h-11 items-center rounded-full border border-warn-border bg-warn-surface px-4 py-1 text-sm font-bold text-warn">
      {translate("{environment}, bukan produksi", { environment: environment.environment.toUpperCase() })}
    </p>
  );
}

/** Why the last sign-in did not open a session, in words that say what to do next. */
const SIGN_IN_FAILURES: Record<string, string> = {
  "auth.user_not_member": "Akun itu belum terdaftar di server ini. Minta pemilik mengundangnya.",
  "auth.user_not_active": "Akun itu dinonaktifkan atau masa berlakunya habis.",
  "auth.unauthorized":
    "Percobaan masuk tidak cocok dengan browser ini, atau sudah kedaluwarsa. Mulai lagi dari tombol Masuk.",
  "auth.invalid_credentials": "Nama pengguna atau passphrase salah. Periksa lagi.",
  "auth.password_disabled": "Masuk dengan password sedang dimatikan di server ini.",
  "auth.not_configured": "Penyedia login belum dikonfigurasi di server ini. Laporkan kode ini ke administrator.",
  "auth.provider_unavailable": "Penyedia login tidak menjawab. Tunggu sebentar, lalu coba lagi.",
  "auth.rate_limited": "Terlalu banyak percobaan masuk. Tunggu satu menit, lalu coba lagi.",
  "http.rate_limited": "Terlalu banyak percobaan masuk. Tunggu satu menit, lalu coba lagi.",
};

function localReturnTarget(): string | undefined {
  const target = sessionStorage.getItem(RETURN_KEY);
  return target && /^#\/[a-z][a-z0-9-]*(?:[/?]|$)/.test(target) && parseHash(target).path[0] !== "masuk"
    ? target
    : undefined;
}

function SignIn({ error }: { error?: Error }) {
  const t = useT();
  const [query] = useHashQuery();
  const environment = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/environment")), []),
    false,
  );
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState<string | undefined>();
  const remembered = (() => {
    try {
      return localReturnTarget();
    } catch {
      return null;
    }
  })();
  const failed = attempt ?? query.get("error") ?? undefined;
  const unauthenticated = !error || (error instanceof ApiError && error.status === 401);
  const hours = environment.data ? Math.round(environment.data.session_seconds / 360) / 10 : undefined;
  const methods = environment.data?.auth_methods ?? [];
  const passwordOn = methods.includes("password");
  const oidcOn = methods.includes("oidc");

  // The link the server printed; it means nothing once an account exists.
  const setupToken =
    environment.data && methods.length === 0 && parseHash(window.location.hash).path[0] === "mulai"
      ? query.get("token")
      : null;

  async function passwordSignIn(event: React.FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setAttempt(undefined);
    try {
      await unwrap(api.POST("/v1/owner/login/password", { body: { login, password } }));
      // The session cookie is set; reload so every screen starts from the new session.
      window.location.reload();
    } catch (caught) {
      setAttempt(caught instanceof ApiError ? caught.code : "http.error");
      setBusy(false);
    }
  }

  return (
    <main className="signin">
      <div className="signin-card">
        <p className="m-0 flex items-center gap-2.5">
          <span className="grid size-11 flex-none place-items-center rounded-full bg-primary text-primary-foreground">
            <Icon name="publish" size={22} />
          </span>
          <strong className="text-lg" translate="no">
            Video Engines
          </strong>
        </p>
        <EnvironmentBadge environment={environment.data} />
        <h1 className="m-0">{setupToken ? t("Selamat datang") : t("Masuk ke dashboard")}</h1>
        {setupToken && <FirstOwner token={setupToken} />}
        {environment.data && methods.length === 0 && !setupToken && (
          <p className="m-0" role="alert">
            {t("Belum ada akun di pemasangan ini. Di komputer server, jalankan make setup-link di folder video-engines, lalu buka tautan yang muncul.")}
          </p>
        )}
        {failed && (
          <p className="failure m-0" role="alert">
            {t(SIGN_IN_FAILURES[failed] ?? "Masuk gagal.")} <Code>{failed}</Code>
          </p>
        )}
        {remembered && (
          <p className="m-0 muted">
            {t("Setelah masuk, Anda kembali ke")} <Code>{remembered}</Code>.
          </p>
        )}
        {hours !== undefined && methods.length > 0 && (
          <p className="m-0 muted">{t("Sesi berlaku sekitar {hours} jam; setelah itu Anda masuk lagi.", { hours })}</p>
        )}
        {unauthenticated || methods.length === 0 ? null : <Failure error={error} />}
        {passwordOn && (
          <form className="stack" onSubmit={passwordSignIn}>
            <div className="field">
              <label htmlFor="signin-login">{t("Nama pengguna")}</label>
              <Input
                id="signin-login"
                name="username"
                autoComplete="username"
                value={login}
                onChange={(event) => setLogin(event.target.value)}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="signin-password">{t("Passphrase")}</label>
              <Input
                id="signin-password"
                name="password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
              />
            </div>
            <Button type="submit" className="min-h-12" disabled={busy || !login || !password}>
              {busy ? t("Memeriksa…") : t("Masuk dengan passphrase")}
            </Button>
          </form>
        )}
        {oidcOn && (
          <p className="m-0">
            <Button asChild className="min-h-12 no-underline">
              <a href="/api/v1/owner/login" onClick={rememberWhereToReturn}>
                {t("Masuk dengan akun tunggal (SSO)")}
              </a>
            </Button>
          </p>
        )}
      </div>
    </main>
  );
}

/** Keeps the page the owner asked for, so signing in returns them to it (a notification link). */
function rememberWhereToReturn() {
  const { path } = parseHash(window.location.hash);
  if (path.length === 0 || path[0] === "masuk" || path[0] === "mulai") return;
  try {
    sessionStorage.setItem(RETURN_KEY, window.location.hash);
  } catch {
    // Storage is blocked: signing in still works, it just lands on the overview.
  }
}

function takeWhereToReturn(): string | undefined {
  try {
    const target = localReturnTarget();
    sessionStorage.removeItem(RETURN_KEY);
    return target ?? undefined;
  } catch {
    return undefined;
  }
}

export function App() {
  // Keeps the page's theme right while the device changes between light and dark.
  useTheme();
  // Subscribes this tree to the account's language, so switching it redraws every screen, not
  // only the selector that made the change (decision K-E3).
  useLocale();
  const session = useResource(useCallback(() => openSession(), []), false);
  const environment = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/environment")), []),
    false,
  );
  const [signedOut, setSignedOut] = useState(false);

  useEffect(() => {
    const leave = () => setSignedOut(true);
    window.addEventListener(SIGNED_OUT, leave);
    return () => window.removeEventListener(SIGNED_OUT, leave);
  }, []);

  // The account's language, read once the session is open: a second browser or device gets the
  // same choice, because the API stores it on the account (decision K-E3).
  useEffect(() => {
    if (!session.data) return;
    unwrap(api.GET("/v1/owner/preferences")).then(
      (preferences) => setLocale(preferences.locale),
      // A dashboard that cannot read the preference still works in the default language.
      () => undefined,
    );
  }, [session.data]);

  // The remembered frame and list views belong to one account.
  const subject = session.data?.subject;
  useEffect(() => {
    if (subject) loadShell();
    return () => {
      resetShell();
      resetViews();
    };
  }, [subject]);

  // A link that arrived without a session lands where it pointed once the session is open.
  useEffect(() => {
    if (!session.data) return;
    const { path } = parseHash(window.location.hash);
    const target = takeWhereToReturn();
    if (path[0] === "masuk" || path[0] === "mulai") window.location.replace(target ?? "#/ringkasan");
    else if (target) window.location.replace(target);
  }, [session.data]);

  async function signOut() {
    await unwrap(api.POST("/v1/owner/logout"));
    setSignedOut(true);
  }

  if (signedOut || session.error) return <SignIn error={signedOut ? undefined : session.error} />;
  if (!session.data) {
    return (
      <main className="signin">
        <p role="status">{translate("Memeriksa sesi…")}</p>
      </main>
    );
  }
  return (
    <Shell
      owner={session.data.display_name}
      role={session.data.role}
      signOut={() => void signOut()}
      environment={environment.data}
    />
  );
}
