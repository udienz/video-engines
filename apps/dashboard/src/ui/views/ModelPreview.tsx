import { useEffect, useRef, useState } from "react";
import {
  Box3, Color, DirectionalLight, Group, HemisphereLight, LinearFilter,
  LinearMipmapLinearFilter, LoadingManager, Mesh, PerspectiveCamera, Scene, Texture,
  Vector3, WebGLRenderer,
} from "three";
import { translate } from "../i18n";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

type Status = "loading" | "ready" | "failed";

export default function ModelPreview({ url, digest, label }: {
  url: string;
  digest: string;
  label: string;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const draw = useRef<(angle: number) => void>(() => {});
  const position = useRef(35);
  const [angle, setAngle] = useState(35);
  const [attempt, retry] = useState(0);
  const [status, setStatus] = useState<Status>("loading");

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    const controller = new AbortController();
    let renderer: WebGLRenderer | undefined;
    let model: Group | undefined;
    const textures = new Set<Texture>();
    const release = () => {
      model?.traverse(object => {
        if (!(object instanceof Mesh)) return;
        object.geometry.dispose();
        const materials = Array.isArray(object.material) ? object.material : [object.material];
        for (const material of materials) {
          for (const value of Object.values(material)) {
            if (value instanceof Texture) textures.add(value);
          }
          material.dispose();
        }
      });
      for (const texture of textures) {
        texture.dispose();
        if (texture.image instanceof ImageBitmap) texture.image.close();
      }
      textures.clear();
    };
    async function load(canvasElement: HTMLCanvasElement) {
      const response = await fetch(url, {
        signal: controller.signal, credentials: "same-origin", redirect: "error",
      });
      if (!response.ok) throw Error("Model unavailable");
      const data = await response.arrayBuffer();
      if (data.byteLength > 8 * 1024 * 1024) throw Error("Asset exceeds preview limit");
      const checksum = await crypto.subtle.digest("SHA-256", data);
      if (Array.from(new Uint8Array(checksum), byte => byte.toString(16).padStart(2, "0")).join("") !== digest)
        throw Error("Asset checksum changed");

      const manager = new LoadingManager();
      manager.setURLModifier(() => { throw Error("External model resource denied"); });
      const loader = new GLTFLoader(manager);
      // Decode only validated embedded bytes, including textures, with the existing CSP.
      loader.register(parser => {
        const inline = parser.json.buffers?.[0]?.uri as string | undefined;
        const prefix = "data:application/octet-stream;base64,";
        const bytes = inline?.startsWith(prefix)
          ? Uint8Array.from(atob(inline.slice(prefix.length)), c => c.charCodeAt(0))
          : undefined;
        return {
          name: "StudioEmbeddedResources",
          loadBufferView(index) {
            if (!bytes) return null;
            const view = parser.json.bufferViews[index];
            const first = view.byteOffset ?? 0;
            return Promise.resolve(bytes.slice(first, first + view.byteLength).buffer);
          },
          async loadTexture(index) {
            const texture = parser.json.textures[index];
            const image = parser.json.images[texture.source];
            if (image.uri || image.mimeType !== "image/png") throw Error("Unsupported model texture");
            const embedded = await parser.getDependency("bufferView", image.bufferView);
            const bitmap = await createImageBitmap(new Blob([embedded], { type: "image/png" }), {
              premultiplyAlpha: "none", colorSpaceConversion: "none",
            });
            const loaded = new Texture(bitmap);
            loaded.flipY = false;
            loaded.magFilter = LinearFilter;
            loaded.minFilter = LinearMipmapLinearFilter;
            loaded.needsUpdate = true;
            textures.add(loaded);
            return loaded;
          },
        };
      });
      model = (await loader.parseAsync(data, "")).scene;
      if (controller.signal.aborted) { release(); return; }
      const bounds = new Box3().setFromObject(model);
      const span = bounds.getSize(new Vector3()).length();
      if (!Number.isFinite(span) || !span) throw Error("Model has no visible mesh");
      model.position.sub(bounds.getCenter(new Vector3()));
      const normalized = new Group();
      normalized.add(model);
      normalized.scale.setScalar(3 / span);
      const scene = new Scene();
      scene.background = new Color("#121c2c");
      const light = new DirectionalLight("#fff1da", 2.2);
      light.position.set(-6, 8, 6);
      scene.add(normalized, light, new HemisphereLight("#dcebff", "#3a3328", 1.35));
      const camera = new PerspectiveCamera(32, 3 / 2, .1, 40);
      renderer = new WebGLRenderer({ canvas: canvasElement, antialias: true });
      renderer.setSize(480, 320, false);
      draw.current = (angle: number) => {
        const radians = angle * Math.PI / 180;
        camera.position.set(4.2 * Math.sin(radians), 2.25, 4.2 * Math.cos(radians));
        camera.lookAt(0, 0, 0);
        renderer?.render(scene, camera);
      };
      draw.current(position.current);
      setStatus("ready");
    }
    void load(element).catch(() => {
      release();
      if (!controller.signal.aborted) setStatus("failed");
    });
    return () => {
      controller.abort();
      draw.current = () => {};
      release();
      renderer?.dispose();
    };
  }, [url, digest, attempt]);

  return (
    <div className="scene-model-preview">
      <canvas ref={canvas} role="img" aria-label={translate("Pratinjau {label}", { label })} width={480} height={320}
        hidden={status !== "ready"} />
      {status === "loading" && <p role="status">{translate("Memuat model…")}</p>}
      {status === "failed" && (
        <div role="alert">
          <p>{translate("Model belum dapat ditampilkan. Periksa WebGL atau pilih model lain.")}</p>
          <button type="button" onClick={() => { setStatus("loading"); retry(attempt + 1); }}>
            {translate("Coba muat lagi")}
          </button>
        </div>
      )}
      {status === "ready" && (
        <label>{translate("Sudut pandang")}
          <input type="range" min={0} max={359} value={angle} onChange={event => {
            position.current = event.target.valueAsNumber;
            setAngle(position.current);
            draw.current(position.current);
          }} />
        </label>
      )}
    </div>
  );
}
