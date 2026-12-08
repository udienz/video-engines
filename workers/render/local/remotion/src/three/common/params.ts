export type ParamSpec =
  | { type: "integer" | "number"; min: number; max: number; default: number }
  | { type: "string"; enum: string[]; default: string };
export type Manifest = {
  id: string; version: number; title: string; keywords: string[]; kinds: string[];
  min_ms: number; max_ms: number; priority?: number; cost_class: string; concurrency: number; deterministic: boolean;
  params: Record<string, ParamSpec>;
  camera: { move: "orbit" | "dolly" | "fly" | "static"; from?: Record<string, any>; to?: Record<string, any>; ease?: "linear" | "smooth" };
};

/** Fill defaults and refuse unknown or out-of-range parameters (throws; the caller stops the render with cancelRender). */
export const resolveParams = (manifest: Manifest, given: Record<string, unknown> = {}): Record<string, any> => {
  const out: Record<string, any> = {};
  for (const key of Object.keys(given)) {
    if (!(key in manifest.params)) throw new Error(`${manifest.id}@${manifest.version}: unknown parameter "${key}"`);
  }
  for (const [key, spec] of Object.entries(manifest.params)) {
    const v = key in given ? given[key] : spec.default;
    if (spec.type === "string") {
      if (typeof v !== "string" || !spec.enum.includes(v)) throw new Error(`${manifest.id}@${manifest.version}: "${key}" must be one of ${spec.enum.join(", ")}`);
    } else {
      if (typeof v !== "number" || !Number.isFinite(v) || v < spec.min || v > spec.max || (spec.type === "integer" && !Number.isInteger(v))) {
        throw new Error(`${manifest.id}@${manifest.version}: "${key}" must be ${spec.type === "integer" ? "an integer" : "a number"} from ${spec.min} to ${spec.max}`);
      }
    }
    out[key] = v;
  }
  return out;
};
