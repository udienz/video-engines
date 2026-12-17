import { Panel } from "../parts";
import { useStatus } from "./api";
import { AssetPage } from "./AssetPage";
import { ImportAssets } from "./ImportAssets";
import { Library } from "./Library";
import { Overview } from "./Overview";
import { Playground } from "./Playground";
import { Queue } from "./Queue";
import { Review } from "./Review";
import { Schedules } from "./Schedules";
import { Settings } from "./Settings";
import "./visual-assets.css";

const TABS = [
  ["", "Overview"],
  ["library", "Asset Library"],
  ["import", "Impor Aset"],
  ["playground", "Playground"],
  ["queue", "Render Queue"],
  ["review", "Quality Review"],
  ["schedules", "Schedules"],
  ["settings", "Settings"],
] as const;

function Nav({ section }: { section: string }) {
  return (
    <nav className="va-nav" aria-label="Visual Asset Studio">
      {TABS.map(([segment, label]) => {
        const href = segment ? `#/visual-assets/${segment}` : "#/visual-assets";
        const current = section === segment;
        return (
          <a key={label} href={href} aria-current={current ? "page" : undefined}>
            {label}
          </a>
        );
      })}
      <span aria-disabled="true" title="Asset Demands belum tersedia">
        Asset Demands
      </span>
    </nav>
  );
}

export function VisualAssets({ route }: { route: string[] }) {
  const status = useStatus();
  const section = route[1] ?? "";
  const rest = route.slice(2);

  return (
    <div className="visual-assets grid gap-3">
      <Nav section={section} />
      {section === "" && <Overview status={status} />}
      {section === "library" && <Library status={status.data} />}
      {section === "assets" && rest[0] && <AssetPage assetId={rest[0]} />}
      {section === "assets" && !rest[0] && <p className="empty">Aset tidak disebutkan di alamat halaman.</p>}
      {section === "import" && <ImportAssets />}
      {section === "playground" && <Playground />}
      {section === "queue" && <Queue status={status} />}
      {section === "review" && <Review />}
      {section === "schedules" && <Schedules />}
      {section === "settings" && <Settings status={status} />}
      {section === "demands" && (
        <Panel icon="info" title="Asset Demands" note="Belum tersedia.">
          <p className="muted m-0">
            Halaman permintaan aset dari alur editorial dikerjakan pada wave berikutnya. Sampai itu ada,
            pakai Asset Library untuk melihat apa yang sudah terdaftar.
          </p>
        </Panel>
      )}
      {!["", "library", "assets", "import", "playground", "queue", "review", "schedules", "settings", "demands"].includes(
        section,
      ) && (
        <p>
          Halaman tidak ditemukan. <a href="#/visual-assets">Ke Overview</a>
        </p>
      )}
    </div>
  );
}
