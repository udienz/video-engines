import modelManifest from "./templates/model_showcase/template.json";
import PhoneMockupManifest from "./templates/phone_mockup/template.json";
import WaveFieldManifest from "./templates/wave_field/template.json";
import CityBlocksManifest from "./templates/city_blocks/template.json";
import type { Manifest } from "./common/params";
import orbitManifest from "./templates/orbit_object/template.json";
import explodedManifest from "./templates/exploded_assembly/template.json";
import phyllotaxisManifest from "./templates/phyllotaxis/template.json";
import solarSystemManifest from "./templates/solar_system/template.json";

/** Template manifests by `id@version`. Code for each lives next to its manifest; ThreeShot maps the id to a component. */
export const MANIFESTS: Record<string, Manifest> = Object.fromEntries(
  ([modelManifest, CityBlocksManifest, WaveFieldManifest, PhoneMockupManifest, orbitManifest, explodedManifest, phyllotaxisManifest, solarSystemManifest] as unknown as Manifest[]).map((m) => [`${m.id}@${m.version}`, m]),
);
