/**
 * Discount codes (F-DSC-01..06).
 *
 * The form's shape is the requirement. Choosing **percent** shows one value and no
 * currency, because a percent code is currency-agnostic. Choosing **flat** shows one amount
 * field *per currency*, each entered by hand — and a code with an amount in CAD only is a
 * code that works on CAD orders and is refused on THB ones. That refusal is the correct
 * outcome, so the form never offers to fill the second field in from the first (§6.2,
 * F-DSC-05).
 *
 * Codes are deactivated, never deleted: a redeemed code is part of the financial record.
 */
import { useCallback, useEffect, useState } from "react";

import { api, ApiError, formatMoney, newIdempotencyKey } from "../../api/client";
import type { Currency, DiscountCodeView } from "../../api/client";

const ALL_CURRENCIES: Currency[] = ["CAD", "THB"];

function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString();
}

export function DiscountCodes() {
  const [rows, setRows] = useState<DiscountCodeView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api
      .discountCodes()
      .then((next) => {
        setRows(next);
        setError(null);
      })
      .catch((caught) => setError((caught as ApiError).message));
  }, []);

  useEffect(load, [load]);

  async function run(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(success);
      load();
    } catch (caught) {
      setError((caught as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <h1>Discount codes</h1>
      <p role="note">
        A code and points never stack — a member applies one or the other. Codes are stored
        in upper case, so members can type them however they like.
      </p>

      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      <NewCodeForm
        busy={busy}
        onSubmit={(body) =>
          run(
            () => api.createDiscountCode(body, newIdempotencyKey()),
            `Created ${String(body.code).toUpperCase()}.`,
          )
        }
      />

      {rows === null && !error && <p>Loading…</p>}
      {rows !== null && rows.length === 0 && <p>No codes yet.</p>}

      {rows !== null && rows.length > 0 && (
        <table>
          <caption>
            {rows.length} code{rows.length === 1 ? "" : "s"}
          </caption>
          <thead>
            <tr>
              <th scope="col">Code</th>
              <th scope="col">Discount</th>
              <th scope="col">Valid</th>
              <th scope="col">Used</th>
              <th scope="col">Status</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.code_id}>
                <th scope="row">{row.code}</th>
                <td>
                  {row.type === "percent" ? (
                    `${row.percent_value}% — any currency`
                  ) : (
                    // Listed per currency, each labelled. A flat code is usable only where
                    // it defines an amount; the list IS the answer to "where".
                    <>
                      {row.amounts.map((amount, index) => (
                        <span key={amount.currency}>
                          {index > 0 ? " · " : ""}
                          {formatMoney(amount)}
                        </span>
                      ))}
                      {row.amounts.length < ALL_CURRENCIES.length && (
                        <div>
                          Not usable on orders in{" "}
                          {ALL_CURRENCIES.filter(
                            (currency) =>
                              !row.amounts.some((a) => a.currency === currency),
                          ).join(", ")}
                        </div>
                      )}
                    </>
                  )}
                </td>
                <td>
                  {formatDate(row.valid_from)} – {formatDate(row.valid_to)}
                </td>
                <td>
                  {row.used_count} / {row.usage_limit}
                  <div>{row.per_member_limit} per member</div>
                </td>
                <td>{row.active ? "active" : "deactivated"}</td>
                <td>
                  {row.active && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        run(
                          () =>
                            api.deactivateDiscountCode(row.code_id, newIdempotencyKey()),
                          `${row.code} deactivated.`,
                        )
                      }
                    >
                      Deactivate
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}

function NewCodeForm({
  busy,
  onSubmit,
}: {
  busy: boolean;
  onSubmit: (body: Record<string, unknown>) => void;
}) {
  const [code, setCode] = useState("");
  const [type, setType] = useState<"percent" | "flat">("percent");
  const [percentValue, setPercentValue] = useState(10);
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [usageLimit, setUsageLimit] = useState(100);
  const [perMemberLimit, setPerMemberLimit] = useState(1);
  const [validFrom, setValidFrom] = useState("");
  const [validTo, setValidTo] = useState("");

  const enteredAmounts = Object.entries(amounts).filter(([, value]) => value !== "");

  function submit() {
    onSubmit({
      code,
      type,
      usage_limit: usageLimit,
      per_member_limit: perMemberLimit,
      valid_from: new Date(validFrom).toISOString(),
      valid_to: new Date(validTo).toISOString(),
      ...(type === "percent"
        ? { percent_value: percentValue }
        : {
            amounts_minor: Object.fromEntries(
              enteredAmounts.map(([currency, value]) => [currency, Number(value)]),
            ),
          }),
    });
  }

  return (
    <form
      aria-label="Create a discount code"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <p>
        <label htmlFor="code">Code</label>
        <input
          id="code"
          required
          pattern="[A-Za-z0-9_-]+"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          aria-describedby="code-note"
        />
        <span id="code-note">Stored in upper case; members may type it in any case.</span>
      </p>

      <p>
        <label htmlFor="type">Type</label>
        <select
          id="type"
          value={type}
          onChange={(event) => setType(event.target.value as "percent" | "flat")}
        >
          <option value="percent">Percentage — works in any currency</option>
          <option value="flat">Fixed amount — one per currency</option>
        </select>
      </p>

      {type === "percent" ? (
        <p>
          <label htmlFor="percent_value">Percent off</label>
          <input
            id="percent_value"
            type="number"
            min={1}
            max={100}
            required
            value={percentValue}
            onChange={(event) => setPercentValue(Number(event.target.value))}
          />
        </p>
      ) : (
        <>
          <p role="note">
            Enter an amount for each currency this code should work in, in minor units
            (cents for CAD, satang for THB). Each is set by hand: leaving one blank means the
            code cannot be used on orders in that currency, which is often what you want.
          </p>
          {ALL_CURRENCIES.map((currency) => (
            <p key={currency}>
              <label htmlFor={`amount-${currency}`}>Amount off in {currency}</label>
              <input
                id={`amount-${currency}`}
                type="number"
                min={0}
                step={1}
                value={amounts[currency] ?? ""}
                onChange={(event) =>
                  setAmounts({ ...amounts, [currency]: event.target.value })
                }
              />
            </p>
          ))}
        </>
      )}

      <p>
        <label htmlFor="usage_limit">Total uses</label>
        <input
          id="usage_limit"
          type="number"
          min={1}
          required
          value={usageLimit}
          onChange={(event) => setUsageLimit(Number(event.target.value))}
        />
      </p>
      <p>
        <label htmlFor="per_member_limit">Uses per member</label>
        <input
          id="per_member_limit"
          type="number"
          min={1}
          required
          value={perMemberLimit}
          onChange={(event) => setPerMemberLimit(Number(event.target.value))}
        />
      </p>
      <p>
        <label htmlFor="valid_from">Valid from</label>
        <input
          id="valid_from"
          type="datetime-local"
          required
          value={validFrom}
          onChange={(event) => setValidFrom(event.target.value)}
        />
      </p>
      <p>
        <label htmlFor="valid_to">Valid to</label>
        <input
          id="valid_to"
          type="datetime-local"
          required
          value={validTo}
          onChange={(event) => setValidTo(event.target.value)}
        />
      </p>

      <button
        type="submit"
        disabled={busy || (type === "flat" && enteredAmounts.length === 0)}
      >
        Create code
      </button>
    </form>
  );
}
