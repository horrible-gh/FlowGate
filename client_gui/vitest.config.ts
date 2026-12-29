import { dirname, resolve } from 'node:path'
import { createRequire } from 'node:module'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'

const require = createRequire(import.meta.url)
// Package directory, not `require.resolve(name)` (the Node/CJS entry) — see vite.config.ts.
const pkgDir = (name: string) => dirname(require.resolve(`${name}/package.json`))

const baseAlias = {
  '@shared': resolve(__dirname, 'src/shared'),
  '@': resolve(__dirname, 'src'),
  // Keep a single vue/vue-i18n/axios instance in tests too (see vite.config.ts).
  vue: pkgDir('vue'),
  'vue-i18n': pkgDir('vue-i18n'),
  axios: pkgDir('axios'),
}

// jsdom cannot run the terminal packages; both resolve to one stand-in file. The exact-match patterns leave
// `@xterm/xterm/css/xterm.css` pointing at the real package.
const xtermStandIn = resolve(__dirname, 'tests/testkit/modules/xterm.ts')

export default defineConfig({
  plugins: [vue()],
  // vite.config.ts injects the real build date; tests pin a fixed value.
  define: {
    __FG_GUI_BUILD__: JSON.stringify('test-build'),
  },
  test: {
    environment: 'jsdom',
    globals: true,
    // A unit test must never reach a real server: setup/network.ts replaces XHR and fetch with `apiFake`.
    setupFiles: ['./tests/setup/network.ts', './tests/setup/browserState.ts'],
    include: ['tests/**/*.spec.ts'],
    clearMocks: true,
    restoreMocks: true,
    // Style sheets are left out of every test but the one a spec applies itself, by an `?inline` import.
    css: { include: [/\/flowNodeCard\.css\?inline$/] },
    unstubGlobals: true,
    unstubEnvs: true,
    reporters: ['default', './tests/setup/fileTimeReporter.ts'],
  },
  resolve: {
    preserveSymlinks: true,
    alias: [
      { find: /^@xterm\/xterm$/, replacement: xtermStandIn },
      { find: /^@xterm\/addon-fit$/, replacement: xtermStandIn },
      { find: '@testkit', replacement: resolve(__dirname, 'tests/testkit') },
      ...Object.entries(baseAlias).map(([find, replacement]) => ({ find, replacement })),
    ],
  },
})
