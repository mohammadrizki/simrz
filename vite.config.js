import { defineConfig } from 'vite';
import { resolve } from 'path';

export default defineConfig({
  build: {
    outDir: 'static',
    emptyOutDir: false,
    rolldownOptions: {
      input: resolve(import.meta.dirname, 'frontend/main.js'),
      onwarn(warning, warn) {
        if (warning.code === 'EVAL' && warning.id?.includes('htmx.org')) return;
        warn(warning);
      },
      output: {
        entryFileNames: 'js/bundle.js',
        chunkFileNames: 'js/[name]-[hash].js',
        assetFileNames: 'css/style.css',
        codeSplitting: {
          groups: [
            {
              name: 'vendor-editor',
              test: /node_modules[\\/](@tiptap|prosemirror|linkifyjs|orderedmap|rope-sequence|w3c-keyname)/,
              priority: 20,
            },
            {
              name: 'vendor-ui',
              test: /node_modules[\\/](preline|htmx\.org)/,
              priority: 15,
            },
            {
              name: 'vendor',
              test: /node_modules/,
              priority: 10,
            },
          ],
        },
      },
    },
  },
});
