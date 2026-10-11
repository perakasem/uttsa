import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { VitePWA } from 'vite-plugin-pwa'

import { requireToken } from './scripts/readTokens.ts'

export default defineConfig({
  plugins: [
    react(),
    // M5/P1 is the offline card. The shell is precached from gate 0 so that work is a
    // matter of what the card reads, not of wiring a service worker in late.
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['favicon.ico', 'favicon-16x16.png', 'favicon-32x32.png', 'apple-touch-icon.png', 'full-android-chrome-192x192.png'],
      // Fonts are precached with the shell: the offline card (M5) must not fall back to
      // system fonts, and workbox's default patterns skip woff2.
      workbox: { globPatterns: ['**/*.{js,css,html,svg,woff2}'] },
      manifest: {
        name: 'UTTSA Membership',
        short_name: 'UTTSA',
        description: 'Membership card and partner rewards',
        start_url: '/',
        display: 'standalone',
        background_color: requireToken('--color-ground'),
        theme_color: requireToken('--color-ink'),
        // The logo is a circle on transparent corners, so it is not marked maskable:
        // Android would crop into the artwork.
        icons: [
          { src: 'android-chrome-192x192.png', sizes: '192x192', type: 'image/png' },
          { src: 'android-chrome-512x512.png', sizes: '512x512', type: 'image/png' },
        ],
      },
    }),
  ],
  // Matches site_url in supabase/config.toml, so auth redirects land on this server.
  server: { host: '127.0.0.1', port: 3000 },
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts', 'tests/*.test.ts'],
  },
})
