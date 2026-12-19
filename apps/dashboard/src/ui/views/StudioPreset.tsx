import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Loaded } from "../parts";
import { useAct } from "../useAct";

/** The preset (brand and format) of a Video; a Video held for the wrong brand is fixed here. */
export function PresetChoice({
  videoId,
  current,
  locked,
  onChanged,
}: {
  videoId: string;
  current: string;
  locked: boolean;
  onChanged: () => void;
}) {
  const presets = useResource(useCallback(() => unwrap(api.GET("/v1/owner/studio/presets")), []), false);
  const act = useAct(onChanged);
  const id = useId();
  const [chosen, setChosen] = useState<string>();
  if (locked) return <span translate="no">{current}</span>;
  const value = chosen ?? current;
  return (
    <Loaded resource={presets} what={translate("preset")}>
      {(items) => (
        <span className="actions">
          <label className="sr-only" htmlFor={id}>
            {translate("Preset")}
          </label>
          <NativeSelect id={id} value={value} onChange={(event) => setChosen(event.target.value)}>
            {items.map((item) => (
              <option key={item.preset_key} value={item.preset_key}>
                {item.preset_key} (brand {item.brand_id})
              </option>
            ))}
          </NativeSelect>
          <Button
            type="button"
            variant="outline"
            disabled={act.busy || value === current}
            onClick={() =>
              void act.run(() =>
                unwrap(
                  api.PUT("/v1/owner/studio/videos/{video_id}/preset", {
                    params: { path: { video_id: videoId } },
                    body: { preset_key: value },
                  }),
                ),
              )
            }
          >
            {translate("Simpan preset")}
          </Button>
        </span>
      )}
    </Loaded>
  );
}
