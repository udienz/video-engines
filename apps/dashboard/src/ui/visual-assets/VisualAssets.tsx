import { AcquireResources } from "./AcquireResources";
import { useStatus } from "./api";
import { AssetPage } from "./AssetPage";
import { Characters } from "./Characters";
import { DemandPage, Demands } from "./Demands";
import { ImportAssets } from "./ImportAssets";
import { Library } from "./Library";
import { Overview } from "./Overview";
import { Playground } from "./Playground";
import { Queue } from "./Queue";
import { Review } from "./Review";
import { Schedules } from "./Schedules";
import { Settings } from "./Settings";
import { translate } from "../i18n";
import "./visual-assets.css";

const TABS = [
  ["", "Ringkasan"],
  ["library", "Pustaka Aset"],
  ["characters", "Karakter"],
  ["import", "Impor Aset"],
  ["acquire", "Ambil Sumber"],
  ["playground", "Playground"],
  ["demands", "Permintaan Aset"],
  ["queue", "Antrean Render"],
  ["review", "Tinjauan Mutu"],
  ["schedules", "Jadwal"],
  ["settings", "Pengaturan"],
] as const;

function Nav({ section }: { section: string }) {
  return (
    <nav className="va-nav" aria-label="Visual Asset Studio">
      {TABS.map(([segment, label]) => {
        const href = segment ? `#/visual-assets/${segment}` : "#/visual-assets";
        const current = section === segment;
        return (
          <a key={label} href={href} aria-current={current ? "page" : undefined}>
            {translate(label)}
          </a>
        );
      })}
    </nav>
  );
}

export function VisualAssets({ route }: { route: string[] }) {
  const section = route[1] ?? "";
  const status = useStatus(section);
  const rest = route.slice(2);

  return (
    <div className="visual-assets grid gap-3">
      <Nav section={section} />
      {section === "" && <Overview status={status} />}
      {section === "library" && <Library status={status.data} />}
      {section === "assets" && rest[0] && <AssetPage assetId={rest[0]} />}
      {section === "assets" && !rest[0] && (
        <p className="empty">{translate("Aset tidak disebutkan di alamat halaman.")}</p>
      )}
      {section === "characters" && <Characters />}
      {section === "import" && <ImportAssets />}
      {section === "acquire" && <AcquireResources />}
      {section === "playground" && <Playground />}
      {section === "queue" && <Queue status={status} />}
      {section === "review" && <Review />}
      {section === "schedules" && <Schedules />}
      {section === "settings" && <Settings status={status} />}
      {section === "demands" && !rest[0] && <Demands />}
      {section === "demands" && rest[0] && <DemandPage demandId={rest[0]} />}
      {!["", "library", "characters", "assets", "import", "acquire", "playground", "queue", "review", "schedules", "settings", "demands"].includes(
        section,
      ) && (
        <p>
          {translate("Halaman tidak ditemukan.")} <a href="#/visual-assets">{translate("Ke Overview")}</a>
        </p>
      )}
    </div>
  );
}
