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

/**
 * A money amount, always with its currency (F-MNY-04, PRD §6.2).
 *
 * There is no bare-number money type in this file and there must not be one. Every amount
 * the API returns arrives labelled, and every amount rendered is rendered with its label —
 * a figure without one is a bug, because CAD and THB are never comparable and a reader who
 * has to guess will guess wrong.
 */
export interface Money {
  minor: number;
  currency: Currency;
}

export type Currency = "CAD" | "THB";
export type EventStatus = "draft" | "published" | "closed" | "cancelled";
export type Visibility = "exec_only" | "members_only" | "public";

export interface Tier {
  id: string;
  name: string;
  quantity: number | null;
  sort_order: number;
  /** Currencies this tier deliberately does not accept — distinct from "no price yet". */
  excluded_currencies: Currency[];
  prices: Money[];
}

export interface EventSummary {
  id: string;
  title_en: string;
  title_th: string | null;
  starts_at: string;
  ends_at: string;
  venue: string | null;
  capacity: number;
  seats_taken: number;
  seats_remaining: number;
  waitlist_enabled: boolean;
  accepted_currencies: Currency[];
  visibility: Visibility;
  status: EventStatus;
}

export interface EventDetail extends EventSummary {
  description_en: string | null;
  description_th: string | null;
  points_earn: number;
  allow_unlinked_guests: boolean;
  max_guests_per_order: number;
  waitlist_claim_hours: number;
  published_at: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  tiers: Tier[];
  /** Empty means publishable. Every entry names the cell to fix (F-EVT-03, F-EVT-11). */
  publish_blockers: string[];
}

export interface DiscountCodeView {
  code_id: string;
  code: string;
  type: "percent" | "flat";
  active: boolean;
  percent_value: number | null;
  /** One entry per currency a `flat` code defines. Empty for `percent`. */
  amounts: Money[];
  usage_limit: number;
  per_member_limit: number;
  used_count: number;
  valid_from: string;
  valid_to: string;
  applicable_event_ids: string[];
  created_at: string;
}

export interface WaitlistEntryView {
  id: string;
  event_id: string;
  event_title: string;
  starts_at: string;
  position: number;
  status: "waiting" | "offered" | "claimed" | "expired" | "released";
  created_at: string;
  notified_at: string | null;
  claim_expires_at: string | null;
  /** How many are ahead in the queue — `position` is a gapped ticket number, not a place. */
  ahead_of_you: number | null;
}

export interface PointValueView {
  currency: Currency;
  minor_per_point: number;
  updated_at: string;
  updated_by: string | null;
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
/** The three holder kinds (F-GST). Bearer collects nothing and is the preferred default. */
export type HolderKind = "linked" | "unlinked" | "bearer";

export type OrderStatus =
  | "awaiting_payment"
  | "pending_verification"
  | "payment_confirmed"
  | "issued"
  | "checked_in"
  | "cancelled"
  | "voided"
  | "expired"
  | "rejected";

/**
 * One guest as the buyer typed them.
 *
 * **Both fields omitted is a bearer ticket** — a pass the buyer hands over at the door,
 * which collects no third-party data at all (F-PRV-05). An email requires a name, because
 * the name is all the door scanner has to show for an unlinked guest.
 */
export interface HolderInput {
  email?: string | null;
  name?: string | null;
}

export interface QuoteRequest {
  tier_id: string;
  currency: Currency;
  guests: HolderInput[];
  discount_code?: string | null;
  points?: number;
}

export interface OrderRequest extends QuoteRequest {
  /** F-PRV-05(a). Required once any guest resolves `unlinked`. */
  permission_affirmed?: boolean;
  waitlist_entry_id?: string | null;
}

export interface ResolvedHolder {
  kind: HolderKind;
  label: string;
  email: string | null;
  /** F-GST-04: only a linked holder earns anything, and the buyer sees this before paying. */
  earns_points: boolean;
}

/** What an order would cost. Every figure is computed by the server (NFR-SEC-03). */
export interface Quote {
  gross: Money;
  discount: Money;
  amount_due: Money;
  points_applied: number;
  points_cap: Money | null;
  discount_code: string | null;
  ticket_count: number;
  holders: ResolvedHolder[];
  urgent: boolean;
  warnings: string[];
  permission_required: boolean;
}

export interface OrderTicket {
  id: string;
  kind: HolderKind;
  holder_name: string | null;
  holder_email: string | null;
  status: "pending" | "issued" | "checked_in" | "voided";
}

export interface Order {
  id: string;
  event_id: string;
  event_title: string;
  starts_at: string;
  reference_code: string;
  currency: Currency;
  ticket_count: number;
  gross: Money;
  discount: Money;
  amount_due: Money;
  points_applied: number;
  status: OrderStatus;
  urgent: boolean;
  hold_expires_at: string | null;
  created_at: string;
  tickets: OrderTicket[];
  /** The instructions for this order's currency and no other (F-PAY-04). */
  payment_instructions: string | null;
}

/**
 * Where the browser PUTs one proof file, and the key it hands back afterwards.
 *
 * The bytes never pass through FastAPI: the upload goes straight to private storage against
 * this URL, and `submitProof` then names the key. `object_key` is minted server-side and is
 * the only thing the API will accept — a key the client invented is refused.
 */
export interface ProofUploadTarget {
  object_key: string;
  upload_url: string;
  expires_in: number;
}

/** Who a seat is for. `name` and `email` are null for a bearer ticket. */
export interface QueueHolder {
  ticket_id: string;
  name: string | null;
  email: string | null;
  linked: boolean;
}

/** One row of the finance verification queue (F-PAY-06). */
export interface VerificationEntry {
  order_id: string;
  reference_code: string;
  buyer_name: string;
  buyer_email: string;
  event_id: string;
  event_title: string;
  starts_at: string;
  amount_due: Money;
  ticket_count: number;
  points_applied: number;
  submitted_at: string | null;
  waiting_hours: number;
  urgent: boolean;
  has_proof: boolean;
  holders: QueueHolder[];
}

/** A signed URL and how long it lives. Never the object key — that is the server's. */
export interface ProofUrl {
  url: string;
  expires_in: number;
}

export interface Decision {
  order_id: string;
  status: string;
  reference_code: string;
  tickets_issued: number;
  seats_released: number;
}

export interface BatchResult {
  order_id: string;
  ok: boolean;
  error: string | null;
}

export interface BatchConfirmResponse {
  results: BatchResult[];
}

export interface QueueFilters {
  event_id?: string;
  currency?: Currency;
  urgent?: boolean;
  min_age_hours?: number;
}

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

  // Events, member-facing (F-EVT-09). An `exec_only` event simply is not here.
  events: () => request<EventSummary[]>("/events"),
  event: (id: string) => request<EventDetail>(`/events/${id}`),

  // Events, exec (F-EVT-01..11)
  execEvents: (status?: EventStatus) =>
    request<EventSummary[]>(`/exec/events${status ? `?status=${status}` : ""}`),
  createEvent: (body: Record<string, unknown>, idempotencyKey: string) =>
    request<EventDetail>("/exec/events", {
      method: "POST",
      body: JSON.stringify(body),
      idempotencyKey,
    }),
  updateEvent: (id: string, changes: Record<string, unknown>, idempotencyKey: string) =>
    request<EventDetail>(`/exec/events/${id}`, {
      method: "PATCH",
      body: JSON.stringify(changes),
      idempotencyKey,
    }),
  publishEvent: (id: string, idempotencyKey: string) =>
    request<{ status: EventStatus }>(`/exec/events/${id}/publish`, {
      method: "POST",
      idempotencyKey,
    }),
  cancelEvent: (id: string, reason: string | null, idempotencyKey: string) =>
    request<{ tickets_voided: number; holders_notified: number }>(
      `/exec/events/${id}/cancel`,
      { method: "POST", body: JSON.stringify({ reason }), idempotencyKey },
    ),
  createTier: (eventId: string, body: Record<string, unknown>, idempotencyKey: string) =>
    request<EventDetail>(`/exec/events/${eventId}/tiers`, {
      method: "POST",
      body: JSON.stringify(body),
      idempotencyKey,
    }),
  updateTier: (tierId: string, changes: Record<string, unknown>, idempotencyKey: string) =>
    request<EventDetail>(`/exec/tiers/${tierId}`, {
      method: "PATCH",
      body: JSON.stringify(changes),
      idempotencyKey,
    }),
  deleteTier: (tierId: string, idempotencyKey: string) =>
    request<EventDetail>(`/exec/tiers/${tierId}`, { method: "DELETE", idempotencyKey }),

  // One cell of the price matrix. Deliberately one currency per call: every cell is
  // hand-entered (§6.2), and a call taking several invites deriving one from another.
  setTierPrice: (tierId: string, currency: Currency, minor: number, idempotencyKey: string) =>
    request<EventDetail>(`/exec/tiers/${tierId}/prices/${currency}`, {
      method: "PUT",
      body: JSON.stringify({ amount_minor: minor }),
      idempotencyKey,
    }),
  clearTierPrice: (tierId: string, currency: Currency, idempotencyKey: string) =>
    request<EventDetail>(`/exec/tiers/${tierId}/prices/${currency}`, {
      method: "DELETE",
      idempotencyKey,
    }),

  // Discount codes (F-DSC)
  discountCodes: () => request<DiscountCodeView[]>("/exec/discount-codes"),
  createDiscountCode: (body: Record<string, unknown>, idempotencyKey: string) =>
    request<DiscountCodeView>("/exec/discount-codes", {
      method: "POST",
      body: JSON.stringify(body),
      idempotencyKey,
    }),
  deactivateDiscountCode: (codeId: string, idempotencyKey: string) =>
    request<DiscountCodeView>(`/exec/discount-codes/${codeId}/deactivate`, {
      method: "POST",
      idempotencyKey,
    }),

  // Waitlist (F-EVT-05). Joining a queue is not a purchase, so it carries no currency —
  // the buyer picks that at checkout, and a choice made days earlier would be a quote that
  // went stale before it was used.
  joinWaitlist: (eventId: string, idempotencyKey: string) =>
    request<WaitlistEntryView>(`/events/${eventId}/waitlist`, {
      method: "POST",
      idempotencyKey,
    }),
  leaveWaitlist: (eventId: string, idempotencyKey: string) =>
    request<void>(`/events/${eventId}/waitlist`, { method: "DELETE", idempotencyKey }),
  myWaitlist: () => request<WaitlistEntryView[]>("/me/waitlist"),

  // Points economy (F-PTS-08). Admin only; the event editor reads it to explain F-EVT-11.
  pointValues: () => request<PointValueView[]>("/admin/points-config"),

  // Checkout (F-PAY, F-GST). The quote is read-only and the server owns every figure in
  // it — nothing below sends an amount, because no request model has anywhere to put one.
  quote: (eventId: string, body: QuoteRequest, idempotencyKey: string) =>
    request<Quote>(`/events/${eventId}/quote`, {
      method: "POST",
      body: JSON.stringify(body),
      idempotencyKey,
    }),
  createOrder: (eventId: string, body: OrderRequest, idempotencyKey: string) =>
    request<Order>(`/events/${eventId}/orders`, {
      method: "POST",
      body: JSON.stringify(body),
      idempotencyKey,
    }),
  myOrders: () => request<Order[]>("/me/orders"),
  order: (orderId: string) => request<Order>(`/orders/${orderId}`),
  proofUploadTarget: (orderId: string, filename: string, idempotencyKey: string) =>
    request<ProofUploadTarget>(`/orders/${orderId}/proof-upload`, {
      method: "POST",
      body: JSON.stringify({ filename }),
      idempotencyKey,
    }),
  submitProof: (orderId: string, imageRef: string, idempotencyKey: string) =>
    request<Order>(`/orders/${orderId}/proof`, {
      method: "POST",
      body: JSON.stringify({ image_ref: imageRef }),
      idempotencyKey,
    }),
  cancelOrder: (orderId: string, reason: string | null, idempotencyKey: string) =>
    request<Order>(`/orders/${orderId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ reason }),
      idempotencyKey,
    }),

  // ---- the finance verification queue (F-PAY-05, F-PAY-06, F-PAY-11) ----
  //
  // Finance and Admin only, enforced server-side. Nothing here is reachable to an exec, and
  // the queue arrives already sorted by event start — that ordering is the requirement, so
  // no caller re-sorts it.
  verificationQueue: (filters: QueueFilters = {}) => {
    const query = new URLSearchParams();
    if (filters.event_id) query.set("event_id", filters.event_id);
    if (filters.currency) query.set("currency", filters.currency);
    if (filters.urgent !== undefined) query.set("urgent", String(filters.urgent));
    if (filters.min_age_hours) query.set("min_age_hours", String(filters.min_age_hours));
    const suffix = query.toString();
    return request<VerificationEntry[]>(`/finance/verifications${suffix ? `?${suffix}` : ""}`);
  },
  /** Mint a signed URL on demand. It expires within the minute, so never prefetch a page of them. */
  proofUrl: (orderId: string) =>
    request<ProofUrl>(`/finance/verifications/${orderId}/proof`),
  confirmVerification: (orderId: string, bankReference: string | null, idempotencyKey: string) =>
    request<Decision>(`/finance/verifications/${orderId}/confirm`, {
      method: "POST",
      body: JSON.stringify({ bank_reference: bankReference }),
      idempotencyKey,
    }),
  rejectVerification: (orderId: string, reason: string, idempotencyKey: string) =>
    request<Decision>(`/finance/verifications/${orderId}/reject`, {
      method: "POST",
      body: JSON.stringify({ reason }),
      idempotencyKey,
    }),
  requestBetterProof: (orderId: string, reason: string, idempotencyKey: string) =>
    request<Decision>(`/finance/verifications/${orderId}/request-proof`, {
      method: "POST",
      body: JSON.stringify({ reason }),
      idempotencyKey,
    }),
  batchConfirm: (orderIds: string[], bankReference: string | null, idempotencyKey: string) =>
    request<BatchConfirmResponse>("/finance/verifications/confirm", {
      method: "POST",
      body: JSON.stringify({ order_ids: orderIds, bank_reference: bankReference }),
      idempotencyKey,
    }),
};

/**
 * Render an amount with its currency, always (§6.2).
 *
 * Both currencies use two minor digits (cents, satang). `Intl` supplies the symbol and the
 * grouping; the currency code is what makes the figure unambiguous, so it is never dropped
 * even when only one currency is on screen.
 */
export function formatMoney(amount: Money): string {
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency: amount.currency,
    currencyDisplay: "code",
  }).format(amount.minor / 100);
}

/** The consent version the form was built against, stamped into every submission. */
export const CONSENT_VERSION: string = import.meta.env.VITE_CONSENT_VERSION ?? "2026-08-01";
export const PRIVACY_NOTICE_URL: string =
  import.meta.env.VITE_PRIVACY_NOTICE_URL ?? "/privacy";
