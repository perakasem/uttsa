/**
 * Identity linking (F-AUTH-10).
 *
 * A member who signed up by magic link may later link Google, and vice versa. Automatic
 * linking on a matching address is permitted only for providers that return a verified
 * email — Google does. Any future provider that does not must never be added here: it is
 * an account-takeover vector, not a convenience gap.
 */
import { useEffect, useState } from "react";
import type { UserIdentity } from "@supabase/supabase-js";

import { supabase } from "./client";
import { useSession } from "./SessionProvider";

// Providers whose verified-email guarantee we rely on. Adding to this list is a security
// decision, not a UI one.
const LINKABLE_PROVIDERS = ["google"] as const;

export function Profile() {
  const { session, signOut } = useSession();
  const [identities, setIdentities] = useState<UserIdentity[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    supabase.auth.getUserIdentities().then(({ data }) => {
      setIdentities(data?.identities ?? []);
    });
  }, [session]);

  const linked = new Set(identities.map((identity) => identity.provider));

  const link = async (provider: (typeof LINKABLE_PROVIDERS)[number]) => {
    const { error: linkError } = await supabase.auth.linkIdentity({
      provider,
      options: { redirectTo: `${window.location.origin}/auth/callback` },
    });
    if (linkError) setError(linkError.message);
  };

  return (
    <main>
      <h1>Profile</h1>
      <p>{session?.user.email}</p>

      <h2>Sign-in methods</h2>
      <ul>
        {identities.map((identity) => (
          <li key={identity.identity_id}>{identity.provider}</li>
        ))}
      </ul>

      {LINKABLE_PROVIDERS.filter((provider) => !linked.has(provider)).map((provider) => (
        <button key={provider} type="button" onClick={() => link(provider)}>
          Link {provider}
        </button>
      ))}

      {error && <p role="alert">{error}</p>}
      <button type="button" onClick={signOut}>
        Sign out
      </button>
    </main>
  );
}
