export const APPLIED_THEME_KEY = 'simrz.applied-theme';

export function validTheme(value) {
  if (typeof value?.hex !== 'string' || !/^#[0-9a-f]{6}$/i.test(value.hex)
      || !['complementary', 'split'].includes(value.harmony) || typeof value.dark !== 'boolean') return null;
  return { hex: value.hex.toLowerCase(), harmony: value.harmony, dark: value.dark };
}
