import { defineConfig } from 'vite';
import { resolve } from 'path';

export default defineConfig({
  build: {
    outDir: 'static',
    emptyOutDir: false,
    rollupOptions: {
      input: resolve(import.meta.dirname, 'frontend/main.js'),
      output: {
        entryFileNames: 'js/bundle.js',
        assetFileNames: 'css/style.css',
      },
    },
  },
});
