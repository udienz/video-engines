import React, { useEffect, useMemo, useState } from "react";
import { cancelRender, continueRender, delayRender } from "remotion";
import { prepareRig, rigInstance, rigStateAt } from "../../shared/scene-3d-rig.js";
import { parseVerified } from "../templates/model_showcase";
import type { Cue, Scene, SceneObject } from "./state";

type Rig = ReturnType<typeof prepareRig>;

/** A figure drawn with the registered model its scene names, posed for this frame. */
export const Person: React.FC<{
    obj: SceneObject; scene: Scene; ms: number; cues: Cue[]; duration: number; opacity: number;
}> = ({ obj, scene, ms, cues, duration, opacity }) => {
    const [rig, setRig] = useState<Rig>();
    const [handle] = useState(() => delayRender("Loading verified person"));
    useEffect(() => { if (rig) continueRender(handle); }, [rig, handle]);
    useEffect(() => {
        let active = true;
        parseVerified(obj.rig)
            .then((gltf) => { if (active) setRig(prepareRig(gltf)); })
            .catch((error) => { if (active) cancelRender(error); });
        return () => { active = false; };
    }, [obj.rig]);
    const person = useMemo(() => rig && rigInstance(rig, obj), [rig, obj]);
    if (!person) return null;
    person.pose(rigStateAt(scene, obj.id, ms, cues, duration, person.lengths), opacity);
    return <primitive object={person.group} />;
};
