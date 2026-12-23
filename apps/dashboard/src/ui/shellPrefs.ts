import { useSyncExternalStore } from "react";
import { api, unwrap, type Schemas } from "../api/client";
import { applyTheme, type Theme } from "./theme";

/**
 * The frame of the dashboard as the account wants it: theme, folded sidebar and hidden menu
 * entries. The API keeps it, so another device shows the same. The browser copy of the theme and
 * the sidebar stays: it paints the page before the account is read, and serves when it cannot be.
 */
type Patch = Schemas["ShellPatch"];
type Shell = Partial<Schemas["Shell"]> & { failed?: boolean };

let shell: Shell = {};
let chosenHere: Patch = {};
let turn = 0;
let queue: Promise<unknown> = Promise.resolve();
const listeners = new Set<() => void>();

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};
const read = () => shell;
function publish(next: Shell) {
  shell = next;
  for (const listener of listeners) listener();
}

export const useShell = () => useSyncExternalStore(subscribe, read);

export function loadShell(): void {
  const mine = turn;
  unwrap(api.GET("/v1/owner/shell")).then(
    (stored) => {
      if (mine !== turn) return;
      // What was chosen while this was loading is newer than what was stored.
      const next = { ...stored, ...chosenHere } as Shell;
      publish(next);
      if (next.theme) applyTheme(next.theme);
    },
    () => undefined,
  );
}

/** Another account must not see these: called when the session changes. */
export function resetShell(): void {
  turn += 1;
  chosenHere = {};
  publish({});
}

export function saveShell(patch: Patch): void {
  chosenHere = { ...chosenHere, ...patch };
  publish({ ...shell, ...patch, failed: false } as Shell);
  const mine = turn;
  queue = queue.then(() => {
    // Not sent once the account is gone: it would be saved under whoever signed in next.
    if (mine !== turn) return;
    return unwrap(api.PATCH("/v1/owner/shell", { body: patch })).catch(() => {
      if (mine === turn) publish({ ...shell, failed: true });
    });
  });
}

/** A theme the person picked: shown at once, and kept on the account. */
export function chooseTheme(theme: Theme): void {
  applyTheme(theme);
  saveShell({ theme });
}
