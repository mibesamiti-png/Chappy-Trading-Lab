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
