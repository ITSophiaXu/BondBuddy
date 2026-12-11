/** Host-observed reading ledger for file authoring.
 *
 * The worker derives entries only from shell commands that exited successfully, and stores
 * the ledger next to the sandbox working directory (host-reading.json in the attempt dir), outside
 * the model's readable and writable roots. It records which text inputs were printed, not
 * whether they were understood or are still in context. Model text never feeds the ledger.
 */
import { existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';

export const READING_LEDGER_FILE = 'host-reading.json';
export const READING_LEDGER_VERSION = 'host-reading-ledger-v1';
const MAX_ENTRIES = 64, MAX_RANGES = 16, MAX_SUMMARY_CHARS = 3000;
/** Line number used for "to end of file" ranges (cat, sed '$', tail -n +N). */
export const TO_END = Number.MAX_SAFE_INTEGER;

export type ReadingEntry = { lines: [number, number][]; reads: number };
export type ReadingLedger = { version: typeof READING_LEDGER_VERSION; entries: Record<string, ReadingEntry> };

// Inputs whose repeated full reads waste context. Materials are read through tools with their own cursors.
const TRACKED = /^(?:input\.json|task\.md|knowledge\/[A-Za-z0-9._-]+\.md|scratch\/[A-Za-z0-9._\/-]+\.(?:md|txt|json|jsonl|csv))$/;

export function emptyReadingLedger(): ReadingLedger { return { version: READING_LEDGER_VERSION, entries: {} }; }
export function readingLedgerPath(cwd: string): string { return resolve(cwd, '..', READING_LEDGER_FILE); }

function innerScript(command: string): string {
  const wrapped = /^\s*\/bin\/(?:ba)?sh\s+-l?c\s+(['"])([\s\S]*)\1\s*$/.exec(command);
  return wrapped ? wrapped[2] : command;
}
function tokens(segment: string): string[] {
  return (segment.match(/'[^']*'|"[^"]*"|[^\s'"]+/g) ?? []).map(t => /^(['"]).*\1$/s.test(t) ? t.slice(1, -1) : t);
}
function trackedPath(token: string, cwd: string): string | null {
  let path = token.replace(/\\/g, '/');
  for (const base of [cwd, resolve(cwd)]) {
    const root = base.replace(/\\/g, '/').replace(/\/$/, '') + '/';
    if (path.startsWith(root)) { path = path.slice(root.length); break; }
  }
  path = path.replace(/^\.\//, '');
  return TRACKED.test(path) && !path.split('/').includes('..') ? path : null;
}
function sedRange(script: string): [number, number] | null {
  const m = /^(\d+)(?:,(\d+|\$))?p$/.exec(script.trim());
  if (!m) return null;
  const start = Number(m[1]), end = m[2] === undefined ? start : m[2] === '$' ? TO_END : Number(m[2]);
  return start >= 1 && end >= start ? [start, end] : null;
}

/** Text reads that a successful command printed. Unknown or partial forms are ignored. */
export function readsFromCommand(command: string, cwd: string): { path: string; range: [number, number] }[] {
  if (typeof command !== 'string' || command.length > 64 * 1024) return [];
  const found: { path: string; range: [number, number] }[] = [];
  // Heredoc bodies are program text, never reads of the named files.
  const script = innerScript(command).replace(/<<-?\s*['"]?(\w+)['"]?[\s\S]*?^\s*\1\s*$/gm, '');
  for (const statement of script.split(/;|&&|\|\||\n/)) {
    const stages = statement.split('|').map(tokens).filter(stage => stage.length);
    if (!stages.length || stages.some(stage => stage.some(t => t === '>' || t === '>>' || /^\d?>/.test(t)))) continue;
    const [first, ...rest] = stages;
    const files = first.slice(1).filter(t => !t.startsWith('-')).map(t => trackedPath(t, cwd)).filter((p): p is string => !!p);
    let range: [number, number] | null = null;
    if (first[0] === 'cat' || first[0] === 'nl') range = [1, TO_END];
    else if (first[0] === 'sed' && first[1] === '-n' && first.length >= 4) range = sedRange(first[2]);
    else if (first[0] === 'head') {
      const n = first[1] === '-n' ? Number(first[2]) : /^-\d+$/.test(first[1] ?? '') ? Number(first[1].slice(1)) : first[1] === '-c' ? NaN : 10;
      range = Number.isSafeInteger(n) && n > 0 ? [1, n] : null;
    } else if (first[0] === 'tail' && first[1] === '-n' && /^\+\d+$/.test(first[2] ?? '')) range = [Number(first[2].slice(1)), TO_END];
    if (!range || !files.length) continue;
    // `cat file | sed -n 'a,bp'` and `nl -ba file | head -n N` narrow the printed range.
    // Any other filter (grep, wc, awk...) means the file itself was not printed.
    for (const stage of rest) {
      const narrowed = stage[0] === 'sed' && stage[1] === '-n' ? sedRange(stage[2] ?? '')
        : stage[0] === 'head' && stage[1] === '-n' && Number.isSafeInteger(Number(stage[2])) && Number(stage[2]) > 0 ? [1, Number(stage[2])] as [number, number] : null;
      if (!narrowed) { range = null; break; }
      range = [range[0] + narrowed[0] - 1, Math.min(range[1], range[0] + narrowed[1] - 1)];
    }
    if (range) for (const path of files) found.push({ path, range });
  }
  return found;
}

function merge(lines: [number, number][]): [number, number][] {
  const sorted = [...lines].sort((a, b) => a[0] - b[0]);
  const out: [number, number][] = [];
  for (const [s, e] of sorted) {
    const last = out[out.length - 1];
    if (last && s <= last[1] + 1) last[1] = Math.max(last[1], e); else out.push([s, e]);
  }
  return out.slice(0, MAX_RANGES);
}

/** Apply one successful command. Returns true when the ledger changed. */
export function recordReadingCommand(ledger: ReadingLedger, command: string, cwd: string): boolean {
  const reads = readsFromCommand(command, cwd);
  for (const { path, range } of reads) {
    const entry = ledger.entries[path] ?? (Object.keys(ledger.entries).length < MAX_ENTRIES ? (ledger.entries[path] = { lines: [], reads: 0 }) : null);
    if (!entry) continue;
    entry.reads++;
    entry.lines = merge([...entry.lines, range]);
  }
  return reads.length > 0;
}

function valid(value: unknown): value is ReadingLedger {
  const v = value as ReadingLedger;
  return !!v && v.version === READING_LEDGER_VERSION && !!v.entries && typeof v.entries === 'object' &&
    Object.entries(v.entries).every(([path, e]) => TRACKED.test(path) && Number.isSafeInteger(e?.reads) &&
      Array.isArray(e.lines) && e.lines.every(r => Array.isArray(r) && r.length === 2 && r.every(Number.isSafeInteger)));
}
/** Synchronous load/save for the worker's event callback (small file, one writer per attempt). */
export function loadReadingLedgerSync(cwd: string): ReadingLedger {
  try { const value = JSON.parse(readFileSync(readingLedgerPath(cwd), 'utf8')); return valid(value) ? value : emptyReadingLedger(); }
  catch { return emptyReadingLedger(); }
}
export function saveReadingLedgerSync(cwd: string, ledger: ReadingLedger): void {
  const path = readingLedgerPath(cwd), temporary = path + '.tmp';
  writeFileSync(temporary, JSON.stringify(ledger), { mode: 0o600 });
  renameSync(temporary, path);
}
export async function readReadingLedger(cwd: string): Promise<ReadingLedger | null> {
  const path = readingLedgerPath(cwd);
  if (!existsSync(path)) return null;
  try { const value = JSON.parse(await readFile(path, 'utf8')); return valid(value) ? value : null; } catch { return null; }
}

/** Bounded, explicitly untrusted-by-construction summary for status and SessionStart. */
export function formatReadingLedger(ledger: ReadingLedger | null): string | null {
  const entries = ledger ? Object.entries(ledger.entries) : [];
  if (!entries.length) return null;
  const describe = ([path, e]: [string, ReadingEntry]) => {
    const whole = e.lines.length === 1 && e.lines[0][0] === 1 && e.lines[0][1] === TO_END;
    const ranges = whole ? 'whole file' : e.lines.map(([s, t]) => t === TO_END ? `lines ${s}-end` : `lines ${s}-${t}`).join(', ');
    return `${path}: ${ranges} (printed ${e.reads}x)`;
  };
  let text = 'BB_HOST_OBSERVED_READS_V1: the host recorded these text reads from commands that exited successfully in this attempt. '
    + 'They show what was printed, not what was understood or is still in context. Do not re-read these files in full to re-initialise; '
    + 'use your checkpoint and re-open only a specific range or grep a specific rule you still need.\n';
  for (const line of entries.map(describe)) {
    if (text.length + line.length + 1 > MAX_SUMMARY_CHARS) { text += '- (further entries omitted)\n'; break; }
    text += '- ' + line + '\n';
  }
  return text.trimEnd();
}
