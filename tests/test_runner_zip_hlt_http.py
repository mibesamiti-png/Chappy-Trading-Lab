"""Real loopback sockets with artificial credentials/authority; no live apps."""
import hashlib
import hmac
import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'operations'))
import runner_hlt_http as listener
import runner_hlt_rpc as rpc
import runner_hlt_journal as journal
import runner_hlt_wire as wire


class HltHttpTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.key=b'x'*32
        self.pair='a'*32
        self.session='b'*32
        self.cancel=threading.Event()
        self.lock=threading.Lock()
        self.calls=[]
        self.entered=threading.Event()
        self.release=threading.Event()
        self.slow=False
        journal.provision(self.root,self.pair,self.session,3)
        for _ in range(5):
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
                probe.bind(('127.0.0.1',0))
                port=probe.getsockname()[1]
            try:
                self.server=listener.LoopbackServer(port,self.dispatch)
                break
            except OSError:
                continue
        else:
            self.fail('could not reserve loopback fixture port')
        self.thread=threading.Thread(target=self.server.serve_forever,
                                     kwargs={'poll_interval':0.02})
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def fresh(self,req):
        return journal.accept_fresh(self.root,req,now=1700000000)

    def transition(self,response):
        self.calls.append(response)
        if self.slow:
            self.entered.set()
            if not self.release.wait(5):raise RuntimeError('fixture timeout')
        return dict(state='NEED_DECISION',request=dict(cycle=1,stage='PLAN',
                    context={},request_sha256=wire.digest({})),completed_cycles=0)

    def dispatch(self,raw):
        return rpc.dispatch(raw,root=self.root,key=self.key,pairing_id=self.pair,
            session_id=self.session,now=lambda:1700000000,accept_fresh=self.fresh,
            authorized=lambda:True,can_read=lambda:True,
            snapshot=lambda:dict(state='WAITING',reason=None,
                                  expires=1700001800,completed_cycles=0),
            transition=self.transition,cancel=self.cancel,revoke=lambda:True,
            mutation_lock=self.lock,app_version='0.8.49')

    def req(self,op='tick',seq=1,rid='c'*32,body=None):
        return dict(v=1,kind='request',pairing_id=self.pair,session_id=self.session,
                    request_id=rid,issued=1700000000,op=op,seq=seq,
                    body={'response':None} if body is None and op=='tick' else body or {})

    def sign(self,req):
        return wire.canonical(dict(req,mac=hmac.new(self.key,wire.canonical(req),hashlib.sha256).hexdigest()))

    def post(self,raw,*,path='/hlt/v1/rpc',headers=None,method='POST'):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
        try:
            conn.request(method,path,body=raw,headers={'Content-Type':'application/json',**(headers or {})})
            res=conn.getresponse()
            data=res.read()
            self.assertEqual(int(res.getheader('Content-Length')),len(data))
            return res.status,res.getheader('Content-Type'),data
        finally:
            conn.close()

    def call(self,req):
        status,kind,raw=self.post(self.sign(req))
        self.assertEqual((status,kind),(200,'application/json'))
        obj=wire.decode(raw)
        mac=obj.pop('mac')
        self.assertEqual(mac,hmac.new(self.key,wire.canonical(obj),hashlib.sha256).hexdigest())
        self.assertEqual(obj['request_sha256'],wire.digest(req))
        return obj['body']

    def test_real_http_tick_and_read_only_receipt(self):
        self.assertEqual(self.server.server_address[0],'127.0.0.1')
        req=self.req()
        answer=self.call(req)
        self.assertEqual(answer['state'],'NEED_DECISION')
        self.assertEqual(self.call(self.req('status',None,'d'*32))['next_seq'],2)
        found=self.call(self.req('receipt',None,'e'*32,
                         dict(seq=1,request_sha256=wire.digest(req))))
        self.assertEqual(found['result'],answer)
        self.assertEqual(self.calls,[None])
        self.assertEqual(self.post(self.sign(req))[0],400)
        self.assertEqual(self.calls,[None])

    def test_reject_wrong_route_headers_method_and_auth(self):
        raw=self.sign(self.req())
        for kwargs in ({'path':'/hlt/v1/rpc?x=1'}, {'path':'//hlt/v1/rpc'},
                       {'headers':{'Origin':'http://localhost'}},
                       {'headers':{'Host':'localhost'}},
                       {'headers':{'Content-Type':'text/plain'}},
                       {'headers':{'Transfer-Encoding':'chunked'}},
                       {'headers':{'Expect':'100-continue'}},
                       {'method':'GET'}):
            with self.subTest(kwargs=kwargs):
                # The rejected chunked header is sufficient to refuse before
                # reading a body. Sending only headers avoids the Windows TCP
                # reset race when a server closes with unread request bytes.
                if kwargs=={'headers':{'Transfer-Encoding':'chunked'}}:
                    status,kind,data=self.post(b'',**kwargs)
                    self.assertEqual((status,kind,data),(400,'text/plain',b'REFUSED'))
                    # Also retain the original malformed body-bearing request.
                    # Only the documented Windows unread-body reset is allowed;
                    # verify no dispatch/mutation occurred even on that path.
                    try:
                        status,kind,data=self.post(raw,**kwargs)
                    except (ConnectionAbortedError,ConnectionResetError) as exc:
                        if os.name!='nt' or exc.winerror not in (10053,10054):raise
                    else:
                        self.assertEqual((status,kind,data),(400,'text/plain',b'REFUSED'))
                    self.assertEqual(self.calls,[])
                    self.assertEqual(journal.status(self.root,self.pair,self.session)['next_seq'],1)
                else:
                    status,kind,data=self.post(raw,**kwargs)
                    self.assertGreaterEqual(status,400)
                    self.assertEqual((kind,data),('text/plain',b'REFUSED'))
        obj=json.loads(raw);obj['mac']='0'*64
        self.assertEqual(self.post(wire.canonical(obj))[0],400)
        try:
            self.assertEqual(self.post(b'x'*65537)[0],400)
        except (ConnectionAbortedError,ConnectionResetError) as exc:
            # Windows may reset a rejected socket with an unread oversize body.
            # This is rejection only if the kernel and cursor below stayed untouched.
            if os.name!='nt' or exc.winerror not in (10053,10054):raise
        self.assertEqual(self.calls,[])
        self.assertEqual(journal.status(self.root,self.pair,self.session)['next_seq'],1)

    def test_stop_can_arrive_while_tick_is_in_flight(self):
        self.slow=True
        result=[]
        errors=[]
        def work():
            try:result.append(self.call(self.req()))
            except BaseException as exc:errors.append(exc)
        thread=threading.Thread(target=work)
        thread.start()
        try:
            self.assertTrue(self.entered.wait(3))
            stop=self.call(self.req('stop',None,'d'*32))
            self.assertTrue(self.cancel.is_set())
            self.assertEqual(stop['state'],'STOPPED')
        finally:
            self.release.set()
            thread.join(6)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors,[])
        self.assertEqual(result[0]['state'],'STOPPED')
        self.assertNotIn('request',result[0])
        self.assertEqual(len(self.calls),1)


    def test_active_listener_cannot_be_replaced(self):
        # Address reuse on POSIX only permits recovery after the old listener
        # closes; never allow a competing listener on the active endpoint.
        with self.assertRaises(OSError):
            competing=listener.LoopbackServer(self.server.server_port,self.dispatch)
            competing.server_close()
        self.assertEqual(self.call(self.req('status',None))['next_seq'],1)
        self.assertEqual(self.calls,[])
