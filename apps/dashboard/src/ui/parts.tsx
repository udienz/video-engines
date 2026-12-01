import { useId, useState, type FormEvent, type ReactNode } from "react";
import { ApiError } from "../api/client";
import type { Resource } from "./hooks";
import { Icon } from "./icons";
import { stateLabel, stateTone } from "./labels";

/** A state is always written out; color only repeats it. */
export function Badge({ value }: { value: string }) {
  return <span className={`badge ${stateTone(value)}`}>{stateLabel(value)}</span>;
}

export function Failure({ error }: { error: Error }) {
  const code = error instanceof ApiError ? error.code : "network.error";
  return (
    <p className="failure" role="alert">
      {error.message} <code>{code}</code>
    </p>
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
          <button type="button" onClick={resource.reload}>
            Coba lagi
          </button>
        </>
      )}
      {resource.data !== undefined && children(resource.data)}
      {resource.data === undefined && !resource.error && (
        <p className="loading" role="status">
          Memuat {what}…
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
      {children}
    </section>
  );
}

export function Table({
  caption,
  columns,
  rows,
  empty,
}: {
  caption: string;
  columns: string[];
  rows: { key: string | number; cells: ReactNode[] }[];
  empty: string;
}) {
  if (rows.length === 0) return <p className="empty">{empty}</p>;
  return (
    // Focusable so a keyboard user can scroll a wide table.
    <div className="scroll" role="region" aria-label={caption} tabIndex={0}>
      <table>
        <caption className="visually-hidden">{caption}</caption>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} scope="col">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key}>
              {row.cells.map((cell, index) => (
                <td key={columns[index]}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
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
      <button type="button" disabled={cursor === undefined} onClick={() => onChange(undefined)}>
        Terbaru
      </button>
      <button type="button" disabled={!next} onClick={() => onChange(next ?? undefined)}>
        Lebih lama
      </button>
    </div>
  );
}

/** An action that asks for a reason first. Nothing is sent until the form is submitted. */
export function ReasonAction({
  label,
  subject,
  required,
  run,
  done,
}: {
  label: string;
  subject: string;
  required: boolean;
  run: (reason: string) => Promise<unknown>;
  done: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const field = useId();

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await run(reason.trim());
      setOpen(false);
      setReason("");
      done();
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button type="button" aria-label={`${label} ${subject}`} onClick={() => setOpen(true)}>
        {label}
      </button>
    );
  }
  return (
    <form
      className="reason"
      onSubmit={submit}
      onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
    >
      <label htmlFor={field}>
        Alasan untuk {label.toLowerCase()} {subject}
        {required ? "" : " (opsional)"}
      </label>
      <input
        id={field}
        autoFocus
        maxLength={2000}
        required={required}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
      />
      <button type="submit" className="primary" disabled={busy}>
        {busy ? "Mengirim…" : `Konfirmasi ${label.toLowerCase()}`}
      </button>
      <button type="button" onClick={() => setOpen(false)}>
        Tidak jadi
      </button>
      {error && <Failure error={error} />}
    </form>
  );
}
