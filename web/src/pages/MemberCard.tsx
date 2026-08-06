/**
 * The digital member card (F-MEM-02, F-MEM-03, F-MEM-04).
 *
 * The QR encodes a signed token with a five-minute life, not the membership id. It is
 * re-minted before it expires, which is why a screenshot of this screen stops working —
 * and, because verification consumes the token, why a photograph of it is good for at most
 * one scan.
 *
 * Not a Wallet pass in v1 (F-MEM-04): a short-lived token cannot live in a static PassKit
 * pass without an update web service.
 */
import { useCallback, useEffect, useState } from "react";
import QRCode from "react-qr-code";

import { api } from "../api/client";
import type { Card, MembershipBlock } from "../api/client";

/** Re-mint this many milliseconds before expiry, so the QR on screen is never stale. */
const REFRESH_MARGIN_MS = 20_000;

function statusLabel(status: MembershipBlock["status"]): string {
  // NFR-A11Y-01: the state is in the words, not in a colour.
  switch (status) {
    case "active":
      return "Active";
    case "expired":
      return "Expired — renew to use this card";
    case "suspended":
      return "Suspended — contact an exec";
  }
}

export function MemberCard({ membership }: { membership: MembershipBlock }) {
  const [card, setCard] = useState<Card | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mint = useCallback(() => {
    api
      .card()
      .then((next) => {
        setCard(next);
        setError(null);
      })
      .catch(() => setError("Could not refresh your card. Check your connection."));
  }, []);

  useEffect(() => {
    if (membership.status !== "active") return;
    mint();
  }, [mint, membership.status]);

  useEffect(() => {
    if (!card) return;
    const remaining = new Date(card.expires_at).getTime() - Date.now() - REFRESH_MARGIN_MS;
    const timer = setTimeout(mint, Math.max(remaining, 1_000));
    return () => clearTimeout(timer);
  }, [card, mint]);

  return (
    <section aria-labelledby="card-heading">
      <h2 id="card-heading">Member card</h2>
      <dl>
        <dt>Membership ID</dt>
        <dd>{membership.membership_id}</dd>
        <dt>Status</dt>
        <dd>{statusLabel(membership.status)}</dd>
        <dt>Valid until</dt>
        <dd>{membership.term_expiry}</dd>
      </dl>

      {membership.status !== "active" && (
        <p role="status">
          This card cannot be scanned while your membership is {membership.status}.
        </p>
      )}

      {membership.status === "active" && (
        <>
          {error && <p role="alert">{error}</p>}
          {card ? (
            <figure>
              <QRCode value={card.token} size={220} aria-label="Member card QR code" />
              <figcaption>
                Show this to an exec. It refreshes every few minutes, so a screenshot will
                not work.
              </figcaption>
            </figure>
          ) : (
            !error && <p>Preparing your card…</p>
          )}
        </>
      )}
    </section>
  );
}
