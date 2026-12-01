const clamp = (number, low, high) => Math.max(low, Math.min(number, high));
export const wrapHue = (hue) => ((hue % 360) + 360) % 360;

export function hexToHsl(hex) {
  const [r, g, b] = hex.slice(1).match(/../g).map(channel => parseInt(channel, 16) / 255);
  const upper = Math.max(r, g, b);
  const lower = Math.min(r, g, b);
  const delta = upper - lower;
  const lightness = (upper + lower) / 2;
  if (!delta) return [215, 0, lightness * 100];
  const turn = upper === r ? (g - b) / delta : upper === g ? (b - r) / delta + 2 : (r - g) / delta + 4;
  return [wrapHue(turn * 60), 100 * delta / (1 - Math.abs(2 * lightness - 1)), lightness * 100];
}

export function hslToRgb([hue, saturation, lightness]) {
  const s = saturation / 100;
  const l = lightness / 100;
  const a = s * Math.min(l, 1 - l);
  return [0, 8, 4].map(n => {
    const k = (n + hue / 30) % 12;
    return l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1));
  });
}

export function rgbToHex(rgb) {
  return '#' + rgb.map(channel => Math.round(clamp(channel, 0, 1) * 255).toString(16).padStart(2, '0')).join('');
}

function luminance(color) {
  return hslToRgb(color).map(value => value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4)
    .reduce((sum, value, index) => sum + value * [.2126, .7152, .0722][index], 0);
}

export function contrast(first, second) {
  const pair = [luminance(first), luminance(second)].sort((a, b) => b - a);
  return (pair[0] + .05) / (pair[1] + .05);
}

const black = [0, 0, 0];
const white = [0, 0, 100];
const css = color => `hsl(${wrapHue(color[0]).toFixed(3)} ${color[1].toFixed(2)}% ${color[2].toFixed(2)}%)`;

// Keep hue fixed and move only lightness until the role clears its contrast target.
function fit(color, surfaces, dark, minimum) {
  const [hue, saturation, lightness] = color;
  let current = color;
  for (let step = 0; step <= 100; step++) {
    const candidate = [hue, saturation, clamp(lightness + (dark ? step : -step), 0, 100)];
    if (surfaces.every(surface => contrast(surface, candidate) >= minimum)) return candidate;
    current = candidate;
  }
  return current;
}

function foregroundFor(fill) {
  return contrast(white, fill) >= contrast(black, fill) ? white : black;
}

export function makeTheme(hex, harmony, dark) {
  const [hue, inputSaturation, lightness] = hexToHsl(hex);
  const split = harmony === 'split';
  const secondHue = wrapHue(hue + (split ? 150 : 180));
  const accentHue = wrapHue(hue + (split ? 210 : 180));
  const canvas = [hue, 18, dark ? 10 : 98];
  const surface = [hue, 14, dark ? 16 : 94];
  const surface1 = [secondHue, split ? 17 : 8, dark ? 22 : 89];
  const surfaces = [canvas, surface, surface1];
  const foreground = fit([hue, 16, dark ? 95 : 15], surfaces, dark, 4.6);
  const muted = fit([hue, 12, dark ? 72 : 40], surfaces, dark, 4.6);
  const border = fit([hue, 10, dark ? 55 : 52], surfaces, dark, 3.1);
  const targetLightness = dark ? Math.max(lightness, 53) : Math.min(lightness, 53);
  const saturation = clamp(inputSaturation, 35, 87);
  const primary = fit([hue, inputSaturation, targetLightness], surfaces, dark, 3.1);
  const accent = fit([accentHue, saturation, targetLightness], surfaces, dark, 3.1);
  const secondary = split ? fit([secondHue, saturation, targetLightness], surfaces, dark, 3.1) : surface1;
  const colors = {
    background: canvas, surface, 'surface-1': surface1, foreground,
    'muted-foreground': muted, border, primary, 'primary-foreground': foregroundFor(primary),
    secondary, 'secondary-foreground': foregroundFor(secondary),
    accent, 'accent-foreground': foregroundFor(accent),
  };
  const ratios = [
    ['Teks', Math.min(...surfaces.map(item => contrast(foreground, item)))],
    ['Teks redup', Math.min(...surfaces.map(item => contrast(muted, item)))],
    ...['primary', 'secondary', 'accent'].map(role => [
      role[0].toUpperCase() + role.slice(1), contrast(colors[role], colors[`${role}-foreground`]),
    ]),
  ];
  return { tokens: Object.fromEntries(Object.entries(colors).map(([role, color]) => [role, css(color)])), ratios };
}

export function themeCss(light, dark) {
  const block = (selector, tokens, scheme) => [
    `${selector} {`, `  color-scheme: ${scheme};`,
    ...Object.entries(tokens).map(([role, value]) => `  --${role}: ${value};`), '}',
  ].join('\n');
  return `${block(':root', light, 'light')}\n\n${block('.dark', dark, 'dark')}\n`;
}

