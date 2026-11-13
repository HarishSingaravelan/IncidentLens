import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    // in dev, send API calls through Traefik (docker compose) exactly like production
    proxy: {
      '/api': { target: 'http://localhost', changeOrigin: true },
    },
  },
})
