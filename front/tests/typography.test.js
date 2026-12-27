import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import postcss from 'postcss';

const styles = ['tokens', 'base', 'ui'].map(name =>
  postcss.parse(readFileSync(new URL(`../../prototype/${name}.css`, import.meta.url), 'utf8'))
);

test('Обе темы MMA сохраняют утверждённые шрифт и интервалы основного текста', () => {
  const expected = {
    '--font-main': 'Arial, "Liberation Sans", "Manrope"',
    '--font-body': 'var(--font-main), sans-serif',
    '--font-display': 'var(--font-body)',
    '--text-sm': '.875rem',
    '--body-size': 'var(--text-sm)',
    '--body-weight': '400',
    '--body-spacing': '.175em',
  };
  const body = {
    'font-family': 'var(--font-body)',
    'font-size': 'var(--body-size)',
    'font-weight': 'var(--body-weight)',
    'word-spacing': 'var(--body-spacing)',
    'letter-spacing': 'normal',
    'line-height': '1.6',
  };
  const seen = new Set();
  for (const sheet of styles) {
    sheet.walkRules(rule => {
      const settings = rule.selector.startsWith(':root') ? expected :
        rule.selectors.includes('body') ? body : null;
      if (!settings) return;
      rule.walkDecls(({prop, value}) => {
        if (!Object.hasOwn(settings, prop)) return;
        assert.equal(value, settings[prop], `${rule.selector} / ${prop}`);
        seen.add(prop);
      });
    });
  }
  assert.deepEqual(seen, new Set(Object.keys({...expected, ...body})));
});
