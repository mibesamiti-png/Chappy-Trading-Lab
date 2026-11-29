"""Local-only result binding; invented fixtures, no network or market files."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
from runner_private_results import save_result,read_result


class PrivateResultTests(unittest.TestCase):
    def test_saved_binding_reuses_objects_and_rejects_mutation_or_wrong_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            run='a'*32;job='b'*32+'-1';input_id='c'*64
            value={'invented_value':7,'note':'private fixture'}
            binding=save_result(root,run,job,input_id,value)
            self.assertEqual(binding['external_ai_access'],'NOT_AUTHORIZED')
            before={p:p.read_bytes() for p in root.rglob('*.json')}
            self.assertEqual(save_result(root,run,job,input_id,value),binding)
            self.assertEqual(read_result(root,run,job,input_id),value)
            self.assertEqual(before,{p:p.read_bytes() for p in before})
            with self.assertRaisesRegex(ValueError,'PRIVATE_RESULT_REBIND'):
                save_result(root,run,job,input_id,{'invented_value':8})
            with self.assertRaisesRegex(ValueError,'PRIVATE_RESULT_BINDING'):
                read_result(root,run,job,'d'*64)
            obj=next((root/'private_runner_results.local/objects').glob('*.json'))
            obj.write_text('{}')
            with self.assertRaisesRegex(ValueError,'PRIVATE_RESULT_HASH'):
                read_result(root,run,job,input_id)

    def test_paths_and_oversized_results_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            with self.assertRaisesRegex(ValueError,'PRIVATE_RESULT_ID'):
                save_result(root,'../outside','b'*32+'-1','c'*64,{})
            self.assertEqual(list(root.iterdir()),[])
            with self.assertRaisesRegex(ValueError,'CONTROLLER_SIZE'):
                save_result(root,'a'*32,'b'*32+'-1','c'*64,{'value':'x'*9000})
            self.assertEqual(list(root.rglob('*.json')),[])


    def test_type_confusion_and_binding_schema_fail_closed(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            run='a'*32;job='b'*32+'-1';input_id='c'*64
            value={'count':1,'nested':{'valid':False}}
            binding=save_result(root,run,job,input_id,value)
            obj=next((root/'private_runner_results.local/objects').glob('*.json'))
            bp=next((root/'private_runner_results.local/bindings').glob('*.json'))
            original=obj.read_bytes()
            for changed in ({'count':True,'nested':{'valid':False}},
                            {'count':1.0,'nested':{'valid':False}},
                            {'count':1,'nested':{'valid':0}}):
                obj.write_text(json.dumps(changed))
                before=obj.read_bytes()
                with self.assertRaisesRegex(ValueError,'PRIVATE_RESULT_HASH'):
                    save_result(root,run,job,input_id,value)
                with self.assertRaisesRegex(ValueError,'PRIVATE_RESULT_HASH'):
                    read_result(root,run,job,input_id)
                self.assertEqual(obj.read_bytes(),before)
            obj.write_bytes(original)
            for changed in (dict(binding,schema=True),dict(binding,extra='unexpected')):
                bp.write_text(json.dumps(changed))
                before=bp.read_bytes()
                with self.assertRaisesRegex(ValueError,'PRIVATE_RESULT_REBIND'):
                    save_result(root,run,job,input_id,value)
                with self.assertRaisesRegex(ValueError,'PRIVATE_RESULT_BINDING'):
                    read_result(root,run,job,input_id)
                self.assertEqual(bp.read_bytes(),before)

    def test_missing_bound_object_is_not_recreated_but_exact_orphan_adoption_is_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            run='a'*32;job='b'*32+'-1';input_id='c'*64;value={'count':7}
            binding=save_result(root,run,job,input_id,value)
            obj=next((root/'private_runner_results.local/objects').glob('*.json'))
            bp=next((root/'private_runner_results.local/bindings').glob('*.json'))
            original=obj.read_bytes();bound=bp.read_bytes()
            obj.unlink()
            with self.assertRaises(FileNotFoundError):
                save_result(root,run,job,input_id,value)
            self.assertFalse(obj.exists())
            self.assertEqual(bp.read_bytes(),bound)
            # Model interruption after saving object, before binding.
            obj.write_bytes(original);bp.unlink()
            self.assertEqual(save_result(root,run,job,input_id,value),binding)
            self.assertEqual(obj.read_bytes(),original)
            self.assertEqual(bp.read_bytes(),bound)
