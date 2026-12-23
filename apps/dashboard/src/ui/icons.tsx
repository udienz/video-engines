import {
  ArrowRight,
  Archive,
  Bell,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Circle,
  CircleCheck,
  CirclePause,
  Clapperboard,
  Clock,
  EllipsisVertical,
  FileText,
  Folder,
  House,
  Inbox,
  Info,
  KeyRound,
  Languages,
  Layers,
  Link,
  List,
  LoaderCircle,
  Lock,
  LogOut,
  Maximize,
  Menu,
  Moon,
  MonitorPlay,
  Pencil,
  Play,
  Plus,
  Save,
  Server,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Search,
  Sun,
  Trash2,
  TriangleAlert,
  Undo2,
  User,
  Workflow,
  X,
  type LucideIcon,
} from "lucide-react";

const ICONS: Record<string, LucideIcon> = {
  arrow: ArrowRight,
  archive: Archive,
  bell: Bell,
  check: CircleCheck,
  chevron: ChevronDown,
  clapper: Clapperboard,
  clock: Clock,
  close: X,
  collapse: ChevronLeft,
  doc: FileText,
  dots: EllipsisVertical,
  expand: ChevronRight,
  folder: Folder,
  frame: Maximize,
  gear: Settings,
  graph: Workflow,
  home: House,
  inbox: Inbox,
  info: Info,
  key: KeyRound,
  language: Languages,
  layers: Layers,
  link: Link,
  list: List,
  lock: Lock,
  logout: LogOut,
  menu: Menu,
  moon: Moon,
  pause: CirclePause,
  pencil: Pencil,
  play: Play,
  plus: Plus,
  publish: MonitorPlay,
  ring: Circle,
  save: Save,
  server: Server,
  shield: ShieldCheck,
  sliders: SlidersHorizontal,
  search: Search,
  spinner: LoaderCircle,
  sun: Sun,
  trash: Trash2,
  undo: Undo2,
  user: User,
  warning: TriangleAlert,
};

/** Decorative: whatever an icon says is also written next to it or in a label. */
export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  const Glyph = ICONS[name] ?? Circle;
  return <Glyph className={`icon icon-${name}`} size={size} aria-hidden="true" focusable="false" />;
}

/* Lucide carries no brand marks, so the two platforms are drawn here. */
export function YouTubeMark({ className }: { className?: string }) {
  return (
    <svg className={className} width="26" height="19" viewBox="0 0 28 20" aria-hidden="true">
      <rect width="28" height="20" rx="5" fill="#e0231b" />
      <path d="M11 5.5v9l8-4.5z" fill="#fff" />
    </svg>
  );
}

export function TelegramMark({ className }: { className?: string }) {
  return (
    <svg className={className} width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M22 3 2 11l6 2.5L18 7l-7.5 8v5.5L14 17l4.500 3.500z" fill="#2aa1e0" />
    </svg>
  );
}
