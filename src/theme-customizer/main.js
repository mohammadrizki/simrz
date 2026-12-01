import { HSStaticMethods } from 'preline/non-auto';
import prelineThemes from '../../frontend/preline-themes.css?raw';
import tailwindPalette from 'tailwindcss-v4/theme.css?raw';
import { hexToHsl, hslToRgb, makeTheme, rgbToHex, themeCss } from './colors.js';
import { APPLIED_THEME_KEY, validTheme } from './preferences.js';
import '../styles/themes.css';

const presetPicker = document.getElementById('theme-preset');
const picker = document.getElementById('theme-color');
const familyPicker = document.getElementById('theme-family');
const darkSwitch = document.getElementById('theme-dark');
const shades = document.getElementById('theme-shades');
const ratios = document.getElementById('theme-contrast');
const preview = document.getElementById('simrz-layout-preview');
const applyStatus = document.getElementById('apply-status');
const storageKey = 'simrz.theme-customizer';
const levels = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950];
const defaultPresets = {
  oceanic: { hex: '#2563eb', harmony: 'complementary', family: 'blue' },
  royal: { hex: '#4f46e5', harmony: 'split', family: 'indigo' },
  'teal-coral': { hex: '#0f766e', harmony: 'complementary', family: 'teal' },
  'crimson-mint': { hex: '#be123c', harmony: 'split', family: 'rose' },
};
const themeStyle = document.createElement('style');
themeStyle.id = 'customizer-theme';
document.head.append(themeStyle);

let saved;
try {
  saved = JSON.parse(localStorage.getItem(storageKey) || 'null');
} catch {
  saved = null;
}

const hasOption = (element, value) => Array.from(element.options).some(option => option.value === value);
const state = {
  ...defaultPresets.oceanic,
  preset: hasOption(presetPicker, saved?.preset) ? saved.preset : 'oceanic',
  dark: saved?.dark === true,
};
if (/^#[0-9a-f]{6}$/i.test(saved?.hex)) state.hex = saved.hex.toLowerCase();
if (['complementary', 'split'].includes(saved?.harmony)) state.harmony = saved.harmony;
if (hasOption(familyPicker, saved?.family)) state.family = saved.family;

const canvas = document.createElement('canvas');
canvas.width = canvas.height = 1;
const context = canvas.getContext('2d', { willReadFrequently: true });

function readColor(css) {
  context.clearRect(0, 0, 1, 1);
  context.fillStyle = css;
  context.fillRect(0, 0, 1, 1);
  return rgbToHex([...context.getImageData(0, 0, 1, 1).data].slice(0, 3).map(channel => channel / 255));
}

function prelinePalette(name) {
  return prelineThemes.split(`:root[data-theme="${name}"] {`)[1]?.split('}')[0] || '';
}

function paletteColor(level) {
  if (state.family) {
    const key = `--color-${state.family}-${level}:`;
    return readColor(tailwindPalette.split(key)[1].split(';')[0].trim());
  }
  const color = prelinePalette(state.preset).match(new RegExp(`--theme-brand-${level}: ([^;]+)`));
  if (color) return readColor(color[1]);
  const [hue, saturation] = hexToHsl(state.hex);
  return rgbToHex(hslToRgb([hue, saturation, [98, 94, 88, 80, 70, 58, 49, 39, 30, 22, 13][levels.indexOf(level)]]));
}

function renderShades() {
  const activeLevel = document.activeElement?.dataset.level;
  shades.replaceChildren(...levels.map(level => {
    const value = paletteColor(level);
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'grid gap-1 rounded-md px-0.5 text-center text-[0.7rem] font-medium';
    button.dataset.hex = value;
    button.dataset.level = String(level);
    button.setAttribute('aria-label', `Pilih tingkat ${level} ${value}`);
    button.setAttribute('aria-pressed', String(value === state.hex));
    const sample = document.createElement('span');
    sample.className = 'block h-6 w-6 rounded border border-border';
    sample.style.backgroundColor = value;
    if (value === state.hex) sample.classList.add('ring-2', 'ring-primary', 'ring-offset-1', 'ring-offset-surface');
    button.append(sample, String(level));
    return button;
  }));
  if (activeLevel) shades.querySelector(`[data-level="${activeLevel}"]`)?.focus();
}

function kirimPratinjau() {
  preview.contentWindow?.postMessage({ type: 'simrz-theme-preview', theme: validTheme(state) }, location.origin);
}

preview.addEventListener('load', kirimPratinjau);

function render() {
  const light = makeTheme(state.hex, state.harmony, false);
  const dark = makeTheme(state.hex, state.harmony, true);
  themeStyle.textContent = themeCss(light.tokens, dark.tokens);
  document.documentElement.classList.toggle('dark', state.dark);
  presetPicker.value = state.preset;
  picker.value = state.hex;
  familyPicker.value = state.family;
  darkSwitch.checked = state.dark;
  document.querySelector(`input[name=harmony][value=${state.harmony}]`).checked = true;
  (state.dark ? dark : light).ratios.forEach(([label, value], index) => {
    if (!ratios.children[index]) {
      const item = document.createElement('div');
      item.className = 'rounded-md border border-border/50 bg-background px-2 py-1.5';
      item.append(document.createElement('dt'), document.createElement('dd'));
      ratios.append(item);
    }
    const [name, number] = ratios.children[index].children;
    name.textContent = label;
    number.textContent = `${value.toFixed(2)}:1 ${value >= 4.5 ? '· AA' : ''}`;
  });
  renderShades();
  applyStatus.textContent = '';
  try {
    localStorage.setItem(storageKey, JSON.stringify(state));
  } catch {
    // The customizer still works when browser storage is unavailable.
  }
  kirimPratinjau();
  window.HSStaticMethods.autoInit(['overlay']);
}

presetPicker.addEventListener('change', () => {
  state.preset = presetPicker.value;
  const config = defaultPresets[state.preset];
  Object.assign(state, config || {
    hex: readColor(prelinePalette(state.preset).match(/--theme-brand-600: ([^;]+)/)[1]),
    harmony: state.harmony,
    family: '',
  });
  render();
});

familyPicker.addEventListener('change', () => {
  state.family = familyPicker.value;
  if (state.family) {
    state.hex = paletteColor(600);
    state.preset = 'custom';
  }
  render();
});

picker.addEventListener('input', () => {
  state.hex = picker.value.toLowerCase();
  state.preset = 'custom';
  state.family = '';
  render();
});

shades.addEventListener('click', event => {
  const shade = event.target.closest('[data-hex]');
  if (!shade) return;
  state.hex = shade.dataset.hex;
  render();
});

document.querySelectorAll('input[name=harmony]').forEach(input => {
  input.addEventListener('change', () => {
    if (!input.checked) return;
    state.harmony = input.value;
    render();
  });
});

darkSwitch.addEventListener('change', () => {
  state.dark = darkSwitch.checked;
  render();
});

document.getElementById('theme-apply').addEventListener('click', () => {
  const theme = validTheme(state);
  try {
    localStorage.setItem(APPLIED_THEME_KEY, JSON.stringify(theme));
  } catch {
    applyStatus.textContent = 'Tema tidak dapat disimpan. Izinkan penyimpanan lokal di browser lalu coba lagi.';
    return;
  }
  window.location.assign(document.body.dataset.home);
});

window.HSStaticMethods = HSStaticMethods;
render();
