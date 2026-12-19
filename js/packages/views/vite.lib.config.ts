// The views as a library: <openms-insight-view> and mountView, with Vue
// bundled, for pages that are not Streamlit (npm run build-lib -> lib/).
// An app build with element.ts as its entry rather than Vite's library mode,
// which would inline the icon fonts into the stylesheet (7 MB).
import { fileURLToPath, URL } from 'node:url'
import { defineConfig, mergeConfig } from 'vite'
import base, { thirdPartyLicenses } from './vite.config'

export default mergeConfig(
  { ...base, plugins: [...(base.plugins ?? []).slice(0, 2), thirdPartyLicenses('lib')] },
  defineConfig({
    build: {
      outDir: 'lib',
      emptyOutDir: true,
      cssCodeSplit: false,
      rollupOptions: {
        input: fileURLToPath(new URL('./src/element.ts', import.meta.url)),
        preserveEntrySignatures: 'exports-only',
        output: {
          entryFileNames: 'openms-insight-views.js',
          chunkFileNames: 'chunks/[name]-[hash].js',
          assetFileNames: (info) =>
            info.names?.some((n) => n.endsWith('.css'))
              ? 'openms-insight-views.css'
              : '[name]-[hash][extname]',
        },
      },
    },
  })
)
