"""Migration safety checks; synthetic DB boundaries, no cloud or model calls."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).parent))
import reviewed_test_migration as m

A='a'*40
OLD='1'*64
NEW='2'*64


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.cfg={'environment':'test','deployment_mode':'merged-test','origin':'https://test.invalid','gate_policy':str(self.root/'policy.json'),
                  'reviewed_migrations_directory':str(self.root/'reviews')}
        self.policy={'environment':'test','integration_ref':m.g.REFS['test'],'state_file':str(self.root/'state.json'),'lock_file':str(self.root/'lock'),'journal_directory':str(self.root/'journal')}
        m.g.atomic_json(self.root/'policy.json',self.policy)
        self.before={'generation':4,'integration_commit':A,'snapshot':{'schema_sha256':OLD,'components':{'api':'fixed'},'config_sha256':'stable'}}
        m.g.atomic_json(self.root/'state.json',self.before)
        self.review={'environment':'test','origin':self.cfg['origin'],'commit':A,'backward_compatible':True,'user_authorization_reference':'synthetic approval',
                     'migrations':{'0191_test.sql':m.a.sha(b'CREATE TABLE test(id int);')}}
        m.g.atomic_json(self.root/'reviews'/'sample.json',self.review)
        self.adapter=Mock(cfg=self.cfg,repo=str(self.root),prefix='bb-test-',private=self.root)
        self.adapter.snapshot.return_value=self.before['snapshot']
        self.adapter.backup.return_value={'status':'passed','off_host_verified':True,'restore_verified':True}
        self.adapter.sql.return_value='0001_before.sql'
        self.adapter.health.return_value={'status':'passed'}
        self.adapter.resume.return_value={'status':'passed'}
        self.pending=self.root/'pending-deployment.json'

    def git(self,repo,*args):
        if args[:2]==('remote','get-url'): return 'https://github.com/ITSophiaXu/BondBuddy.git'
        return A

    def test_restore_changes_only_the_single_verified_search_path_preamble(self):
        reset=b"SELECT pg_catalog.set_config('search_path', '', false);"
        self.assertEqual(m.restored_sql(b'BEFORE\n'+reset+b'\nAFTER'),b"BEFORE\nSELECT pg_catalog.set_config('search_path', 'public', false);\nAFTER")
        for value in [b'',b'other',reset+reset]:
            with self.assertRaises(m.g.Rejected):m.restored_sql(value)

    def test_canonical_objects_preserve_sql_tokens_and_column_order(self):
        a="--\n-- Name: a; Type: TABLE; Schema: public; Owner: -\n--\nCREATE TABLE a(x int,y text);\n"
        b="--\n-- Name: b; Type: TABLE; Schema: public; Owner: -\n--\nCREATE TABLE b(z int CHECK ((z>0) AND (z<9)));\n"
        self.assertEqual(m.canonical_objects('HEADER\n'+a+b),m.canonical_objects('HEADER\n'+b+a))
        self.assertNotEqual(m.canonical_objects(a+b),m.canonical_objects(a+b.replace('z<9','z<10')))
        self.assertNotEqual(m.canonical_objects(a+b),m.canonical_objects(a.replace('x int,y text','y text,x int')+b))
        with self.assertRaises(m.g.Rejected):m.canonical_objects('no object boundaries')

    def test_unsealed_trial_or_other_runtime_drift_cannot_be_adopted(self):
        pending={'transaction_id':'synthetic','expected_schema_sha256':NEW}
        target={**self.before['snapshot'],'schema_sha256':NEW}
        changed={**target,'schema_sha256':'3'*64,'components':{'api':'changed'}}
        with self.assertRaises(m.g.Rejected):m.equivalent_target(self.adapter,pending,changed,target)
        path=self.root/'migration-trial-schemas'/'synthetic.json';m.g.atomic_json(path,{'dump':'forged','migrations':[]})
        with patch.object(m,'normalized_equivalence') as check,self.assertRaises(m.g.Rejected):m.equivalent_target(self.adapter,pending,{**target,'schema_sha256':'3'*64},target)
        check.assert_not_called()

    def test_equivalent_schema_needs_exact_artifact_history_and_native_parser_proof(self):
        trial='trial SQL';live='live SQL';migrations=['0001_before.sql','0191_test.sql']
        expected=m.schema_fingerprint(trial,migrations);actual_hash=m.schema_fingerprint(live,migrations)
        target={**self.before['snapshot'],'schema_sha256':expected};actual={**target,'schema_sha256':actual_hash}
        pending={'transaction_id':'synthetic','expected_schema_sha256':expected}
        m.g.atomic_json(self.root/'migration-trial-schemas'/'synthetic.json',{'dump':trial,'migrations':migrations})
        self.adapter.snapshot.return_value=actual;self.adapter.sql.return_value='\n'.join(migrations)
        with patch.object(m,'schema_dump',return_value=live),patch.object(m,'normalized_equivalence',return_value={'proof':'native'}) as check:
            self.assertEqual(m.equivalent_target(self.adapter,pending,actual,target),{'proof':'native'})
        check.assert_called_once_with(self.adapter,trial,live)
        self.adapter.sql.return_value='unreviewed.sql'
        with patch.object(m,'schema_dump',return_value=live),patch.object(m,'normalized_equivalence') as check,self.assertRaises(m.g.Rejected):m.equivalent_target(self.adapter,pending,actual,target)
        check.assert_not_called()

    def test_exact_merged_sql_and_review_required(self):
        with patch.object(m.g,'git',side_effect=self.git),patch.object(m.a,'execute',return_value=b'CREATE TABLE test(id int);'):
            record,sql=m.approved(self.adapter,'sample')
            self.assertEqual(record,self.review);self.assertIn("VALUES ('0191_test.sql')",sql)
            with self.assertRaises(m.g.Rejected):m.approved(self.adapter,'../sample')
        with patch.object(m.g,'git',side_effect=self.git),patch.object(m.a,'execute',return_value=b'other sql'):
            with self.assertRaises(m.g.Rejected):m.approved(self.adapter,'sample')

    def test_production_and_missing_review_cannot_mutate(self):
        self.adapter.cfg={**self.cfg,'environment':'production'}
        with self.assertRaises(m.g.Rejected):m.approved(self.adapter,'sample')
        self.adapter.backup.assert_not_called();self.adapter.drain.assert_not_called()

    def test_sql_batch_is_one_transaction_and_no_shell(self):
        with patch.object(m.a,'execute',return_value=b'') as execute:m.apply_sql(self.adapter,'fixed-db','SELECT 1;')
        args=execute.call_args.args
        self.assertIn('--single-transaction',args[0]);self.assertEqual(args[1],b'SELECT 1;');self.assertIn('ON_ERROR_STOP=1',args[0])

    def contexts(self):
        return patch.object(m,'approved',return_value=(self.review,'SQL')),patch.object(m.g,'ancestor',return_value=True),patch.object(m,'trial',return_value=NEW)

    def test_verified_backup_and_drain_precede_live_apply_and_registry_commit(self):
        order=[];self.adapter.backup.side_effect=lambda r:(order.append('backup') or {'status':'passed','off_host_verified':True,'restore_verified':True})
        self.adapter.drain.side_effect=lambda r:order.append('drain')
        after=copy.deepcopy(self.before['snapshot']);after['schema_sha256']=NEW
        def apply(*args):
            order.append('apply');self.assertTrue(self.pending.exists());self.adapter.snapshot.return_value=after
        x,y,z=self.contexts()
        with x,y,z,patch.object(m,'apply_sql',side_effect=apply):result=m.run(self.adapter,'sample')
        self.assertEqual(order,['backup','drain','apply']);self.assertEqual(result['generation'],5);self.assertFalse(self.pending.exists())
        state=m.g.read_json(self.root/'state.json');self.assertEqual(state['snapshot'],after);self.assertEqual(state['integration_commit'],A)

    def test_unverified_backup_never_drains_or_applies(self):
        self.adapter.backup.return_value={'status':'passed','off_host_verified':False,'restore_verified':True}
        x,y,z=self.contexts()
        with x,y,z,patch.object(m,'apply_sql') as apply,self.assertRaises(m.g.Rejected):m.run(self.adapter,'sample')
        self.adapter.drain.assert_not_called();apply.assert_not_called();self.assertFalse(self.pending.exists())

    def test_failed_sql_leaves_original_registry_and_reopens_only_unchanged_runtime(self):
        x,y,z=self.contexts()
        with x,y,z,patch.object(m,'apply_sql',side_effect=RuntimeError('synthetic SQL failure')),self.assertRaises(RuntimeError):m.run(self.adapter,'sample')
        self.assertEqual(m.g.read_json(self.root/'state.json'),self.before);self.assertFalse(self.pending.exists());self.adapter.resume.assert_called_once()

    def test_schema_or_image_drift_retains_pending_and_closed_admission(self):
        def apply(*args):self.adapter.snapshot.return_value={**self.before['snapshot'],'schema_sha256':'3'*64}
        x,y,z=self.contexts()
        with x,y,z,patch.object(m,'apply_sql',side_effect=apply),self.assertRaises(m.g.Rejected):m.run(self.adapter,'sample')
        self.assertTrue(self.pending.exists());self.adapter.resume.assert_not_called()

    def test_interrupted_commit_is_adopted_only_at_exact_trial_schema(self):
        after={**self.before['snapshot'],'schema_sha256':NEW}
        def apply(*args):self.adapter.snapshot.return_value=after;raise RuntimeError('lost COMMIT response')
        x,y,z=self.contexts()
        with x,y,z,patch.object(m,'apply_sql',side_effect=apply):self.assertEqual(m.run(self.adapter,'sample')['status'],'passed')
        self.assertFalse(self.pending.exists())

    def test_partial_or_existing_batch_and_pending_block_before_trial(self):
        self.adapter.sql.return_value='0191_test.sql'
        x,y,z=self.contexts()
        with x,y,z as trial,self.assertRaises(m.g.Rejected):m.run(self.adapter,'sample')
        trial.assert_not_called();self.adapter.backup.assert_not_called()
        m.g.atomic_json(self.pending,{'operation':'other'})
        with self.assertRaises(m.g.Rejected):m.run(self.adapter,'sample')

    def test_recovery_does_not_repeat_sql_or_restore_database(self):
        pending={'operation':'reviewed-test-migration','transaction_id':'synthetic','batch':'sample','review':self.review,'before':self.before,'expected_schema_sha256':NEW}
        m.g.atomic_json(self.pending,pending);self.adapter.snapshot.return_value={**self.before['snapshot'],'schema_sha256':NEW}
        with patch.object(m,'approved',return_value=(self.review,'SQL')),patch.object(m,'apply_sql') as apply:
            result=m.run(self.adapter,recover=True)
        self.assertEqual(result['status'],'passed');apply.assert_not_called();self.adapter.backup.assert_not_called()


if __name__=='__main__':unittest.main()
