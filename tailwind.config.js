import typography from '@tailwindcss/typography';

// Keep application utilities linked to the selected palette and retain clinical status scales.
const palette = (group) => Object.fromEntries(
  [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950].map(
    shade => [shade, `color-mix(in srgb, var(--theme-${group}-${shade}) calc(<alpha-value> * 100%), transparent)`],
  ),
);
const brand = palette('brand');
const neutral = palette('neutral');
const ui = Object.fromEntries(
  ['canvas', 'content', 'support', 'toolbar', 'text', 'muted', 'line', 'control-line',
    'action', 'action-hover', 'on-action', 'selection', 'on-selection', 'focus'].map(
    role => [`ui-${role}`, `var(--ui-${role})`],
  ),
);

/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./app/templates/**/*.html",
    "!./app/templates/theme_customizer.html",
    "./frontend/**/*.js",
    "./node_modules/preline/dist/*.js",
  ],
  theme: {
    extend: { colors: { ...ui, slate: neutral, teal: brand, blue: brand } },
  },
  plugins: [
    typography,
  ],
}
