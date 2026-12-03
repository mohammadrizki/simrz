import assert from 'node:assert/strict';
import test from 'node:test';
import { contrast, hexToHsl, makeTheme, themeCss, wrapHue } from '../src/theme-customizer/colors.js';

import { HARMONIES, RATIOS, validTheme } from '../src/theme-customizer/preferences.js';

const hsl = (value) => value.match(/[\d.]+/g).map(Number);

test('harmonies preserve the hue offsets through contrast adjustments', () => {
  for (const dark of [false, true]) {
    const hue = hexToHsl('#2563eb')[0];
    for (const [harmony, offsets] of [['monochromatic', [0, 0]], ['analogous', [30, 60]], ['triadic', [120, 240]]]) {
      const { tokens } = makeTheme('#2563eb', harmony, dark);
      assert.equal(hsl(tokens.secondary)[0], Number(wrapHue(hue + offsets[0]).toFixed(3)));
      assert.equal(hsl(tokens.accent)[0], Number(wrapHue(hue + offsets[1]).toFixed(3)));
    }
    const complementary = makeTheme('#2563eb', 'complementary', dark).tokens;
    const split = makeTheme('#2563eb', 'split', dark).tokens;
    assert.equal(hsl(complementary.accent)[0], Number(wrapHue(hue + 180).toFixed(3)));
    assert.equal(hsl(split.secondary)[0], Number(wrapHue(hue + 150).toFixed(3)));
    assert.equal(hsl(split.accent)[0], Number(wrapHue(hue + 210).toFixed(3)));
  }
});

test('text and interactive color pairs meet AA after export rounding', () => {
  for (const hex of ['#000000', '#ffffff', '#ffff00', '#2563eb', '#4f46e5', '#0f766e', '#be123c']) {
    for (const harmony of HARMONIES) {
      for (const dark of [false, true]) {
        for (const ratio of RATIOS) {
          const { tokens } = makeTheme(hex, harmony, dark, ratio);
          const check = (a, b, minimum) => assert.ok(contrast(hsl(tokens[a]), hsl(tokens[b])) >= minimum,
            `${hex} ${harmony} dark=${dark}: ${a} / ${b}`);
          check('navigation-foreground', 'navigation', 4.5);
          for (const surface of ['background', 'surface', 'surface-1']) {
            check('foreground', surface, 4.5);
            check('muted-foreground', surface, 4.5);
            check('border', surface, 3);
            check('primary', surface, 3);
            check('accent', surface, 3);
          }
          for (const role of ['primary', 'secondary', 'accent']) check(role, `${role}-foreground`, 4.5);
        }
      }
    }
  }
});

test('preview stylesheet contains both modes', () => {
  const light = makeTheme('#2563eb', 'split', false).tokens;
  const dark = makeTheme('#2563eb', 'split', true).tokens;
  const css = themeCss(light, dark);
  assert.match(css, /:root \{/);
  assert.match(css, /\.dark \{/);
  for (const role of Object.keys(light)) {
    assert.ok(css.includes(`--${role}: ${light[role]};`));
    assert.ok(css.includes(`--${role}: ${dark[role]};`));
  }
});

test('applied preference migrates legacy themes and validates layout and ratio', () => {
  const theme = { hex: '#ABCDEF', harmony: 'split', dark: true };
  assert.deepEqual(validTheme({ ...theme, preset: 'custom' }), { ...theme, hex: '#abcdef', layout: 'standard', ratio: '60-30-10' });
  for (const ratio of RATIOS) {
    assert.equal(validTheme({ ...theme, ratio, layout: 'bento' }).ratio, ratio);
  }
  assert.equal(validTheme({ ...theme, layout: 'invalid' }).layout, 'standard');
  for (const invalid of [{ ...theme, hex: '#a; }' }, { ...theme, harmony: 'other' }, { ...theme, dark: 'true' }, null]) {
    assert.equal(validTheme(invalid), null);
  }
});
