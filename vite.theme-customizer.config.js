import { defineConfig } from 'vite';
import tailwind from '@tailwindcss/postcss';
import { resolve } from 'node:path';

export default defineConfig({
  css: { postcss: { plugins: [tailwind()] } },
  build: {
    outDir: 'static-theme-customizer',
    emptyOutDir: true,
    rollupOptions: {
      input: {
        app: resolve(import.meta.dirname, 'src/theme-customizer/main.js'),
        applied: resolve(import.meta.dirname, 'src/theme-customizer/applied.js'),
      },
      output: { entryFileNames: '[name].js', assetFileNames: 'app[extname]' },
    },
  },
});
