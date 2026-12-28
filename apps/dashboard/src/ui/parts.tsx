import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Component, useId, useState, type ErrorInfo, type FormEvent, type ReactNode } from "react";
import { ApiError } from "../api/client";
import { translate } from "./i18n";
import { useReturnFocus, type Resource } from "./hooks";
import { Icon } from "./icons";
import { stateLabel, stateTone } from "./labels";
import { focusesByItself } from "./media";
import { Paged } from "./Paged";
import { SortHead } from "./tableView";
import type { View } from "./useView";

/** A state is always written out; color only repeats it. */
export function Badge({ value }: { value: string }) {
  return <span className={`badge ${stateTone(value)}`}>{stateLabel(value)}</span>;
}

/** An identifier or code: kept as written when the page is machine-translated. */
export function Code({ children }: { children: ReactNode }) {
  return <code translate="no">{children}</code>;
}

/**
 * Keeps one failing view from blanking the whole page: React unmounts the entire tree when a render
 * throws and nothing catches it. `resetKey` clears the error, so leaving the page recovers it.
 */
export class ErrorBoundary extends Component<
  { children: ReactNode; resetKey?: string },
  { error: Error | null }
> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidUpdate(previous: { resetKey?: string }) {
    if (this.state.error && previous.resetKey !== this.props.resetKey) this.setState({ error: null });
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(error, info.componentStack);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div className="failure" role="alert">
        <p>
          {translate("Bagian ini gagal ditampilkan:")} {error.message} <Code>ui.render_error</Code>
        </p>
        <Button variant="outline" type="button" onClick={() => this.setState({ error: null })}>
          {translate("Coba lagi")}
        </Button>
      </div>
    );
  }
}

/** What went wrong, with the code. Pass `onRetry` where sending the same thing again makes sense. */
export function Failure({ error, onRetry }: { error: Error; onRetry?: () => void }) {
  const code = error instanceof ApiError ? error.code : "network.error";
  return (
    <>
      <p className="failure" role="alert">
        {error.message} <Code>{code}</Code>
      </p>
      {onRetry && (
        <Button variant="outline" type="button" onClick={onRetry}>
          {translate("Coba lagi")}
        </Button>
      )}
    </>
  );
}

/** Loading, error, and data states of one request. */
export function Loaded<T>({
  resource,
  what,
  children,
}: {
  resource: Resource<T>;
  what: string;
  children: (data: T) => ReactNode;
}) {
  return (
    <>
      {resource.error && (
        <>
          <Failure error={resource.error} />
          <Button variant="outline" type="button" onClick={resource.reload}>
            {translate("Coba lagi")}
          </Button>
        </>
      )}
      {resource.data !== undefined && children(resource.data)}
      {resource.data === undefined && !resource.error && (
        <p className="loading" role="status">
          {translate("Memuat {what}…", { what })}
        </p>
      )}
    </>
  );
}

/** A titled card, as on the overview. */
export function Panel({
  icon,
  title,
  note,
  link,
  className = "",
  children,
}: {
  icon: string;
  title: string;
  note?: string;
  link?: { href: string; label: string };
  className?: string;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section className={`panel ${className}`} aria-labelledby={id}>
      <header className="panel-head">
        <span className="panel-icon">
          <Icon name={icon} size={22} />
        </span>
        <div>
          <h2 id={id}>{title}</h2>
          {note && <p>{note}</p>}
        </div>
        {link && (
          <a className="more" href={link.href}>
            {link.label} <Icon name="arrow" size={16} />
          </a>
        )}
      </header>
      <ErrorBoundary>{children}</ErrorBoundary>
    </section>
  );
}

export function Table({
  caption,
  columns,
  rows,
  empty,
  hidden = [],
  view,
  sorts = [],
  paged = true,
  cards = false,
}: {
  caption: string;
  columns: string[];
  rows: { key: string | number; cells: ReactNode[] }[];
  empty: string;
  /** Positions of the columns a person chose not to see. */
  hidden?: number[];
  /** With ``sorts``, the sort key of each column by position, for headers that sort the list. */
  view?: View;
  sorts?: (string | undefined)[];
  /** False when the server already pages this list. */
  paged?: boolean;
  /** One card a row on a phone instead of a table that scrolls sideways. */
  cards?: boolean;
}) {
  if (rows.length === 0) return <p className="empty">{empty}</p>;
  const table = (shown: typeof rows) => (
    // Focusable so a keyboard user can scroll a wide table.
    <div className={cards ? "scroll cards-sm" : "scroll"} role="region" aria-label={caption} tabIndex={0}>
      <table className="w-full text-sm">
        <caption className="visually-hidden">{caption}</caption>
        <TableHeader>
          <TableRow>
            {columns.map((column, index) =>
              hidden.includes(index) ? null : (
                view ? (
                  <SortHead key={column} view={view} sort={sorts[index]} label={column} />
                ) : (
                  <TableHead key={column} scope="col">
                    {column}
                  </TableHead>
                )
              ),
            )}
          </TableRow>
        </TableHeader>
        <TableBody>
          {shown.map((row) => (
            <TableRow key={row.key}>
              {row.cells.map((cell, index) =>
                hidden.includes(index) ? null : <TableCell key={columns[index]} data-label={columns[index]}>{cell}</TableCell>,
              )}
            </TableRow>
          ))}
        </TableBody>
      </table>
    </div>
  );
  return paged ? <Paged items={rows}>{table}</Paged> : table(rows);
}

export function Pager<Cursor>({
  cursor,
  next,
  onChange,
}: {
  cursor: Cursor | undefined;
  next: Cursor | null | undefined;
  onChange: (cursor: Cursor | undefined) => void;
}) {
  if (cursor === undefined && !next) return null;
  return (
    <div className="actions">
      <Button variant="outline" type="button" disabled={cursor === undefined} onClick={() => onChange(undefined)}>
        {translate("Terbaru")}
      </Button>
      <Button variant="outline" type="button" disabled={!next} onClick={() => onChange(next ?? undefined)}>
        {translate("Lebih lama")}
      </Button>
    </div>
  );
}

/** An action that asks for a reason first. Nothing is sent until the form is submitted. */
export function ReasonAction({
  label,
  subject,
  required,
  initial = "",
  detail,
  suggest,
  run,
  done,
}: {
  label: string;
  subject: string;
  required: boolean;
  /** Text already in the reason field: it says what will happen, and can be edited. */
  initial?: string;
  /** Asks the server for a suggested reason (AI, else a default) and returns the text to fill in. */
  suggest?: () => Promise<{ note: string; source: "ai" | "default" }>;
  /** One more value the action needs, asked before the reason. Always required. */
  detail?: { label: string; pattern: string; title: string };
  run: (reason: string, detail: string) => Promise<unknown>;
  done: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [value, setValue] = useState("");
  const detailField = useId();
  const [busy, setBusy] = useState(false);
  const [suggesting, setSuggesting] = useState(false);
  const [source, setSource] = useState<"ai" | "default">();
  const [error, setError] = useState<Error>();
  const field = useId();

  const trigger = useReturnFocus(open);

  async function askSuggestion() {
    if (!suggest) return;
    setSuggesting(true);
    setError(undefined);
    try {
      const answer = await suggest();
      setReason(answer.note);
      setSource(answer.source);
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setSuggesting(false);
    }
  }

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await run(reason.trim(), value.trim());
      setOpen(false);
      setReason("");
      setValue("");
      done();
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <Button
        ref={trigger}
        variant="outline"
        type="button"
        aria-label={`${label} ${subject}`}
        onClick={() => {
          // Kept if the form was closed after typing.
          setReason((typed) => typed || initial);
          setOpen(true);
        }}
      >
        {label}
      </Button>
    );
  }
  return (
    <form
      className="reason"
      onSubmit={submit}
      onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
    >
      {detail && (
        <>
          <label htmlFor={detailField}>{detail.label}</label>
          <Input
            id={detailField}
            name="detail"
            autoComplete="off"
            spellCheck={false}
            translate="no"
            autoFocus={focusesByItself()}
            maxLength={128}
            pattern={detail.pattern}
            title={detail.title}
            required
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        </>
      )}
      <label htmlFor={field}>
        {translate("Alasan untuk {action} {subject}", { action: translate(label).toLowerCase(), subject })}
        {required ? "" : translate(" (opsional)")}
      </label>
      <Input
        id={field}
        name="reason"
        autoComplete="off"
        autoFocus={!detail && focusesByItself()}
        maxLength={2000}
        required={required}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
      />
      {suggest && (
        <Button variant="outline" type="button" disabled={suggesting} onClick={() => void askSuggestion()}>
          {suggesting ? translate("Mencari saran…") : translate("Saran AI")}
        </Button>
      )}
      {source === "default" && <small className="muted">{translate("AI tidak tersedia; ini saran bawaan.")}</small>}
      <Button type="submit" disabled={busy}>
        {busy
          ? translate("Mengirim…")
          : translate("Konfirmasi {action}", { action: translate(label).toLowerCase() })}
      </Button>
      <Button variant="outline" type="button" onClick={() => setOpen(false)}>
        {translate("Tidak jadi")}
      </Button>
      {error && <Failure error={error} onRetry={() => void submit()} />}
    </form>
  );
}

/** A yes-or-no question before an action that cannot be taken back. */
export function Confirm({
  trigger,
  title,
  label,
  destructive = false,
  onConfirm,
  children,
}: {
  trigger: ReactNode;
  title: string;
  label: string;
  destructive?: boolean;
  onConfirm: () => void;
  children: ReactNode;
}) {
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{children}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel className="min-h-11">{translate("Batal")}</AlertDialogCancel>
          <AlertDialogAction variant={destructive ? "destructive" : "default"} onClick={onConfirm}>
            {label}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
