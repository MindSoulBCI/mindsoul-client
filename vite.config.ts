import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: {
    emptyOutDir: false,
  },
  server: {
    port: 5173,
    watch: {
      ignored: ['**/src-tauri/**']
    },
    proxy: {
      '/user': {
        target: 'https://mindsoul.cn',
        changeOrigin: true,
      },
      '/api': {
        target: 'https://mindsoul.cn',
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: 'node'
  }
})
