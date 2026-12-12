import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { emptyReadingLedger, formatReadingLedger, loadReadingLedgerSync, readReadingLedger, readingLedgerPath, readsFromCommand,
  recordReadingCommand, saveReadingLedgerSync, TO_END } from './authoring-reading-ledger.js';
import { sessionStartFeedback } from './file-authoring-session-start.js';

const cwd = '/var/lib/bondbuddy/parse-staging/file-authoring/attempt-2REHpr/cwd';

test('reads are derived from the command forms seen in real authoring runs', () => {
  // DeepSeek: whole-file cat, then a range, then cd-prefixed absolute workspace.
  assert.deepEqual(readsFromCommand("/bin/bash -lc 'cat knowledge/k0.md'", cwd), [{ path: 'knowledge/k0.md', range: [1, TO_END] }]);
  assert.deepEqual(readsFromCommand(`/bin/bash -lc "cd ${cwd}; sed -n '100,260p' knowledge/k0.md"`, cwd), [{ path: 'knowledge/k0.md', range: [100, 260] }]);
  assert.deepEqual(readsFromCommand(`/bin/bash -lc "cat knowledge/k1.md; echo '===== K2 ====='; cat ${cwd}/knowledge/k2.md"`, cwd),
    [{ path: 'knowledge/k1.md', range: [1, TO_END] }, { path: 'knowledge/k2.md', range: [1, TO_END] }]);
  // GPT: labelled pages.
  assert.deepEqual(readsFromCommand(`/bin/bash -lc "echo '---- knowledge/k0.md lines 1–175 ----'; sed -n '1,175p' knowledge/k0.md"`, cwd),
    [{ path: 'knowledge/k0.md', range: [1, 175] }]);
  assert.deepEqual(readsFromCommand("/bin/bash -lc 'cat input.json'", cwd), [{ path: 'input.json', range: [1, TO_END] }]);
  // allow_login_shell=false runs commands as non-login `bash -c`.
  assert.deepEqual(readsFromCommand("/bin/bash -c \"sed -n '1,150p' knowledge/k2.md\"", cwd), [{ path: 'knowledge/k2.md', range: [1, 150] }]);
  assert.deepEqual(readsFromCommand("/bin/bash -lc 'nl -ba knowledge/k0.md | sed -n \"40,60p\"'", cwd), [{ path: 'knowledge/k0.md', range: [40, 60] }]);
  assert.deepEqual(readsFromCommand("/bin/bash -lc 'head -n 80 scratch/m0_paragraphs.txt'", cwd), [{ path: 'scratch/m0_paragraphs.txt', range: [1, 80] }]);
  assert.deepEqual(readsFromCommand("/bin/bash -lc 'tail -n +200 scratch/recon_dump.txt'", cwd), [{ path: 'scratch/recon_dump.txt', range: [200, TO_END] }]);
});

test('non-reads are ignored: filters, counts, redirects, heredoc bodies, untracked paths', () => {
  for (const command of [
    "/bin/bash -lc 'wc -l knowledge/k0.md'",
    "/bin/bash -lc 'cat knowledge/k0.md | grep 募集资金'",
    "/bin/bash -lc 'cat knowledge/k0.md > scratch/copy.md'",
    "/bin/bash -lc \"python3 - <<'EOF'\nprint(open('knowledge/k0.md').read())\nEOF\"",
    "/bin/bash -lc 'cat /etc/passwd'",
    "/bin/bash -lc 'cat ../outside/knowledge/k0.md'",
    "/bin/bash -lc 'cat materials/m0.docx'",
    "/bin/bash -lc 'head -c 2000 scratch/direct-material-index.jsonl'",
  ]) assert.deepEqual(readsFromCommand(command, cwd), [], command);
});

test('ledger merges ranges, counts repeated prints and formats a bounded summary', () => {
  const ledger = emptyReadingLedger();
  for (const command of ["/bin/bash -lc 'cat knowledge/k0.md'", "/bin/bash -lc \"sed -n '60,200p' knowledge/k0.md\"",
    "/bin/bash -lc \"sed -n '1,150p' knowledge/k1.md\"", "/bin/bash -lc \"sed -n '151,300p' knowledge/k1.md\"", "/bin/bash -lc 'cat input.json'"])
    assert.equal(recordReadingCommand(ledger, command, cwd), true);
  assert.equal(recordReadingCommand(ledger, "/bin/bash -lc 'ls -la'", cwd), false);
  assert.deepEqual(ledger.entries['knowledge/k0.md'], { lines: [[1, TO_END]], reads: 2 });
  assert.deepEqual(ledger.entries['knowledge/k1.md'], { lines: [[1, 300]], reads: 2 });
  const text = formatReadingLedger(ledger)!;
  assert.match(text, /^BB_HOST_OBSERVED_READS_V1/);
  assert.match(text, /knowledge\/k0\.md: whole file \(printed 2x\)/);
  assert.match(text, /knowledge\/k1\.md: lines 1-300 \(printed 2x\)/);
  assert.match(text, /input\.json: whole file/);
  assert.match(text, /Do not re-read these files in full/);
  assert.equal(formatReadingLedger(emptyReadingLedger()), null);
  assert.equal(formatReadingLedger(null), null);
  const many = emptyReadingLedger();
  for (let i = 0; i < 200; i++) recordReadingCommand(many, `/bin/bash -lc 'cat scratch/part-${i}-${'x'.repeat(40)}.txt'`, cwd);
  assert.ok(Object.keys(many.entries).length <= 64);
  assert.ok(formatReadingLedger(many)!.length <= 3100);
});

test('ledger persists beside the sandbox cwd and is attached after compaction', async () => {
  const attempt = await mkdtemp(join(tmpdir(), 'bb-reading-ledger-'));
  const root = join(attempt, 'cwd');
  try {
    await mkdir(root);
    assert.equal(readingLedgerPath(root), join(attempt, 'host-reading.json'));
    assert.equal(await readReadingLedger(root), null);
    const ledger = loadReadingLedgerSync(root);
    recordReadingCommand(ledger, "/bin/bash -lc 'cat knowledge/k0.md'", root);
    saveReadingLedgerSync(root, ledger);
    assert.deepEqual(loadReadingLedgerSync(root), ledger);
    // A tampered or foreign file is ignored rather than trusted.
    await writeFile(join(attempt, 'host-reading.json'), JSON.stringify({ version: 'host-reading-ledger-v1', entries: { '/etc/passwd': { lines: [], reads: 1 } } }));
    assert.equal(await readReadingLedger(root), null);
    saveReadingLedgerSync(root, ledger);
    await writeFile(join(root, 'input.json'), JSON.stringify({ version: 'codex-file-input-v1' }));
    const brief = async () => JSON.stringify({ version: 'file-authoring-continuation-v1', status: 'missing' });
    const compacted = await sessionStartFeedback(root, 'compact', brief) as { hookSpecificOutput: { additionalContext: string } };
    assert.match(compacted.hookSpecificOutput.additionalContext, /BB_HOST_OBSERVED_READS_V1[\s\S]*knowledge\/k0\.md: whole file/);
    const failing = await sessionStartFeedback(root, 'compact', brief, async () => { throw Error('unreadable'); }) as { hookSpecificOutput: { additionalContext: string } };
    assert.doesNotMatch(failing.hookSpecificOutput.additionalContext, /BB_HOST_OBSERVED_READS_V1/, 'a ledger failure never blocks SessionStart');
  } finally { await rm(attempt, { recursive: true, force: true }); }
});
