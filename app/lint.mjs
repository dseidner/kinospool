// Validate classic scripts together in HTML order. Report locations in the original files.
import {readFileSync} from 'node:fs';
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
