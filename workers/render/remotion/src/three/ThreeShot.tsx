import { ComposeScene } from "./compose/ComposeScene";
import type { Cue, Scene } from "./compose/state";
import * as Domain from "./templates/Domain";
import { Model } from "./templates/model_showcase";
import { PhoneMockup } from "./templates/phone_mockup";
import { WaveField } from "./templates/wave_field";
import { CityBlocks } from "./templates/city_blocks";
import React from "react";
import { ThreeCanvas } from "@remotion/three";
import { cancelRender } from "remotion";
import { poseAt } from "./common/camera";
import { BACKGROUNDS } from "./common/look";
import { resolveParams } from "./common/params";
import { Stage } from "./common/Stage";
import { MANIFESTS } from "./registry";
import { ExplodedAssembly } from "./templates/exploded_assembly";
import { OrbitObject } from "./templates/orbit_object";
import { Phyllotaxis } from "./templates/phyllotaxis";
import { SolarSystem } from "./templates/solar_system";

type Shot = {
    models?: string[];
    template: string;
    params?: Record<string, unknown>;
    camera?: any;
    seed?: number;
    progress: number;
    ms?: number;
    duration?: number;
    cues?: Cue[];
    assets?: Record<string, string>;
};

/** The 3D picture of one plan shot. Only the shot (a pure function of the frame) decides what is drawn. */
export const ThreeShot: React.FC<{
    shot: Shot;
    width: number;
    height: number;
}> = ({ shot, width, height }) => {
    if (shot.template === "compose@2") {
        // compose@2 is drawn from verified bundle images; it has no manifest in the 3D catalogue.
        return <ComposeScene scene={shot.params as unknown as Scene} width={width} height={height}
            ms={shot.ms ?? 0} duration={shot.duration ?? 1} cues={shot.cues ?? []}
            assets={shot.assets ?? {}} />;
    }
    const manifest = MANIFESTS[shot.template];
    if (!manifest) {
        cancelRender(
            new Error(
                `template_missing: ${shot.template} is not in this adapter (has: ${Object.keys(MANIFESTS).join(", ")})`,
            ),
        );
        return null;
    }
    if (manifest.id === "compose") {
        return <ComposeScene scene={shot.params as unknown as Scene} width={width} height={height}
            ms={shot.ms ?? 0} duration={shot.duration ?? 1} cues={shot.cues ?? []} />;
    }
    let params: Record<string, any>;
    try {
        params = resolveParams(manifest, shot.params);
    } catch (error) {
        cancelRender(error as Error);
        return null;
    }
    const pose = poseAt(shot.camera, manifest.camera, shot.progress);
    const background = BACKGROUNDS[params.background] ?? BACKGROUNDS.night;
    return (
        <ThreeCanvas
            width={Math.round(width)}
            height={Math.round(height)}
            dpr={[0.5, 1]}
            gl={{ antialias: true }}
            camera={{ position: pose.pos, fov: pose.fov }}
        >
            <Stage
                template={shot.template}
                pose={pose}
                background={background}
            />
            {manifest.id === "model_showcase" && (
                <group
                    position={[params.x, params.y, 0]}
                    scale={params.scale}
                    rotation={[
                        0,
                        shot.progress * Math.PI * 2 * params.turns,
                        0,
                    ]}
                >
                    <Model
                        key={shot.models?.[0]}
                        hash={shot.models?.[0] ?? ""}
                        part={params.highlight}
                    />
                </group>
            )}
            {manifest.id === "orbit_object" && (
                <OrbitObject params={params as any} progress={shot.progress} />
            )}
            {manifest.id === "exploded_assembly" && (
                <ExplodedAssembly
                    params={params as any}
                    progress={shot.progress}
                    seed={shot.seed ?? 0}
                />
            )}
            {manifest.id === "phyllotaxis" && (
                <Phyllotaxis params={params as any} progress={shot.progress} />
            )}
            {manifest.id === "solar_system" && (
                <SolarSystem params={params as any} progress={shot.progress} />
            )}
            {manifest.id === "phone_mockup" && (
                <PhoneMockup params={params as any} progress={shot.progress} />
            )}
            {manifest.id === "wave_field" && (
                <WaveField params={params as any} progress={shot.progress} />
            )}
            {manifest.id === "city_blocks" && (
                <CityBlocks
                    params={params as any}
                    progress={shot.progress}
                    seed={shot.seed ?? 0}
                />
            )}
            {manifest.id === "terrain_cross_section" && (
                <Domain.Terrain
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "molecular_structure" && (
                <Domain.Molecule
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "earth_globe" && (
                <Domain.Globe
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "particle_flow" && (
                <Domain.Flow
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "biological_cell" && (
                <Domain.Cell
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "dna_helix" && (
                <Domain.Helix
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "optics_lab" && (
                <Domain.Optics
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "fractal_growth" && (
                <Domain.Fractal
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "mechanical_system" && (
                <Domain.Mechanism
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "environment_diorama" && (
                <Domain.Landscape
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "network_graph" && (
                <Domain.Graph
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
            {manifest.id === "scale_comparison" && (
                <Domain.Compare
                    params={params}
                    progress={shot.progress}
                    models={shot.models}
                />
            )}
        </ThreeCanvas>
    );
};
