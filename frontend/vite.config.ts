import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
export default defineConfig({
  plugins: [react(), {
    name: 'missing-public-assets-are-not-pages',
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        const path = (request.url || '/').split('?')[0]
        const internal = /^\/(api|src|node_modules|@)/.test(path)
        const asset = /^\/(assets|ui|brand)(\/|$)/.test(path) || /\.[a-z0-9]+$/i.test(path)
        if (!internal && asset && path !== '/index.html' && !existsSync(resolve(server.config.publicDir, '.' + path))) {
          response.statusCode = 404
          response.setHeader('Content-Type', 'text/plain')
          response.end('Asset not found')
          return
        }
        next()
      })
    },
  }],
  server: { proxy: { '/api': 'http://localhost:8000' } },
  base: './',
  build: { outDir: '../backend/static', emptyOutDir: true },
})
