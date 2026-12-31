import type { Schemas } from "../../api/client";
import { translate } from "../i18n";
import { Panel } from "../parts";

type Item = Schemas["SetupItem"];

const GUIDE = "https://github.com/udienz/video-engines/blob/main/";
const WORKERS = `${GUIDE}INSTALL.md#6-add-workers`;
const RUNNER = `${GUIDE}docs/runbooks/studio-production.md`;

/** For each part: what it is called, why it matters, and where it is set up. */
const PARTS: Record<Item["key"], { name: string; why: string; href: string; action: string }> = {
  runner: { name: "Penulis video", why: "menulis naskah dan menyiapkan gambar", href: RUNNER, action: "Buka panduan penulis video" },
  voice: { name: "Pembaca narasi", why: "membuat suara", href: WORKERS, action: "Buka panduan worker suara" },
  render: { name: "Perender video", why: "menggambar video", href: WORKERS, action: "Buka panduan worker render" },
  qc: { name: "Pemeriksa mutu", why: "memeriksa hasil sebelum terbit", href: WORKERS, action: "Buka panduan worker QC" },
  chat: { name: "AI penulis", why: "menulis naskah; tanpa ini tidak ada video yang bisa dibuat", href: "#/pengaturan/ai", action: "Atur AI penulis" },
  images: { name: "Gambar AI", why: "membuat gambar bila tidak ada foto yang cocok", href: "#/pengaturan/ai", action: "Atur gambar AI" },
};

const STATES: Record<Exclude<Item["state"], "ready">, [string, string]> = {
  missing: ["Belum terpasang", "badge bad"],
  offline: ["Sedang mati, permintaan akan antre", "badge warn"],
  unknown: ["Opsional, belum diatur", "badge"],
};

/** What this installation still lacks to make a Video. Nothing is shown when all of it is ready. */
export function SetupNotice({ setup }: { setup: Schemas["Setup"] | undefined }) {
  const open = (setup?.items ?? []).filter((item) => item.state !== "ready");
  if (!setup || open.length === 0) return null;
  return (
    <Panel
      icon="sliders"
      title={setup.can_create ? translate("Kesiapan sistem") : translate("Yang perlu diatur dulu")}
      note={
        setup.can_create
          ? translate("Video tetap bisa dibuat. Bagian di bawah ini belum siap.")
          : translate("Video belum bisa selesai di pemasangan ini. Buat Video dimatikan dan jadwal otomatis berhenti dulu supaya token AI tidak terbuang.")
      }
    >
      <ul>
        {open.map((item) => {
          const part = PARTS[item.key];
          const [state, badge] = STATES[item.state as keyof typeof STATES];
          const label = item.key === "chat" ? "Belum diatur" : state;
          return (
            <li key={item.key}>
              <strong>{translate(part.name)}</strong> <span className={badge}>{translate(label)}</span>{" "}
              {translate(part.why)}. <a href={part.href}>{translate(part.action)}</a>
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}
