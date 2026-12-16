// Export a clean historical source tree. Never give the reviewer this script,
// the grading file, git history or access to post on the original PR.
import { execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, copyFileSync, writeFileSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { instructions, plan, schema } from '../../scripts/review.mjs';

const examples = JSON.parse(readFileSync(new URL('cases.json', import.meta.url)));
const [number, role = 'frontend'] = process.argv.slice(2);
const example = examples.find((c) => String(c.pr) === number);
if (!example || !['general', 'frontend'].includes(role))
  throw Error('Expected 416, 422 or 423 and general or frontend');
const head = example.commit;
const base = execFileSync('git', ['rev-parse', head + '^'], { encoding: 'utf8' }).trim();
const state = plan(role, base, head, []);
const dir = mkdtempSync(join(tmpdir(), 'source-'));
const archive = execFileSync('git', ['archive', head], { maxBuffer: 256 * 1024 * 1024 });
execFileSync('tar', ['-xf', '-', '-C', dir], { input: archive });
const out = join(dir, '.pr-review');
mkdirSync(out);
copyFileSync('REVIEW.md', join(out, 'rubric.md'));
writeFileSync(join(out, 'scope.json'), JSON.stringify(state, null, 2));
writeFileSync(
  join(out, 'review.diff'),
  execFileSync('git', ['diff', '--no-renames', base, head, '--', ...state.files], {
    maxBuffer: 32 * 1024 * 1024,
  }),
);
writeFileSync(join(out, 'instructions.txt'), instructions(state));
writeFileSync(join(out, 'schema.json'), JSON.stringify(schema));
copyFileSync(join(out, 'review.diff'), join(out, 'full.diff'));
console.log(dir);
