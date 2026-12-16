import composeManifest from "./templates/compose/template.json";
import CompareManifest from "./templates/scale_comparison/template.json";
import GraphManifest from "./templates/network_graph/template.json";
import LandscapeManifest from "./templates/environment_diorama/template.json";
import MechanismManifest from "./templates/mechanical_system/template.json";
import FractalManifest from "./templates/fractal_growth/template.json";
import OpticsManifest from "./templates/optics_lab/template.json";
import HelixManifest from "./templates/dna_helix/template.json";
import CellManifest from "./templates/biological_cell/template.json";
import FlowManifest from "./templates/particle_flow/template.json";
import GlobeManifest from "./templates/earth_globe/template.json";
import MoleculeManifest from "./templates/molecular_structure/template.json";
import TerrainManifest from "./templates/terrain_cross_section/template.json";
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
    (
        [
            composeManifest,
            modelManifest,
            CompareManifest,
            GraphManifest,
            LandscapeManifest,
            MechanismManifest,
            FractalManifest,
            OpticsManifest,
            HelixManifest,
            CellManifest,
            FlowManifest,
            GlobeManifest,
            MoleculeManifest,
            TerrainManifest,
            CityBlocksManifest,
            WaveFieldManifest,
            PhoneMockupManifest,
            orbitManifest,
            explodedManifest,
            phyllotaxisManifest,
            solarSystemManifest,
        ] as unknown as Manifest[]
    ).map((m) => [`${m.id}@${m.version}`, m]),
);
