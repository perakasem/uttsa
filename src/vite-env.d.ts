/// <reference types="vite/client" />
/// <reference types="vite-plugin-pwa/client" />

interface ImportMetaEnv {
  readonly VITE_SUPABASE_URL: string
  readonly VITE_SUPABASE_ANON_KEY: string
  /** "Contact organisers" on the inactive card. The button is hidden when unset. */
  readonly VITE_ORGANISER_EMAIL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
