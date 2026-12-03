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

const hueOffsets = {
  monochromatic: [0, 0], analogous: [30, 60], complementary: [180, 180],
  split: [150, 210], triadic: [120, 240],
};

// Variations in surface tint keep the neutral canvas dominant for each ratio.
const surfaceProfiles = {
  '90-10': [2, 3, 92, 18],
  '80-20': [14, 24, 91, 19],
  '70-20-10': [3, 20, 92, 20],
  '60-30-10': [14, 24, 91, 22],
};

export function makeTheme(hex, harmony, dark, ratio = '60-30-10') {
  const [hue, inputSaturation, lightness] = hexToHsl(hex);
  const [secondaryOffset, accentOffset] = hueOffsets[harmony] || hueOffsets.complementary;
  const secondHue = wrapHue(hue + secondaryOffset);
  const accentHue = wrapHue(hue + accentOffset);
  const [surfaceTint, supportTint, supportLight, supportDark] = surfaceProfiles[ratio] || surfaceProfiles['60-30-10'];
  const canvas = dark ? [hue, surfaceTint, 10]
    : ratio === '80-20' ? [hue, 25, 97]
      : ratio === '60-30-10' ? [hue, 20, 96] : [210, 40, 98];
  const surface = dark ? [hue, surfaceTint, 16] : [hue, 0, 100];
  const surface1 = [secondHue, supportTint, dark ? supportDark : supportLight];
  const surfaces = [canvas, surface, surface1];
  const foreground = fit([hue, 16, dark ? 95 : 15], surfaces, dark, 4.6);
  const muted = fit([hue, 12, dark ? 72 : 40], surfaces, dark, 4.6);
  const border = fit([hue, 10, dark ? 55 : 52], surfaces, dark, 3.1);
  const targetLightness = dark ? Math.max(lightness, 53) : Math.min(lightness, 53);
  const saturation = clamp(inputSaturation, 35, 87);
  const primary = fit([hue, inputSaturation, targetLightness], surfaces, dark, 3.1);
  const accent = fit([accentHue, saturation, targetLightness + (harmony === 'monochromatic' ? (dark ? 12 : -12) : 0)], surfaces, dark, 3.1);
  const secondary = harmony === 'complementary' ? surface1
    : fit([secondHue, saturation * .8, targetLightness + (dark ? 5 : -5)], surfaces, dark, 3.1);
  const navigation = {
    '90-10': dark ? [hue, 10, 15] : [210, 40, 98],
    '80-20': [hue, 35, dark ? 17 : 94],
    '70-20-10': [secondHue, dark ? 32 : 65, dark ? 20 : 92],
    '60-30-10': [secondHue, 45, dark ? 15 : 18],
  }[ratio] || surface1;
  const navigationForeground = fit([hue, 16, dark || ratio === '60-30-10' ? 95 : 15],
    [navigation], dark || ratio === '60-30-10', 4.6);
  const colors = {
    navigation, 'navigation-foreground': navigationForeground,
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

