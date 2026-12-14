import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// In dev, /api is proxied to the backend. In Docker, nginx does the same (see nginx.conf).
export default defineConfig({
  plugins: [react()],
  server: { port: 3000, host: true, proxy: { '/api': process.env.API_PROXY || 'http://localhost:8000' } },
})
