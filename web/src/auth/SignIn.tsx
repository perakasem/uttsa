/**
 * Sign in: magic link or Google (F-AUTH-01).
 *
 * Authentication precedes the application form (F-AUTH-02), so the OAuth redirect fires
 * here — before there is any form state on the page to lose. Do not move a sign-in button
 * onto a form.
 */
import { useState } from "react";

import { supabase } from "./client";

export function SignIn() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const signInWithGoogle = async () => {
    const { error: oauthError } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: `${window.location.origin}/auth/callback` },
    });
    if (oauthError) setError(oauthError.message);
  };

  const sendMagicLink = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    const { error: otpError } = await supabase.auth.signInWithOtp({
      email,
      options: { emailRedirectTo: `${window.location.origin}/auth/callback` },
    });
    if (otpError) setError(otpError.message);
    else setSent(true);
  };

  return (
    <main>
      <h1>UTTSA</h1>
      <button type="button" onClick={signInWithGoogle}>
        Continue with Google
      </button>

      <form onSubmit={sendMagicLink}>
        <label htmlFor="email">Or sign in with your email</label>
        <input
          id="email"
          type="email"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
        <button type="submit">Send magic link</button>
      </form>

      {sent && <p>Check your inbox for a sign-in link.</p>}
      {error && <p role="alert">{error}</p>}
    </main>
  );
}
