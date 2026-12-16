import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // In development the frontend runs on :5173 and FastAPI on :8000.
    // Forward /api calls so the browser only ever talks to one address.
    // API_URL=http://localhost:8001 npm run dev  points it at another port.
    proxy: { '/api': process.env.API_URL ?? 'http://localhost:8000' },
  },
})
