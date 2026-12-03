"""G4 independently implemented peer contract interoperability."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/"operations"), os.environ["CQ_HUB_ROOT"]]
import cq02_g4_contract_candidate as lab
from app import hlt_v2_contract as hub
from app import hlt_v2_codec as hub_codec
from app.hlt_local import Pairing
from app.foundation_store import Store
from dev_cq02_g3_test import FileFixtureVault

class ContractInterop(unittest.TestCase):
    def test_bilateral_confirmation_readback_reconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            p=Pairing(8765,"a"*32,"b"*32,b"x"*32)
            ids=dict(pairing_id=p.pairing_id,session_id=p.session_id)
            h=hub.offer("HUB","1"*32);l=lab.offer("2"*32)
            ht=hub.transcript(h,l,**ids)
            lt=lab.transcript(h,l,p.pairing_id,p.session_id)
            self.assertEqual(ht,lt)
            self.assertEqual(hub.digest(ht),lab.digest(lt))
            hc=hub.confirmation(p.key,"HUB",ht)
            lc=lab.confirmation(p.key,"LAB",lt)
            self.assertEqual(hc,lab.confirmation(p.key,"HUB",lt))
            self.assertEqual(lc,hub.confirmation(p.key,"LAB",ht))
            hs=Store(FileFixtureVault(root/"hub.json"))
            hp=hub.pin_candidate(p.key,"HUB",h,l,**ids,hub_confirmation=hc,lab_confirmation=lc)
            lp=lab.candidate(p.key,h,l,p.pairing_id,p.session_id,hc,lc)
            hub.save_pin(hs,p.key,"HUB",hp,**ids)
            lab.save_pin(root,p.key,p.pairing_id,p.session_id,lp)
            self.assertEqual(lp["body"]["contract"],hp["body"]["contract"])
            self.assertEqual(lp["body"]["contract"]["authority"],"NOT_ESTABLISHED")
            hs=Store(FileFixtureVault(root/"hub.json"))
            a=hub.ConnectionProof(hs,p,"HUB")
            b=lab.Connection(root,p.key,p.pairing_id,p.session_id)
            c=a.begin()
            proof=lab.proof(root,p.key,p.pairing_id,p.session_id,c)
            self.assertEqual(a.accept(proof)["contract_sha256"],lab.digest(lt))
            d=b.begin()
            hp2=hub.proof(hs,p.key,"HUB",challenge=d,**ids)
            self.assertEqual(b.accept(hp2),a.read())
            with self.assertRaises(hub_codec.CodecError):a.accept(proof)
            with self.assertRaises(ValueError):b.accept(hp2)
            with self.assertRaises(hub_codec.CodecError):a.read()
            with self.assertRaises(ValueError):b.read()
            c=a.begin();d=b.begin()
            a.accept(lab.proof(root,p.key,p.pairing_id,p.session_id,c))
            b.accept(hub.proof(hs,p.key,"HUB",challenge=d,**ids))
            self.assertEqual(a.read(),b.read())
            print("CQ02_G4_BILATERAL PASS contract_sha256="+lab.digest(lt)+" authority=NOT_ESTABLISHED fixture_only",flush=True)


    def test_bounded_host_transport_and_wrong_contract_stop(self):
        import http.client
        import threading
        import cq02_g4_host_candidate as host
        from runner_hlt_lifecycle import ListenerLifecycle
        import cq02_g1_codec_candidate as lc
        import cq02_g2_journal_candidate as db
        from app import hlt_v2_client as client
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            pair="a"*32;sid="b"*32;key=b"x"*32
            binding=dict(profile_sha256=lc.PROFILE,contract_sha256="c"*64,
                         pairing_id=pair,session_id=sid)
            db.provision(root,pair,sid,40,profile=lc.PROFILE,contract_sha256="c"*64)
            cancel=threading.Event();lock=threading.Lock();revokes=[]
            def revoke():
                revokes.append(True);return True
            def forbidden(*args,**kwargs):
                raise AssertionError("status/stop cannot execute kernel")
            args=dict(root=root,key=key,pairing=pair,session=dict(session_id=sid,issued=100,expires=700),
                runtime={},now=lambda:101,pin=lambda:dict(binding),
                authorized=lambda:True,can_read=lambda:True,
                snapshot=forbidden,transition=forbidden,mutation_lock=lock,
                cancel=cancel,revoke=revoke,public_status=lambda:dict(state="WAITING",reason=None,completed_cycles=0),
                app_version="CQ2_FIXTURE")
            h=host.Host(fixture_ephemeral=True,**args)
            lifecycle=ListenerLifecycle(h,0)
            self.assertFalse(lifecycle.blocks_update())
            lifecycle.start()
            self.assertTrue(lifecycle.blocks_update())
            srv=lifecycle._server
            try:
                def request(op,rid):
                    return dict(v=2,kind="request",profile_sha256=lc.PROFILE,pairing_id=pair,
                                session_id=sid,request_id=rid*32,issued=101,op=op,seq=None,body={})
                req=request("status","1")
                raw=lc.sign(req,"request",key=key)
                def post_bad(path,headers,body):
                    conn=http.client.HTTPConnection("127.0.0.1",srv.server_port,timeout=3)
                    try:
                        conn.request("POST",path,body=body,headers=headers)
                        response=conn.getresponse()
                        self.assertEqual(response.status,400)
                        self.assertEqual(response.read(),b"REFUSED")
                    finally:conn.close()
                headers={"Content-Type":"application/json"}
                before=(root/db.NAME).read_bytes()
                post_bad("/hlt/v1/rpc",headers,raw)
                post_bad(host.PATH,dict(headers,Origin="https://invalid.example"),raw)
                post_bad(host.PATH,{"Content-Type":"text/plain"},raw)
                post_bad(host.PATH,headers,b"{}")
                self.assertEqual((root/db.NAME).read_bytes(),before)
                result=client.validate_response(client.loopback_post(srv.server_port,raw),key,req)
                self.assertEqual(result["next_seq"],1)
                stop=request("stop","2")
                stop_raw=lc.sign(stop,"request",key=key)
                binding["contract_sha256"]="d"*64
                before=(root/db.NAME).read_bytes()
                post_bad(host.PATH,headers,stop_raw)
                self.assertFalse(cancel.is_set())
                self.assertEqual(revokes,[])
                self.assertEqual((root/db.NAME).read_bytes(),before)
                with self.assertRaisesRegex(ValueError,"PROFILE_MISMATCH"):host.Host(**args)
                binding["contract_sha256"]="c"*64
                with lock:
                    result=client.validate_response(client.loopback_post(srv.server_port,stop_raw),key,stop)
                    self.assertEqual(result["state"],"STOPPED")
                self.assertTrue(cancel.is_set())
                self.assertEqual(revokes,[True])
                self.assertTrue(db.stopped(root,pair,sid,lc.PROFILE,contract_sha256="c"*64))
                print("CQ02_G4_HOST PASS actual_loopback strict_headers wrong_contract_stop no_kernel fixture_only",flush=True)
            finally:
                lifecycle.begin_drain()
                lifecycle._drain.join(timeout=15)
                self.assertTrue(lifecycle.drained())
                self.assertFalse(lifecycle.blocks_update())
            self.assertTrue(db.stopped(root,pair,sid,lc.PROFILE,contract_sha256='c'*64))
            print('CQ02_G4_LIFECYCLE PASS existing_drain update_gate durable_stop fixture_only',flush=True)


    def test_protected_pairing_format_and_record_paths(self):
        import runner_hlt_v2_pairing as pairing
        import runner_hlt_v2_records as records
        import runner_hlt_v2_wire as wire
        import runner_synthetic_cycles as cycles
        from app import hlt_v2_client as client
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            value=dict(schema=2,app="Chappy-Trading-Lab",scope="LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY",
                port=47831,pairing_id="a"*32,session_id="b"*32,key_hex="78"*32,profile_sha256=wire.PROFILE)
            # Reversible test double only, never a production encryption fallback.
            def crypto(data,protect):
                if protect:return b"FIXTURE:"+data[::-1]
                if not data.startswith(b"FIXTURE:"):raise ValueError()
                return data[8:][::-1]
            with self.assertRaisesRegex(ValueError,"UNAUTHORIZED"):
                pairing.provision(root,value,crypto=crypto)
            self.assertEqual(list(root.iterdir()),[])
            path=pairing.provision(root,value,approved=True,crypto=crypto)
            self.assertEqual(path.name,client.PAIRING_FILENAME)
            result=client.import_protected_pairing(path,unprotect=lambda raw:crypto(raw,False))
            self.assertEqual((result.pairing_id,result.session_id,result.key),
                             (value["pairing_id"],value["session_id"],b"x"*32))
            self.assertEqual(pairing.load(root,crypto=crypto),value)
            self.assertEqual(list(root.iterdir()),[path])
            before=path.read_bytes()
            with self.assertRaises(FileExistsError):
                pairing.provision(root,value,approved=True,crypto=crypto)
            self.assertEqual(path.read_bytes(),before)
            io=records.RecordIO(root)
            self.assertEqual(io.snapshot(),{})
            with self.assertRaises(ValueError):io.once(root/"arbitrary.json",{})
            with self.assertRaises(ValueError):io.read(root/".."/cycles.SESSION)
            io.once(root/cycles.SESSION,dict(text="判"*1000))
            self.assertEqual(io.read(root/cycles.SESSION),dict(text="判"*1000))
            with self.assertRaises(FileExistsError):io.once(root/cycles.SESSION,{})
            with self.assertRaises(ValueError):io.once(root/cycles.REVOKED,dict(text="a"*65536))
            self.assertFalse((root/cycles.REVOKED).exists())
            self.assertEqual(io.snapshot()[cycles.SESSION],wire.canonical(dict(text="判"*1000)))
            print("CQ02_G4_RECORD_PAIRING PASS bounded_immutable_records hub_schema2 fixture_crypto no_grant",flush=True)


    def test_independent_control_http_setup_reopen_and_replay(self):
        from runner_hlt_v2_control import ControlHost, provision, NAME
        from runner_hlt_v2_journal import NAME as JOURNAL
        from runner_synthetic_cycles import SESSION
        from runner_hlt_lifecycle import ListenerLifecycle
        from app import hlt_v2_client as client
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            pair="a"*32;sid="b"*32;key=b"x"*32
            provision(root,pair,sid,approved=True)
            permitted=True
            allowed=lambda:permitted
            hs=Store(FileFixtureVault(root/"hub.json"))
            hs.change(lambda s:s.setdefault("projects",{}).update(fixture={"root":str(root)}))
            h=ControlHost(root,key,pair,sid,allowed=allowed,now=lambda:101,fixture_ephemeral=True)
            life=ListenerLifecycle(h,0);life.start()
            calls=[]
            def transport(port,raw):
                calls.append(raw)
                return client.control_post(port,raw)
            try:
                p=Pairing(life._server.server_port,pair,sid,key)
                c=hub.ControlClient(hs,p,transport=transport,allowed=allowed,now=lambda:101)
                with self.assertRaises(ValueError):h.read_binding()
                self.assertEqual(c.setup("fixture"),h.read_binding())
                expected=h.read_binding()
                self.assertEqual(len(calls),4)
                self.assertFalse((root/JOURNAL).exists())
                self.assertFalse((root/SESSION).exists())
                self.assertNotIn("hlt_v2_sessions",hs.read())
                self.assertEqual(hs.read()[hub.CONTROL_INTENTS][sid]["state"],"CONFIRMED")
            finally:
                life.begin_drain();life._drain.join(timeout=15)
                self.assertTrue(life.drained())
            h=ControlHost(root,key,pair,sid,allowed=allowed,now=lambda:101,fixture_ephemeral=True)
            with self.assertRaises(ValueError):h.read_binding()
            life=ListenerLifecycle(h,0);life.start()
            try:
                p=Pairing(life._server.server_port,pair,sid,key)
                before=(root/NAME).read_bytes()
                with self.assertRaises(hub_codec.CodecError):client.control_post(p.port,calls[0])
                self.assertEqual((root/NAME).read_bytes(),before)
                c=hub.ControlClient(Store(FileFixtureVault(root/"hub.json")),p,
                                     transport=transport,allowed=allowed,now=lambda:101)
                self.assertEqual(c.reconnect(),expected)
                self.assertEqual(h.read_binding(),expected)
                self.assertEqual(len(calls),6)
                permitted=False
                with self.assertRaises(ValueError):h.read_binding()
                self.assertFalse((root/JOURNAL).exists())
                self.assertFalse((root/SESSION).exists())
                print("CQ02_G4_CONTROL_HTTP PASS independent_peer durable_replay restart reconnect no_grant",flush=True)
            finally:
                life.begin_drain();life._drain.join(timeout=15)
                self.assertTrue(life.drained())


    def test_combined_listener_explicit_data_binding(self):
        import threading
        import runner_hlt_v2_control as control
        import runner_hlt_v2_host as data
        import runner_hlt_v2_wire as wire
        import runner_hlt_v2_journal as journal
        from runner_hlt_lifecycle import ListenerLifecycle
        from app import hlt_v2_client as client
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            pair="a"*32;sid="b"*32;key=b"x"*32
            control.provision(root,pair,sid,approved=True)
            setup=True;execution=False
            peer=control.ControlHost(root,key,pair,sid,allowed=lambda:setup,now=lambda:101,fixture_ephemeral=True)
            combined=control.CombinedHost(peer)
            life=ListenerLifecycle(combined,0);life.start()
            try:
                p=Pairing(life._server.server_port,pair,sid,key)
                hs=Store(FileFixtureVault(root/"hub.json"))
                hs.change(lambda s:s.setdefault("projects",{}).update(fixture={"root":str(root)}))
                c=hub.ControlClient(hs,p,transport=client.control_post,allowed=lambda:setup,now=lambda:101)
                binding=c.setup("fixture")
                def request(op,rid):
                    return dict(v=2,kind="request",profile_sha256=wire.PROFILE,pairing_id=pair,
                        session_id=sid,request_id=rid*32,issued=101,op=op,seq=None,body={})
                req=request("status","1")
                raw=wire.sign(req,"request",key=key)
                with self.assertRaises(hub_codec.CodecError):client.loopback_post(p.port,raw)
                self.assertFalse((root/journal.NAME).exists())
                # Explicit artificial provisioning only, never triggered by HTTP.
                journal.provision(root,pair,sid,40,profile=wire.PROFILE,contract_sha256=binding["contract_sha256"])
                cancel=threading.Event();lock=threading.Lock()
                def forbidden(*args):raise AssertionError("no research execution")
                host=data.Host(root=root,key=key,pairing=pair,session=dict(session_id=sid,issued=100,expires=700),
                    runtime={},now=lambda:101,pin=peer.read_binding,
                    authorized=lambda:execution,can_read=lambda:execution,snapshot=forbidden,
                    transition=forbidden,mutation_lock=lock,cancel=cancel,revoke=lambda:True,
                    public_status=lambda:dict(state="WAITING",reason=None,completed_cycles=0),
                    app_version="CQ2_FIXTURE")
                with self.assertRaises(ValueError):combined.attach(host)
                with self.assertRaises(ValueError):combined.attach(host,approved=True)
                execution=True
                combined.attach(host,approved=True)
                with self.assertRaises(ValueError):combined.attach(host,approved=True)
                status=client.validate_response(client.loopback_post(p.port,raw),key,req)
                self.assertTrue(status["authorized"])
                self.assertEqual(status["next_seq"],1)
                self.assertEqual(c.reconnect(),binding)
                execution=False
                req=request("status","2")
                status=client.validate_response(client.loopback_post(p.port,wire.sign(req,"request",key=key)),key,req)
                self.assertFalse(status["authorized"])
                self.assertEqual(status["state"],"STOPPED")
                self.assertEqual(journal.status(root,pair,sid,wire.PROFILE,
                    contract_sha256=binding["contract_sha256"])["next_seq"],1)
                self.assertEqual(c.reconnect(),binding)
                self.assertFalse(cancel.is_set())
                self.assertTrue(life.blocks_update())
                print("CQ02_G4_COMBINED PASS same_port explicit_attach authority_separate reconnect no_kernel",flush=True)
            finally:
                life.begin_drain();life._drain.join(timeout=15)
                self.assertTrue(life.drained())


    def test_recovery_modal_update_and_stop_guards(self):
        # Exercise the actual generated desktop methods, not copies.
        import ast, importlib.util
        from types import SimpleNamespace
        from unittest.mock import Mock
        repo=Path(__file__).resolve().parents[1]
        spec=importlib.util.spec_from_file_location("rcv_modal_lifecycle",repo/"scripts/bundle_runner_continuation.py")
        bundler=importlib.util.module_from_spec(spec);spec.loader.exec_module(bundler)
        tree=ast.parse(bundler.unsigned_product_review_source())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef)
            and any(isinstance(m,ast.FunctionDef) and m.name=="hlt_recovery_review_confirm" for m in n.body))
        names={"update_tick","stop","close"}
        methods=[m for m in cls.body if isinstance(m,ast.FunctionDef) and m.name in names]
        self.assertEqual({m.name for m in methods},names)
        class Base:
            def update_tick(self):self.updated+=1;return True
            def stop(self):self.base_stops+=1
            def close(self):self.closing=True;self.stop()
        node=ast.parse("class Candidate(Base): pass").body[0]
        node.body=methods
        ns=dict(Base=Base)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),
            "<candidate-lifecycle>","exec"),ns)
        owner=ns["Candidate"]()
        owner.updated=owner.base_stops=0
        owner.closing=owner.parquet_busy=owner.catalog_busy=False
        owner.folder_dialog=None
        owner.hlt_v2_selected=True
        owner.hlt_link=SimpleNamespace(blocks_update=lambda:False,
            recovery_proposal_prompt=True,recovery_waiting_start=lambda:False,stop=Mock())
        self.assertFalse(owner.update_tick())
        self.assertEqual(owner.updated,0)
        owner.stop()
        owner.hlt_link.stop.assert_called_once_with(approved=True)
        self.assertEqual(owner.base_stops,0)
        owner.hlt_link.stop.reset_mock()
        owner.close()
        self.assertTrue(owner.closing)
        owner.hlt_link.stop.assert_called_once_with(approved=True)
        owner.closing=False
        owner.hlt_link.recovery_proposal_prompt=False
        owner.hlt_link.recovery_waiting_start=lambda:True
        self.assertFalse(owner.update_tick())
        owner.hlt_link.stop.reset_mock()
        owner.stop()
        owner.hlt_link.stop.assert_called_once_with(approved=True)
        owner.hlt_link.recovery_waiting_start=lambda:False
        self.assertTrue(owner.update_tick())
        self.assertEqual(owner.updated,1)
        owner.stop()
        self.assertEqual(owner.base_stops,1)
        print("RCV01_MODAL_LIFECYCLE PASS update deferred during consent and finite START wait, stop/close cancel, idle update retained",flush=True)

    def test_recovery_controller_single_command(self):
        self.test_desktop_existing_consent_and_local_stop(_controller=True)

    @unittest.skipUnless(os.name=="nt","real Windows current-user DPAPI required")
    def test_recovery_controller_windows_dpapi(self):
        self.test_desktop_existing_consent_and_local_stop(_controller=True,_real_dpapi=True)

    def test_desktop_existing_consent_and_local_stop(self,_controller=False,_real_dpapi=False):
        import threading
        from types import SimpleNamespace
        import runner_hlt_v2_desktop as desk
        import runner_hlt_v2_pairing as pairing
        import runner_hlt_v2_control as control
        import runner_hlt_v2_journal as journal
        import runner_hlt_v2_wire as wire
        import runner_synthetic_cycles as cycles
        from runner_job_controller import _once
        from app import hlt_v2_client as client
        import test_runner_zip_synthetic_cycles as fixture
        import socket
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve();root=base/desk.FOLDER
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
            token="fixture-owner"
            def crypto(raw,protect):return b"fixture:"+raw[::-1] if protect else raw[8:][::-1]
            if _real_dpapi:
                import importlib.util
                vault_path=Path(__file__).resolve().parents[1]/"operations/runner_dist/vault.py"
                spec=importlib.util.spec_from_file_location("rcv_exact_windows_vault",vault_path)
                win_vault=importlib.util.module_from_spec(spec)
                spec.loader.exec_module(win_vault)
                crypto=win_vault.dpapi
            f=fixture.SyntheticCycleTests("test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute")
            f.setUp();self.addCleanup(f.doCleanups)
            owner=SimpleNamespace(path=str(base/"existing.sqlite"),busy=False,resident=False,parquet_busy=False,
                catalog_busy=False,folder_dialog=None,closing=False,saved_token=token,
                token=SimpleNamespace(get=lambda:token),runner_execution_lock=threading.Lock(),buttons=lambda:None)
            with self.assertRaises(ValueError):desk.prepare_setup(owner,port=port,crypto=crypto)
            self.assertFalse(root.exists())
            desk.prepare_setup(owner,approved=True,port=port,crypto=crypto)
            record=pairing.load(root,crypto=crypto)
            pair,sid,key=record["pairing_id"],record["session_id"],bytes.fromhex(record["key_hex"])
            with self.assertRaisesRegex(ValueError,"UNAUTHORIZED:EXISTING_SETUP"):
                desk.prepare_setup(owner,approved=True,port=port,crypto=crypto)
            link=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:101,crypto=crypto)
            with self.assertRaises(ValueError):link.start()
            link.start(approved=True)
            try:
                self.assertTrue(link.blocks_update());self.assertTrue(owner.busy and owner.parquet_busy)
                hs=Store(FileFixtureVault(base/"hub.json"))
                hs.change(lambda s:s.setdefault("projects",{}).update(fixture={"root":str(base)}))
                p=Pairing(port,pair,sid,key)
                c=hub.ControlClient(hs,p,transport=client.control_post,allowed=lambda:True,now=lambda:101)
                b=c.setup("fixture")
                with self.assertRaises((ValueError,OSError)):link.attach_existing(approved=True)
                self.assertFalse((root/cycles.SESSION).exists())
                self.assertFalse((root/journal.NAME).exists())
                with self.assertRaises(ValueError):link.authorize_execution(f.session["queue_record"])
                self.assertFalse((root/cycles.SESSION).exists())
                self.assertFalse((root/journal.NAME).exists())
                session=link.authorize_execution(f.session["queue_record"],approved=True)
                self.assertEqual(session["session_id"],sid)
                with self.assertRaises(ValueError):link.authorize_execution(f.session["queue_record"],approved=True)
                link.attach_existing(approved=True)
                self.assertTrue(link.execution_allowed())
                req=dict(v=2,kind="request",profile_sha256=wire.PROFILE,pairing_id=pair,
                    session_id=sid,request_id="1"*32,issued=101,op="tick",seq=1,body={"response":None})
                result=client.validate_response(client.loopback_post(port,wire.sign(req,"request",key=key)),key,req)
                self.assertEqual(result["state"],"NEED_DECISION")
                self.assertEqual(f.computations,0)
                # A normal application close must preserve the original consent,
                # session, ledger and consumed tick. Reopen without approving again.
                original={n:(root/n).read_bytes() for n in (
                    desk.EXECUTION_CLAIM,desk.EXECUTION_CONSENT,cycles.SESSION,journal.NAME)}
                link.shutdown();link.lifecycle._drain.join(timeout=15);link.poll()
                self.assertFalse(link.blocks_update())
                self.assertFalse((root/cycles.REVOKED).exists())
                self.assertFalse((root/desk.SETUP_STOP).exists())
                link=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:102,
                    crypto=crypto,auto_restore=True)
                link.poll()
                self.assertTrue(link.blocks_update())
                self.assertIsNone(link.host)
                self.assertEqual(original,{n:(root/n).read_bytes() for n in original})
                link.poll()
                self.assertIsNone(link.host)
                c=hub.ControlClient(Store(FileFixtureVault(base/"hub.json")),p,
                    transport=client.control_post,allowed=lambda:True,now=lambda:102)
                self.assertEqual(c.reconnect(),b)
                link.poll()
                self.assertIsNotNone(link.host)
                self.assertTrue(link.execution_allowed())
                self.assertEqual(original,{n:(root/n).read_bytes() for n in original})
                status=journal.status(root,pair,sid,wire.PROFILE,contract_sha256=b["contract_sha256"])
                self.assertEqual(status["next_seq"],2)
                self.assertFalse(status["pending_claim"])
                self.assertEqual(f.computations,0)
                link.control.connection.invalidate()
                link.stop(approved=True)
                self.assertTrue((root/cycles.REVOKED).exists())
                self.assertFalse(link.execution_allowed())
                print("CQ02_G4_DESKTOP_BINDING PASS explicit_setup separate_execution_consent owner_gate real_tick local_stop_without_pin",flush=True)
            finally:
                link.shutdown()
                link.lifecycle._drain.join(timeout=15);link.poll()
                self.assertFalse(link.blocks_update());self.assertFalse(owner.busy or owner.parquet_busy)
            self.assertTrue((root/desk.SETUP_STOP).exists())
            import runner_hlt_v2_evidence as evidence
            original={str(x.relative_to(root)):x.read_bytes() for x in root.rglob("*") if x.is_file()}
            self.assertEqual(link.evidence_state,"SAVED")
            with owner.runner_execution_lock:
                state,report=evidence.capture(base,version="0.8.62",now=103,crypto=crypto)
            self.assertEqual(state,"REPLAY")
            self.assertEqual((report["kind"],report["authority"],report["mutations"],report["committed"]),
                             ("PARTIAL_STOP","REVOKED",1,1))
            self.assertIsNone(report["completed_cycles"])
            self.assertNotIn(key.hex(),str(report))
            self.assertEqual(evidence.capture(base,version="0.8.62",now=104,read_only=True,crypto=crypto),
                             ("REPLAY",report))
            self.assertEqual(original,{n:(root/n).read_bytes() for n in original})
            print("CQ02_G4_EVIDENCE PASS historical_pin partial_stop immutable_summary no_regrant",flush=True)
            before={str(x.relative_to(root)):x.read_bytes() for x in root.rglob("*") if x.is_file()}
            stopped=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:103,
                crypto=crypto,auto_restore=True)
            stopped.poll()
            self.assertFalse(stopped.blocks_update())
            self.assertIsNone(stopped.lifecycle)
            self.assertTrue(stopped.blocked)
            self.assertEqual(before,{str(x.relative_to(root)):x.read_bytes() for x in root.rglob("*") if x.is_file()})
            self.assertEqual(f.computations,0)
            print("CQ02_G4_DESKTOP_RESTORE PASS same_port fresh_proof persisted_consent tick_preserved durable_stop no_regrant",flush=True)
            # Reuse the actual independent Hub client and the same drained
            # local port, but require a new identity and separate consent.
            import runner_hlt_v2_trials as trials
            self.assertEqual(trials.previous_closed(root,crypto=crypto),"EXECUTION_CLOSED")
            owner.hlt_link=stopped
            new_path=desk.prepare_setup(owner,approved=True,fresh=True,port=port,crypto=crypto)
            new_root=new_path.parent
            self.assertEqual(new_root,base/trials.TRIALS/"trial-01")
            self.assertEqual(before,{str(x.relative_to(root)):x.read_bytes() for x in root.rglob("*") if x.is_file()})
            new=pairing.load(new_root,crypto=crypto)
            self.assertTrue(all(new[k]!=record[k] for k in ("pairing_id","session_id","key_hex")))
            fresh=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:104,crypto=crypto)
            self.assertEqual(fresh.root,new_root)
            fresh.start(approved=True)
            try:
                with self.assertRaises(hub_codec.CodecError):
                    c.reconnect()
                new_store=Store(FileFixtureVault(base/"hub-new.json"))
                new_store.change(lambda s:s.setdefault("projects",{}).update(fixture={"root":str(base)}))
                peer=Pairing(port,new["pairing_id"],new["session_id"],bytes.fromhex(new["key_hex"]))
                fresh_client=hub.ControlClient(new_store,peer,transport=client.control_post,
                    allowed=lambda:True,now=lambda:104)
                fresh_binding=fresh_client.setup("fixture")
                self.assertNotEqual(fresh_binding["contract_sha256"],b["contract_sha256"])
                self.assertFalse((new_root/cycles.SESSION).exists())
                self.assertFalse((new_root/journal.NAME).exists())
                with self.assertRaises(ValueError):fresh.authorize_execution(f.session["queue_record"])
                self.assertFalse((new_root/cycles.SESSION).exists())
                # An interrupted inherited-copy attempt cannot be promoted
                # into an ordinary fresh 40-tick grant.
                import runner_rcv01_checkpoint_audit as recovery
                partial=new_root/"synthetic_cycle_fixture.local.json"
                partial.write_bytes(wire.canonical({"fixture":"partial inherited copy"}))
                partial_before={x.relative_to(new_root).as_posix():x.read_bytes()
                    for x in new_root.rglob("*") if x.is_file()}
                with self.assertRaisesRegex(ValueError,"NONEMPTY_FRESH_BASELINE"):
                    recovery.require_empty_fresh_baseline(new_root)
                self.assertEqual(partial_before,{x.relative_to(new_root).as_posix():x.read_bytes()
                    for x in new_root.rglob("*") if x.is_file()})
                self.assertFalse((new_root/desk.EXECUTION_CLAIM).exists())
                self.assertFalse((new_root/desk.EXECUTION_CONSENT).exists())
                self.assertFalse((new_root/cycles.SESSION).exists())
                self.assertFalse((new_root/journal.NAME).exists())
                partial.unlink() # fixture-only cleanup; never product repair
                print("RCV01_FRESH_BASELINE_GUARD_CANDIDATE PASS inherited partial refused before integration",flush=True)
                granted=fresh.authorize_execution(f.session["queue_record"],approved=True)
                self.assertEqual(granted["session_id"],new["session_id"])
                fresh.attach_existing(approved=True)
                self.assertTrue(fresh.execution_allowed())
                # An authenticated old data request cannot be reused.
                with self.assertRaises(hub_codec.CodecError):
                    client.loopback_post(port,wire.sign(req,"request",key=key))
                fresh_req=dict(v=2,kind="request",profile_sha256=wire.PROFILE,
                    pairing_id=new["pairing_id"],session_id=new["session_id"],
                    request_id="2"*32,issued=104,op="tick",seq=1,body={"response":None})
                out=client.validate_response(client.loopback_post(port,wire.sign(fresh_req,"request",key=peer.key)),peer.key,fresh_req)
                self.assertEqual(out["state"],"NEED_DECISION")
                self.assertEqual(f.computations,0)
                self.assertEqual(evidence.capture(base,version="0.8.62",now=104,read_only=True,
                    crypto=crypto,trial_root=root),("REPLAY",report))
                self.assertEqual(before,{str(x.relative_to(root)):x.read_bytes() for x in root.rglob("*") if x.is_file()})
                # RCV-01: actual remote stop differs from local GUI stop.
                import runner_rcv01_checkpoint_audit as recovery
                import runner_hlt_v2_validators as validators
                owner.hlt_link=fresh
                remote=dict(fresh_req,request_id="3"*32,op="stop",seq=None,body={})
                result=client.validate_response(client.loopback_post(port,wire.sign(remote,"request",key=peer.key)),peer.key,remote)
                self.assertEqual(result["state"],"STOPPED")
                self.assertTrue((new_root/cycles.REVOKED).exists())
                self.assertFalse((new_root/desk.SETUP_STOP).exists())
                with self.assertRaisesRegex(ValueError,"RCV_CLOSURE_NOT_DRAINED"):
                    recovery.finalize_remote_setup_stop(fresh,validators.bind_runtime(f.s),approved=True)
            finally:
                fresh.shutdown()
                fresh.lifecycle._drain.join(timeout=15);fresh.poll()
                self.assertFalse(fresh.blocks_update())
            old_bytes={str(x.relative_to(new_root)):x.read_bytes() for x in new_root.rglob("*") if x.is_file()}
            self.assertFalse((new_root/desk.SETUP_STOP).exists())
            with self.assertRaises((ValueError,OSError)):
                trials.previous_closed(new_root,crypto=crypto)
            rt=validators.bind_runtime(f.s)
            with self.assertRaisesRegex(ValueError,"RCV_CLOSURE_APPROVAL"):
                recovery.finalize_remote_setup_stop(fresh,rt)
            with owner.runner_execution_lock:
                with self.assertRaisesRegex(ValueError,"RCV_CLOSURE_BUSY"):
                    recovery.finalize_remote_setup_stop(fresh,rt,approved=True)
            self.assertEqual(old_bytes,{str(x.relative_to(new_root)):x.read_bytes() for x in new_root.rglob("*") if x.is_file()})
            # Remote stop without the setup closure cannot qualify as a closed parent.
            with self.assertRaises((ValueError,OSError)):
                recovery.closed_parent_checkpoint(fresh,rt)
            self.assertEqual(recovery.finalize_remote_setup_stop(fresh,rt,approved=True),"CLOSED")
            self.assertEqual(recovery.finalize_remote_setup_stop(fresh,rt,approved=True),"ALREADY_CLOSED")
            after={str(x.relative_to(new_root)):x.read_bytes() for x in new_root.rglob("*") if x.is_file()}
            self.assertEqual(set(after)-set(old_bytes),{desk.SETUP_STOP})
            self.assertEqual(old_bytes,{n:after[n] for n in old_bytes})
            self.assertEqual(trials.previous_closed(new_root,crypto=crypto),"EXECUTION_CLOSED")
            with owner.runner_execution_lock:
                with self.assertRaisesRegex(ValueError,"RCV_PARENT_BUSY"):
                    recovery.closed_parent_checkpoint(fresh,rt)
            proof=recovery.closed_parent_checkpoint(fresh,rt)
            self.assertEqual(proof["state"],"CLOSED_PARENT_LOCAL_ONLY")
            self.assertEqual(proof["authority"],"NOT_ESTABLISHED")
            self.assertEqual(proof["child_eligibility"],"NOT_ESTABLISHED")
            self.assertEqual(proof["checkpoint"]["committed"],1)
            self.assertEqual(proof["checkpoint"]["saved_decisions"],0)
            self.assertEqual(proof["checkpoint"]["next_step"]["stage"],"PLAN")
            self.assertEqual(proof["checkpoint"]["session_id"],new["session_id"])
            self.assertEqual(proof["checkpoint"]["contract_sha256"],fresh_binding["contract_sha256"])
            self.assertEqual(proof["lab_expires"],granted["expires"])
            self.assertTrue(proof["journal_stopped"])
            self.assertNotIn(new["key_hex"],str(proof))
            self.assertEqual(recovery.closed_parent_checkpoint(fresh,rt),proof)
            self.assertEqual(after,{str(x.relative_to(new_root)):x.read_bytes() for x in new_root.rglob("*") if x.is_file()})
            print("RCV01_CLOSED_PARENT PASS protected_binding closed_nonterminal common_lock read_only no_authority",flush=True)
            self.assertEqual(len(trials.roots(base)),2)
            self.assertEqual(f.computations,0)
            print("RCV01_REMOTE_SETUP_CLOSURE PASS signed_stop drained common_lock append_only idempotent no_grant",flush=True)
            self.assertEqual(before,{str(x.relative_to(root)):x.read_bytes() for x in root.rglob("*") if x.is_file()})
            print("V2_FRESH_INDEPENDENT_HUB PASS fresh_contract separate_grant stale_peer_refused old_evidence_preserved",flush=True)
            # Allocate and authenticate the actual new setup-only child,
            # then repeat the parent audit under the lock for that identity.
            import runner_rcv01_manifest as manifest
            owner.hlt_link=fresh
            path=desk.prepare_setup(owner,approved=True,fresh=True,port=port,crypto=crypto)
            child_link=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:105,crypto=crypto)
            owner.hlt_link=child_link
            child_rec=pairing.load(path.parent,crypto=crypto)
            child_link.start(approved=True)
            try:
                child_store=Store(FileFixtureVault(base/"hub-child-preview.json"))
                child_store.change(lambda s:s.setdefault("projects",{}).update(fixture={"root":str(base)}))
                cp_peer=Pairing(port,child_rec["pairing_id"],child_rec["session_id"],bytes.fromhex(child_rec["key_hex"]))
                child_client=hub.ControlClient(child_store,cp_peer,transport=client.control_post,
                    allowed=lambda:True,now=lambda:105)
                cb=child_client.setup("fixture")
            finally:
                child_link.shutdown()
                child_link.lifecycle._drain.join(timeout=15);child_link.poll()
            cp=proof["checkpoint"]
            common=dict(schema=1,committed=cp["committed"],common_prefix_sha256=cp["common_prefix_sha256"])
            budget=dict(policy="REPORTED_USAGE_STOP",issued=granted["issued"],expires=granted["expires"],
                mutations_limit=cp["original_mutation_limit"],judgments_limit=10,tokens_limit=30000,
                reservations_limit=11,mutations_used=cp["committed"],judgments_used=0,reservations_used=0,
                tokens_used=0,unknown_liability=False)
            ev=manifest.checkpoint_evidence(cp,common=common,provider_lineage_sha256="3"*64,
                kernel_sha256="4"*64,storage_binding_sha256=None,budget=budget,schema=2)
            identity=dict(profile_sha256=wire.PROFILE,pairing_id=child_rec["pairing_id"],
                session_id=child_rec["session_id"],contract_sha256=cb["contract_sha256"])
            auth=manifest.child_authorization(ev,identity,consent_sha256="5"*64,issued=105,
                expires=granted["expires"],now=105,allowances=dict(mutations=2,judgments=1,tokens=100,reservations=1),
                consumed_parent_ids=frozenset())
            if _controller:
                # Construct the exact shared Hub consent envelope for this
                # artificial parent; Hub independently owns real provenance.
                roles={stage:dict(provider="GPT",model="fixture") for stage in wire.legacy.STAGES}
                consent_body=dict(schema=1,purpose="RCV01_FINITE_OWNER_CONSENT_FIXTURE",
                    authority="NOT_ESTABLISHED",parent_use_sha256=ev["parent_use_sha256"],
                    checkpoint_evidence_sha256=auth["checkpoint_evidence_sha256"],child=identity,
                    parent_consent_sha256="6"*64,roles=roles,provider_identity={"GPT":"7"*64},
                    policy=budget["policy"],issued=auth["issued"],expires=auth["expires"],
                    allowances=auth["allowances"])
                hub_consent=dict(body=consent_body,sha256=manifest.digest(
                    "RCV01-FINITE-OWNER-CONSENT-FIXTURE-V1",consent_body))
                auth=dict(auth,consent_sha256=hub_consent["sha256"])
            child_session=dict(granted,session_id=identity["session_id"],issued=105)
            args=dict(prior_parent=proof,evidence=ev,candidate=auth,child_session=child_session)
            child_before={x.relative_to(child_link.root).as_posix():x.read_bytes() for x in child_link.root.rglob("*") if x.is_file()}
            preview=recovery.preview_after_child_setup(child_link,rt,**args)
            self.assertEqual(preview["state"],"SETUP_CHILD_PREVIEW_ONLY")
            self.assertEqual(preview["child"],identity)
            self.assertEqual(preview["preview"]["repeated_question_ticks"],1)
            self.assertEqual(preview["authority"],"NOT_ESTABLISHED")
            with self.assertRaisesRegex(ValueError,"RCV_CHILD_PARENT_CHANGED"):
                recovery.preview_after_child_setup(child_link,rt,**dict(args,prior_parent=dict(proof,lab_expires=0)))
            with self.assertRaisesRegex(ValueError,"RCV_CHILD_IDENTITY"):
                recovery.preview_after_child_setup(child_link,rt,**dict(args,candidate=dict(auth,child=dict(identity,session_id="9"*32))))
            self.assertEqual(after,{str(x.relative_to(new_root)):x.read_bytes() for x in new_root.rglob("*") if x.is_file()})
            self.assertEqual(child_before,{x.relative_to(child_link.root).as_posix():x.read_bytes() for x in child_link.root.rglob("*") if x.is_file()})
            self.assertEqual(f.computations,0)
            print("RCV01_ACTUAL_CHILD_REPREVIEW PASS fresh_setup_identity prior_parent unchanged no_grant",flush=True)
            # Disposable stage bound to actual child and both fixture proofs.
            # This parent is a first-question cut with zero saved records.
            # The Hub combined fixture additionally exercises nonempty records.
            pp=dict(key=cp_peer.key,now=105,consumed_parent_ids=frozenset())
            ch=manifest.fixture_challenge_record({}, {},ev,auth,
                hub_challenge="a"*32,lab_challenge="b"*32,now=105)
            hp=manifest.fixture_child_proof(ev,auth,role="HUB",challenge=ch["hub_challenge"],**pp)
            lp=manifest.fixture_child_proof(ev,auth,role="LAB",challenge=ch["lab_challenge"],**pp)
            used,hold=manifest.fixture_verify_hold_records({ch["parent_use_sha256"]:ch},{},ev,auth,
                key=cp_peer.key,hub_proof=hp,lab_proof=lp,now=105)
            if _controller:
                # The existing one-command regression now uses the actual
                # candidate embedded desktop adapter and protected approval.
                import ast,importlib.util
                repo=Path(__file__).resolve().parents[1]
                spec=importlib.util.spec_from_file_location("rcv_bundle_controller",repo/"scripts/bundle_runner_continuation.py")
                bundler=importlib.util.module_from_spec(spec);spec.loader.exec_module(bundler)
                tree=ast.parse(bundler.unsigned_product_review_source())
                nodes=[n for n in tree.body if
                    (isinstance(n,ast.FunctionDef) and n.name=="continuation_modules")
                    or (isinstance(n,ast.Assign) and any(isinstance(x,ast.Name)
                        and x.id=="CONTINUATION_SOURCES" for x in n.targets))]
                ns={};exec(compile(ast.Module(body=nodes,type_ignores=[]),"<unsigned-review>","exec"),ns)
                embedded=ns["continuation_modules"](include_v2=True)
                er=embedded["runner_rcv01_checkpoint_audit"]
                ed=embedded["runner_hlt_v2_desktop"]
                old_link=child_link
                child_link=ed.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),
                    now=lambda:105,crypto=crypto,auto_restore=True)
                child_link.lifecycle=old_link.lifecycle
                owner.hlt_link=child_link
                self.assertFalse(er._local_approval_path(base).exists())
                with self.assertRaisesRegex(ValueError,"RCV_LOCAL_APPROVAL_REQUIRED"):
                    child_link.approve_recovery_review(**args)
                protected=er.RecoveryControllerFixture(child_link,child_link.runtime)
                command_args=dict(args,challenge=ch,hub_proof=hp,lab_proof=lp)
                with self.assertRaisesRegex(ValueError,"RCV_LOCAL_APPROVAL_MISSING"):
                    protected.start(approved=True,protected_approval=True,**command_args)
                with self.assertRaisesRegex(ValueError,"RCV_HUB_CONSENT_REQUIRED"):
                    child_link.approve_recovery_review(approved=True,**args)
                with self.assertRaises(ValueError):
                    child_link.approve_recovery_review(approved=True,
                        hub_consent=dict(hub_consent,sha256="0"*64),challenge=ch,**args)
                # Authentic proposal, derived local parent and exactly one
                # owner-thread confirmation. No direct local approve call.
                import hmac,hashlib
                proposal=dict(schema=1,purpose="RCV01_ACTIVATION_PROPOSAL_REVIEW",
                    child=identity,issued=105,expires=min(auth["expires"],ch["expires"],165),
                    request_id="9"*32,evidence=ev,candidate=auth,child_session=child_session,
                    challenge=ch,hub_consent=hub_consent)
                def frame(value):
                    return wire.canonical(dict(body=value,mac=hmac.new(cp_peer.key,
                        b"RCV01-ACTIVATION-PROPOSAL-REVIEW-V1"+bytes([0])+wire.canonical(value),
                        hashlib.sha256).hexdigest()))
                proposal_path=base/er.ACTIVATION_PROPOSAL_REVIEW
                proposal_path.write_bytes(frame(dict(proposal,expires=105)))
                with self.assertRaisesRegex(ValueError,"RCV_PROPOSAL_TIME"):
                    er.read_activation_proposal_review(child_link)
                proposal_path.write_bytes(frame(proposal))
                with self.assertRaisesRegex(ValueError,"RCV_PROPOSAL_DECLINED"):
                    er.review_activation_proposal(child_link,child_link.runtime,lambda _:False)
                self.assertFalse(er._local_approval_path(base).exists())
                # The same actual unsigned candidate must drain a live
                # setup-only listener before requesting approval. Reopen
                # setup only in the disposable test, not a product retry.
                proposal_path.unlink()
                child_link.lifecycle=None
                child_link.start(approved=True)
                try:
                    live_setup=hub.ControlClient(child_store,cp_peer,transport=client.control_post,
                        allowed=lambda:True,now=lambda:105)
                    self.assertEqual(live_setup.reconnect(),identity)
                    proposal_path.write_bytes(frame(proposal))
                    self.assertTrue(child_link.blocks_update())
                    child_link.poll()
                    self.assertTrue(child_link.reserved)
                    self.assertFalse(er._local_approval_path(base).exists())
                    child_link.lifecycle._drain.join(timeout=15)
                    child_link.poll()
                    self.assertFalse(child_link.blocks_update())
                    self.assertFalse(owner.busy or owner.parquet_busy)
                    self.assertFalse(er._local_approval_path(base).exists())
                finally:
                    if child_link.reserved:
                        child_link.shutdown()
                        child_link.lifecycle._drain.join(timeout=15)
                        child_link.poll()
                # Cancellation during confirmation must not persist consent.
                def cancelled(_):
                    child_link.cancel.set()
                    return True
                with self.assertRaisesRegex(ValueError,"RCV_PROPOSAL_CANCELLED"):
                    er.review_activation_proposal(child_link,child_link.runtime,cancelled)
                self.assertFalse(er._local_approval_path(base).exists())
                # Reset only the artificial cancellation latch for the
                # positive test; the actual owner poll never retries.
                child_link.cancel.clear()
                confirmations=[]
                def confirm(summary):
                    confirmations.append(summary)
                    self.assertEqual(threading.get_ident(),owner_thread_for_proposal)
                    self.assertEqual(summary["allowances"],auth["allowances"])
                    self.assertEqual(summary["original_budget"],ev["budget"])
                    # Simulate modal reentrant owner polling.
                    child_link.poll()
                    return True
                owner_thread_for_proposal=threading.get_ident()
                owner.hlt_recovery_review_confirm=confirm
                if _real_dpapi:
                    # Actual generated method and Tk root; intercept only
                    # the human modal choice, not the protection or execution.
                    import tkinter as tk
                    import time
                    from tkinter import messagebox
                    from unittest.mock import patch
                    node=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef)
                        and n.name=="hlt_recovery_review_confirm")
                    gui_scope=dict(time=time,messagebox=messagebox)
                    exec(compile(ast.Module(body=[node],type_ignores=[]),
                        "<candidate-confirmation>","exec"),gui_scope)
                    root_ui=tk.Tk()
                    root_ui.withdraw()
                    try:
                        owner.root=root_ui
                        owner.hlt_setup_prompt=False
                        def actual_confirm(summary):
                            confirm(summary)
                            return gui_scope["hlt_recovery_review_confirm"](owner,summary)
                        owner.hlt_recovery_review_confirm=actual_confirm
                        with patch.object(messagebox,"askyesno",return_value=True) as modal:
                            child_link.poll();child_link.poll()
                            modal.assert_called_once()
                            self.assertIn("RCV-01",modal.call_args.args[0])
                            self.assertIn("トークン 100",modal.call_args.args[1])
                            self.assertIn("実AI送信",modal.call_args.args[1])
                            self.assertIs(modal.call_args.kwargs["parent"],root_ui)
                            self.assertFalse(owner.hlt_setup_prompt)
                    finally:root_ui.destroy()
                else:
                    child_link.poll()
                    child_link.poll()
                self.assertEqual(len(confirmations),1)
                self.assertEqual(child_link.recovery_start_deadline,min(auth["expires"],ch["expires"]))
                self.assertTrue(child_link.recovery_waiting_start())
                # Inspect the real guard at the exact expiry boundary without
                # mutating the continuing fixture or resetting durable state.
                saved_now=child_link.now
                try:
                    child_link.now=lambda:child_link.recovery_start_deadline
                    self.assertFalse(child_link.recovery_waiting_start())
                finally:child_link.now=saved_now
                self.assertTrue(child_link.recovery_waiting_start())
                print("RCV01_FINITE_START_WAIT PASS protected approval deadline and expiry boundary",flush=True)
                print("RCV01_ACTIVE_SETUP_DRAIN PASS actual candidate live setup drains before one confirmation; cancelled modal cannot approve",flush=True)
                local=er._read_local_approval(child_link,ev,auth,child_session)
                self.assertEqual(local["context"]["prior_parent"],proof)
                if _real_dpapi:
                    import subprocess
                    # Independent same-user process reports only a digest.
                    approval_path=er._local_approval_path(base)
                    blob=approval_path.read_bytes()
                    self.assertNotEqual(blob,wire.canonical(local))
                    code=("import sys,hashlib; from pathlib import Path; "
                          "sys.path.insert(0,sys.argv[1]); from vault import dpapi; "
                          "print(hashlib.sha256(dpapi(Path(sys.argv[2]).read_bytes(),False)).hexdigest())")
                    result=subprocess.run([sys.executable,"-c",code,str(vault_path.parent),str(approval_path)],
                        capture_output=True,text=True,check=True,timeout=15)
                    self.assertEqual(result.stdout.strip(),hashlib.sha256(wire.canonical(local)).hexdigest())
                    approval_path.write_bytes(b"invalid DPAPI fixture")
                    try:
                        with self.assertRaisesRegex(ValueError,"RCV_LOCAL_APPROVAL_MISMATCH"):
                            er._read_local_approval(child_link,ev,auth,child_session)
                    finally:approval_path.write_bytes(blob)
                    self.assertEqual(er._read_local_approval(child_link,ev,auth,child_session),local)
                    print("RCV01_WINDOWS_DPAPI_APPROVAL PASS current-user crypto separate process readback corrupt refusal candidate dialog callback",flush=True)
                self.assertEqual(local["hub_consent"],hub_consent)
                self.assertEqual(local["allowances"],auth["allowances"])
                self.assertEqual(local["hub_consent_sha256"],auth["consent_sha256"])
                self.assertEqual(local["authority"],"NOT_ESTABLISHED")
                with self.assertRaisesRegex(ValueError,"RCV_LOCAL_APPROVAL_ALREADY_BOUND"):
                    child_link.approve_recovery_review(approved=True,hub_consent=hub_consent,challenge=ch,**args)
                with self.assertRaisesRegex(ValueError,"RCV_LOCAL_APPROVAL_REQUIRED"):
                    protected.start(approved=True,**command_args)
                with self.assertRaises(ValueError):
                    protected.start(approved=True,protected_approval=True,
                        **dict(command_args,hub_proof=dict(hp,mac="0"*64)))
                self.assertFalse((base/er.STAGE_FOLDER).exists())
                self.assertFalse((base/er.ACTIVATION_REGISTRY_FIXTURE).exists())
                # Independent peer publishes one immutable authenticated IPC
                # command; no direct Python call supplies execution arguments.
                import hmac,hashlib
                body=dict(schema=1,purpose="RCV01_ACTIVATION_START_REVIEW",
                    child=identity,parent_use_sha256=ev["parent_use_sha256"],
                    candidate_sha256=manifest.digest("RCV01-CHILD-AUTHORIZATION-V2",auth),
                    consent_sha256=auth["consent_sha256"],challenge_sha256=ch["record_sha256"],
                    hub_proof=hp,lab_proof=lp,issued=105,expires=min(auth["expires"],ch["expires"],165),
                    request_id="8"*32)
                envelope=dict(body=body,mac=hmac.new(cp_peer.key,
                    b"RCV01-ACTIVATION-START-REVIEW-V1"+bytes([0])+wire.canonical(body),
                    hashlib.sha256).hexdigest())
                command_file=base/er.ACTIVATION_COMMAND_REVIEW
                # Same-directory exclusive publication, no overwrite.
                tmp_command=base/"fixture-command-publish.tmp"
                with tmp_command.open("xb") as stream:
                    stream.write(wire.canonical(envelope));stream.flush();os.fsync(stream.fileno())
                os.link(tmp_command,command_file)
                tmp_command.unlink()
                self.assertEqual(er.read_activation_command_review(child_link),command_args)
                child_link.poll()
                command=child_link.recovery_review
                self.assertIsNotNone(command)
                self.assertEqual(command.state,"WAITING_FRESH_PROOF")
                ack_file=base/er.ACTIVATION_ACK_REVIEW
                ack=dict(schema=1,purpose="RCV01_ACTIVATION_ACK_REVIEW",child=identity,
                    parent_use_sha256=ev["parent_use_sha256"],
                    request_sha256=manifest.digest("RCV01-ACTIVATION-START-REVIEW-V1",body),
                    state="QUEUED_REVIEW",authority="NOT_ESTABLISHED",automatic_retry=False)
                ack_expected=wire.canonical(dict(body=ack,mac=hmac.new(cp_peer.key,
                    b"RCV01-ACTIVATION-ACK-REVIEW-V1"+bytes([0])+wire.canonical(ack),
                    hashlib.sha256).hexdigest()))
                self.assertEqual(ack_file.read_bytes(),ack_expected)
                with self.assertRaisesRegex(ValueError,"RCV_ACTIVATION_ALREADY_QUEUED"):
                    er.queue_activation_command_review(child_link,child_link.runtime)
                try:
                    child_link.poll()
                    self.assertEqual(command.state,"WAITING_FRESH_PROOF")
                    self.assertFalse(child_link.execution_allowed())
                    self.assertEqual(command.ready["state"],"READY")
                    self.assertEqual(command.bound["authority"],"NOT_ESTABLISHED")
                    self.assertTrue(owner.busy and child_link.blocks_update())
                    with self.assertRaisesRegex(ValueError,"RCV_CONTROLLER_ALREADY_ATTEMPTED"):
                        child_link.start_recovery_review()
                    server=command.listener.lifecycle._server
                    fresh_peer=Pairing(server.server_port,identity["pairing_id"],identity["session_id"],cp_peer.key)
                    reconnect=hub.ControlClient(child_store,fresh_peer,transport=client.control_post,
                        allowed=lambda:True,now=lambda:105)
                    self.assertEqual(reconnect.reconnect(),identity)
                    child_link.poll()
                    self.assertEqual(command.state,"ACTIVE")
                    req=dict(v=2,kind="request",profile_sha256=wire.PROFILE,
                        pairing_id=identity["pairing_id"],session_id=identity["session_id"],
                        request_id="a"*32,issued=105,op="tick",seq=1,body={"response":None})
                    raw=client.loopback_post(server.server_port,wire.sign(req,"request",key=cp_peer.key))
                    self.assertEqual(client.validate_response(raw,cp_peer.key,req)["state"],"NEED_DECISION")
                    req=dict(req,request_id="d"*32,op="stop",seq=None,body={})
                    raw=client.loopback_post(server.server_port,wire.sign(req,"request",key=cp_peer.key))
                    self.assertEqual(client.validate_response(raw,cp_peer.key,req)["state"],"STOPPED")
                finally:
                    child_link.stop(approved=True)
                    command.listener.lifecycle._drain.join(timeout=15)
                    child_link.poll()
                    self.assertEqual(command.state,"DRAINED")
                self.assertFalse(owner.busy or owner.parquet_busy or child_link.blocks_update())
                closure_file=base/er.RECOVERY_CLOSURE_REVIEW
                closure_bytes=closure_file.read_bytes()
                closure=wire.decode(closure_bytes)
                self.assertEqual(closure,command.closure)
                closed=closure["body"]
                self.assertEqual(closed["state"],"CLOSED_LOCAL_ONLY")
                self.assertEqual(closed["authority"],"NOT_ESTABLISHED")
                self.assertEqual(closed["committed"],1)
                self.assertEqual(closed["max_ticks"],2)
                self.assertEqual(closed["cumulative_mutations"],budget["mutations_used"]+1)
                self.assertEqual(closed["cumulative_saved_decisions"],0)
                self.assertEqual(closed["last_state"],"NEED_DECISION")
                self.assertIsNone(closed["terminal_sha256"])
                # Reconstruct the exact closure hash independently from
                # immutable record bytes, with STOP control state separate.
                saved_records=er.records.RecordIO(child_link.root).snapshot()
                revoked=wire.decode(saved_records[cycles.REVOKED])
                self.assertEqual(revoked,dict(session_sha256=er._digest(child_session)))
                self.assertTrue(journal.stopped(child_link.root,identity["pairing_id"],
                    identity["session_id"],wire.PROFILE,contract_sha256=identity["contract_sha256"]))
                logical={name:hashlib.sha256(raw).hexdigest()
                    for name,raw in saved_records.items() if name!=cycles.REVOKED}
                expected=hashlib.sha256(wire.canonical(logical)).hexdigest()
                full=hashlib.sha256(wire.canonical({name:hashlib.sha256(raw).hexdigest()
                    for name,raw in saved_records.items()})).hexdigest()
                self.assertEqual(closed["snapshot_sha256"],expected)
                self.assertNotEqual(closed["snapshot_sha256"],full)
                self.assertEqual(closed["provider_accounting"],"REQUIRED")
                self.assertEqual(closed["further_continuation"],"NOT_AUTHORIZED")
                self.assertEqual(closure["mac"],hmac.new(cp_peer.key,
                    b"RCV01-RECOVERY-CLOSURE-REVIEW-V1"+bytes([0])+wire.canonical(closed),
                    hashlib.sha256).hexdigest())
                child_link.poll()
                self.assertEqual(closure_file.read_bytes(),closure_bytes)
                with self.assertRaisesRegex(ValueError,"RCV_CLOSURE_ALREADY_RECORDED"):
                    er.finalize_recovery_closure_review(command)
                print("RCV01_RECOVERY_CLOSURE PASS drained signed stop exact inherited prefix no further authority",flush=True)
                self.assertEqual(after,{str(x.relative_to(new_root)):x.read_bytes() for x in new_root.rglob("*") if x.is_file()})
                self.assertFalse((child_link.root/desk.EXECUTION_CONSENT).exists())
                self.assertEqual(f.computations,0)
                restarted=ed.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),
                    now=lambda:105,crypto=crypto,auto_restore=True)
                owner.hlt_link=restarted
                self.assertTrue(ed.recovery_review_artifacts_present(base))
                before_restart={x.relative_to(base).as_posix():x.read_bytes()
                    for x in base.rglob("*") if x.is_file()}
                # The explicit setup/start routes are guarded even before
                # the first automatic owner poll after restart.
                with self.assertRaisesRegex(ValueError,"RCV_SETUP_REVIEW_REQUIRED"):
                    ed.prepare_setup(owner,approved=True,fresh=True,crypto=crypto)
                with self.assertRaisesRegex(ValueError,"RCV_SETUP_REVIEW_REQUIRED"):
                    restarted.start(approved=True)
                restarted.poll()
                self.assertTrue(restarted.blocked)
                self.assertFalse(restarted.blocks_update())
                self.assertEqual(before_restart,{x.relative_to(base).as_posix():x.read_bytes()
                    for x in base.rglob("*") if x.is_file()})
                print("RCV01_RESTART_SETUP_GUARD PASS retained evidence blocks ordinary allocation and start before first poll",flush=True)
                self.assertIsNone(restarted.lifecycle)
                self.assertEqual(command_file.read_bytes(),wire.canonical(envelope))
                self.assertEqual(ack_file.read_bytes(),ack_expected)
                print("RCV01_SINGLE_CONTROLLER_FIXTURE PASS shared START ACK protected context IPC owner poll stop restart HOLD",flush=True)
                if _real_dpapi:
                    print("RCV01_WINDOWS_DPAPI_FULL_PATH PASS actual Windows protection through signed stop and audited closure",flush=True)
                return
            staged=dict(args,challenge=used,hold=hold)
            with self.assertRaisesRegex(ValueError,"RCV_STAGE_CHALLENGE"):
                recovery.stage_child_fixture(child_link,rt,**dict(staged,challenge=ch))
            with owner.runner_execution_lock:
                with self.assertRaisesRegex(ValueError,"RCV_CHILD_BUSY"):
                    recovery.stage_child_fixture(child_link,rt,**staged)
            header=recovery.stage_child_fixture(child_link,rt,**staged)
            stage=base/recovery.STAGE_FOLDER
            self.assertEqual(recovery.inspect_stage_fixture(stage,header,child_session),{})
            with self.assertRaisesRegex(ValueError,"RCV_STAGE_EXISTS"):
                recovery.stage_child_fixture(child_link,rt,**staged)
            # One permanent local intent, not a grant. Lost acknowledgement
            # is reconciled by readback, never by re-reserving.
            recovery.provision_activation_registry_fixture(base,approved=True)
            empty_registry=(base/recovery.ACTIVATION_REGISTRY_FIXTURE).read_bytes()
            activation=dict(staged,header=header)
            with self.assertRaisesRegex(ValueError,"RCV_ACTIVATION_APPROVAL"):
                recovery.reserve_activation_intent_fixture(child_link,rt,**activation)
            with owner.runner_execution_lock:
                with self.assertRaisesRegex(ValueError,"RCV_CHILD_BUSY"):
                    recovery.reserve_activation_intent_fixture(child_link,rt,approved=True,**activation)
            intent=recovery.reserve_activation_intent_fixture(child_link,rt,approved=True,**activation)
            self.assertEqual(intent["state"],"HOLD_REVIEW")
            self.assertEqual(intent["authority"],"NOT_ESTABLISHED")
            self.assertEqual(intent["allowances"],auth["allowances"])
            self.assertEqual(recovery.read_activation_intent_fixture(base,ev["parent_use_sha256"]),intent)
            with self.assertRaisesRegex(ValueError,"RCV_ACTIVATION_ALREADY_RESERVED"):
                recovery.reserve_activation_intent_fixture(child_link,rt,approved=True,**activation)
            self.assertEqual(recovery.read_activation_intent_fixture(base,ev["parent_use_sha256"]),intent)
            print("RCV01_ACTIVATION_INTENT_FIXTURE PASS durable local HOLD no grant readback no reserve replay",flush=True)
            # Test the actual unsigned embedded candidate against the
            # real durable intent before INSTALL_ATTEMPT or child writes.
            import ast,importlib.util
            repo_root=Path(__file__).resolve().parents[1]
            bundle_file=repo_root/"scripts/bundle_runner_continuation.py"
            spec=importlib.util.spec_from_file_location("rcv_bundle_review",bundle_file)
            bundler=importlib.util.module_from_spec(spec);spec.loader.exec_module(bundler)
            signed_path=repo_root/"operations/runner_dist/START_GUI.pyw"
            manifest_path=repo_root/"operations/runner_release.json"
            signed_before=(signed_path.read_bytes(),manifest_path.read_bytes())
            tree=ast.parse(bundler.unsigned_product_review_source())
            nodes=[n for n in tree.body if
                (isinstance(n,ast.FunctionDef) and n.name=="continuation_modules")
                or (isinstance(n,ast.Assign) and any(isinstance(x,ast.Name)
                    and x.id=="CONTINUATION_SOURCES" for x in n.targets))]
            ns={}
            exec(compile(ast.Module(body=nodes,type_ignores=[]),"<unsigned-review>","exec"),ns)
            self.assertFalse(any(n.startswith("runner_rcv01_") for n in ns["continuation_modules"]()))
            prior_modules=dict(sys.modules)
            embedded=ns["continuation_modules"](include_v2=True)
            self.assertEqual(set(embedded),set(ns["CONTINUATION_SOURCES"]))
            er=embedded["runner_rcv01_checkpoint_audit"]
            self.assertIs(er.wire,embedded["runner_hlt_v2_wire"])
            self.assertIs(er.records,embedded["runner_hlt_v2_records"])
            self.assertTrue(all(sys.modules.get(n) is prior_modules.get(n) for n in embedded))
            self.assertEqual(signed_before,(signed_path.read_bytes(),manifest_path.read_bytes()))
            with self.assertRaisesRegex(ValueError,"RCV_ORDINARY_PATH"):
                er.require_ordinary_path_fixture(base,child_link.root,identity["session_id"],fresh=True)
            # Call the actual patched ordinary grant and attach methods
            # using a trusted artificial desktop state, with no real listener.
            ed=embedded["runner_hlt_v2_desktop"]
            from types import SimpleNamespace
            import threading
            fake=SimpleNamespace(owner=SimpleNamespace(runner_execution_lock=threading.Lock()),
                base=base,root=child_link.root,record=child_rec,reserved=True,host=None,
                cancel=threading.Event(),lifecycle=SimpleNamespace(blocks_update=lambda:True),
                setup_allowed=lambda:True,sample_auth=lambda:None)
            with self.assertRaisesRegex(ValueError,"RCV_ORDINARY_PATH"):
                ed.DesktopBinding.authorize_execution(fake,child_session["queue_record"],approved=True)
            with self.assertRaisesRegex(ValueError,"RCV_ORDINARY_PATH"):
                ed.DesktopBinding.attach_existing(fake,approved=True)
            self.assertEqual(child_before,{x.relative_to(child_link.root).as_posix():x.read_bytes()
                for x in child_link.root.rglob("*") if x.is_file()})
            print("RCV01_UNSIGNED_BUNDLE_REVIEW PASS embedded modules ordinary grant and attach refuse preinstall intent",flush=True)
            anchor=base/recovery.ACTIVATION_ANCHOR_FIXTURE
            registry=base/recovery.ACTIVATION_REGISTRY_FIXTURE
            protected_bytes=anchor.read_bytes()
            registry_bytes=registry.read_bytes()
            recovery._verify_activation_anchor(child_link,intent)
            def ordinary_refused():
                with self.assertRaisesRegex(ValueError,"RCV_ORDINARY_PATH"):
                    ed.DesktopBinding.authorize_execution(fake,child_session["queue_record"],approved=True)
                with self.assertRaisesRegex(ValueError,"RCV_ORDINARY_PATH"):
                    ed.DesktopBinding.attach_existing(fake,approved=True)
            # All destructive operations here are on disposable fixtures.
            registry.unlink()
            try:
                ordinary_refused()
                with self.assertRaisesRegex(ValueError,"RCV_ACTIVATION_ANCHOR_EXISTS"):
                    recovery.provision_activation_registry_fixture(base,approved=True)
                registry.write_bytes(empty_registry)
                ordinary_refused()
                with self.assertRaisesRegex(ValueError,"RCV_INSTALL_NO_INTENT"):
                    recovery.install_ready_fixture(child_link,rt,approved=True,**activation)
            finally:registry.write_bytes(registry_bytes)
            anchor.unlink()
            try:
                ordinary_refused()
                with self.assertRaisesRegex(ValueError,"RCV_ACTIVATION_ANCHOR_MISSING"):
                    recovery.install_ready_fixture(child_link,rt,approved=True,**activation)
                anchor.write_bytes(b"corrupt")
                ordinary_refused()
                with self.assertRaisesRegex(ValueError,"RCV_ACTIVATION_ANCHOR_MISMATCH"):
                    recovery.install_ready_fixture(child_link,rt,approved=True,**activation)
            finally:anchor.write_bytes(protected_bytes)
            recovery._verify_activation_anchor(child_link,intent)
            self.assertEqual(registry.read_bytes(),registry_bytes)
            self.assertEqual(child_before,{x.relative_to(child_link.root).as_posix():x.read_bytes()
                for x in child_link.root.rglob("*") if x.is_file()})
            print("RCV01_ACTIVATION_ANCHOR_FIXTURE PASS missing replaced registry and missing corrupt anchor fail closed",flush=True)
            # Read-only reconciliation bound to actual protected fresh key
            # and peer-selected nonce, even after original execution expiry.
            import hmac,hashlib
            status_args=dict(parent_use_sha256=ev["parent_use_sha256"],
                candidate_sha256=intent["candidate_sha256"],challenge="7"*32,issued=105)
            db_path=base/recovery.ACTIVATION_REGISTRY_FIXTURE
            before_registry=db_path.read_bytes()
            status=recovery.activation_status_fixture(child_link,**status_args)
            expected=dict(schema=1,purpose="RCV01_ACTIVATION_STATUS_FIXTURE",authority="NOT_ESTABLISHED",
                parent_use_sha256=ev["parent_use_sha256"],candidate_sha256=intent["candidate_sha256"],
                child=identity,challenge="7"*32,request_issued=105,
                intent_sha256=intent["record_sha256"],state="HOLD_REVIEW",automatic_retry=False)
            self.assertEqual(status["body"],expected)
            tag=hmac.new(cp_peer.key,b"RCV01-ACTIVATION-STATUS-FIXTURE-V1\x00"+wire.canonical(expected),
                hashlib.sha256).hexdigest()
            self.assertEqual(status["mac"],tag)
            self.assertNotEqual(status["mac"],hmac.new(peer.key,
                b"RCV01-ACTIVATION-STATUS-FIXTURE-V1\x00"+wire.canonical(expected),hashlib.sha256).hexdigest())
            for change in (dict(challenge="0"*32),dict(issued=106),
                           dict(candidate_sha256="0"*64),dict(parent_use_sha256="0"*64)):
                with self.assertRaises(ValueError):
                    recovery.activation_status_fixture(child_link,**dict(status_args,**change))
            previous_now=child_link.now
            try:
                child_link.now=lambda:auth["expires"]+1
                with self.assertRaisesRegex(ValueError,"RCV_ACTIVATION_STATUS_TIME"):
                    recovery.activation_status_fixture(child_link,**status_args)
                late=recovery.activation_status_fixture(child_link,**dict(status_args,
                    issued=auth["expires"]+1,challenge="8"*32))
                self.assertEqual(late["body"]["state"],"HOLD_REVIEW")
                self.assertEqual(late["body"]["authority"],"NOT_ESTABLISHED")
                self.assertFalse(late["body"]["automatic_retry"])
            finally:child_link.now=previous_now
            self.assertEqual(db_path.read_bytes(),before_registry)
            print("RCV01_ACTIVATION_STATUS_FIXTURE PASS protected fresh key nonce bound HOLD read only expiry no renewal",flush=True)
            marker=stage/recovery.STAGE_MARKER
            marker.unlink() # fixture only: simulate incomplete stage
            with self.assertRaisesRegex(ValueError,"RCV_STAGE_INCOMPLETE"):
                recovery.inspect_stage_fixture(stage,header,child_session)
            self.assertEqual(after,{str(x.relative_to(new_root)):x.read_bytes() for x in new_root.rglob("*") if x.is_file()})
            self.assertEqual(child_before,{x.relative_to(child_link.root).as_posix():x.read_bytes() for x in child_link.root.rglob("*") if x.is_file()})
            self.assertEqual(f.computations,0)
            print("RCV01_LAB_STAGE_FIXTURE PASS lock exact actual child hold marker no activation",flush=True)
            # Restore only the disposable fixture marker, then install the
            # actual child baseline without any execution consent or host.
            marker.write_bytes(wire.canonical(header))
            install_args=dict(activation,approved=True)
            with self.assertRaisesRegex(ValueError,"RCV_INSTALL_APPROVAL"):
                recovery.install_ready_fixture(child_link,rt,**dict(install_args,approved=False))
            with owner.runner_execution_lock:
                with self.assertRaisesRegex(ValueError,"RCV_CHILD_BUSY"):
                    recovery.install_ready_fixture(child_link,rt,**install_args)
            ready=recovery.install_ready_fixture(child_link,rt,**install_args)
            self.assertEqual(ready["state"],"READY")
            self.assertEqual(ready["authority"],"NOT_ESTABLISHED")
            self.assertEqual(recovery.read_install_fixture(base,ev["parent_use_sha256"])["records"]["READY"],ready)
            self.assertEqual(recovery.read_activation_intent_fixture(base,ev["parent_use_sha256"]),intent)
            self.assertFalse((child_link.root/desk.EXECUTION_CONSENT).exists())
            self.assertFalse((child_link.root/desk.EXECUTION_CLAIM).exists())
            self.assertFalse(child_link.execution_allowed())
            self.assertIsNone(child_link.host)
            self.assertEqual(journal.status(child_link.root,identity["pairing_id"],identity["session_id"],
                wire.PROFILE,contract_sha256=identity["contract_sha256"])["max_ticks"],2)
            with self.assertRaisesRegex(ValueError,"RCV_INSTALL_ALREADY_ATTEMPTED"):
                recovery.install_ready_fixture(child_link,rt,**install_args)
            self.assertEqual(after,{str(x.relative_to(new_root)):x.read_bytes() for x in new_root.rglob("*") if x.is_file()})
            self.assertEqual(f.computations,0)
            print("RCV01_READY_INSTALL_FIXTURE PASS actual child exact ceiling permanent attempt no grant",flush=True)
            # READY alone is not authorization. Bind a separate finite
            # fixture approval after rechecking actual child and journal.
            consent_args=dict(evidence=ev,candidate=auth,child_session=child_session,
                challenge=used,hold=hold,header=header)
            with self.assertRaisesRegex(ValueError,"RCV_READY_CONSENT_APPROVAL"):
                recovery.bind_ready_consent_fixture(child_link,rt,**consent_args)
            previous_now=child_link.now
            try:
                child_link.now=lambda:auth["expires"]
                with self.assertRaisesRegex(ValueError,"RCV_READY_CONSENT_EXPIRED"):
                    recovery.bind_ready_consent_fixture(child_link,rt,approved=True,**consent_args)
            finally:child_link.now=previous_now
            installed_before={x.relative_to(child_link.root).as_posix():x.read_bytes()
                for x in child_link.root.rglob("*") if x.is_file()}
            bound=recovery.bind_ready_consent_fixture(child_link,rt,approved=True,**consent_args)
            self.assertEqual(bound["state"],"READY_CONSENT")
            self.assertEqual(bound["authority"],"NOT_ESTABLISHED")
            self.assertEqual(bound["ready_sha256"],ready["record_sha256"])
            self.assertEqual(bound["allowances"],auth["allowances"])
            self.assertEqual(bound["expires"],auth["expires"])
            self.assertEqual(recovery.read_install_fixture(base,ev["parent_use_sha256"])["records"]["READY_CONSENT"],bound)
            with self.assertRaisesRegex(ValueError,"RCV_READY_CONSENT_ALREADY_BOUND"):
                recovery.bind_ready_consent_fixture(child_link,rt,approved=True,**consent_args)
            self.assertEqual(installed_before,{x.relative_to(child_link.root).as_posix():x.read_bytes()
                for x in child_link.root.rglob("*") if x.is_file()})
            self.assertFalse(child_link.execution_allowed())
            self.assertIsNone(child_link.host)
            self.assertEqual(f.computations,0)
            print("RCV01_READY_CONSENT_FIXTURE PASS explicit finite binding ready journal no renewal no product grant",flush=True)
            # Finite authenticated loopback host, not attached to desktop.
            with self.assertRaisesRegex(ValueError,"RCV_HOST_APPROVAL"):
                recovery.build_ready_host_fixture(child_link,rt,**consent_args)
            host=recovery.build_ready_host_fixture(child_link,rt,approved=True,**consent_args)
            with self.assertRaisesRegex(ValueError,"RCV_HOST_ALREADY_ATTEMPTED"):
                recovery.build_ready_host_fixture(child_link,rt,approved=True,**consent_args)
            # Reuse owner lifecycle rather than unreserved raw server.
            listener=recovery.ReadyListenerFixture(child_link,host)
            owner_thread=threading.get_ident()
            original_get=owner.token.get
            def owner_only_get():
                self.assertEqual(threading.get_ident(),owner_thread)
                return original_get()
            from unittest.mock import patch
            with patch.object(owner.token,"get",side_effect=owner_only_get):
                listener.start(approved=True,fresh_reconnect=True)
                self.assertTrue(child_link.blocks_update())
                self.assertTrue(owner.busy and owner.parquet_busy)
                self.assertEqual(listener.poll(),"WAITING_FRESH_PROOF")
                with self.assertRaisesRegex(ValueError,"RCV_LISTENER_BUSY"):
                    recovery.ReadyListenerFixture(child_link,host).start(approved=True)
            server=listener.lifecycle._server
            try:
                def rpc(op,request_id,seq=None,body=None):
                    req=dict(v=2,kind="request",profile_sha256=wire.PROFILE,
                        pairing_id=identity["pairing_id"],session_id=identity["session_id"],
                        request_id=request_id,issued=105,op=op,seq=seq,body=body or {})
                    with patch.object(owner.token,"get",side_effect=owner_only_get):
                        raw=client.loopback_post(server.server_port,wire.sign(req,"request",key=cp_peer.key))
                    return req,client.validate_response(raw,cp_peer.key,req)
                before_proof=journal.status(child_link.root,identity["pairing_id"],identity["session_id"],
                    wire.PROFILE,contract_sha256=identity["contract_sha256"])
                with self.assertRaises(hub_codec.CodecError):
                    rpc("tick","a"*32,1,{"response":None})
                self.assertEqual(journal.status(child_link.root,identity["pairing_id"],identity["session_id"],
                    wire.PROFILE,contract_sha256=identity["contract_sha256"]),before_proof)
                # Independent Hub control client reuses its saved contract,
                # but obtains a new proof on the actual new listener.
                fresh_peer=Pairing(server.server_port,identity["pairing_id"],identity["session_id"],cp_peer.key)
                reconnected=hub.ControlClient(child_store,fresh_peer,transport=client.control_post,
                    allowed=lambda:True,now=lambda:105)
                with patch.object(owner.token,"get",side_effect=owner_only_get):
                    self.assertEqual(reconnected.reconnect(),identity)
                    self.assertEqual(listener.poll(),"ACTIVE")
                self.assertTrue(listener.data_attached)
                req,q=rpc("tick","a"*32,1,{"response":None})
                self.assertEqual(q["state"],"NEED_DECISION")
                answer=f.answer(q)
                req,saved=rpc("tick","b"*32,2,{"response":answer})
                self.assertEqual((saved["state"],saved["stage"]),("SAVED","PLAN"))
                _,receipt=rpc("receipt","c"*32,body={"seq":2,"request_sha256":wire.request_digest(req)})
                self.assertEqual(receipt["result"],saved)
                _,stopped=rpc("stop","d"*32)
                self.assertEqual(stopped["state"],"STOPPED")
                self.assertTrue(journal.stopped(child_link.root,identity["pairing_id"],identity["session_id"],
                    wire.PROFILE,contract_sha256=identity["contract_sha256"]))
                self.assertTrue((child_link.root/cycles.REVOKED).exists())
            finally:
                listener.stop()
                self.assertTrue(child_link.blocks_update())
                listener.lifecycle._drain.join(timeout=15)
                self.assertEqual(listener.poll(),"DRAINED")
            self.assertFalse(child_link.blocks_update())
            self.assertFalse(owner.busy or owner.parquet_busy)
            self.assertFalse(child_link.execution_allowed())
            self.assertIsNone(child_link.host)
            self.assertFalse((child_link.root/desk.EXECUTION_CONSENT).exists())
            self.assertFalse((child_link.root/desk.EXECUTION_CLAIM).exists())
            self.assertEqual(after,{str(x.relative_to(new_root)):x.read_bytes() for x in new_root.rglob("*") if x.is_file()})
            self.assertEqual(f.computations,0)
            print("RCV01_READY_HOST_FIXTURE PASS signed loopback two ticks receipt stop no desktop grant",flush=True)
            print("RCV01_READY_LISTENER_FIXTURE PASS owner-only auth sampling busy update gate through drain",flush=True)
            print("RCV01_FRESH_RECONNECT_FIXTURE PASS no data before proof existing combined control and data routes",flush=True)



    def test_inactive_owner_stop_without_current_token(self):
        import threading
        from types import SimpleNamespace
        import runner_hlt_v2_desktop as desk
        import runner_hlt_v2_pairing as pairing
        import runner_hlt_v2_journal as journal
        import runner_hlt_v2_wire as wire
        import runner_synthetic_cycles as cycles
        import test_runner_zip_synthetic_cycles as fixture
        from runner_job_controller import _once
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve();root=base/desk.FOLDER
            owner=SimpleNamespace(path=str(base/"existing.sqlite"),busy=False,resident=False,
                parquet_busy=False,catalog_busy=False,folder_dialog=None,closing=False,
                saved_token="fixture-owner",token=SimpleNamespace(get=lambda:owner.saved_token),
                runner_execution_lock=threading.Lock(),buttons=lambda:None)
            def crypto(raw,protect):return b"fixture:"+raw[::-1] if protect else raw[8:][::-1]
            f=fixture.SyntheticCycleTests("test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute")
            f.setUp();self.addCleanup(f.doCleanups)
            desk.prepare_setup(owner,approved=True,crypto=crypto)
            record=pairing.load(root,crypto=crypto)
            session=dict(f.session,session_id=record["session_id"])
            # Artificial pre-existing local session; no listener or peer proof.
            (root/cycles.SESSION).write_bytes(wire.canonical(session))
            source=(root/cycles.SESSION).read_bytes()
            owner.saved_token=""
            link=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:101,
                crypto=crypto,auto_restore=True)
            with self.assertRaises(ValueError):link.revoke_inactive()
            self.assertFalse((root/desk.SETUP_STOP).exists())
            owner.busy=True
            with self.assertRaises(ValueError):link.revoke_inactive(approved=True)
            owner.busy=False
            link.revoke_inactive(approved=True)
            self.assertTrue((root/desk.SETUP_STOP).exists())
            self.assertTrue((root/cycles.REVOKED).exists())
            self.assertEqual((root/cycles.SESSION).read_bytes(),source)
            self.assertFalse((root/journal.NAME).exists())
            self.assertFalse((root/desk.EXECUTION_CONSENT).exists())
            before={str(x.relative_to(root)):x.read_bytes() for x in root.rglob("*") if x.is_file()}
            link.revoke_inactive(approved=True)
            owner.saved_token="fixture-owner"
            reopened=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:102,
                crypto=crypto,auto_restore=True)
            reopened.poll()
            self.assertIsNone(reopened.lifecycle)
            self.assertTrue(reopened.blocked)
            self.assertEqual(before,{str(x.relative_to(root)):x.read_bytes() for x in root.rglob("*") if x.is_file()})
            self.assertEqual(f.computations,0)
            print("CQ02_G4_INACTIVE_STOP PASS no_current_token no_listener immutable_session no_regrant",flush=True)


    def test_desktop_auto_db_save_and_drained_evidence(self):
        import threading
        import socket
        from types import SimpleNamespace
        import ast
        import hashlib
        import json
        # Use the actual reviewed source embedded in the distributed file.
        # No imported development adapter may stand in for the installed code.
        root_dir=Path(__file__).resolve().parents[1]
        source=root_dir/"operations/runner_dist/START_GUI.pyw"
        # Distribution updater consumes raw committed Git bytes, not the
        # checkout after Windows core.autocrlf conversion. Reuse verifier.
        from verify_runner_zip_manifest import committed
        manifest=json.loads(committed("operations/runner_release.json"))
        raw=committed("operations/runner_dist/START_GUI.pyw")
        self.assertEqual(hashlib.sha256(raw).hexdigest(),manifest["files"]["START_GUI.pyw"])
        self.assertEqual(source.read_text(encoding="utf-8"),raw.decode("utf-8"))
        tree=ast.parse(raw.decode("utf-8"))
        nodes=[n for n in tree.body if
            (isinstance(n,ast.FunctionDef) and n.name=="continuation_modules") or
            (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and
                t.id=="CONTINUATION_SOURCES" for t in n.targets))]
        ns={}
        exec(compile(ast.Module(body=nodes,type_ignores=[]),str(source),"exec"),ns)
        modules=ns["continuation_modules"](include_v2=True)
        desk=modules["runner_hlt_v2_desktop"]
        pairing=modules["runner_hlt_v2_pairing"]
        wire=modules["runner_hlt_v2_wire"]
        evidence=modules["runner_hlt_v2_evidence"]
        store=modules["runner_research_store"]
        journal=modules["runner_hlt_v2_journal"]
        cycles=modules["runner_synthetic_cycles"]
        self.assertIs(evidence.desktop,desk)
        self.assertIs(evidence.journal,journal)
        self.assertIs(evidence.store,store)
        self.assertIs(desk.cycles,cycles)
        self.assertIs(desk.pairing,pairing)
        self.assertIs(desk.wire,wire)
        self.assertIsNot(desk,sys.modules.get("runner_hlt_v2_desktop"))
        self.assertIsNot(store,sys.modules.get("runner_research_store"))
        import test_runner_migration_preflight as migration
        import test_runner_zip_synthetic_cycles as fixture
        from app import hlt_v2_client as client
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
            def crypto(raw,protect):return b"fixture:"+raw[::-1] if protect else raw[8:][::-1]
            source=migration.PreflightTests("test_lab_owned_store_direct_pair_no_intermediate")
            source.setUp();self.addCleanup(source.doCleanups)
            outputs,approved_data=source.output_pair()
            db=base/"research_store.sqlite"
            original=store.import_pair(source.path,outputs,db,approved=True,approved_artifacts=list(approved_data))
            baseline=store.store_binding(db)
            f=fixture.SyntheticCycleTests("test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute")
            f.setUp();self.addCleanup(f.doCleanups)
            owner=SimpleNamespace(path=str(base/"existing.sqlite"),busy=False,resident=False,
                parquet_busy=False,catalog_busy=False,folder_dialog=None,closing=False,
                saved_token="fixture",token=SimpleNamespace(get=lambda:"fixture"),
                runner_execution_lock=threading.Lock(),buttons=lambda:None)
            desk.prepare_setup(owner,approved=True,port=port,crypto=crypto)
            root=base/desk.FOLDER;rec=pairing.load(root,crypto=crypto)
            pair,sid,key=rec["pairing_id"],rec["session_id"],bytes.fromhex(rec["key_hex"])
            link=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:101,crypto=crypto)
            link.start(approved=True)
            try:
                hs=Store(FileFixtureVault(base/"hub.json"))
                hs.change(lambda s:s.setdefault("projects",{}).update(fixture={"root":str(base)}))
                c=hub.ControlClient(hs,Pairing(port,pair,sid,key),transport=client.control_post,
                    allowed=lambda:True,now=lambda:101)
                c.setup("fixture")
                link.authorize_execution(f.session["queue_record"],approved=True,storage_approved=True)
                link.attach_existing(approved=True)
                self.assertTrue((root/evidence.STORAGE).exists())
                answer=None
                for seq in range(1,31):
                    req=dict(v=2,kind="request",profile_sha256=wire.PROFILE,pairing_id=pair,
                        session_id=sid,request_id="%032x"%seq,issued=101,op="tick",seq=seq,
                        body={"response":answer})
                    out=client.validate_response(client.loopback_post(port,wire.sign(req,"request",key=key)),key,req)
                    if out["state"] in ("COMPLETE","STOPPED"):break
                    answer=f.answer(out) if out["state"]=="NEED_DECISION" else None
                else:self.fail("finite terminal missing")
                self.assertEqual(out["completed_cycles"],2)
                self.assertEqual(f.computations,1)
                self.assertEqual(store.saved_terminal_status(db,sid,out,expected_binding=baseline),"NOT_SAVED")
                # Close at the durable receipt / before DB save boundary.
                # Do not finalize an opted-in terminal as permanently unsaved
                # while its original execution consent can still recover.
                names=(desk.EXECUTION_CLAIM,desk.EXECUTION_CONSENT,evidence.STORAGE,
                       cycles.SESSION,journal.NAME)
                preserved={n:(root/n).read_bytes() for n in names}
                prior_db=db.read_bytes()
                link.shutdown();link.lifecycle._drain.join(timeout=15);link.poll()
                self.assertFalse(link.blocks_update())
                self.assertFalse((root/evidence.NAME).exists())
                with owner.runner_execution_lock:
                    self.assertEqual(evidence.capture(base,version="0.8.62",now=102,crypto=crypto),
                                     ("NOT_FINAL",None))
                self.assertFalse((root/evidence.NAME).exists())
                self.assertEqual(db.read_bytes(),prior_db)
                print("CQ02_G4_EVIDENCE_DEFER PASS manual_capture_preserves_pending_storage_recovery",flush=True)
                link=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:102,
                    crypto=crypto,auto_restore=True)
                link.poll()
                self.assertTrue(link.blocks_update())
                self.assertIsNone(link.host)
                self.assertEqual(db.read_bytes(),prior_db)
                self.assertEqual(preserved,{n:(root/n).read_bytes() for n in names})
                # Fresh proof only: no new execution or storage approval.
                restored=hub.ControlClient(Store(FileFixtureVault(base/"hub.json")),
                    Pairing(port,pair,sid,key),transport=client.control_post,
                    allowed=lambda:True,now=lambda:102)
                restored.reconnect()
                link.poll()
                self.assertIsNotNone(link.host)
                self.assertEqual(link.storage_state,"SAVED")
                self.assertEqual(preserved,{n:(root/n).read_bytes() for n in names})
                self.assertEqual(f.computations,1)
                print("CQ02_G4_STORAGE_RESTORE PASS committed_receipt fresh_proof original_consent no_recompute",flush=True)
                self.assertEqual(store.saved_terminal_status(db,sid,out,expected_binding=baseline),"SAVED")
                saved=db.read_bytes()
                link.poll();self.assertEqual(db.read_bytes(),saved)
                self.assertEqual(store.inspect_store(db,verify_artifacts=True),original)
                # Reopen after DB commit as well; the saved row is verified,
                # not inserted again. The immutable final evidence is replayed.
                link.shutdown();link.lifecycle._drain.join(timeout=15);link.poll()
                self.assertEqual(link.evidence_state,"SAVED")
                prior_evidence=(root/evidence.NAME).read_bytes()
                link=desk.DesktopBinding(owner,dict(f.s,VERSION="0.8.62"),now=lambda:103,
                    crypto=crypto,auto_restore=True)
                link.poll()
                self.assertIsNone(link.host)
                hub.ControlClient(Store(FileFixtureVault(base/"hub.json")),
                    Pairing(port,pair,sid,key),transport=client.control_post,
                    allowed=lambda:True,now=lambda:103).reconnect()
                link.poll()
                self.assertEqual(link.storage_state,"SAVED")
                self.assertEqual(db.read_bytes(),saved)
                self.assertEqual((root/evidence.NAME).read_bytes(),prior_evidence)
                self.assertEqual(preserved,{n:(root/n).read_bytes() for n in names})
                self.assertEqual(f.computations,1)
            finally:
                link.shutdown();link.lifecycle._drain.join(timeout=15);link.poll()
            self.assertFalse(link.blocks_update())
            self.assertEqual(link.evidence_state,"REPLAY")
            state,report=evidence.capture(base,version="0.8.62",now=104,read_only=True,crypto=crypto)
            self.assertEqual((state,report["kind"],report["db_save"],report["completed_cycles"]),
                             ("REPLAY","TERMINAL","SAVED",2))
            self.assertEqual(db.read_bytes(),saved)
            self.assertEqual(f.computations,1)
            print("CQ02_G4_DESKTOP_STORAGE PASS opt_in actual_http terminal auto_save drained_evidence no_recompute",flush=True)
            print("CQ02_INSTALLED_LAB PASS manifest_bound embedded_desktop embedded_evidence embedded_db actual_http 2cycles restart_no_regrant",flush=True)
