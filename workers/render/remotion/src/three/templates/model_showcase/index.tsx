import React, {useEffect, useState} from "react";
import {cancelRender, continueRender, delayRender, staticFile, useCurrentFrame, useVideoConfig} from "remotion";
import {AnimationMixer, Box3, Group, LoadingManager, Mesh, MeshStandardMaterial, Vector3} from "three";
import {useThree} from "@react-three/fiber";
import {castShadows} from "../../../shared/scene-3d-stage.js";
import {GLTFLoader} from "three/examples/jsm/loaders/GLTFLoader.js";

// Only a bundle-local content address reaches fetch. No URL from the model may leave the browser.
export const parseVerified = async (hash: string) => {
  if (!/^[a-f0-9]{64}$/.test(hash)) throw Error("model.missing: select a verified asset");
  const response = await fetch(staticFile(`models/${hash}.glb`));
  if (!response.ok) throw Error("model.missing: rebuild the asset bundle");
  const bytes = await response.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  if (Array.from(new Uint8Array(digest), x => x.toString(16).padStart(2, "0")).join("") !== hash)
    throw Error("model.integrity: restore the registered bytes");
  const manager = new LoadingManager();
  manager.setURLModifier(url => {
    if (url.startsWith("blob:") || url.startsWith("data:application/octet-stream;base64,")) return url;
    throw Error("model.external: embed all resources");
  });
  return new GLTFLoader(manager).parseAsync(bytes, "");
};

const load = async (hash: string, part: number) => {
  const {scene, animations} = await parseVerified(hash);
  const box = new Box3().setFromObject(scene);
  const span = box.getSize(new Vector3()).length();
  if (!Number.isFinite(span) || !span) throw Error("model.empty: select a visible mesh");
  scene.position.sub(box.getCenter(new Vector3()));
  let index = 0;
  scene.traverse(child => {
    if (!(child instanceof Mesh)) return;
    if (!child.geometry.attributes.normal) child.geometry.computeVertexNormals();
    if (++index === part) child.material = new MeshStandardMaterial({color: "#ffb627", roughness: .6});
  });
  if (part > index) throw Error("model.part: select an existing mesh or disable highlighting");
  const group = new Group();
  group.add(scene);
  group.scale.setScalar(4 / span);
  // A model may move its own parts (BoneDry). Its clips loop, unless the scene says when they play.
  const mixer = animations.length ? new AnimationMixer(scene) : null;
  for (const clip of animations) mixer?.clipAction(clip).play();
  const length = Math.max(0, ...animations.map(clip => clip.duration)) || 1;
  return {group, length, pose: (seconds: number) => {mixer?.setTime(seconds % length);}};
};

/**
 * `onError` lets a scene with a picture of its own show that instead of failing the video.
 * `clipAt` gives the seconds into the clip for a clip of the given length.
 */
export const Model: React.FC<{
  hash: string; part: number; shadows?: boolean; onError?: () => void; clipAt?: (length: number) => number;
}> = ({hash, part, shadows, onError, clipAt}) => {
  const [model, setModel] = useState<Awaited<ReturnType<typeof load>>>();
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const [handle] = useState(() => delayRender("Loading verified model"));
  const advance = useThree(state => state.advance);
  useEffect(() => {
    if (!model) return;
    // ThreeCanvas draws once per frame, so a model that arrives after that needs one more pass.
    advance(0);
    continueRender(handle);
  }, [model, handle, advance]);
  useEffect(() => {
    let active = true;
    load(hash, part).then(loaded => {
      if (!active) return;
      if (shadows) castShadows(loaded.group);
      setModel(loaded);
    }).catch(error => {
      if (!active) return;
      if (!onError) return cancelRender(error);
      onError();
      continueRender(handle);
    });
    return () => {active = false;};
  }, [hash, part]);
  model?.pose(clipAt ? clipAt(model.length) : frame / fps);
  return model ? <primitive object={model.group}/> : null;
};
