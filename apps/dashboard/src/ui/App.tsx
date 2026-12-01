import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, openSession, SIGNED_OUT, unwrap, type Schemas } from "../api/client";
import { useResource, useRoute, type Resource } from "./hooks";
import { Icon } from "./icons";
import { Failure } from "./parts";
import { Artifacts } from "./views/Artifacts";
import { Audit } from "./views/Audit";
import { Graph } from "./views/Graph";
import { Job } from "./views/Job";
import { Jobs } from "./views/Jobs";
import { Review } from "./views/Review";
import { Ringkasan } from "./views/Ringkasan";
import { Settings } from "./views/Settings";
import { Task } from "./views/Task";
import { Workers } from "./views/Workers";

const SECTIONS = [
  ["ringkasan", "Ringkasan", "home"],
  ["jobs", "Jobs", "layers"],
  ["graph", "Task Graph", "graph"],
  ["workers", "Workers", "server"],
  ["artifacts", "Artifacts", "folder"],
  ["qc", "QC & Approval", "shield"],
  ["audit", "Audit Log", "list"],
  ["pengaturan", "Pengaturan", "gear"],
] as const;

const HEADINGS: Record<string, [string, string]> = {
  ringkasan: [
    "Ringkasan Operasional",
    "Status produksi, workers, QC, dan approval dalam satu tampilan.",
  ],
  jobs: ["Jobs", "Semua job produksi dan fasenya."],
  tasks: ["Task", "Percobaan, input, output, dan tindakan satu task."],
  graph: ["Task Graph", "Urutan dan ketergantungan task per job."],
  workers: ["Workers", "Status worker, heartbeat, dan kapabilitas."],
  artifacts: ["Artifacts", "Aset unggahan dan hasil task."],
  qc: ["QC & Approval", "Tinjau hasil, putuskan, lalu serahkan ke publikasi."],
  audit: ["Audit Log", "Siapa mengubah apa, kapan, dan mengapa."],
  pengaturan: ["Pengaturan", "Nilai yang sedang dipakai Control Plane."],
};

function View({ route, summary }: { route: string[]; summary: Resource<Schemas["Summary"]> }) {
  const [section = "ringkasan", first, second] = route;
  switch (section) {
    case "ringkasan":
      return <Ringkasan summary={summary} />;
    case "jobs":
      return first ? <Job id={first} /> : <Jobs />;
    case "tasks":
      return first ? <Task id={first} /> : <Jobs />;
    case "graph":
      return <Graph id={first} />;
    case "workers":
      return <Workers />;
    case "artifacts":
      return <Artifacts />;
    case "qc":
      return <Review chosen={first} />;
    case "audit":
      return (
        <Audit
          key={`${first}/${second}`}
          entityType={first}
          entityId={second && decodeURIComponent(second)}
        />
      );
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
function health(summary: Resource<Schemas["Summary"]>): [string, "good" | "warn" | "bad"] {
  if (summary.error) return ["API tidak terjangkau", "bad"];
  if (!summary.data) return ["Memeriksa Control Plane", "warn"];
  const { orchestrator_active, storage_ready } = summary.data;
  return orchestrator_active && storage_ready
    ? ["Control Plane sehat", "good"]
    : ["Control Plane bermasalah", "warn"];
}

function Status({ ok, children }: { ok: boolean; children: string }) {
  return (
    <li className={ok ? "good" : "warn"}>
      <span className="dot" aria-hidden="true" />
      {children}
    </li>
  );
}

function Shell({ owner, signOut }: { owner: string; signOut: () => void }) {
  const route = useRoute();
  const path = route.join("/");
  const main = useRef<HTMLElement>(null);
  const shown = useRef(path);
  const section = route[0] ?? "ringkasan";
  const selected = section === "tasks" ? "jobs" : section;
  const [title, subtitle] = HEADINGS[section] ?? ["Video Engines", ""];
  const summary = useResource(useCallback(() => unwrap(api.GET("/v1/owner/summary")), []));
  const [healthText, healthTone] = health(summary);

  // After navigation, continue from the new content, not from the link that was pressed.
  useEffect(() => {
    if (shown.current !== path) main.current?.focus();
    shown.current = path;
  }, [path]);

  return (
    <div className="app">
      <button type="button" className="skip" onClick={() => main.current?.focus()}>
        Lewati ke konten
      </button>
      <aside className="sidebar">
        <p className="brand">
          <span className="brand-mark">
            <Icon name="play" size={30} />
          </span>
          <span>
            <strong>Video Engines</strong>
            <small>Production Pipeline</small>
          </span>
        </p>
        <nav aria-label="Menu utama">
          {SECTIONS.map(([id, label, icon]) => (
            <a key={id} href={`#/${id}`} aria-current={selected === id ? "page" : undefined}>
              <Icon name={icon} size={22} />
              {label}
            </a>
          ))}
        </nav>
        <div className="about">
          <strong>Video Engines</strong>
          <p>Platform produksi video netral durasi, rasio aspek, format, dan kanal distribusi.</p>
          <ul>
            <Status ok={summary.data?.orchestrator_active === true}>
              {summary.data?.orchestrator_active ? "Orchestrator aktif" : "Orchestrator diam"}
            </Status>
            <Status ok={!!summary.data && !summary.error}>
              {summary.data && !summary.error
                ? "DB (PostgreSQL): terhubung"
                : "DB (PostgreSQL): belum terbaca"}
            </Status>
            {summary.data && !summary.data.storage_ready && (
              <Status ok={false}>Artifact store tidak siap</Status>
            )}
          </ul>
        </div>
      </aside>
      <div className="content">
        <header className="topbar">
          <div>
            <h1>{title}</h1>
            <p>{subtitle}</p>
          </div>
          <p className={`health ${healthTone}`} role="status">
            <span className="dot" aria-hidden="true" />
            {healthText}
          </p>
          <details
            className="menu profile"
            onKeyDown={(e) => e.key === "Escape" && e.currentTarget.removeAttribute("open")}
          >
            <summary>
              <span className="avatar">
                <Icon name="user" size={24} />
              </span>
              <span>
                <strong>{owner}</strong>
                <small>Pemilik · Admin</small>
              </span>
              <Icon name="chevron" size={16} />
            </summary>
            <ul>
              <li>
                <button type="button" onClick={signOut}>
                  Keluar
                </button>
              </li>
            </ul>
          </details>
        </header>
        <main ref={main} tabIndex={-1}>
          <View route={route} summary={summary} />
        </main>
      </div>
    </div>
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
        <a className="button primary" href="/api/v1/owner/login">
          Masuk
        </a>
      </p>
    </main>
  );
}

export function App() {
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
