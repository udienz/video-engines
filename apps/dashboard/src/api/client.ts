import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];

/** Fired when the API says the owner session is gone. */
export const SIGNED_OUT = "ve:signed-out";

// The API owns the session cookie. Browser code never receives an access token; it only holds
// the CSRF token, which the API requires on writes.
let csrfToken = "";

export const api = createClient<paths>({
  baseUrl: `${window.location.origin}/api`,
  credentials: "same-origin",
  fetch: (request) => globalThis.fetch(request),
});

api.use({
  onRequest({ request }) {
    if (request.method !== "GET") request.headers.set("X-CSRF-Token", csrfToken);
    return request;
  },
});

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

type Reply<T> = { data?: T; error?: unknown; response: Response };

/** The data of a successful reply, or an ApiError carrying the stable code. */
export async function unwrap<T>(pending: Promise<Reply<T>>): Promise<T> {
  const { data, error, response } = await pending;
  if (response.ok) return data as T;
  if (response.status === 401) window.dispatchEvent(new Event(SIGNED_OUT));
  const body = (error as { error?: { code?: string; message?: string } } | undefined)?.error;
  // The edge answers a 429 with its own page, not with the API's error shape.
  if (response.status === 429 && !body?.code) {
    throw new ApiError(429, "http.rate_limited", "Too many requests in a short time; try again shortly.");
  }
  throw new ApiError(
    response.status,
    body?.code ?? "http.error",
    body?.message ?? `The API answered ${response.status}`,
  );
}

export async function openSession(): Promise<Schemas["OwnerSession"]> {
  const session = await unwrap(api.GET("/v1/owner/session"));
  csrfToken = session.csrf_token;
  return session;
}

/** The CSRF token, for the few writes that send raw bytes instead of JSON. */
export const csrf = () => csrfToken;

export const contentUrl = (artifactId: string) => `/api/v1/owner/artifacts/${artifactId}/content`;
