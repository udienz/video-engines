import type { Manifest } from "./common/params";
import orbitManifest from "./templates/orbit_object/template.json";
import explodedManifest from "./templates/exploded_assembly/template.json";
import phyllotaxisManifest from "./templates/phyllotaxis/template.json";
import solarSystemManifest from "./templates/solar_system/template.json";

/** Template manifests by `id@version`. Code for each lives next to its manifest; ThreeShot maps the id to a component. */
export const MANIFESTS: Record<string, Manifest> = Object.fromEntries(
  ([orbitManifest, explodedManifest, phyllotaxisManifest, solarSystemManifest] as unknown as Manifest[]).map((m) => [`${m.id}@${m.version}`, m]),
);
