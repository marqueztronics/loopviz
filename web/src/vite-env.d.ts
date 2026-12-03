/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** 'pyodide' for the browser-only build (GitHub Pages); unset for the local server. */
  readonly VITE_BACKEND?: string
}
