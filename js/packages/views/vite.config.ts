import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import vuetify from 'vite-plugin-vuetify'
import license from 'rollup-plugin-license'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'

const CSS_ONLY_PACKAGES = ['@mdi/font']

// Resolved through Node, so that a dependency hoisted to the workspace's
// node_modules (js/node_modules) is found as well as one next to this file.
const require = createRequire(import.meta.url)

function readPackage(name: string) {
  const dir = dirname(require.resolve(`${name}/package.json`))
  const pkg = JSON.parse(readFileSync(join(dir, 'package.json'), 'utf8'))
  return {
    name: pkg.name,
    version: pkg.version,
    license: pkg.license,
    licenseText: readFileSync(join(dir, 'LICENSE'), 'utf8')
  }
}

/**
 * The bundles keep only some of the license headers of the libraries they
 * contain, so write the license text of every bundled package next to them,
 * into `outDir` (relative to this file).
 */
export function thirdPartyLicenses(outDir: string) {
  return license({
    thirdParty: {
      includePrivate: false,
      output: {
        file: fileURLToPath(new URL(`./${outDir}/THIRD-PARTY-LICENSES.txt`, import.meta.url)),
        // Packages that reach the bundle only through a stylesheet (the
        // icon font) are not modules rollup sees, so they are added here.
        template(dependencies) {
          const entries = [...dependencies, ...CSS_ONLY_PACKAGES.map(readPackage)]
          return entries
            .map((dep) =>
              [
                `Name: ${dep.name}`,
                `Version: ${dep.version}`,
                `License: ${dep.license}`,
                '',
                (dep.licenseText || '').trim()
              ].join('\n')
            )
            .join('\n\n---\n\n')
        }
      }
    }
  })
}

export default defineConfig({
  plugins: [
    vue(),
    vuetify({ autoImport: true }),
    thirdPartyLicenses('dist')
  ],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      // The view protocol, from source: no separate build step for the bundle
      '@openms-insight/contracts': fileURLToPath(
        new URL('../contracts/src/index.ts', import.meta.url)
      )
    }
  },
  base: './',
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    // One stylesheet for every view, as before the views became separate
    // chunks: some views rely on styles another view's component brings
    cssCodeSplit: false,
    rollupOptions: {
      // File names carry a hash of their content, so a server may let browsers
      // keep them for good: every view is an iframe of its own, and without a
      // cache lifetime each one asks again for every script and stylesheet.
      // A new release changes the names, never the content behind a name.
      // They go in their own folder, hashed/, so a server can tell them from
      // files whose content may change behind their name by the path alone.
      output: {
        entryFileNames: 'hashed/[name]-[hash].js',
        chunkFileNames: 'hashed/[name]-[hash].js',
        assetFileNames: 'hashed/[name]-[hash].[ext]'
      }
    }
  },
  server: {
    port: 5173,
    strictPort: true
  }
})
