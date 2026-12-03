import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Two builds of the same UI:
// * default: written into the Python package so `loopviz serve` can serve it (API over HTTP);
// * `--mode pages` (.env.pages sets VITE_BACKEND=pyodide): a static site for GitHub Pages in
//   dist-pages/, where the Python code runs in the browser. Relative paths, so it works under
//   any URL (https://<user>.github.io/loopviz/ or a custom domain).
export default defineConfig(({ mode }) => ({
  plugins: [react()],
  base: mode === 'pages' ? './' : '/',
  build:
    mode === 'pages'
      ? { outDir: 'dist-pages', emptyOutDir: true }
      : { outDir: '../src/loopviz/server/static', emptyOutDir: true },
  worker: { format: 'es' },
  server: {
    proxy: { '/api': 'http://127.0.0.1:8765' },
  },
}))
