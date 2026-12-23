import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import process from 'node:process'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const port = Number(env.VITE_PORT)

  return {
    plugins: [react()],
    server: {
      port: Number.isFinite(port) ? port : 5173,
      allowedHosts: ['localhost', '127.0.0.1'],
    },
    base: (env.FRONTEND_BASE || process.env.FRONTEND_BASE || '') + '/',
  }
})
