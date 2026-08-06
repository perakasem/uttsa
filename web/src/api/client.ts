/**
 * The only way the browser reaches data: FastAPI, with the Supabase access token attached.
 *
 * Mutating calls carry an Idempotency-Key (NFR-REL-01). The key belongs to the *operation*,
 * not to the HTTP attempt: the caller mints one and reuses it across retries, which is what
 * makes retrying a request that may already have succeeded safe. Generating a fresh key per
 * attempt would defeat the entire mechanism, so there is no default.
 */
import { supabase } from "../auth/client";

const baseUrl: string = import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";

export interface Me {
  id: string;
  email: string;
  name_en: string;
  photo_ref: string | null;
  role: string;
  roles: string[];
  application_status: "pending" | "approved" | "rejected" | null;
  member_status: "active" | "expired" | "suspended" | null;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Mint one per user-initiated operation, then reuse it for every retry of that operation. */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

interface RequestOptions extends RequestInit {
  /** Required for every mutating call — see the module docstring. */
  idempotencyKey?: string;
}

async function request<T>(path: string, init: RequestOptions = {}): Promise<T> {
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;

  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body) headers.set("Content-Type", "application/json");
  if (init.method && init.method !== "GET") {
    if (!init.idempotencyKey) {
      throw new Error(`${init.method} ${path} needs an idempotency key from its caller`);
    }
    headers.set("Idempotency-Key", init.idempotencyKey);
  }

  const response = await fetch(`${baseUrl}${path}`, { ...init, headers });
  if (!response.ok) {
    const detail = await response.text();
    throw new ApiError(response.status, detail || response.statusText);
  }
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

export const api = {
  me: () => request<Me>("/me"),
  claimInvite: (token: string, idempotencyKey: string) =>
    request<{ granted_role: string; roles: string[] }>("/invites/claim", {
      method: "POST",
      body: JSON.stringify({ token }),
      idempotencyKey,
    }),
};
