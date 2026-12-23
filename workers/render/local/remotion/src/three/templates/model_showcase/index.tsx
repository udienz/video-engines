import React, {useEffect, useState} from "react";
import {cancelRender, continueRender, delayRender, staticFile} from "remotion";
import {Box3, Group, LoadingManager, Mesh, MeshStandardMaterial, Vector3} from "three";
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
  const {scene} = await parseVerified(hash);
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
  return group;
};

export const Model: React.FC<{hash: string; part: number}> = ({hash, part}) => {
  const [model, setModel] = useState<Group>();
  const [handle] = useState(() => delayRender("Loading verified model"));
  useEffect(() => { if (model) continueRender(handle); }, [model, handle]);
  useEffect(() => {
    let active = true;
    load(hash, part).then(group => {
      if (active) setModel(group);
    }).catch(error => {if (active) cancelRender(error);});
    return () => {active = false;};
  }, [hash, part]);
  return model ? <primitive object={model}/> : null;
};
