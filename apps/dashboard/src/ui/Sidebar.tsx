import { type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import type { Schemas } from "../api/client";
import { initials } from "./format";
import { useT } from "./i18n";
import { Icon, TelegramMark, YouTubeMark } from "./icons";

const SECTIONS = [
  ["ringkasan", "Ringkasan", "home"],
  ["jobs", "Job", "layers"],
  ["studio", "Studio", "clapper"],
  ["kalender", "Kalender", "clock"],
  ["inventaris", "Inventaris", "inbox"],
  ["visual-assets", "Aset Visual", "frame"],
  ["graph", "Grafik Task", "graph"],
  ["workers", "Worker", "server"],
  ["artifacts", "Artifak", "folder"],
  ["qc", "QC & Persetujuan", "shield"],
  ["audit", "Log Audit", "list"],
  ["pengaturan", "Pengaturan", "gear"],
] as const;

/** Shortcuts into the settings tab that holds each outside service. */
const INTEGRATIONS = [
  ["#/pengaturan/publikasi", "YouTube", <YouTubeMark />],
  ["#/pengaturan/notifikasi", "Telegram", <TelegramMark />],
] as const;

function NavLink({
  href,
  label,
  icon,
  folded,
  current,
}: {
  href: string;
  label: string;
  icon: ReactNode;
  folded: boolean;
  current?: boolean;
}) {
  const link = (
    <a
      href={href}
      aria-current={current ? "page" : undefined}
      className={cn(
        "flex min-h-11 items-center gap-3.5 rounded-lg text-sidebar-foreground no-underline transition-colors",
        folded ? "w-12 justify-center" : "px-4",
        current ? "bg-primary font-bold text-primary-foreground" : "font-medium hover:bg-white/10",
      )}
    >
      <span className="grid w-6 flex-none place-items-center">{icon}</span>
      {/* A folded link keeps its name for screen readers; sighted users get the tooltip. */}
      <span className={folded ? "sr-only" : "truncate"}>{label}</span>
    </a>
  );
  if (!folded) return link;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent side="right" sideOffset={8} className="text-sm font-semibold">
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

export function Avatar({ name }: { name: string }) {
  return (
    <span className="grid size-10 flex-none place-items-center rounded-full bg-(--avatar) font-extrabold text-foreground">
      {initials(name) ? <span aria-hidden="true">{initials(name)}</span> : <Icon name="user" />}
    </span>
  );
}

const ROLE_LABEL: Record<string, string> = {
  owner: "Pemilik",
  operator: "Operator",
  viewer: "Pembaca",
  test: "Uji sementara",
};

export function AccountMenu({
  owner,
  role,
  signOut,
  compact,
}: {
  owner: string;
  role?: string;
  signOut: () => void;
  compact: boolean;
}) {
  const t = useT();
  const roleLabel = t(ROLE_LABEL[role ?? "owner"] ?? (role ?? "Pemilik"));
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          className={cn(
            "flex min-h-11 items-center gap-3 rounded-lg text-left",
            compact ? "min-w-11 justify-center rounded-full" : "w-full p-1.5 hover:bg-white/10",
          )}
        >
          <Avatar name={owner} />
          <span className={compact ? "sr-only" : "min-w-0 flex-1"}>
            <strong className="block truncate">{owner}</strong>
            <span className="block text-sm text-sidebar-muted">{roleLabel}</span>
          </span>
          {!compact && <Icon name="chevron" size={16} />}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-44">
        <DropdownMenuItem className="min-h-11 cursor-pointer text-sm" onSelect={signOut}>
          <Icon name="logout" size={18} /> {t("Keluar")}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function Brand({
  folded,
  environment,
}: {
  folded: boolean;
  environment?: Schemas["OwnerEnvironment"];
}) {
  const t = useT();
  // A host that is not production says so under the name, not only in the tab title.
  const subtitle =
    environment && !environment.production
      ? t("{environment}, bukan produksi", { environment: environment.environment.toUpperCase() })
      : t("Production Pipeline");
  return (
    <a
      href="#/ringkasan"
      aria-label={t("Video Engines, ke Ringkasan")}
      className="flex min-h-11 min-w-0 items-center gap-2.5 rounded-lg text-sidebar-foreground no-underline"
    >
      <span className="grid size-11 flex-none place-items-center rounded-full bg-primary text-primary-foreground">
        <Icon name="publish" size={22} />
      </span>
      {!folded && (
        <span className="min-w-0 leading-tight">
          <strong className="block truncate text-base" translate="no">
            Video Engines
          </strong>
          <span className={cn("block truncate text-xs", environment && !environment.production ? "font-semibold text-warn" : "text-sidebar-muted")}>
            {subtitle}
          </span>
        </span>
      )}
    </a>
  );
}

/** Everything inside the sidebar, whether it sits beside the page or slides over it. */
export function SidebarBody({
  selected,
  folded,
  owner,
  role,
  signOut,
  corner,
  bottom,
  hidden,
  environment,
}: {
  selected: string;
  /** Sections with nothing to show, left out of the menu. */
  hidden?: ReadonlySet<string>;
  folded: boolean;
  owner: string;
  role?: string;
  signOut: () => void;
  corner?: ReactNode;
  bottom?: ReactNode;
  environment?: Schemas["OwnerEnvironment"];
}) {
  const t = useT();
  return (
    <div className={cn("flex min-h-full flex-col gap-1", folded && "items-center")}>
      <div className="mb-3 flex items-center justify-between gap-1">
        <Brand folded={folded} environment={environment} />
        {corner}
      </div>
      <nav aria-label={t("Menu utama")} className="flex flex-col gap-0.5">
        {SECTIONS.filter(([id]) => !hidden?.has(id)).map(([id, label, icon]) => (
          <NavLink
            key={id}
            href={`#/${id}`}
            label={t(label)}
            icon={<Icon name={icon} size={20} />}
            folded={folded}
            current={selected === id}
          />
        ))}
      </nav>
      <hr className={cn("my-3 border-sidebar-border", folded ? "w-10" : "mx-3")} />
      {!folded && (
        <p className="mx-4 mb-1 text-sm font-semibold text-sidebar-muted">
          {t("Integrasi")}
        </p>
      )}
      <nav aria-label={t("Pintasan integrasi")} className="flex flex-col gap-0.5">
        {INTEGRATIONS.map(([href, label, mark]) => (
          <NavLink key={label} href={href} label={label} icon={mark} folded={folded} />
        ))}
      </nav>
      <div className="mt-auto pt-3">
        {bottom ?? (
          <div className="border-t border-sidebar-border pt-3">
            <AccountMenu owner={owner} role={role} signOut={signOut} compact={false} />
          </div>
        )}
      </div>
    </div>
  );
}

export function SidebarButton({
  label,
  icon,
  ...props
}: { label: string; icon: string } & React.ComponentProps<typeof Button>) {
  return (
    <Button
      variant="ghost"
      size="icon"
      aria-label={label}
      className="flex-none border border-sidebar-border text-sidebar-foreground hover:bg-white/10 hover:text-sidebar-foreground"
      {...props}
    >
      <Icon name={icon} size={20} />
    </Button>
  );
}
