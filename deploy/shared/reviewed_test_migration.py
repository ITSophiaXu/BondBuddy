#!/usr/bin/env python3
"""Explicit, administrator-reviewed additive migrations for the shared test site only."""
import argparse
import copy
import contextlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid
import importlib.util
spec = importlib.util.spec_from_file_location("compose_adapter", Path(__file__).with_name("compose_adapter.py"))
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)

g = a.g


def approved(adapter, batch, current=True):
    g.require(a.self_service(adapter.cfg) and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', batch or ''), 'Reviewed test batch required')
    directory = Path(adapter.cfg['reviewed_migrations_directory'])
    path = directory / (batch + '.json')
    g.trusted_path(path)
    record = g.read_json(path)
    g.require(record.get('environment') == 'test' and record.get('origin') == adapter.cfg['origin'] and
              record.get('backward_compatible') is True and record.get('user_authorization_reference'), 'Test migration review is incomplete')
    commit = record.get('commit', '')
    g.require(g.SHA.fullmatch(commit), 'Reviewed full commit required')
    policy = g.read_json(adapter.cfg['gate_policy'])
    g.require(policy['environment'] == 'test' and policy['integration_ref'] == g.REFS['test'], 'Test policy required')
    g.require(g.git(adapter.repo, 'remote', 'get-url', 'origin') in g.ORIGINS, 'Unexpected source origin')
    if current:
        g.git(adapter.repo, 'fetch', '--no-tags', 'origin', policy['integration_ref'])
        g.require(g.git(adapter.repo, 'rev-parse', 'FETCH_HEAD^{commit}') == commit, 'Review latest merged test/staging before migration')
    files = record.get('migrations', {})
    g.require(isinstance(files, dict) and 1 <= len(files) <= 10, 'Explicit migration list required')
    statements = []
    for filename, digest in sorted(files.items()):
        g.require(re.fullmatch(r'[0-9]{4}_[a-z0-9_]+\.sql', filename) and g.DIGEST.fullmatch(digest or ''), 'Invalid migration identity')
        data = a.execute(['git', '-C', adapter.repo, 'show', commit + ':db/migrations/' + filename])
        g.require(a.sha(data) == digest, 'Reviewed migration bytes changed')
        statements.extend([data.decode('utf-8'), "INSERT INTO bb_schema_migrations(filename) VALUES ('" + filename + "');"])
    sql = "SET lock_timeout='5s'; SET statement_timeout='60s';\n" + '\n'.join(statements)
    return record, sql


def apply_sql(adapter, container, sql):
    # One transaction for the whole reviewed batch. Errors cannot leave half a batch.
    a.execute(['docker', 'exec', '-i', container, 'psql', '-X', '-q', '--single-transaction', '-v', 'ON_ERROR_STOP=1',
               '-U', 'bondbuddy', '-d', 'bondbuddy', '-f', '-'], sql.encode(), timeout=180)


def restored_sql(decoded):
    # Match the already verified test backup restore: historical SQL functions
    # resolve unqualified public tables while restoring generated/check values.
    reset = b"SELECT pg_catalog.set_config('search_path', '', false);"
    g.require(decoded.count(reset) == 1, 'Unexpected restore search_path preamble')
    return decoded.replace(reset, b"SELECT pg_catalog.set_config('search_path', 'public', false);")


def schema_dump(adapter, container):
    return a.execute(['docker', 'exec', container, 'pg_dump', '-U', 'bondbuddy', '-d', 'bondbuddy',
                      '--schema-only', '--no-owner', '--no-privileges']).decode()


def stable_dump(dump):
    return '\n'.join(line for line in dump.splitlines() if not line.startswith(('\\restrict ', '\\unrestrict ', '-- Started on:', '-- Completed on:')))


def schema_fingerprint(dump, migrations):
    return g.digest({'schema': stable_dump(dump), 'migrations': migrations})


def canonical_objects(dump):
    # Sort complete pg_dump objects, preserving every SQL token and column order.
    text = re.sub(r'\n--\n-- PostgreSQL database dump complete\n--\n?', '\n', stable_dump(dump)).strip()
    parts = re.split(r'(?m)(?=^--\n-- Name: [^\n]+; Type: [^\n]+; Schema: [^\n]+; Owner: [^\n]+\n--\n)', text)
    g.require(len(parts) > 1, 'Schema dump object boundaries are missing')
    return [parts[0].strip(), sorted(part.strip() for part in parts[1:])]


@contextlib.contextmanager
def isolated_postgres(adapter):
    image = adapter.images()['postgres']['image']
    name = 'bb-test-migration-' + uuid.uuid4().hex[:16]
    try:
        a.execute(['docker', 'run', '-d', '--name', name, '--network', 'none', '--memory', '1g', '--cpus', '1', '--pids-limit', '128',
                   '--tmpfs', '/var/lib/postgresql/data:rw,size=2g', '-e', 'POSTGRES_USER=bondbuddy', '-e', 'POSTGRES_DB=bondbuddy',
                   '-e', 'POSTGRES_HOST_AUTH_METHOD=trust', image])
        for i in range(80):
            try:
                # Initdb's temporary server only listens on a Unix socket. Wait for the final server.
                a.execute(['docker', 'exec', name, 'pg_isready', '-h', '127.0.0.1', '-U', 'bondbuddy', '-d', 'bondbuddy'])
                break
            except Exception:
                if i == 79: raise
                time.sleep(.25)
        yield name, image
    finally:
        a.execute(['docker', 'rm', '-f', '-v', name])


def trial(adapter, sql, txid=None):
    """Restore current test data in an isolated disposable database, then execute exact SQL."""
    with tempfile.TemporaryDirectory(prefix='migration-', dir=adapter.private) as directory:
        dump = Path(directory) / 'before.dump'
        with dump.open('xb') as stream:
            dump.chmod(0o600)
            result = subprocess.run(['docker', 'exec', adapter.prefix + 'postgres-1', 'pg_dump', '-U', 'bondbuddy', '-d', 'bondbuddy', '-Fc', '--no-owner', '--no-privileges'],
                                    stdout=stream, stderr=subprocess.PIPE, timeout=180)
        g.require(result.returncode == 0, 'Cannot create migration trial dump')
        with isolated_postgres(adapter) as (name, _):
            a.execute(['docker', 'cp', str(dump), name + ':/tmp/before.dump'])
            decoded = a.execute(['docker', 'exec', name, 'pg_restore', '--no-owner', '--no-privileges', '-f', '-', '/tmp/before.dump'], timeout=180)
            a.execute(['docker', 'exec', '-i', name, 'psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-U', 'bondbuddy', '-d', 'bondbuddy'], restored_sql(decoded), timeout=180)
            apply_sql(adapter, name, sql)
            data = {'dump': schema_dump(adapter, name), 'migrations': adapter.sql('SELECT filename FROM bb_schema_migrations ORDER BY filename', container=name).splitlines()}
            if txid:
                g.require(re.fullmatch(r'[0-9a-f]{32}', txid), 'Invalid migration transaction')
                g.atomic_json(adapter.private / 'migration-trial-schemas' / (txid + '.json'), data)
            return schema_fingerprint(data['dump'], data['migrations'])


def normalized_equivalence(adapter, expected, actual):
    # PostgreSQL may flatten logically identical CHECK expressions during restore.
    # Reparse BOTH complete schemas with the SAME immutable PostgreSQL image;
    # never strip parentheses/operators or weaken the live schema fingerprint.
    with isolated_postgres(adapter) as (name, image):
        values = []
        for index, dump in enumerate((expected, actual)):
            if index:
                a.execute(['docker', 'exec', name, 'dropdb', '-U', 'bondbuddy', 'bondbuddy'])
                a.execute(['docker', 'exec', name, 'createdb', '-U', 'bondbuddy', 'bondbuddy'])
            a.execute(['docker', 'exec', '-i', name, 'psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-U', 'bondbuddy', '-d', 'bondbuddy'], restored_sql(dump.encode()))
            values.append(canonical_objects(schema_dump(adapter, name)))
        g.require(values[0] == values[1], 'Native PostgreSQL schema equivalence failed; keep admission closed')
        return {'mode': 'isolated-postgresql-reparse', 'postgres_image': image, 'schema_objects': len(values[0][1]), 'normalized_sha256': g.digest(values[0])}


def equivalent_target(adapter, pending, actual, target):
    g.require({k:v for k,v in actual.items() if k != 'schema_sha256'} == {k:v for k,v in target.items() if k != 'schema_sha256'}, 'Non-schema runtime drift during migration')
    path = adapter.private / 'migration-trial-schemas' / (pending['transaction_id'] + '.json')
    g.require(path.exists(), 'Sealed trial schema is required for equivalence recovery')
    g.trusted_path(path)
    trial_data = g.read_json(path)
    g.require(schema_fingerprint(trial_data['dump'], trial_data['migrations']) == pending['expected_schema_sha256'], 'Trial schema does not match the sealed fingerprint')
    migrations = adapter.sql('SELECT filename FROM bb_schema_migrations ORDER BY filename').splitlines()
    dump = schema_dump(adapter, adapter.prefix + 'postgres-1')
    g.require(migrations == trial_data['migrations'] and schema_fingerprint(dump, migrations) == actual['schema_sha256'], 'Live schema changed during verification')
    proof = normalized_equivalence(adapter, trial_data['dump'], dump)
    g.require(adapter.snapshot() == actual, 'Runtime changed during schema equivalence check')
    return proof


def paths(adapter):
    policy = g.read_json(adapter.cfg['gate_policy'])
    state = Path(policy['state_file'])
    return policy, state, state.with_name('pending-deployment.json')


def reconcile(adapter, pending, state_path, pending_path):
    before = pending['before']
    actual = adapter.snapshot()
    target = copy.deepcopy(before['snapshot'])
    target['schema_sha256'] = pending['expected_schema_sha256']
    request = {'transaction_id': pending['transaction_id'], 'operation': 'reviewed-test-migration'}
    state = g.read_json(state_path)
    committed = state.get('transaction_id') == pending['transaction_id']
    g.require(committed or g.digest(state) == g.digest(before), 'Migration registry changed; keep admission closed')
    proof = None
    if actual != target and actual != before['snapshot']:
        proof = equivalent_target(adapter, pending, actual, target)
        target['schema_sha256'] = actual['schema_sha256']
    if actual == target:
        adapter.health(request)
        after = {**before, 'generation': before['generation'] + 1, 'snapshot': target, 'transaction_id': pending['transaction_id']}
        g.atomic_json(Path(paths(adapter)[0]['journal_directory']) / (pending['transaction_id'] + '.json'),
                      {'status': 'migration-passed', 'batch': pending['batch'], 'review': pending['review'], 'schema_equivalence': proof, 'before': before, 'after': after})
        g.atomic_json(state_path, after)
        adapter.resume(request)
        pending_path.unlink()
        return {'status': 'passed', 'batch': pending['batch'], 'generation': after['generation'], 'schema_sha256': target['schema_sha256']}
    g.require(not committed and actual == before['snapshot'], 'Unexpected migration state; keep admission closed and pending evidence')
    adapter.resume(request)
    g.atomic_json(Path(paths(adapter)[0]['journal_directory']) / (pending['transaction_id'] + '.json'),
                  {'status': 'migration-not-applied', 'batch': pending['batch'], 'before': before})
    pending_path.unlink()
    return {'status': 'not-applied', 'batch': pending['batch']}


def run(adapter, batch=None, recover=False):
    policy, state_path, pending_path = paths(adapter)
    g.require(policy['environment'] == 'test' and a.self_service(adapter.cfg), 'Reviewed migrations are test-only')
    with g.locked(policy['lock_file']):
        if recover:
            pending = g.read_json(pending_path)
            g.require(pending.get('operation') == 'reviewed-test-migration', 'Use ordinary recovery for application deployment')
            review, _ = approved(adapter, pending['batch'], current=False)
            g.require(review == pending['review'], 'Migration approval changed during recovery')
            return reconcile(adapter, pending, state_path, pending_path)
        g.require(not pending_path.exists(), 'Unfinished shared transaction exists')
        review, sql = approved(adapter, batch)
        before = g.read_json(state_path)
        g.require(g.ancestor(adapter.repo, before['integration_commit'], review['commit']), 'Migration cannot discard current integration')
        g.require(adapter.snapshot() == before['snapshot'], 'Runtime drift before migration')
        applied = set(adapter.sql('SELECT filename FROM bb_schema_migrations ORDER BY filename').splitlines())
        g.require(not applied.intersection(review['migrations']), 'Batch already or partially applied; inspect registry')
        txid = uuid.uuid4().hex
        expected = trial(adapter, sql, txid=txid)
        g.require(expected != before['snapshot']['schema_sha256'], 'Migration did not change schema fingerprint')
        backup = adapter.backup({'transaction_id': txid})
        g.require(backup.get('status') == 'passed' and backup.get('off_host_verified') is True and backup.get('restore_verified') is True,
                  'Verified off-host backup and isolated restore required')
        pending = {'operation': 'reviewed-test-migration', 'transaction_id': txid, 'batch': batch,
                   'review': review, 'before': before, 'expected_schema_sha256': expected}
        g.atomic_json(pending_path, pending)
        try:
            adapter.drain({'transaction_id': txid, 'operation': 'reviewed-test-migration',
                           'manifest': {'snapshot': before['snapshot']}, 'before': before})
            g.require(adapter.snapshot() == before['snapshot'], 'Runtime changed before migration')
            apply_sql(adapter, adapter.prefix + 'postgres-1', sql)
        except Exception:
            # After an interrupted COMMIT, reconcile the observed schema; never restore an old DB.
            result = reconcile(adapter, pending, state_path, pending_path)
            if result['status'] == 'passed': return result
            raise
        return reconcile(adapter, pending, state_path, pending_path)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', required=True)
    p.add_argument('--batch')
    p.add_argument('--recover', action='store_true')
    args = p.parse_args()
    g.trusted_path(args.config)
    config = g.read_json(args.config)
    print(json.dumps(run(a.Adapter(config), args.batch, args.recover)))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        import sys,traceback
        if hasattr(__import__('os'), 'geteuid') and __import__('os').geteuid() == 0:
            path=Path('/var/log/bondbuddy-deploy/test-migration.log');path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            with path.open('a') as log: path.chmod(0o600);traceback.print_exc(file=log)
        print('Reviewed test migration stopped; admission remains closed if schema is uncertain', file=sys.stderr)
        raise SystemExit(1)
