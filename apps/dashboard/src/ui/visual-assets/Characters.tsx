import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap } from "../../api/client";
import { translate } from "../i18n";
import { Failure, Loaded, Panel } from "../parts";
import { useAct } from "../useAct";
import { CHARACTER_LABEL, humanoidReason, useOnce, type HumanoidCharacter, type Humanoids } from "./api";
import { Refresh, SavedPreview, VaBadge } from "./parts";

type Slot = Humanoids["slots"][number];
type Colours = HumanoidCharacter["colours"];

const SLOT_LABEL: Record<Slot, string> = {
  skin: "Kulit",
  hair: "Rambut",
  top: "Atasan",
  bottom: "Bawahan",
};

const SOURCE_LABEL: Record<HumanoidCharacter["source"], string> = {
  approved: "Karakter bawaan",
  owner: "Pilihan pemilik",
  procedural: "Figur sederhana",
};

const PROCEDURAL = "procedural";

/** One character: who draws it now, the models that can replace it, and its colours. */
function CharacterCard({
  entry,
  all,
  changed,
}: {
  entry: HumanoidCharacter;
  all: Humanoids;
  changed: () => void;
}) {
  const id = useId();
  const [choice, setChoice] = useState(entry.choice ?? "");
  const [colours, setColours] = useState<Colours>(entry.colours);
  const { busy, error, run } = useAct(changed);
  const name = translate(CHARACTER_LABEL[entry.character]);
  const others = all.models.filter((model) => model.version_id !== entry.approved_version_id);
  const picked = all.models.find((model) => model.version_id === (choice || entry.approved_version_id));
  const slots = all.slots.filter((slot) => picked?.slots.includes(slot));
  const known = choice === "" || choice === PROCEDURAL || others.some((model) => model.version_id === choice);
  const kept = Object.fromEntries(Object.entries(colours).filter(([slot, value]) => value && slots.includes(slot as Slot)));
  const dirty = choice !== (entry.choice ?? "") || JSON.stringify(kept) !== JSON.stringify(entry.colours);

  const save = (next: string, nextColours: Colours) =>
    run(() =>
      unwrap(
        api.PUT("/v1/owner/visual-assets/humanoids/{character}", {
          params: { path: { character: entry.character } },
          body: { choice: next || null, colours: nextColours },
        }),
      ),
    );

  return (
    <li className="va-card">
      <div className="va-thumb">
        {picked && choice !== PROCEDURAL ? (
          <SavedPreview versionId={picked.version_id} alt={translate("Pratinjau {name}", { name: picked.name })} />
        ) : (
          <span>{translate("Tanpa pratinjau")}</span>
        )}
      </div>
      <form
        className="va-card-body"
        onSubmit={(event) => {
          event.preventDefault();
          void save(choice, kept);
        }}
      >
        <div className="va-row">
          <h3>{name}</h3>
          <VaBadge label={translate(SOURCE_LABEL[entry.source])} tone={entry.reason ? "warn" : "good"} />
        </div>
        <p>
          {entry.model ? (
            `${entry.model.name} v${entry.model.version}`
          ) : (
            translate("Digambar dengan figur sederhana.")
          )}
        </p>
        <p>
          {picked && choice !== PROCEDURAL && (
            <a href={`#/visual-assets/assets/${picked.asset_id}?v=${picked.version_id}`}>
              {translate("Buka pratinjau dan validasi")}
            </a>
          )}
        </p>
        {entry.reason && <p className="text-warn">{humanoidReason(entry.reason)}</p>}

        <label htmlFor={`${id}-model`}>{translate("Model")}</label>
        <NativeSelect id={`${id}-model`} value={choice} onChange={(event) => setChoice(event.target.value)}>
          <option value="">{translate("Karakter bawaan")}</option>
          {!known && <option value={choice}>{translate("Pilihan lama, tidak tersedia")}</option>}
          {others.map((model) => (
            <option key={model.version_id} value={model.version_id} disabled={model.refusal !== null}>
              {model.name} v{model.version}
              {model.refusal ? ` (${translate("belum bisa dipakai")})` : ""}
            </option>
          ))}
          <option value={PROCEDURAL}>{translate("Figur sederhana tanpa model")}</option>
        </NativeSelect>

        {picked && choice !== PROCEDURAL && (
          <p className="muted">
            {translate("Gerakan: {clips}.", { clips: Object.keys(picked.clips).join(", ") })}{" "}
            {picked.missing.length > 0 &&
              translate("Tidak ada: {missing}. Adegan yang memerlukannya memakai karakter bawaan.", {
                missing: picked.missing.join(", "),
              })}
          </p>
        )}

        {choice !== PROCEDURAL && slots.length > 0 && (
          <fieldset className="va-colours">
            <legend>{translate("Warna")}</legend>
            {slots.map((slot) => {
              const label = translate(SLOT_LABEL[slot]);
              const value = colours[slot];
              return (
                <div key={slot} className="va-row">
                  <label htmlFor={`${id}-${slot}`}>{label}</label>
                  <input
                    id={`${id}-${slot}`}
                    type="color"
                    value={value ?? picked?.colours[slot]}
                    onChange={(event) => setColours({ ...colours, [slot]: event.target.value })}
                  />
                  {value ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      aria-label={translate("Pakai warna asli untuk {name}", { name: label })}
                      onClick={() => setColours(Object.fromEntries(Object.entries(colours).filter(([key]) => key !== slot)))}
                    >
                      {translate("Pakai warna asli")}
                    </Button>
                  ) : (
                    <span className="muted">{translate("warna asli")}</span>
                  )}
                </div>
              );
            })}
          </fieldset>
        )}

        <div className="actions">
          <Button type="submit" disabled={busy || !dirty}>
            {busy ? translate("Menyimpan…") : translate("Simpan")}
          </Button>
          {(entry.choice !== null || Object.keys(entry.colours).length > 0) && (
            <Button type="button" variant="outline" disabled={busy} onClick={() => void save("", {})}>
              {translate("Kembali ke bawaan")}
            </Button>
          )}
        </div>
        {error && <Failure error={error} />}
      </form>
    </li>
  );
}

/** Who draws the four people a story may show. A change reaches the next package, not old videos. */
export function Characters() {
  const humanoids = useOnce(useCallback(() => unwrap(api.GET("/v1/owner/visual-assets/humanoids")), []));
  return (
    <Panel
      icon="layers"
      title={translate("Karakter")}
      note={translate("Model yang menggambar orang di dalam cerita.")}
      link={{ href: "#/visual-assets/import", label: translate("Impor aset") }}
    >
      <p>
        {translate(
          "Studio dan Scheduler memakai pilihan ini pada paket video berikutnya. Video yang sudah dirender tidak berubah.",
        )}
      </p>
      <Loaded resource={humanoids} what={translate("karakter")}>
        {(all) => (
          <>
            {all.render_gap && (
              <p className="text-warn" role="status">
                {humanoidReason(all.render_gap)}
              </p>
            )}
            <ul className="va-grid">
              {all.characters.map((entry) => (
                <CharacterCard
                  key={`${entry.character}-${entry.choice}-${JSON.stringify(entry.colours)}`}
                  entry={entry}
                  all={all}
                  changed={humanoids.reload}
                />
              ))}
            </ul>
            {all.models.some((model) => model.refusal) && (
              <>
                <h4 className="m-0">{translate("Model yang belum bisa dipakai")}</h4>
                <ul>
                  {all.models
                    .filter((model) => model.refusal)
                    .map((model) => (
                      <li key={model.version_id}>
                        <a href={`#/visual-assets/assets/${model.asset_id}?v=${model.version_id}`}>
                          {model.name} v{model.version}
                        </a>
                        : {humanoidReason(model.refusal ?? "")}
                      </li>
                    ))}
                </ul>
              </>
            )}
          </>
        )}
      </Loaded>
      <div className="actions">
        <Refresh onRefresh={humanoids.reload} />
      </div>
    </Panel>
  );
}
