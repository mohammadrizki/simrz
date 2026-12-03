export const APPLIED_THEME_KEY = 'simrz.applied-theme';
export const HARMONIES = ['monochromatic', 'analogous', 'complementary', 'split', 'triadic'];
export const LAYOUTS = ['bento', 'standard', 'compact', 'spacious'];
export const RATIOS = ['90-10', '80-20', '70-20-10', '60-30-10'];

export function validTheme(value) {
  if (typeof value?.hex !== 'string' || !/^#[0-9a-f]{6}$/i.test(value.hex)
      || !HARMONIES.includes(value.harmony) || typeof value.dark !== 'boolean') return null;
  return {
    hex: value.hex.toLowerCase(), harmony: value.harmony, dark: value.dark,
    layout: LAYOUTS.includes(value.layout) ? value.layout : 'standard',
    ratio: RATIOS.includes(value.ratio) ? value.ratio : '60-30-10',
  };
}
