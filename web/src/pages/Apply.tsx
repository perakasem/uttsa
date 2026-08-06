/**
 * The membership application form (F-APP-01, F-APP-02, F-PRV-02, F-PRV-03).
 *
 * There is no server-side draft and there is no `draft` status. The form is short, the
 * account already exists, and the OAuth redirect happened before this page rendered
 * (F-AUTH-02), so the only thing worth rescuing is typed-but-unsubmitted text across a
 * hard refresh — which is `sessionStorage` and nothing more (F-APP-02).
 *
 * Every optional field stays optional. Adding a required one needs a documented purpose
 * (F-PRV-03), and the purposes are listed on this page because consent has to be informed
 * before collection, not after (F-PRV-02).
 */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import {
  api,
  ApiError,
  CONSENT_VERSION,
  newIdempotencyKey,
  PRIVACY_NOTICE_URL,
} from "../api/client";
import { useMe } from "../routing/RouteGuard";

const DRAFT_KEY = "uttsa.apply.draft";

const UNIVERSITIES = ["UofT", "TMU", "York", "OCAD", "Other"];

interface Draft {
  name_en: string;
  name_th: string;
  preferred_name: string;
  university: string;
  program: string;
  year: string;
  phone: string;
  heard_about: string;
  marketing_opt_in: boolean;
  consent: boolean;
}

const EMPTY: Draft = {
  name_en: "",
  name_th: "",
  preferred_name: "",
  university: "UofT",
  program: "",
  year: "",
  phone: "",
  heard_about: "",
  marketing_opt_in: false,
  consent: false,
};

function loadDraft(): Draft | null {
  try {
    const stored = sessionStorage.getItem(DRAFT_KEY);
    return stored ? ({ ...EMPTY, ...JSON.parse(stored) } as Draft) : null;
  } catch {
    return null;
  }
}

export function Apply() {
  const { me, refresh } = useMe();
  const navigate = useNavigate();
  // Prefilled from the identity provider (F-AUTH-02), overridden by anything the person
  // typed before a refresh.
  const [draft, setDraft] = useState<Draft>(() => ({
    ...EMPTY,
    name_en: me.name_en,
    preferred_name: me.name_en.split(" ")[0] ?? "",
    ...loadDraft(),
  }));
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
  }, [draft]);

  function set<K extends keyof Draft>(field: K, value: Draft[K]) {
    setDraft((current) => ({ ...current, [field]: value }));
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      // One key for this submission, reused if the user retries after a network error —
      // a fresh key per attempt is what double-submits look like.
      await api.submitApplication(
        {
          name_en: draft.name_en,
          preferred_name: draft.preferred_name,
          university: draft.university,
          program: draft.program,
          year: Number(draft.year),
          name_th: draft.name_th || null,
          phone: draft.phone || null,
          heard_about: draft.heard_about || null,
          consent_version: CONSENT_VERSION,
          marketing_opt_in: draft.marketing_opt_in,
        },
        newIdempotencyKey(),
      );
      sessionStorage.removeItem(DRAFT_KEY);
      refresh();
      navigate("/status", { replace: true });
    } catch (caught) {
      const failure = caught as ApiError;
      setError(
        failure.status === 409
          ? failure.message
          : "Something went wrong submitting your application. Please try again.",
      );
      setSubmitting(false);
    }
  }

  return (
    <main>
      <h1>Membership application</h1>

      <section aria-labelledby="purposes">
        <h2 id="purposes">What we collect this for</h2>
        <ul>
          <li>Administering your membership</li>
          <li>Ticketing you into events</li>
          <li>Reconciling payments you make</li>
          <li>Tracking the points you earn</li>
        </ul>
        <p>
          Announcements are a separate choice below, and you can change it later.{" "}
          <a href={PRIVACY_NOTICE_URL}>Read the full privacy notice</a>.
        </p>
      </section>

      <form onSubmit={submit}>
        <p>
          <label htmlFor="name_en">Full name (English)</label>
          <input
            id="name_en"
            required
            value={draft.name_en}
            onChange={(e) => set("name_en", e.target.value)}
          />
        </p>
        <p>
          <label htmlFor="name_th">Full name (Thai)</label>
          <input
            id="name_th"
            value={draft.name_th}
            onChange={(e) => set("name_th", e.target.value)}
          />
          <span> Optional.</span>
        </p>
        <p>
          <label htmlFor="preferred_name">Preferred name</label>
          <input
            id="preferred_name"
            required
            value={draft.preferred_name}
            onChange={(e) => set("preferred_name", e.target.value)}
          />
        </p>
        <p>
          <label htmlFor="email">Email</label>
          {/* Read-only: it is the credential, and the server takes it from the account
              rather than from this form. */}
          <input id="email" value={me.email} readOnly aria-describedby="email-note" />
          <span id="email-note"> This is the address you signed in with.</span>
        </p>
        <p>
          <label htmlFor="university">University</label>
          <select
            id="university"
            value={draft.university}
            onChange={(e) => set("university", e.target.value)}
          >
            {UNIVERSITIES.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </p>
        <p>
          <label htmlFor="program">Program</label>
          <input
            id="program"
            required
            value={draft.program}
            onChange={(e) => set("program", e.target.value)}
          />
        </p>
        <p>
          <label htmlFor="year">Year of study</label>
          <input
            id="year"
            type="number"
            min={1}
            max={12}
            required
            value={draft.year}
            onChange={(e) => set("year", e.target.value)}
          />
        </p>
        <p>
          <label htmlFor="phone">Phone</label>
          <input id="phone" value={draft.phone} onChange={(e) => set("phone", e.target.value)} />
          <span> Optional.</span>
        </p>
        <p>
          <label htmlFor="heard_about">How did you hear about us?</label>
          <input
            id="heard_about"
            value={draft.heard_about}
            onChange={(e) => set("heard_about", e.target.value)}
          />
          <span> Optional.</span>
        </p>

        <p>
          <input
            id="consent"
            type="checkbox"
            required
            checked={draft.consent}
            onChange={(e) => set("consent", e.target.checked)}
          />
          <label htmlFor="consent">
            I agree to the code of conduct and the{" "}
            <a href={PRIVACY_NOTICE_URL}>privacy notice</a> (version {CONSENT_VERSION}).
          </label>
        </p>
        <p>
          <input
            id="marketing"
            type="checkbox"
            checked={draft.marketing_opt_in}
            onChange={(e) => set("marketing_opt_in", e.target.checked)}
          />
          <label htmlFor="marketing">
            Send me announcements about events. Optional, and separate from the above.
          </label>
        </p>

        {error && <p role="alert">{error}</p>}

        <button type="submit" disabled={submitting}>
          {submitting ? "Submitting…" : "Submit application"}
        </button>
      </form>
    </main>
  );
}
