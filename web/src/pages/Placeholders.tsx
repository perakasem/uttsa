/**
 * Landing pages for each routing state. Chunk 1 only proves the guard reaches them —
 * the application form is chunk 2's (F-APP-01..07) and the portal is F-MEM.
 */
export function Apply() {
  return (
    <main>
      <h1>Membership application</h1>
      {/* No server-side drafts (F-APP-02): the form is short and prefilled from the
          identity provider, and the OAuth redirect already happened. */}
      <p>The application form arrives in chunk 2.</p>
    </main>
  );
}

export function Status() {
  return (
    <main>
      <h1>Application status</h1>
      <p>Your application is with the exec team.</p>
    </main>
  );
}

export function Portal() {
  return (
    <main>
      <h1>Member portal</h1>
      <p>Welcome back.</p>
    </main>
  );
}
