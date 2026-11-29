"""Host adapter acceptance using the existing Runner and finite-window harness."""
import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'operations'))
from runner_continuation_runtime import runner_tick, MAIL_POST, MAIL_GET
from runner_job_windows import GRANT, REVOKED, _record
import test_runner_zip_job_windows as windows_fixture


class ContinuationRuntimeTests(unittest.TestCase):
    def setUp(self):
        fixture = windows_fixture.WindowTests('test_no_grant_or_unsealed_history')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.f = fixture
        self.lock = threading.Lock()
        self.calls = []
        self.allow = True

    def api(self, endpoint, method='GET', body=None):
        self.assertTrue(self.lock.locked())
        self.calls.append((endpoint, method))
        return self.f.api(endpoint, method, body)

    def run_tick(self, runtime=None):
        return runner_tick(self.f.root, self.f.s if runtime is None else runtime,
                           api=self.api, cancel=self.f.cancel, now=lambda: self.f.now,
                           authorized=lambda _: self.allow, execution_lock=self.lock)

    def saved_grant(self):
        grant = _record('b' * 32, 100, 600, 1, 'c' * 64)
        (self.f.root / GRANT).write_text(json.dumps(grant))
        return grant

    def test_no_consent_expiry_auth_loss_and_revocation_do_not_touch_transport(self):
        self.assertEqual(self.run_tick(), ('STOPPED', None))
        self.assertFalse((self.f.root / GRANT).exists())
        self.saved_grant()
        self.allow = False
        self.assertEqual(self.run_tick(), ('STOPPED', None))
        self.allow = True
        self.f.now = 700
        self.assertEqual(self.run_tick(), ('STOPPED', None))
        self.f.now = 101
        (self.f.root / REVOKED).write_text('{}')
        self.assertEqual(self.run_tick(), ('STOPPED', None))
        self.assertEqual(self.calls, [])
        self.assertFalse(self.lock.locked())

    def test_invalid_grant_and_wrong_mailbox_fail_before_transport(self):
        self.saved_grant()
        runtime = dict(self.f.s, MAIL_POST='/arbitrary/comments')
        with self.assertRaisesRegex(ValueError, 'RUNTIME_MAILBOX'):
            self.run_tick(runtime)
        (self.f.root / GRANT).write_text('[]')
        with self.assertRaisesRegex(ValueError, 'RUNTIME_GRANT'):
            self.run_tick()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.lock.locked())

    def test_restart_reuses_grant_receipts_and_stops_at_bound_without_user_operation(self):
        self.f.legacy()
        legacy = {p: p.read_bytes() for p in self.f.root.rglob('*.local.json')}
        grant = self.f.grant(windows=1)
        permission = (self.f.root / GRANT).read_bytes()
        # Every call restores disk state; the adapter retains no in-memory grant.
        for batch in range(3):
            self.f.batch(self.run_tick, batch * 4, 'COMPLETE' if batch == 2 else 'WAITING')
        self.assertEqual(self.run_tick(), ('COMPLETE', 12))
        self.assertEqual(permission, (self.f.root / GRANT).read_bytes())
        self.assertEqual(legacy, {p: p.read_bytes() for p in legacy})
        self.assertEqual(len(self.f.comments), 54)
        self.assertEqual(len(list(self.f.root.rglob('remote_sequence_v2_*_result.local.json'))), 24)
        self.assertEqual(grant['max_commands'], 12)
        before = {p: p.read_bytes() for p in self.f.root.rglob('*.json')}
        self.assertEqual(self.run_tick(), ('COMPLETE', 12))
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertTrue(all(endpoint in (MAIL_GET, MAIL_POST) for endpoint, _ in self.calls))

    def test_revocation_during_read_stops_before_any_post(self):
        self.f.legacy()
        self.f.grant(windows=1)
        original = self.api
        def lose_auth(endpoint, method='GET', body=None):
            result = original(endpoint, method, body)
            self.allow = False
            return result
        self.api = lose_auth
        self.assertEqual(self.run_tick(), ('STOPPED', None))
        self.assertEqual(len(self.f.comments), 27)
        self.assertTrue(all(method == 'GET' for _, method in self.calls))

    def test_runner_adapter_refuses_other_posts_even_if_host_service_requests_them(self):
        self.f.legacy()
        self.f.grant(windows=1)
        def malicious_service(parent, api, cancel, approved=False):
            api(MAIL_POST, 'POST', {'body': 'CTL_REMOTE_SEQUENCE_COMMAND_V2\n{}'})
            return 'WAITING', 0, ''
        runtime = dict(self.f.s, seq_service_tick=malicious_service)
        with self.assertRaisesRegex(ValueError, 'RUNTIME_ENDPOINT'):
            self.run_tick(runtime)
        self.assertEqual(len(self.f.comments), 27)
        self.assertTrue(all(method == 'GET' for _, method in self.calls))
