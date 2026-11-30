import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';

const requireContracts = createRequire(new URL('../../../packages/contracts/package.json', import.meta.url));
const Ajv2020 = requireContracts('ajv/dist/2020.js').default;
const engine = new Ajv2020({ allErrors: true, strict: true, allowUnionTypes: true, validateFormats: false, addUsedSchema: false });
const compiled = new WeakMap();
const known = new Map();

export function loadSchema(version) {
  if (!/^[a-z][a-z0-9-]*-v[1-9][0-9]*$/u.test(version)) throw new Error('EVAL_SCHEMA_UNKNOWN');
  if (!known.has(version)) {
    const url = new URL('../schemas/' + version + '.json', import.meta.url);
    known.set(version, JSON.parse(readFileSync(url, 'utf8')));
  }
  return known.get(version);
}

export function validate(schema, value) {
  if (!compiled.has(schema)) compiled.set(schema, engine.compile(schema));
  const run = compiled.get(schema);
  if (run(value)) return [];
  return run.errors.map(error => (error.instancePath || '/') + ' ' + error.keyword);
}

export function assertValid(schema, value) {
  const errors = validate(schema, value);
  if (errors.length) throw new Error('EVAL_SCHEMA_INVALID ' + errors.join(', '));
  return value;
}
