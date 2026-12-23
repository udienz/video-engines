import { NativeSelect } from "@/components/ui/native-select";
import { useCallback, useId } from "react";
import { api, unwrap } from "../../api/client";
import { useHashQuery, useResource } from "../hooks";
import { ViewOptions } from "../tableView";
import { useView, useWhenReady } from "../useView";
import { translate } from "../i18n";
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

export function Jobs() {
  const [query, setQuery] = useHashQuery();
  const view = useView("jobs", { filters: ["state"], pageSize: 25, sorts: ["title", "workflow", "state", "updated"] });
  const asked = view.filters.state;
  const { pageSize, sort, order } = view;
  const state = STATES.find((value) => value === asked) ?? "";
  const before = query.get("before") ?? undefined;
  const filter = useId();
  const load = useCallback(
    () =>
      unwrap(
        api.GET("/v1/owner/instances", {
          params: { query: { state: state || undefined, before, limit: pageSize, sort: sort as "title", order } },
        }),
      ),
    [state, before, pageSize, sort, order],
  );
  const list = useResource(useWhenReady(view.ready, load));

  return (
    <Panel icon="layers" title={translate("Semua job")} note={sort ? undefined : translate("Terbaru di atas.")}>
      <div className="filter">
        <label htmlFor={filter}>{translate("Status job")}</label>
        <NativeSelect
          id={filter}
          value={state}
          onChange={(e) => {
            view.setFilters({ state: e.target.value });
          }}
        >
          <option value="">{translate("Semua status")}</option>
          {STATES.map((value) => (
            <option key={value} value={value}>
              {stateLabel(value)}
            </option>
          ))}
        </NativeSelect>
      </div>
      <ViewOptions
        view={view}
        columns={[
          ["workflow", translate("Alur kerja / Rasio")],
          ["phase", translate("Fase Produksi")],
          ["updated", translate("Update Terakhir")],
        ]}
      />
      <Loaded resource={list} what={translate("job")}>
        {(page) => (
          <>
            <JobsTable
              jobs={page.items}
              hidden={view.hidden}
              view={view}
              empty={
                state
                  ? translate("Tidak ada job dengan status ini.")
                  : translate("Belum ada job. Paket editorial yang diterima akan memulai job.")
              }
            />
            <Pager cursor={before} next={page.next} onChange={(cursor) => setQuery({ before: cursor })} />
          </>
        )}
      </Loaded>
    </Panel>
  );
}
