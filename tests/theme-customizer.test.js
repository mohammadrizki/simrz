import assert from 'node:assert/strict';
import test from 'node:test';
import { contrast, hexToHsl, makeTheme, themeCss, wrapHue } from '../src/theme-customizer/colors.js';

import { validTheme } from '../src/theme-customizer/preferences.js';

const hsl = (value) => value.match(/[\d.]+/g).map(Number);

test('harmonies preserve the hue offsets through contrast adjustments', () => {
  for (const dark of [false, true]) {
    const hue = hexToHsl('#2563eb')[0];
    const complementary = makeTheme('#2563eb', 'complementary', dark).tokens;
    const split = makeTheme('#2563eb', 'split', dark).tokens;
    assert.equal(hsl(complementary.accent)[0], Number(wrapHue(hue + 180).toFixed(3)));
    assert.equal(hsl(split.secondary)[0], Number(wrapHue(hue + 150).toFixed(3)));
    assert.equal(hsl(split.accent)[0], Number(wrapHue(hue + 210).toFixed(3)));
  }
});

test('text and interactive color pairs meet AA after export rounding', () => {
  for (const hex of ['#000000', '#ffffff', '#ffff00', '#2563eb', '#4f46e5', '#0f766e', '#be123c']) {
    for (const harmony of ['complementary', 'split']) {
      for (const dark of [false, true]) {
        const { tokens } = makeTheme(hex, harmony, dark);
        const check = (a, b, minimum) => assert.ok(contrast(hsl(tokens[a]), hsl(tokens[b])) >= minimum,
          `${hex} ${harmony} dark=${dark}: ${a} / ${b}`);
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

test('applied preference accepts only a color, harmony and boolean mode', () => {
  const theme = { hex: '#ABCDEF', harmony: 'split', dark: true };
  assert.deepEqual(validTheme({ ...theme, preset: 'custom' }), { ...theme, hex: '#abcdef' });
  for (const invalid of [{ ...theme, hex: '#a; }' }, { ...theme, harmony: 'other' }, { ...theme, dark: 'true' }, null]) {
    assert.equal(validTheme(invalid), null);
  }
});
