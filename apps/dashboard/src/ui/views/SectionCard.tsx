import { useId, type ReactNode } from "react";
import { Icon } from "../icons";

/** One section of a settings tab: a card with its own mark and heading. */
export function SectionCard({
  icon,
  title,
  note,
  children,
}: {
  icon: string;
  title: string;
  note?: string;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section className="panel" aria-labelledby={id}>
      <header className="panel-head">
        <span className="panel-icon">
          <Icon name={icon} size={22} />
        </span>
        <div>
          <h2 id={id}>{title}</h2>
          {note && <p>{note}</p>}
        </div>
      </header>
      {children}
    </section>
  );
}
