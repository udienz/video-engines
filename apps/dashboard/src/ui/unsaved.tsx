import { createContext, useContext, useEffect, useId } from "react";
import { useT } from "./i18n";

/** A form whose input is lost when it leaves the screen reports here; Settings asks before that. */
export const UnsavedForms = createContext<(id: string, dirty: boolean) => void>(() => {});

export function useUnsaved(dirty: boolean) {
  const report = useContext(UnsavedForms);
  const id = useId();
  useEffect(() => {
    report(id, dirty);
    return () => report(id, false);
  }, [report, id, dirty]);
}

/** An edit that waits for its save button. `saved` keeps it on screen until the server's copy is back. */
export type Draft<T> = { value: T; saved?: boolean };

export function UnsavedNote({ show }: { show: boolean }) {
  const t = useT();
  return (
    <p className="m-0 font-bold text-warn" role="status">
      {show ? t("Perubahan belum disimpan") : ""}
    </p>
  );
}
