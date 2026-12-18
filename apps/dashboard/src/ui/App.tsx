import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetClose, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { TooltipProvider } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { api, ApiError, openSession, SIGNED_OUT, unwrap, type Schemas } from "../api/client";
import { useResource, useRoute, type Resource } from "./hooks";
import { HEADINGS, pageTitle } from "./headings";
import { Icon } from "./icons";
import { BELOW_DESKTOP, PHONE, useMedia } from "./media";
import { ErrorBoundary, Failure } from "./parts";
import { AccountMenu, Brand, SidebarBody, SidebarButton } from "./Sidebar";
import { ThemeToggle } from "./ThemeToggle";
import { useTheme } from "./theme";
import { Artifacts } from "./views/Artifacts";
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
          Halaman tidak ditemukan. <a href="#/ringkasan">Ke Ringkasan</a>
        </p>
      );
  }
}

/** The control plane is healthy only when everything the API can see says so. */
function health(summary: Resource<Schemas["Summary"]>): [string, "good" | "warn" | "bad" | "neutral"] {
  if (summary.error) return ["API tidak terjangkau", "bad"];
  if (!summary.data) return ["Memeriksa Control Plane", "neutral"];
  const { orchestrator_active, storage_ready } = summary.data;
  return orchestrator_active && storage_ready
    ? ["Control Plane sehat", "good"]
    : ["Control Plane bermasalah", "warn"];
}

const SIDEBAR_KEY = "ve.sidebar";
/** Pages whose second address segment is the id of the thing shown. */
const ID_PAGES = new Set(["jobs", "tasks", "graph", "qc", "visual-assets"]);
const HIDE_QC: ReadonlySet<string> = new Set(["qc"]);

/**
 * Whether the sidebar is folded to icons. Until the owner chooses, tablets start folded and wider
 * screens open. The choice stays in this browser and nowhere else.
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
  const folded = chosen === null ? narrow : chosen === "folded";
  const toggle = () => {
    const next = folded ? "open" : "folded";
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
    data && !data.orchestrator_active && "Orchestrator diam",
    data && !data.storage_ready && "Artifact store tidak siap",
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

function Shell({ owner, signOut }: { owner: string; signOut: () => void }) {
  const route = useRoute();
  const path = route.join("/");
  const main = useRef<HTMLElement>(null);
  const shown = useRef(route);
  const section = route[0] ?? "ringkasan";
  const selected = section === "tasks" ? "jobs" : section;
  const [title, subtitle] = HEADINGS[section] ?? ["Video Engines", ""];
  const summary = useResource(useCallback(() => unwrap(api.GET("/v1/owner/summary")), []));
  // The QC menu holds only Git Videos' outputs; it is hidden while there are none.
  const gitReviews = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/reviews", { params: { query: { limit: 1, studio: false } } })), []),
  );
  const hidden = section !== "qc" && gitReviews.data?.items.length === 0 ? HIDE_QC : undefined;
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
    document.title = pageTitle(section);
  }, [section]);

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
          Lewati ke konten
        </button>
        {phone ? (
          <header className="sidebar m-2.5 mb-0 flex items-center justify-between gap-2 rounded-2xl bg-sidebar p-2.5 text-sidebar-foreground">
            <Brand folded={false} />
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
                <SheetTitle className="sr-only">Menu</SheetTitle>
                <SidebarBody
                  selected={selected}
                  hidden={hidden}
                  folded={false}
                  owner={owner}
                  signOut={signOut}
                  corner={
                    <SheetClose asChild>
                      <SidebarButton label="Tutup menu" icon="close" />
                    </SheetClose>
                  }
                />
              </SheetContent>
            </Sheet>
          </header>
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
              owner={owner}
              signOut={signOut}
              corner={
                folded ? undefined : (
                  <SidebarButton label="Ciutkan sidebar" icon="collapse" onClick={toggleSidebar} />
                )
              }
              bottom={
                folded ? (
                  <SidebarButton label="Tampilkan menu" icon="expand" onClick={toggleSidebar} />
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
              <Health summary={summary} />
              <ThemeToggle />
              {rail && <AccountMenu owner={owner} signOut={signOut} compact />}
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

function SignIn({ error }: { error?: Error }) {
  const unauthenticated = !error || (error instanceof ApiError && error.status === 401);
  return (
    <main className="signin">
      <h1>Video Engines</h1>
      {unauthenticated ? (
        <p>Masuk dengan akun pemilik untuk melihat produksi.</p>
      ) : (
        <Failure error={error} />
      )}
      <p>
        <Button asChild className="no-underline">
          <a href="/api/v1/owner/login">Masuk</a>
        </Button>
      </p>
    </main>
  );
}

export function App() {
  // Keeps the page's theme right while the device changes between light and dark.
  useTheme();
  const session = useResource(useCallback(() => openSession(), []), false);
  const [signedOut, setSignedOut] = useState(false);

  useEffect(() => {
    const leave = () => setSignedOut(true);
    window.addEventListener(SIGNED_OUT, leave);
    return () => window.removeEventListener(SIGNED_OUT, leave);
  }, []);

  async function signOut() {
    await unwrap(api.POST("/v1/owner/logout"));
    setSignedOut(true);
  }

  if (signedOut || session.error) return <SignIn error={signedOut ? undefined : session.error} />;
  if (!session.data) {
    return (
      <main className="signin">
        <p role="status">Memeriksa sesi…</p>
      </main>
    );
  }
  return <Shell owner={session.data.display_name} signOut={() => void signOut()} />;
}
