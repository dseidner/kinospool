// Validate classic scripts together in HTML order. Report locations in the original files.
import {readdirSync, readFileSync} from 'node:fs';
import {Linter} from 'eslint';
import js from '@eslint/js';
import globals from 'globals';

const html = readFileSync('web/index.html', 'utf8');
const files = [];
let line = 1, source = '';
for (const [, name] of html.matchAll(/<script src="\/static\/([^"]+\.js)"/g)) {
  const path = 'web/' + name;
  const code = readFileSync(path, 'utf8') + '\n;\n';
  files.push({path, line});
  line += code.split('\n').length - 1;
  source += code;
}
if (!files.length) throw Error('No classic scripts found');
const messages = new Linter().verify(source, {
  languageOptions: { sourceType: 'script', globals: globals.browser },
  rules: {
    ...js.configs.recommended.rules,
    // Assigning canvas.width to itself deliberately clears the canvas.
    'no-self-assign': ['error', {props: false}],
    'no-empty': ['error', {allowEmptyCatch: true}],
    'no-unused-vars': ['error', {args: 'none', caughtErrors: 'none'}],
  },
});
for (const msg of messages) {
  const file = files.findLast(f => f.line <= msg.line);
  console.error(`${file.path}:${msg.line - file.line + 1}:${msg.column} ${msg.message} (${msg.ruleId || 'syntax'})`);
}
if (messages.length) process.exitCode = 1;

// No :has() on an element that holds the month's clips. The browser then checks the whole page again at every change
// in it: one such rule on body made each click on a frame take 0.4 s. Set a class from the script instead.
const big = new Set(['html', 'body', 'main', '*', '.layout', '#days', '.days', '.day', '.clips']);
// The classes the scripts put on body and html are other names for them.
for (const [, args] of source.matchAll(/(?:document\.body|document\.documentElement|\broot)\.classList\.\w+\(([^)]*)/g))
  for (const [, name] of args.matchAll(/'([\w-]+)'/g)) big.add('.' + name);
for (const name of readdirSync('web').filter(f => f.endsWith('.css'))) {
  const css = readFileSync('web/' + name, 'utf8').replace(/\/\*[^]*?\*\//g, c => c.replace(/[^\n]/g, ' '));
  for (const {index} of css.matchAll(/:has\(/gi)) {
    const on = hasSubject(css, index);
    const parts = on.replace(/:not\([^()]*\)|\[[^\]]*\]/g, '').replace(/:root\b/g, ' html ').replace(/::?[\w-]+/g, ' ').match(/[.#]?[\w-]+|\*/g);
    // No name at all, or only div or section, matches the containers too.
    if (parts && !parts.some(p => big.has(p)) && !parts.every(p => p === 'div' || p === 'section')) continue;
    const before = css.slice(0, index).split('\n');
    console.error(`web/${name}:${before.length}:${before.at(-1).length + 1} :has() on ${on || 'any element'} restyles the whole page at every change. Set a class from the script instead (has-on-container)`);
    process.exitCode = 1;
  }
}
// What a :has() at this place is a condition on: the rest of its compound selector, or, inside :not() or :is(), the one around it.
function hasSubject(css, end) {
  let i = end, depth = 0, on = '';
  while (--i >= 0) {
    const c = css[i];
    if (c === ')') depth++;
    else if (c === '(') { if (depth) depth--; else if (on) break; else continue; }
    else if (!depth && /[\s>+~,{};]/.test(c)) {
      if (on) break;
      // First in its selector? Then an enclosing :not( or :is( carries on, also from later in its list.
      const list = css.slice(0, i + 1).match(/\([^(){};]*,\s*$|\(\s*$/);
      if (!list) break;
      i = list.index;
      continue;
    }
    on = c + on;
  }
  return on;
}
