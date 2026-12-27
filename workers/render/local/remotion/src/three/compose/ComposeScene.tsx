import React, { useEffect, useLayoutEffect, useMemo, useState, type ReactElement } from "react";
import { continueRender, delayRender, Img, staticFile } from "remotion";
import { useThree } from "@react-three/fiber";
import { ThreeCanvas } from "@remotion/three";
import {
    BoxGeometry, BufferGeometry, CanvasTexture, CapsuleGeometry, CircleGeometry,
    ConeGeometry, CylinderGeometry, DoubleSide, EdgesGeometry, OrthographicCamera,
    PerspectiveCamera, PlaneGeometry, Quaternion, Shape, ShapeGeometry,
    SphereGeometry, SRGBColorSpace, TorusGeometry, Vector3,
} from "three";
import { applyPose, poseAt, type CameraSpec } from "../common/camera";
import { Model } from "../templates/model_showcase";
import { actionAt, partTransforms, type Character } from "../compose2/parts";
import { useAssetTexture } from "../compose2/texture";
import { labelHalo } from "../../shared/scene-3d.js";
import { dressScene, pictureTexture, stageLights } from "../../shared/scene-3d-stage.js";
import { figurePose } from "./figure";
import { Person } from "./Person";
import { bendAt, clipSecondsAt, eased, sceneStateAt, type Cue, type ObjectState, type Point, type Scene, type SceneObject } from "./state";

const line = (a: Point, b: Point) => {
    const start = new Vector3(...a), end = new Vector3(...b);
    const difference = end.clone().sub(start);
    return {
        length: difference.length(),
        center: start.clone().lerp(end, 0.5),
        rotation: new Quaternion().setFromUnitVectors(new Vector3(0, 1, 0), difference.normalize()),
    };
};

function geometry(o: SceneObject, flat: boolean): BufferGeometry {
    const segments = o.segments ?? 1;
    switch (o.kind) {
        case "box": return new BoxGeometry(...o.size as Point, 1, segments, 1);
        case "sphere": return flat ? new CircleGeometry(o.radius, 32) : new SphereGeometry(o.radius, 24, 16);
        case "cylinder": return new CylinderGeometry(o.radius_top, o.radius_bottom, o.height, 24, segments);
        case "cone": return new ConeGeometry(o.radius, o.height, 24);
        case "torus": return new TorusGeometry(o.radius, o.tube, 12, 32);
        case "capsule": return new CapsuleGeometry(o.radius, o.height, segments, 16);
        case "plane":
        case "rect": return new PlaneGeometry(o.size[0], o.size[1]);
        case "circle": return new CircleGeometry(o.radius, 32);
        case "ellipse": return new CircleGeometry(1, 32).scale(o.radius[0], o.radius[1], 1);
        case "polygon": {
            const shape = new Shape();
            const [first, ...rest] = o.points as [number, number][];
            shape.moveTo(...first);
            rest.forEach((point) => shape.lineTo(...point));
            shape.closePath();
            return new ShapeGeometry(shape);
        }
        default: return new BoxGeometry(1, 1, 1);
    }
}

const Material = ({ flat, color, opacity }: { flat: boolean; color: string; opacity: number }) => {
    const props = { color, transparent: opacity < 1, opacity, depthWrite: opacity === 1, side: DoubleSide };
    return flat ? <meshBasicMaterial {...props} /> : <meshStandardMaterial {...props} />;
};

function ShapeMesh({ obj, state, flat }: { obj: SceneObject; state: ObjectState; flat: boolean }) {
    const base = useMemo(() => geometry(obj, flat), [obj, flat]);
    const rendered = useMemo(() => {
        if (!state.bend.length) return base;
        const mesh = base.clone();
        base.computeBoundingBox();
        const box = base.boundingBox!;
        const vertices = mesh.getAttribute("position");
        for (let i = 0; i < vertices.count; i++) {
            const fraction = (vertices.getY(i) - box.min.y) / (box.max.y - box.min.y);
            const [dx, , dz] = bendAt(state.bend, fraction);
            vertices.setX(i, vertices.getX(i) + dx);
            vertices.setZ(i, vertices.getZ(i) + dz);
        }
        mesh.computeVertexNormals();
        return mesh;
    }, [base, state.bend]);
    const edges = useMemo(() => obj.edges ? new EdgesGeometry(rendered) : null, [obj.edges, rendered]);
    useEffect(() => () => base.dispose(), [base]);
    useEffect(() => () => { if (rendered !== base) rendered.dispose(); }, [base, rendered]);
    useEffect(() => () => edges?.dispose(), [edges]);
    return <>
        <mesh geometry={rendered}><Material flat={flat} color={state.color} opacity={state.opacity} /></mesh>
        {edges && <lineSegments geometry={edges}><lineBasicMaterial color={state.color} /></lineSegments>}
    </>;
}

function Label({ obj, opacity, color }: { obj: SceneObject; opacity: number; color: string }) {
    const texture = useMemo(() => {
        const canvas = document.createElement("canvas");
        const ctx = canvas.getContext("2d")!;
        ctx.font = "48px sans-serif";
        canvas.width = Math.ceil(ctx.measureText(obj.text).width + 16);
        canvas.height = 64;
        ctx.font = "48px sans-serif";
        ctx.fillStyle = color;
        ctx.textBaseline = "middle";
        ctx.lineJoin = "round";
        ctx.lineWidth = 8;
        ctx.strokeStyle = labelHalo(color);
        ctx.strokeText(obj.text, 8, 32);
        ctx.fillText(obj.text, 8, 32);
        const drawn = new CanvasTexture(canvas);
        drawn.colorSpace = SRGBColorSpace;
        return drawn;
    }, [obj.text, color]);
    useEffect(() => () => texture.dispose(), [texture]);
    return <sprite scale={[obj.font_size * texture.image.width / 64, obj.font_size, 1]}>
        <spriteMaterial map={texture} transparent opacity={opacity} depthWrite={false} toneMapped={false} />
    </sprite>;
}

/** One verified image, drawn as a plane whose origin follows the part's anchor. */
function SpritePlane({ file, size, anchor, opacity, tint, order }: {
    file?: string; size: [number, number]; anchor: [number, number];
    opacity: number; tint?: string; order?: number;
}) {
    const texture = useAssetTexture(file);
    const { advance } = useThree();
    const [handle] = useState(() => delayRender("Drawing a picture"));
    useEffect(() => {
        if (file && !texture) return;
        advance(0);  // it arrived after the only pass ThreeCanvas makes for a frame
        continueRender(handle);
    }, [file, texture, handle, advance]);
    useEffect(() => () => continueRender(handle), [handle]);
    if (!texture) return null;
    const [w, h] = size;
    return <mesh position={[(0.5 - anchor[0]) * w, (0.5 - anchor[1]) * h, 0]} renderOrder={order}>
        <planeGeometry args={[w, h]} />
        <meshBasicMaterial map={texture} color={tint ?? "#ffffff"} transparent opacity={opacity}
            depthWrite={false} alphaTest={0.01} toneMapped={false} />
    </mesh>;
}

function CharacterParts({ character, action, progress, assets, opacity, order }: {
    character: Character; action?: string; progress: number;
    assets: Record<string, string>; opacity: number; order?: number;
}) {
    const transforms = partTransforms(character, action, progress);
    const groups = (parent?: string): ReactElement[] => character.parts
        .filter((part) => part.parent === parent)
        .map((part) => {
            const transform = transforms.get(part.id)!;
            return <group key={part.id}
                position={[transform.position[0], transform.position[1], 0]}
                rotation={[0, 0, transform.rotation * Math.PI / 180]}
                scale={transform.scale}>
                <SpritePlane file={assets[part.image]} size={part.size}
                    anchor={part.anchor ?? [0.5, 0.5]} opacity={opacity} order={order} />
                {groups(part.id)}
            </group>;
        });
    return <>{groups(undefined)}</>;
}

function Camera({ scene, progress, width, height }: {
    scene: Scene; progress: number; width: number; height: number;
}) {
    const set = useThree((store) => store.set);
    const flat = scene.projection === "flat";
    const aspect = width / height;
    const camera = useMemo(() => flat
        ? new OrthographicCamera(-5 * aspect, 5 * aspect, 5, -5, 0.1, 400)
        : new PerspectiveCamera(45, aspect, 0.1, 400), [flat, aspect]);
    useLayoutEffect(() => {
        const spec = scene.camera;
        if (camera instanceof OrthographicCamera) {
            const k = eased(progress, spec?.ease ?? "smooth");
            const from = spec?.from ?? {}, to = spec?.move === "static" ? from : spec?.to ?? from;
            const [x, y] = from.center ?? [0, 0];
            const [tx, ty] = to.center ?? [x, y];
            camera.position.set(x + (tx - x) * k, y + (ty - y) * k, 20);
            camera.zoom = (from.zoom ?? 1) + ((to.zoom ?? from.zoom ?? 1) - (from.zoom ?? 1)) * k;
            camera.updateProjectionMatrix();
            camera.updateMatrixWorld();
        } else {
            const lateral = Math.max(5, ...scene.objects.map((o) => Math.abs(o.position[0]) + 3));
            const vertical = Math.max(5, ...scene.objects.map((o) => Math.abs(o.position[1]) + 3));
            const fallback: CameraSpec = { move: "static", from: {
                pos: [0, 0, scene.projection === "layered" ? 12 : 2.8 * Math.max(lateral / aspect, vertical)],
                target: [0, 0, 0], fov: 45,
            } };
            applyPose(camera, poseAt(spec as CameraSpec | undefined, fallback, progress));
        }
        set({ camera });
    }, [camera, scene, progress, aspect, set]);
    return null;
}

/** The studio of a scene of registered models: see `scene-3d-stage.js`. */
function Stage({ stage, picture, width, height }: {
    stage: { floor?: number }; picture?: string; width: number; height: number;
}) {
    const { gl, scene, advance } = useThree();
    const [handle] = useState(() => delayRender("Drawing the backdrop"));
    const image = useAssetTexture(picture);
    const lights = useMemo(() => stageLights(stage), [stage]);
    useLayoutEffect(() => dressScene(gl, scene), [gl, scene]);
    const backdrop = useMemo(() => image && pictureTexture(
        image.image, width, height, () => document.createElement("canvas"),
    ), [image, width, height]);
    useEffect(() => {
        if (picture && !backdrop) return;
        advance(0);  // it arrived after the only pass ThreeCanvas makes for a frame
        continueRender(handle);
    }, [picture, backdrop, handle, advance]);
    useEffect(() => () => continueRender(handle), [handle]);
    return <>
        <primitive object={lights} />
        {backdrop && <primitive attach="background" object={backdrop} />}
    </>;
}

function ObjectView({ obj, state, flat, assets, action, person, staged, onModelError, clipAt }: {
    clipAt: (length: number) => number; staged?: boolean; onModelError?: () => void; person?: ReactElement; obj: SceneObject; state: ObjectState; flat: boolean;
    assets: Record<string, string>; action?: { name: string; progress: number };
}) {
    const material = <Material flat={flat} color={state.color} opacity={state.opacity} />;
    let child;
    if (obj.kind === "sprite") {
        child = <SpritePlane file={assets[obj.asset]} size={obj.size}
            anchor={obj.anchor ?? [0.5, 0.5]} opacity={state.opacity} tint={obj.tint}
            order={obj.layer} />;
    } else if (obj.kind === "character") {
        child = <CharacterParts character={obj as unknown as Character}
            action={action?.name} progress={action?.progress ?? 0} assets={assets}
            opacity={state.opacity} order={obj.layer} />;
    } else if (obj.kind === "label") {
        child = <Label obj={obj} opacity={state.opacity} color={state.color} />;
    } else if (obj.kind === "model") {
        // Model normalizes its diagonal to four units; compose size is the final diagonal.
        child = <group scale={obj.size / 4}><Model hash={obj.model} part={0} shadows={staged} onError={onModelError} clipAt={clipAt} /></group>;
    } else if (person) {
        child = person;
    } else if (obj.kind === "figure") {
        child = <group scale={[obj.height * (obj.facing === "left" ? -1 : 1), obj.height, obj.height]}>
            {figurePose(obj.body, obj.palette, obj.face, obj.accessory, state.action?.name, state.action?.seconds)
                .map((part, index) => {
                    const rod = part.to && line(part.from, part.to);
                    return <mesh key={index} position={rod ? rod.center : part.from} quaternion={rod ? rod.rotation : undefined}
                        scale={rod ? undefined : part.size}>
                        {rod ? <cylinderGeometry args={[part.size[0], part.size[0], rod.length, 10]} />
                            : part.kind === "box" ? <boxGeometry /> : <sphereGeometry args={[1, 16, 12]} />}
                        <Material flat={flat} color={part.color} opacity={state.opacity} />
                    </mesh>;
                })}
        </group>;
    } else if (["line", "rod", "arrow"].includes(obj.kind)) {
        const segment = line(obj.from, obj.to);
        child = <>
            <mesh position={segment.center} quaternion={segment.rotation}>
                <cylinderGeometry args={[obj.width / 2, obj.width / 2, segment.length, 10]} />
                {material}
            </mesh>
            {obj.kind === "arrow" && <mesh position={obj.to} quaternion={segment.rotation}>
                <coneGeometry args={[obj.width * 1.5, obj.width * 4, 12]} />
                {material}
            </mesh>}
        </>;
    } else {
        child = <ShapeMesh obj={obj} state={state} flat={flat} />;
    }
    return <group matrix={state.matrix} matrixAutoUpdate={false}>{child}</group>;
}

export function ComposeScene({ scene, width, height, ms, duration, cues, assets = {} }: {
    scene: Scene; width: number; height: number; ms: number; duration: number; cues: Cue[];
    assets?: Record<string, string>;
}) {
    const states = sceneStateAt(scene, ms, cues, duration);
    const flat = scene.projection === "flat";
    const [broken, setBroken] = useState(false);
    const picture = scene.stage?.picture && assets[scene.stage.picture];
    if (broken && picture) {
        return <Img src={staticFile(picture)} style={{ width, height, objectFit: "cover" }} />;
    }
    return <ThreeCanvas width={Math.round(width)} height={Math.round(height)} gl={{ antialias: true }}
        shadows={scene.stage ? "percentage" : false}>
        <color attach="background" args={[scene.background]} />
        <Camera scene={scene} width={width} height={height} progress={Math.max(0, Math.min(1, ms / Math.max(1, duration)))} />
        {scene.stage && <Stage stage={scene.stage} picture={picture} width={width} height={height} />}
        {!scene.stage && (!flat || scene.objects.some((obj) => obj.rig)) && <>
            <ambientLight intensity={1.0} />
            <directionalLight position={[4, 10, 8]} intensity={2.0} />
        </>}
        {scene.ground && <mesh rotation={[-Math.PI / 2, 0, 0]}>
            <planeGeometry args={[120, 120]} />
            <meshStandardMaterial color={scene.ground.color} side={DoubleSide} />
        </mesh>}
        {scene.objects.map((obj) => <ObjectView key={obj.id} obj={obj} state={states.get(obj.id)!}
            flat={flat} assets={assets} action={actionAt(scene.motions, obj.id, ms, cues, duration)}
            clipAt={(length) => clipSecondsAt(scene.motions, obj.id, ms, cues, duration, length)}
            staged={Boolean(scene.stage)} onModelError={picture ? () => setBroken(true) : undefined}
            person={obj.rig && <Person obj={obj} scene={scene} ms={ms} cues={cues} duration={duration}
                opacity={states.get(obj.id)!.opacity} />} />)}
    </ThreeCanvas>;
}
