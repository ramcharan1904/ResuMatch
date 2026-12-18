import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // The dev server (5173) and the API (8000) are different origins, which the browser
    // would normally block. Forwarding /api straight through means our fetch calls can
    // use plain relative paths like "/api/analyze" — the same paths that work in
    // production, where one server serves both the built page and the API.
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
