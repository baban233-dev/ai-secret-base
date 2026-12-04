// Syntax-check a JS body with vm.Script; report the failing line.
// Usage: node syntaxcheck.js <js-file>
const fs = require('fs');
const vm = require('vm');
const code = fs.readFileSync(process.argv[2], 'utf8');
try {
  new vm.Script(code);
  console.log('SYNTAX_OK');
} catch (e) {
  let line = 0;
  const m = /:(\d+)\s*$/m.exec(e.stack || '') || /evalmachine\.<anonymous>:(\d+)/.exec(e.stack || '');
  if (m) line = parseInt(m[1], 10);
  console.log('SYNTAX_FAIL line=' + line + ' ' + e.constructor.name + ': ' + e.message);
}
