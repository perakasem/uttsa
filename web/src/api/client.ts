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

export interface ApplicationForm {
  name_en: string;
  preferred_name: string;
  university: string;
  program: string;
  year: number;
  name_th?: string | null;
  phone?: string | null;
  heard_about?: string | null;
  consent_version: string;
  marketing_opt_in: boolean;
}

export interface ApplicationStatus {
  status: "pending" | "approved" | "rejected";
  submitted_at: string;
  decided_at: string | null;
  reason: string | null;
}

export interface PriorRejection {
  decided_at: string;
  reason: string | null;
}

export interface ApplicationView {
  id: string;
  user_id: string;
  name_en: string;
  name_th: string | null;
  preferred_name: string | null;
  email: string;
  phone: string | null;
  university: string | null;
  program: string | null;
  year: number | null;
  heard_about: string | null;
  status: "pending" | "approved" | "rejected";
  submitted_at: string;
  decided_at: string | null;
  review_note: string | null;
  consent_version: string;
  marketing_opt_in: boolean;
  prior_rejection: PriorRejection | null;
}

export interface MembershipBlock {
  membership_id: string;
  status: "active" | "expired" | "suspended";
  join_date: string;
  term_expiry: string;
  days_until_expiry: number;
  points_balance: number;
  renewal_available: boolean;
  directory_opt_in: boolean;
}

export interface Profile {
  id: string;
  email: string;
  name_en: string;
  name_th: string | null;
  preferred_name: string | null;
  phone: string | null;
  university: string | null;
  program: string | null;
  year: number | null;
  photo_ref: string | null;
  locale: string;
  membership: MembershipBlock | null;
}

export interface Card {
  token: string;
  expires_at: string;
  membership_id: string;
  ttl_seconds: number;
}

export interface PointsEntry {
  id: string;
  type: string;
  amount: number;
  reason: string;
  balance_after: number;
  created_at: string;
  event_id: string | null;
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
    let detail: string;
    try {
      const body: unknown = await response.json();
      detail =
        typeof body === "object" && body !== null && "detail" in body
          ? String((body as { detail: unknown }).detail)
          : "";
    } catch {
      detail = "";
    }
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

  // Applications (F-APP)
  submitApplication: (body: ApplicationForm, idempotencyKey: string) =>
    request<ApplicationStatus>("/applications", {
      method: "POST",
      body: JSON.stringify(body),
      idempotencyKey,
    }),
  myApplication: () => request<ApplicationStatus>("/applications/me"),

  // Review queue (F-APP-04)
  reviewQueue: (status?: string, order: "asc" | "desc" = "asc") => {
    const query = new URLSearchParams({ order });
    if (status) query.set("status", status);
    return request<ApplicationView[]>(`/exec/applications?${query}`);
  },
  approve: (id: string, idempotencyKey: string) =>
    request<{ membership_id: string }>(`/exec/applications/${id}/approve`, {
      method: "POST",
      idempotencyKey,
    }),
  approveBatch: (ids: string[], idempotencyKey: string) =>
    request<{ results: { application_id: string; ok: boolean; error: string | null }[] }>(
      "/exec/applications/approve",
      { method: "POST", body: JSON.stringify({ application_ids: ids }), idempotencyKey },
    ),
  reject: (id: string, reason: string, idempotencyKey: string) =>
    request<unknown>(`/exec/applications/${id}/reject`, {
      method: "POST",
      body: JSON.stringify({ reason }),
      idempotencyKey,
    }),

  // Member portal (F-MEM)
  profile: () => request<Profile>("/me/profile"),
  updateProfile: (changes: Partial<Profile>, idempotencyKey: string) =>
    request<Profile>("/me/profile", {
      method: "PATCH",
      body: JSON.stringify(changes),
      idempotencyKey,
    }),
  card: () => request<Card>("/me/card"),
  points: () => request<{ balance: number; entries: PointsEntry[] }>("/me/points"),
  renew: (idempotencyKey: string) =>
    request<MembershipBlock>("/me/membership/renew", { method: "POST", idempotencyKey }),
};

/** The consent version the form was built against, stamped into every submission. */
export const CONSENT_VERSION: string = import.meta.env.VITE_CONSENT_VERSION ?? "2026-08-01";
export const PRIVACY_NOTICE_URL: string =
  import.meta.env.VITE_PRIVACY_NOTICE_URL ?? "/privacy";
