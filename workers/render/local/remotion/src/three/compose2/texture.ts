// A bundle-local image, verified by its content address before it becomes a texture.
// The renderer reaches no URL: `staticFile` names a file the bundle put in `public`, and a
// digest mismatch fails the render instead of drawing the wrong picture.
import { useEffect, useState } from "react";
import { continueRender, delayRender, staticFile } from "remotion";
import type { Texture } from "three";
import { imageTexture } from "../../shared/scene-3d-stage.js";

const digestOf = async (bytes: ArrayBuffer) => {
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(digest), (x) => x.toString(16).padStart(2, "0")).join("");
};

export function useAssetTexture(file: string | undefined): Texture | null {
    const [texture, setTexture] = useState<Texture | null>(null);
    const [failure, setFailure] = useState<string | null>(null);
    const [handle] = useState(() => delayRender(`asset ${file ?? "-"}`));
    useEffect(() => {
        if (!file) {
            continueRender(handle);
            return;
        }
        let live = true;
        (async () => {
            const response = await fetch(staticFile(file));
            if (!response.ok) throw Error("asset.missing: rebuild the asset bundle");
            const bytes = await response.arrayBuffer();
            const expected = file.split("/").pop()!.split(".")[0];
            if ((await digestOf(bytes)) !== expected) {
                throw Error("asset.integrity: restore the registered bytes");
            }
            const bitmap = await createImageBitmap(new Blob([bytes]), { premultiplyAlpha: "none" });
            if (!live) return;
            setTexture(imageTexture(bitmap));
            continueRender(handle);
        })().catch((error) => {
            if (live) setFailure(String(error));
        });
        return () => {
            live = false;
            continueRender(handle);  // a scene may be replaced by its picture before this arrives
        };
    }, [file, handle]);
    if (failure) throw Error(failure);
    return texture;
}
