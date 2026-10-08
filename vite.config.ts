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
      includeAssets: ['favicon.svg'],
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
        // Placeholder artwork generated from tokens.css by scripts/gen-icons.mjs. Raster
        // sizes land with the real brand assets; SVG installs fine on both platforms.
        icons: [
          { src: 'icon.svg', sizes: 'any', type: 'image/svg+xml' },
          { src: 'icon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'maskable' },
        ],
      },
    }),
  ],
  server: { port: 3000 },
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts', 'tests/*.test.ts'],
  },
})
