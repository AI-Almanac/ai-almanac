import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { collect, plan, render, previous, instructions, schema } from './review.mjs';

const run = (...args) => execFileSync('git', args, { encoding: 'utf8' }).trim();
const cases = JSON.parse(readFileSync(new URL('../evals/review/cases.json', import.meta.url)));
const coverage = (path) => ({
  path,
  status: 'covered',
  line: 1,
  evidence: 'Traced the changed handler to its consumer.',
});
const report = (state, entries = state.files.map(coverage), findings = []) =>
  JSON.stringify({
    head: state.head,
    role: state.role,
    coverage: entries,
    findings,
    resolved: '',
  });

for (const { pr, commit, omitted, expect } of cases) {
  test('historical scope and partial review #' + pr, () => {
    const base = run('rev-parse', commit + '^');
    for (const role of ['general', 'frontend']) {
      const state = plan(role, base, commit, []);
      for (const path of omitted) assert.ok(state.files.includes(path), path);
      assert.ok(!state.files.includes('web/package-lock.json'));
      assert.ok(!JSON.stringify(state).includes(expect));
      assert.ok(!instructions(state).includes('#' + pr));
      const partial = collect(
        state,
        report(
          state,
          state.files
            .filter((p) => !omitted.includes(p))
            .map((path) => {
              const patch = run('diff', '--no-renames', '-U0', base, commit, '--', path);
              const h = patch.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,(\d+))? @@/m);
              return { ...coverage(path), line: Number(h[3] === '0' ? h[1] : h[2]) };
            }),
        ),
      );
      assert.deepEqual(partial.missing.sort(), [...omitted].sort());
      assert.doesNotMatch(render(state, partial), /No findings|coverage-v2/);
    }
  });
}

test('coverage authority, incremental omissions and rebases', async (t) => {
  const original = process.cwd();
  const dir = mkdtempSync(join(tmpdir(), 'coverage-'));
  process.chdir(dir);
  t.after(() => {
    process.chdir(original);
    rmSync(dir, { recursive: true, force: true });
  });
  run('init', '-q');
  function commit(path, text) {
    writeFileSync(path, text);
    run('add', '--', path);
    run(
      '-c',
      'user.name=Test',
      '-c',
      'user.email=test@example.org',
      '-c',
      'commit.gpgsign=false',
      'commit',
      '-qm',
      'change',
    );
    return run('rev-parse', 'HEAD');
  }
  const base = commit('README.md', 'base');
  mkdirSync('web/src', { recursive: true });
  mkdirSync('web/tests');
  const file = 'web/src/ui.ts',
    other = 'web/tests/ui.test.ts';
  const docs = commit('README.md', 'change');
  assert.deepEqual(plan('general', base, docs, []).files, []);
  const simple = commit(file, 'export const x = 1;');
  assert.deepEqual(plan('frontend', base, simple, []).files, []);
  const head = commit(file, 'onwheel = change;');
  const state = plan('frontend', base, head, []);
  assert.deepEqual(state.files, [file]);
  assert.deepEqual(plan('security', base, head, []).files, []);
  const complete = collect(state, report(state));
  const marker = { body: render(state, complete) };
  assert.match(marker.body, /No findings/);
  assert.deepEqual(plan('frontend', base, head, [marker]).files, []);
  assert.deepEqual(plan('general', base, head, [marker]).files, [file]);
  for (const body of [
    marker.body + 'edited',
    '<!-- reviewed: ' + head + ' -->',
    marker.body.replace('Traced', 'Skipped'),
  ])
    assert.equal(previous([{ body }], 'frontend', base, head).since, null);
  for (const bad of [
    undefined,
    '',
    'null',
    '{',
    '{}',
    report({ ...state, head: base }),
    report({ ...state, role: 'security' }),
    report(state, []),
    report(state, [coverage(file), coverage(file)]),
    report(state, [coverage(other)]),
    report(state, [{ ...coverage(file), status: 'partial' }]),
    report(state, [{ ...coverage(file), line: 100 }]),
    report(state, [{ ...coverage(file), evidence: 'ok' }]),
    report(state, undefined, [{}]),
  ]) {
    const partial = collect(state, bad);
    assert.deepEqual(partial.missing, [file]);
    assert.doesNotMatch(render(state, partial), /No findings|coverage-v2/);
  }
  const next = commit(other, 'test();');
  const incremental = plan('frontend', base, next, [marker]);
  assert.deepEqual(incremental.files, [other]);
  const partial = { body: render(incremental, collect(incremental, '')) };
  const latest = commit(file, 'onwheel = render;');
  const retry = plan('frontend', base, latest, [marker, partial]);
  assert.deepEqual(retry.files, [file, other]);
  const finding = {
    path: file,
    line: 1,
    side: 'RIGHT',
    detail: 'Expensive redraw on every wheel. Coalesce it.',
    severity: 'Major',
    preexisting: false,
  };
  for (const invalid of [{ line: 99 }, { side: 'LEFT' }, { side: 'bogus' }]) {
    assert.ok(collect(state, report(state, undefined, [{ ...finding, ...invalid }])).invalid);
  }
  const deleted = plan('general', latest, commit(file, ''), []);
  assert.deepEqual(
    collect(deleted, report(deleted, undefined, [{ ...finding, side: 'LEFT' }])).missing,
    [],
  );
  assert.ok(collect(deleted, report(deleted, undefined, [finding])).invalid);
  assert.deepEqual(schema.properties.coverage.items.properties.evidence, { type: 'string' });
  for (const [status, evidence] of [
    ['covered', 'CSS.'],
    ['covered', ' CSS.        '],
    ['partial', 'Not read.'],
    ['covered', 'The HTML comment starts with <!-- here.'],
  ]) {
    const weak = { ...coverage(other), status, evidence };
    const result = collect(retry, report(retry, [coverage(file), weak], [finding]));
    assert.deepEqual(result.missing, [other]);
    assert.deepEqual(result.findings, [finding]);
    assert.doesNotMatch(render(retry, result), /coverage-v2|No findings/);
    const outstanding = { ...retry, files: result.missing };
    const repaired = collect(outstanding, report(outstanding), result);
    assert.deepEqual(repaired.missing, []);
    assert.deepEqual(repaired.coverage, [coverage(file), coverage(other)]);
    assert.deepEqual(repaired.findings, [finding]);
  }
  const weakFinding = { ...finding, path: other, detail: 'Broken.' };
  const repair = collect(retry, report(retry, undefined, [finding, weakFinding]));
  assert.deepEqual(repair.missing, [other]);
  assert.deepEqual(repair.findings, [finding]);
  assert.doesNotMatch(render(retry, repair), /coverage-v2|No findings|Broken\./);
  const repairedState = { ...retry, files: repair.missing };
  const fixed = { ...weakFinding, detail: 'This change drops the last comparison row.' };
  const completeRepair = collect(repairedState, report(repairedState, undefined, [fixed]), repair);
  assert.deepEqual(completeRepair.missing, []);
  assert.deepEqual(completeRepair.findings, [finding, fixed]);
  const first = collect(retry, report(retry, [coverage(file)], [finding]));
  assert.deepEqual(first.missing, [other]);
  const narrow = { ...retry, files: first.missing };
  assert.deepEqual(collect(narrow, report(narrow, [coverage(file)]), first).missing, [other]);
  const done = collect(narrow, report(narrow), first);
  assert.deepEqual(done.missing, []);
  assert.match(render(retry, done), /Expensive redraw/);
  const latestMarker = { body: render(retry, done) };
  assert.equal(previous([latestMarker], 'frontend', base, head).since, null);
  assert.equal(previous([latestMarker], 'frontend', docs, latest).since, null);
  assert.equal(previous([latestMarker], 'frontend', base, latest).since, latest);
});

test('security includes runtime, package and build inputs outside the server', (t) => {
  const original = process.cwd();
  const dir = mkdtempSync(join(tmpdir(), 'security-scope-'));
  process.chdir(dir);
  t.after(() => {
    process.chdir(original);
    rmSync(dir, { recursive: true, force: true });
  });
  run('init', '-q');
  const commit = () => {
    run('add', '.');
    run(
      '-c',
      'user.name=Test',
      '-c',
      'user.email=test@example.org',
      '-c',
      'commit.gpgsign=false',
      'commit',
      '--allow-empty',
      '-qm',
      'change',
    );
    return run('rev-parse', 'HEAD');
  };
  const base = commit();
  const sensitive = [
    'src/ai_almanac/paths.py',
    'src/ai_almanac/settings.py',
    'src/ai_almanac/envs/forecast_entrypoint.py',
    'packages/ai-almanac-tools/src/files.py',
    '.dockerignore',
    'web/.dockerignore',
    'Dockerfile.stage',
    'web/Dockerfile.dev',
    'compose.test.yml',
    'pyproject.toml',
    'web/src/lib/auth.ts',
    'web/src/lib/api/core.ts',
    'web/src/lib/account.svelte.ts',
    'web/src/routes/callback/+page.svelte',
    'web/package.json',
  ];
  for (const path of [...sensitive, 'README.md', 'web/src/view.svelte', 'web/package-lock.json']) {
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, 'changed');
  }
  const head = commit();
  const state = plan('security', base, head, []);
  assert.deepEqual(state.files, sensitive.sort());
  const body = render(state, collect(state, report(state)));
  assert.deepEqual(plan('security', base, head, [{ body }]).files, []);
  const legacy = body.replace('coverage-v3', 'coverage-v2');
  assert.deepEqual(plan('security', base, head, [{ body: legacy }]).files, sensitive);
});

test('runner publishes threads before the marker, fails closed on stale or missing results', (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'review-runner-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const script = new URL('review.mjs', import.meta.url).pathname;
  const shell = new URL('prepare-review-inputs.sh', import.meta.url).pathname;
  const env = {
    ...process.env,
    PATH: dir + ':' + process.env.PATH,
    PR: '42',
    ROLE: 'general',
    GITHUB_REPOSITORY: 'org/repo',
    GITHUB_OUTPUT: join(dir, 'outputs'),
    GITHUB_STEP_SUMMARY: join(dir, 'summary'),
  };
  const invoke = (cmd, ...args) =>
    execFileSync(cmd, args, { cwd: dir, env, encoding: 'utf8', stdio: 'pipe' }).trim();
  const git = (...args) => invoke('git', ...args);
  // The stub receives literal API payloads. It has no GitHub credentials.
  writeFileSync(
    join(dir, 'gh'),
    `#!/usr/bin/env bash
set -eu
case "$2" in
  --paginate) printf '%s' "\${PREVIOUS:-}" ;;
  */pulls/42) jq -n --arg head "\${LIVE_HEAD:-$HEAD_SHA}" '{head:{sha:$head}}' ;;
  */pulls/42/comments*)
    [[ "$3" == --paginate && "$4" == --slurp ]] || exit 1
    if [[ -f inline ]]; then
      jq '[[], [.comments[] + {user:{login:"github-actions[bot]"},original_commit_id:.commit_id}]]' inline
    else
      echo '[[]]'
    fi ;;
  */pulls/42/reviews)
    if [[ -f fail-inline ]]; then exit 1; fi
    if [[ -f reject-b ]]; then
      cat > batch
      if jq -e 'any(.comments[]; .path == "b.js")' batch >/dev/null; then
        if [[ -f server-error ]] && jq -e '.comments | length == 1' batch >/dev/null; then
          echo 'gh: private diagnostic (HTTP 500)' >&2
          exit 1
        fi
        echo 'gh: private diagnostic (HTTP 422)' >&2
        exit 1
      fi
      tee inline < batch
      exit 0
    fi
    echo post >> attempts
    tee inline ;;
  */issues/42/comments)
    if [[ -f fail-summary ]]; then exit 1; fi
    jq '. + {id:123,user:{login:"github-actions[bot]"},html_url:"example"}' | tee posted ;;
  */issues/comments/123)
    [[ "$3" == --method && "$4" == PATCH ]] || exit 1
    jq '. + {id:123,user:{login:"github-actions[bot]"},html_url:"example"}' | tee updated ;;
  *) exit 1 ;;
esac
`,
    { mode: 0o755 },
  );
  git('init', '-q');
  const commit = () => {
    git(
      '-c',
      'user.name=Test',
      '-c',
      'user.email=test@example.org',
      '-c',
      'commit.gpgsign=false',
      'commit',
      '-qm',
      'test',
    );
    return git('rev-parse', 'HEAD');
  };
  writeFileSync(join(dir, 'a.js'), 'old');
  git('add', 'a.js');
  env.BASE_SHA = commit();
  writeFileSync(join(dir, 'a.js'), 'new');
  writeFileSync(join(dir, 'b.js'), 'another');
  git('add', 'a.js', 'b.js');
  env.HEAD_SHA = commit();
  function prepare() {
    rmSync(join(dir, '.pr-review'), { recursive: true, force: true });
    invoke('bash', shell);
  }
  const get = (name) => JSON.parse(readFileSync(join(dir, name)));
  env.BOOTSTRAP_VERIFIED = 'true';
  prepare();
  assert.match(readFileSync(env.GITHUB_OUTPUT, 'utf8'), /verified all three bootstrap/);
  const state = get('.pr-review/scope.json');
  const patch = readFileSync(join(dir, '.pr-review/review.diff'), 'utf8');
  assert.match(patch, /LEFT 1 \| -old/);
  assert.match(patch, /RIGHT 1 \| \+new/);
  assert.match(patch, /RIGHT 1 \| \+another/);
  const finding = {
    path: 'a.js',
    line: 1,
    side: 'LEFT',
    detail: 'Removing this check breaks input handling.',
    severity: 'Major',
    preexisting: false,
  };
  env.REPORT = report(
    state,
    [coverage('a.js'), { ...coverage('b.js'), status: 'partial' }],
    [finding],
  );
  invoke('node', script, 'followup');
  const focus = get('.pr-review/scope.json');
  assert.deepEqual(focus.files, ['b.js']);
  assert.doesNotMatch(readFileSync(join(dir, '.pr-review/review.diff'), 'utf8'), /a\.js/);
  assert.doesNotMatch(readFileSync(join(dir, '.pr-review/full.diff'), 'utf8'), /a\.js/);
  env.REPORT = report(focus);
  env.LIVE_HEAD = env.BASE_SHA;
  assert.throws(() => invoke('node', script, 'publish'), /Superseded/);
  delete env.LIVE_HEAD;
  writeFileSync(join(dir, 'fail-inline'), '');
  assert.throws(() => invoke('node', script, 'publish'), /Could not confirm inline/);
  assert.match(get('posted').body, /Partial[\s\S]*Removing this check/);
  assert.doesNotMatch(get('posted').body, /coverage-v2/);
  rmSync(join(dir, 'fail-inline'));
  writeFileSync(join(dir, 'fail-summary'), '');
  assert.throws(() => invoke('node', script, 'publish'), /issues\/42\/comments/);
  rmSync(join(dir, 'fail-summary'));
  invoke('node', script, 'publish');
  assert.equal(readFileSync(join(dir, 'attempts'), 'utf8'), 'post\n');
  assert.equal(get('inline').comments[0].side, 'LEFT');
  const posted = get('posted');
  assert.match(posted.body, /coverage-v2/);
  assert.equal(posted.body.match(/b\.js:1/g).length, 1);
  assert.doesNotMatch(posted.body, /- partial/);
  rmSync(join(dir, 'inline'));
  writeFileSync(join(dir, 'reject-b'), '');
  env.REPORT = report(focus, undefined, [{ ...finding, path: 'b.js', side: 'RIGHT' }]);
  assert.throws(() => invoke('node', script, 'publish'), /Could not confirm inline/);
  assert.deepEqual(
    get('inline').comments.map((c) => c.path),
    ['a.js'],
  );
  assert.match(get('posted').body, /Partial[\s\S]*b\.js:1 \(RIGHT\) with HTTP 422/);
  assert.doesNotMatch(get('posted').body, /coverage-v2|private diagnostic/);
  writeFileSync(join(dir, '.pr-review/comments.json'), JSON.stringify([get('posted')]));
  rmSync(join(dir, 'posted'));
  assert.throws(() => invoke('node', script, 'publish'), /Identical partial review/);
  assert.throws(() => get('posted'), { code: 'ENOENT' });
  env.REPORT = report(
    focus,
    [{ ...coverage('b.js'), evidence: 'Checked the input guard again on the new path.' }],
    [{ ...finding, path: 'b.js', side: 'RIGHT', detail: 'This guard also rejects valid input.' }],
  );
  assert.throws(() => invoke('node', script, 'publish'), /Could not confirm inline/);
  assert.match(
    get('updated').body,
    /Partial[\s\S]*rejects valid input[\s\S]*Checked the input guard/,
  );
  assert.doesNotMatch(get('updated').body, /coverage-v2/);
  assert.throws(() => get('posted'), { code: 'ENOENT' });
  rmSync(join(dir, 'inline'));
  writeFileSync(join(dir, 'server-error'), '');
  assert.throws(() => invoke('node', script, 'publish'), /Could not confirm inline/);
  assert.match(get('posted').body, /Partial[\s\S]*HTTP 500/);
  assert.doesNotMatch(get('posted').body, /coverage-v2|private diagnostic/);
  assert.doesNotMatch(readFileSync(env.GITHUB_STEP_SUMMARY, 'utf8'), /private diagnostic/);
  rmSync(join(dir, 'server-error'));
  rmSync(join(dir, 'reject-b'));
  invoke('node', script, 'publish');
  assert.deepEqual(
    get('inline').comments.map((c) => c.path),
    ['b.js'],
  );
  assert.match(get('posted').body, /coverage-v2/);
  prepare();
  env.REPORT = '';
  invoke('node', script, 'followup');
  assert.throws(() => invoke('node', script, 'publish'), /Incomplete review/);
  assert.doesNotMatch(get('posted').body, /coverage-v2|No findings/);
  env.PREVIOUS = JSON.stringify(posted);
  prepare();
  assert.match(readFileSync(env.GITHUB_OUTPUT, 'utf8'), /skip=true\n$/);
});
