import { NativeSelect } from "@/components/ui/native-select";
import { useCallback, useId, useState } from "react";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { JobsTable } from "../JobsTable";
import { stateLabel } from "../labels";
import { Loaded, Pager, Panel } from "../parts";

const STATES = [
  "PENDING",
  "RUNNING",
  "BLOCKED",
  "CANCEL_REQUESTED",
  "SUCCEEDED",
  "FAILED",
  "CANCELLED",
] as const;
type State = (typeof STATES)[number];

export function Jobs() {
  const [state, setState] = useState<State | "">("");
  const [before, setBefore] = useState<string>();
  const filter = useId();
  const list = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/instances", {
            params: { query: { state: state || undefined, before } },
          }),
        ),
      [state, before],
    ),
  );

  return (
    <Panel icon="layers" title="Semua job" note="Terbaru di atas.">
      <p className="filter">
        <label htmlFor={filter}>Status job</label>
        <NativeSelect
          id={filter}
          value={state}
          onChange={(e) => {
            setState(e.target.value as State | "");
            setBefore(undefined);
          }}
        >
          <option value="">Semua status</option>
          {STATES.map((value) => (
            <option key={value} value={value}>
              {stateLabel(value)}
            </option>
          ))}
        </NativeSelect>
      </p>
      <Loaded resource={list} what="job">
        {(page) => (
          <>
            <JobsTable
              jobs={page.items}
              empty={
                state
                  ? "Tidak ada job dengan status ini."
                  : "Belum ada job. Paket editorial yang diterima akan memulai job."
              }
            />
            <Pager cursor={before} next={page.next} onChange={setBefore} />
          </>
        )}
      </Loaded>
    </Panel>
  );
}
