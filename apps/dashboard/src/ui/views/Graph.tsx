import { NativeSelect } from "@/components/ui/native-select";
import { useCallback, useId } from "react";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { jobRef } from "../labels";
import { translate } from "../i18n";
import { Loaded } from "../parts";
import { Job } from "./Job";

/** The task graph of a chosen job; without a choice, of the newest one. */
export function Graph({ id }: { id?: string }) {
  const field = useId();
  const list = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/instances", { params: { query: { limit: 100 } } })),
      [],
    ),
    false,
  );
  return (
    <Loaded resource={list} what={translate("daftar job")}>
      {({ items }) => {
        const chosen = id ?? items[0]?.id;
        if (!chosen) return <p className="empty">{translate("Belum ada job untuk ditampilkan.")}</p>;
        return (
          <>
            <p className="filter">
              <label htmlFor={field}>{translate("Job")}</label>
              <NativeSelect
                id={field}
                value={chosen}
                onChange={(e) => {
                  window.location.hash = `#/graph/${e.target.value}`;
                }}
              >
                {items.map((job) => (
                  <option key={job.id} value={job.id}>
                    {jobRef(job)}: {job.title}
                  </option>
                ))}
              </NativeSelect>
            </p>
            <Job key={chosen} id={chosen} />
          </>
        );
      }}
    </Loaded>
  );
}
