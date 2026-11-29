"""Real loopback lifecycle test with synthetic dispatcher, not production GUI."""
import http.client
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
from runner_hlt_http import LoopbackServer
from runner_hlt_lifecycle import ListenerLifecycle


class LifecycleTests(unittest.TestCase):
    def test_drain_waits_for_worker_and_does_not_revoke(self):
        entered=threading.Event()
        release=threading.Event()
        errors=[]
        def dispatch(raw):
            entered.set()
            if not release.wait(5):raise ValueError('fixture timeout')
            return b'{}'
        class Host:
            def listener(self,port):
                return LoopbackServer(port,dispatch)
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
            probe.bind(('127.0.0.1',0))
            port=probe.getsockname()[1]
        lifecycle=ListenerLifecycle(Host(),port)
        lifecycle.start()
        self.assertTrue(lifecycle.blocks_update())
        def work():
            conn=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
            try:
                conn.request('POST','/hlt/v1/rpc',body=b'{}',
                             headers={'Content-Type':'application/json'})
                reply=conn.getresponse()
                if reply.status!=200 or reply.read()!=b'{}':
                    raise AssertionError('fixture response')
            except BaseException as exc:
                errors.append(exc)
            finally:conn.close()
        worker=threading.Thread(target=work)
        worker.start()
        try:
            self.assertTrue(entered.wait(3))
            lifecycle.begin_drain()
            self.assertTrue(lifecycle.blocks_update())
            self.assertFalse(lifecycle.drained())
        finally:
            release.set()
            lifecycle.begin_drain()
            worker.join(6)
            deadline=time.monotonic()+6
            while not lifecycle.drained() and time.monotonic()<deadline:
                time.sleep(0.02)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors,[])
        self.assertTrue(lifecycle.drained())
        self.assertFalse(lifecycle.blocks_update())
        with self.assertRaisesRegex(ValueError,'HLT_LIFECYCLE_BOUND'):
            lifecycle.start()
