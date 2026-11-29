"""HLT transport-only synthetic checks. No network or execution authority."""
import hashlib
import hmac
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'operations'))
import runner_hlt_wire as wire
from runner_private_results import _digest


class HltWireTests(unittest.TestCase):
    def setUp(self):
        self.key = b'fixture-only-key'.ljust(32, b'!')
        self.request = dict(v=1, kind='request', pairing_id='a'*32,
                            session_id='b'*32, request_id='c'*32,
                            issued=1700000000, op='tick', seq=1,
                            body={'response': None})

    def signed(self, obj):
        raw = json.dumps(obj, sort_keys=True, ensure_ascii=True,
                         allow_nan=False, separators=(',', ':')).encode()
        return json.dumps(dict(obj, mac=hmac.new(self.key, raw, hashlib.sha256).hexdigest())).encode()

    def verify(self, raw):
        return wire.verify_request(raw, key=self.key, pairing_id='a'*32,
                                   session_id='b'*32, now=1700000000)

    def test_shared_canonical_and_response_binding(self):
        self.assertEqual(wire.digest({}), '44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a')
        self.assertEqual(wire.digest({'context': ['人工', 1.5]}), _digest({'context': ['人工', 1.5]}))
        req = self.verify(self.signed(self.request))
        self.assertEqual(req, self.request)
        body = {'state': 'NEED_DECISION', 'request': dict(cycle=1, stage='PLAN',
                context={}, request_sha256=wire.digest({})), 'completed_cycles': 0}
        out = json.loads(wire.sign_response(req, body, key=self.key))
        mac = out.pop('mac')
        self.assertEqual(mac, json.loads(self.signed(out))['mac'])
        self.assertEqual(out['kind'], 'response')
        self.assertEqual(out['request_id'], req['request_id'])
        self.assertEqual(out['request_sha256'], wire.digest(req))
        self.assertEqual(out['body'], body)

    def test_strict_metadata_authentication_and_bounds(self):
        for change in ({'v': True}, {'seq': True}, {'seq': 41}, {'issued': 1699999939},
                       {'session_id': 'f'*32}, {'kind': 'response'}, {'op': 'shell'},
                       {'request_id': 'C'*32}, {'extra': 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.verify(self.signed(dict(self.request, **change)))
        tampered = json.loads(self.signed(self.request))
        tampered['seq'] = 2
        with self.assertRaisesRegex(ValueError, 'HLT_AUTH'):
            self.verify(json.dumps(tampered).encode())
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}', b'[]', b' '*65537):
            with self.subTest(raw=raw[:40]), self.assertRaises(ValueError):
                self.verify(raw)

    def test_exact_operation_and_decision_schemas(self):
        for op in ('status', 'stop'):
            obj = dict(self.request, op=op, seq=None, body={})
            self.assertEqual(self.verify(self.signed(obj)), obj)
            with self.assertRaises(ValueError):
                self.verify(self.signed(dict(obj, body={'path': 'ignored'})))
        receipt = dict(self.request, op='receipt', seq=None,
                       body={'seq': 1, 'request_sha256': 'd'*64})
        self.assertEqual(self.verify(self.signed(receipt)), receipt)
        response = dict(cycle=1, stage='PLAN', request_sha256='d'*64, payload={})
        for change in ({'cycle': True}, {'stage': 'CODE'}, {'payload': []}):
            with self.assertRaises(ValueError):
                self.verify(self.signed(dict(self.request,
                    body={'response': dict(response, **change)})))
        self.assertEqual(self.verify(self.signed(dict(self.request,
                         body={'response': response})))['body']['response'], response)
