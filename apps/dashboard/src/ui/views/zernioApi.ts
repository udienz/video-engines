/** Owner-side Zernio endpoints used by the Studio connect flow. */
import { csrf } from "../../api/client";

export type ZernioCredentialState = {
  configured: boolean;
  updated_at?: string | null;
};

export type ZernioCost = {
  verified?: boolean;
  requires_owner_verification?: boolean;
  payment_required?: boolean;
  action?: string | null;
};

export type ZernioBinding = {
  destination_id: string;
  brand_id?: string | null;
  profile_id: string;
  account_id: string;
  connection_id?: string | null;
};

export type ZernioStatus = {
  key?: { configured?: boolean; updated_at?: string | null };
  bindings?: ZernioBinding[];
  send_enabled?: boolean;
  native_enabled?: boolean;
  connection_cost?: ZernioCost;
  delivery_controls?: Record<string, unknown>;
};

export type ZernioProfile = {
  id: string;
  name: string;
  timezone?: string | null;
  accounts?: string[];
};

export type ZernioAccount = {
  id: string;
  profile_id: string;
  platform?: string;
  username?: string | null;
  display_name?: string | null;
  status?: string | null;
  connection_valid?: boolean;
  send_ready?: boolean;
  needs_reconnection?: boolean;
  problems?: string[];
  limit_error?: string | null;
  next_check_at?: string | null;
};

export type ZernioCheck = {
  key_configured?: boolean;
  connection_valid?: boolean;
  send_ready?: boolean;
  problems?: string[];
  profiles?: ZernioProfile[];
  accounts?: ZernioAccount[];
  selection_required?: boolean;
  selection?: {
    profiles?: { id: string; name: string; timezone?: string | null }[];
    accounts?: {
      id: string;
      profile_id: string;
      username?: string | null;
      display_name?: string | null;
      connection_valid?: boolean;
      send_ready?: boolean;
    }[];
    action?: string | null;
  };
  binding?: ZernioBinding | null;
  binding_valid?: boolean;
  binding_problems?: string[];
  connection_cost?: ZernioCost;
  prepared_at?: string | null;
};

export type ZernioOAuthResult = {
  status?: string;
  code?: string | null;
  message?: string | null;
  http_status?: number | null;
  destination_id?: string | null;
  profile_id?: string | null;
  connection_id?: string | null;
  action?: string | null;
  connection_valid?: boolean;
  send_ready?: boolean;
  usable?: boolean;
  problems?: string[];
  auth_url?: string | null;
  binding_changed?: boolean;
  send_enabled?: boolean;
  replayed?: boolean;
  studio_url?: string | null;
  connection_cost?: ZernioCost;
  [key: string]: unknown;
};

export class ZernioApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
    this.name = "ZernioApiError";
  }
}

type Reply = { error?: { code?: string; message?: string }; detail?: string; code?: string; message?: string };

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") headers["X-CSRF-Token"] = csrf();
  const response = await fetch(`/api/v1${path}`, {
    method,
    credentials: "same-origin",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!response.ok) {
    const reply = (data ?? {}) as Reply;
    const code = reply.error?.code ?? reply.code ?? `http_${response.status}`;
    const message =
      reply.error?.message ?? reply.detail ?? reply.message ?? response.statusText ?? "Request failed";
    throw new ZernioApiError(response.status, code, message);
  }
  return data as T;
}

function query(params: Record<string, string | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) search.set(key, value);
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const getZernioCredential = () => request<ZernioCredentialState>("GET", "/owner/zernio/credential");

export const putZernioCredential = (value: string) =>
  request<void>("PUT", "/owner/zernio/credential", { value });

export const deleteZernioCredential = () => request<void>("DELETE", "/owner/zernio/credential");

export const getZernioStatus = (destinationId?: string) =>
  request<ZernioStatus>("GET", `/owner/zernio/status${query({ destination_id: destinationId })}`);

export const checkZernioProfiles = (destinationId?: string) =>
  request<ZernioCheck>("GET", `/owner/zernio/profiles/check${query({ destination_id: destinationId })}`);

export const createZernioProfile = (name: string) =>
  request<ZernioProfile>("POST", "/owner/zernio/profiles", { name });

export const saveZernioBinding = (destinationId: string, profileId: string, accountId: string) =>
  request<Record<string, unknown>>(
    "POST",
    `/owner/zernio/destinations/${encodeURIComponent(destinationId)}/binding`,
    { profile_id: profileId, account_id: accountId },
  );

export const startZernioConnect = (destinationId: string, action: "connect" | "reconnect", profileId?: string) =>
  request<ZernioOAuthResult>(
    "POST",
    `/owner/zernio/destinations/${encodeURIComponent(destinationId)}/connect`,
    { action, profile_id: profileId },
  );

export const getZernioOAuthStatus = (destinationId?: string) =>
  request<ZernioOAuthResult>("GET", `/owner/zernio/oauth/status${query({ destination_id: destinationId })}`);

export const recheckZernioOAuth = (destinationId?: string) =>
  request<ZernioOAuthResult>(
    "POST",
    "/owner/zernio/oauth/recheck",
    destinationId ? { destination_id: destinationId } : {},
  );
