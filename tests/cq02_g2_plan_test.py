"""Finite G2 projection acceptance; no production host wiring."""
import json
import os
import types
import unittest

import cq01_capacity_candidates as capacity
import runner_hlt_v2_validators as v2_validators
import cq02_g1_codec_candidate as codec
import cq02_g2_plan_candidate as planner
import cq02_g2_journal_candidate as journal
import runner_hlt_journal as legacy_journal

CONTRACT='c'*64
import runner_synthetic_cycles as cycles
import test_runner_zip_synthetic_cycles as fixture


class Projection(unittest.TestCase):
    def test_fixed_two_cycles_without_shadow_copy_or_preview_compute(self):
        f=fixture.SyntheticCycleTests(
            "test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute")
        f.setUp()
        try:
            f.s=v2_validators.bind_runtime(capacity.existing.scope)
            original_compute=f.s["pilot_compare"]
            def compute():
                f.computations+=1
                return original_compute()
            f.s["pilot_compare"]=compute
            (f.root/cycles.SESSION).write_bytes(codec.canonical(f.session))
            from runner_hlt_v2_records import RecordIO
            io=RecordIO(f.root)
            snapshot=io.snapshot
            def tick(*args,**kwargs):
                return cycles.tick(*args,**kwargs,record_io=io)
            key=capacity.KEY
            pair="a"*32;sid=f.session["session_id"];profile=codec.PROFILE
            legacy_journal.provision(f.root,pair,sid,40)
            old_bytes=(f.root/legacy_journal.NAME).read_bytes()
            journal.provision(f.root,pair,sid,40,profile=profile,contract_sha256=CONTRACT)
            from runner_hlt_v2_evidence import STORAGE, storage_record, persist_terminal
            import runner_research_store as store
            import test_runner_migration_preflight as migration
            from runner_job_controller import _once
            source=migration.PreflightTests("test_lab_owned_store_direct_pair_no_intermediate")
            source.setUp();self.addCleanup(source.doCleanups)
            outputs,approved_data=source.output_pair()
            db=f.root/"research_store.sqlite"
            original_baseline=store.import_pair(source.path,outputs,db,approved=True,
                approved_artifacts=list(approved_data))
            baseline=store.store_binding(db,require_capacity=True)
            self.assertEqual(persist_terminal(f.root,db,pair,f.session,CONTRACT,
                authorized=lambda:False),"NOT_BOUND")
            _once(f.root/STORAGE,storage_record(f.session,CONTRACT,baseline))
            original_db=db.read_bytes()
            bound=f.s["pilot_expected"]()
            answer=None;maximum=0;unknown_refusals=0;steps=0;intents=0
            for seq in range(1,31):
                req=dict(capacity.request(seq,answer),v=2,profile_sha256=codec.PROFILE)
                before=snapshot()
                all_before={str(p.relative_to(f.root)):p.read_bytes()
                            for p in f.root.rglob("*") if p.is_file()}
                count=f.computations
                with self.assertRaisesRegex(ValueError,"UNAUTHORIZED"):
                    planner.project(before,f.session,f.s,req,now=101,
                        authorized=False,key=key,fixed_result_bound=bound)
                try:
                    planner.project(before,f.session,f.s,req,now=101,
                        authorized=True,key=key)
                except ValueError as exc:
                    if str(exc)!="UNSUPPORTED_CAPABILITY:RESULT_BOUND":raise
                    unknown_refusals+=1
                plan=planner.project(before,f.session,f.s,req,now=101,
                    authorized=True,key=key,fixed_result_bound=bound)
                self.assertEqual(snapshot(),before)
                self.assertEqual(all_before,{str(p.relative_to(f.root)):p.read_bytes()
                                             for p in f.root.rglob("*") if p.is_file()})
                self.assertEqual(f.computations,count)
                self.assertTrue(planner.revalidate(plan,before,req,authorized=True))
                with self.assertRaisesRegex(ValueError,"UNAUTHORIZED"):
                    planner.revalidate(plan,before,req,authorized=False)
                with self.assertRaisesRegex(ValueError,"STALE:PLAN"):
                    planner.revalidate(plan,before,dict(req,request_id="0"*32),authorized=True)
                if cycles.REVOKED not in before:
                    with self.assertRaisesRegex(ValueError,"STALE:PLAN"):
                        planner.revalidate(plan,dict(before,**{cycles.REVOKED:b"{}"}),
                                           req,authorized=True)
                # Trusted test harness is single-threaded. Production host
                # must hold the separate transition lock throughout.
                journal_before=(f.root/journal.NAME).read_bytes()
                with self.assertRaisesRegex(ValueError,"UNAUTHORIZED"):
                    journal.claim(f.root,req,plan,snapshot=snapshot,now=101,
                                  authorized=lambda:False,contract_sha256=CONTRACT)
                with self.assertRaisesRegex(ValueError,"STALE:PLAN"):
                    journal.claim(f.root,req,plan,snapshot=lambda:dict(before,**{cycles.REVOKED:b"{}"}),
                                  now=101,authorized=lambda:True,contract_sha256=CONTRACT)
                self.assertEqual((f.root/journal.NAME).read_bytes(),journal_before)
                sha=journal.claim(f.root,req,plan,snapshot=snapshot,now=101,
                                  authorized=lambda:True,contract_sha256=CONTRACT)
                self.assertEqual(sha,codec.request_digest(req))
                self.assertTrue(journal.status(f.root,pair,sid,profile,contract_sha256=CONTRACT)["pending_claim"])
                out=tick(f.root,f.session,f.s,now=lambda:101,authorized=lambda _:True,
                    execution_lock=f.lock,response=answer)
                self.assertEqual(out,plan["result"])
                self.assertEqual(snapshot(),dict(before,**dict(plan["writes"])))
                self.assertEqual(f.computations-count,len(plan["compute_intents"]))
                journal.save_receipt(f.root,req,out,contract_sha256=CONTRACT)
                self.assertEqual(journal.receipt(f.root,pair,sid,profile,seq,sha,
                                  can_read=lambda:True,contract_sha256=CONTRACT)["result"],out)
                self.assertEqual(journal.receipt(f.root,pair,sid,profile,seq,sha,
                                  can_read=lambda:False,contract_sha256=CONTRACT)["state"],"METADATA_ONLY")
                self.assertFalse(journal.status(f.root,pair,sid,profile,contract_sha256=CONTRACT)["pending_claim"])
                self.assertEqual((f.root/legacy_journal.NAME).read_bytes(),old_bytes)
                maximum=max(maximum,plan["max_envelope"])
                intents+=len(plan["compute_intents"]);steps+=1
                if out["state"] in ("COMPLETE","STOPPED"):
                    self.assertEqual(out["completed_cycles"],2)
                    break
                answer=f.answer(out) if out["state"]=="NEED_DECISION" else None
                if answer:
                    q=out["request"];p=answer["payload"]
                    if q["cycle"]==2 and q["stage"]=="PLAN":
                        prior=q["context"]["previous"]["response"]
                        for dest,src in (("question","next_question"),("method","next_method"),
                            ("expected_evidence","next_expected_evidence"),("stop_condition","next_stop_condition")):
                            p[dest]=prior[src]
                    else:
                        for obj,k in capacity.fields(p,q["stage"]):
                            marker=f"{q['cycle']}:{q['stage']}:{k}:"
                            obj[k]=marker+capacity.sample("判",600-len(marker))
            else:self.fail("finite transition limit")
            self.assertEqual(f.computations,1)
            self.assertEqual(intents,1)
            self.assertGreater(unknown_refusals,0)
            self.assertEqual(steps,18)
            self.assertEqual(journal.status(f.root,pair,sid,profile,contract_sha256=CONTRACT)["next_seq"],19)
            from runner_hlt_v2_evidence import counts
            terminal=io.read(f.root/"synthetic_cycle_terminal.local.json")
            before=(f.root/journal.NAME).read_bytes()
            self.assertEqual(counts(f.root,pair,sid,CONTRACT,terminal),
                dict(max_ticks=40,mutations=18,committed=18,pending=False,terminal_match=True))
            self.assertFalse(counts(f.root,pair,sid,CONTRACT,None)["terminal_match"])
            alternate=dict(terminal,state="STOPPED",reason="EVALUATOR_STOP",completed_cycles=1)
            self.assertFalse(counts(f.root,pair,sid,CONTRACT,alternate)["terminal_match"])
            self.assertEqual((f.root/journal.NAME).read_bytes(),before)
            print("CQ02_G2_TERMINAL_EVIDENCE PASS exact_receipt mismatch_refused readonly",flush=True)
            self.assertEqual(db.read_bytes(),original_db)
            with self.assertRaises(ValueError):
                persist_terminal(f.root,db,pair,f.session,CONTRACT,authorized=lambda:False)
            with self.assertRaises(ValueError):
                persist_terminal(f.root,db,pair,f.session,"0"*64,authorized=lambda:True)
            self.assertEqual(db.read_bytes(),original_db)
            terminal_path=f.root/"synthetic_cycle_terminal.local.json"
            saved=terminal_path.read_bytes()
            terminal_path.write_bytes(codec.canonical(alternate))
            try:
                with self.assertRaises(ValueError):
                    persist_terminal(f.root,db,pair,f.session,CONTRACT,authorized=lambda:True)
                self.assertEqual(db.read_bytes(),original_db)
            finally:terminal_path.write_bytes(saved)
            self.assertEqual(persist_terminal(f.root,db,pair,f.session,CONTRACT,
                authorized=lambda:True),"SAVED")
            self.assertEqual(store.saved_terminal_status(db,sid,terminal,
                expected_binding=baseline),"SAVED")
            committed=db.read_bytes()
            self.assertEqual(persist_terminal(f.root,db,pair,f.session,CONTRACT,
                authorized=lambda:True),"SAVED")
            self.assertEqual(db.read_bytes(),committed)
            self.assertEqual(store.inspect_store(db,verify_artifacts=True),original_baseline)
            self.assertEqual((f.root/journal.NAME).read_bytes(),before)
            self.assertEqual(f.computations,1)
            print("CQ02_G2_DB_SAVE PASS exact_terminal consent baseline idempotent old_assets_unchanged",flush=True)
            print("CQ02_G2_PURE_PLAN "+json.dumps(dict(steps=steps,cycles=2,
                actual_compute=f.computations,preview_compute=0,unknown_bound_refusals=unknown_refusals,
                max_envelope=maximum,sqlite_committed=steps,legacy_unchanged=True,fixture_only=True,production_rpc=False),sort_keys=True),flush=True)
        finally:f.doCleanups()


    def test_mismatch_after_claim_stops_without_replay(self):
        f=fixture.SyntheticCycleTests(
            "test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute")
        f.setUp()
        try:
            runtime=v2_validators.bind_runtime(capacity.existing.scope)
            (f.root/cycles.SESSION).write_bytes(codec.canonical(f.session))
            def snapshot():
                return {name:(f.root/name).read_bytes() for name in planner.FILES
                        if (f.root/name).exists()}
            pair="a"*32;sid=f.session["session_id"];profile=codec.PROFILE
            journal.provision(f.root,pair,sid,40,profile=profile,contract_sha256=CONTRACT)
            req=dict(capacity.request(1,None),v=2,profile_sha256=profile)
            plan=planner.project(snapshot(),f.session,runtime,req,now=101,
                       authorized=True,key=capacity.KEY)
            before=snapshot()
            sha=journal.claim(f.root,req,plan,snapshot=snapshot,now=101,
                              authorized=lambda:True,contract_sha256=CONTRACT)
            # A mismatched postclaim outcome is never adopted or retried.
            with self.assertRaisesRegex(ValueError,"UNCERTAIN_COMMIT:RESULT_MISMATCH"):
                journal.save_receipt(f.root,req,{"state":"SAVED"},contract_sha256=CONTRACT)
            after=(f.root/journal.NAME).read_bytes()
            self.assertTrue(journal.status(f.root,pair,sid,profile,contract_sha256=CONTRACT)["pending_claim"])
            self.assertEqual(journal.receipt(f.root,pair,sid,profile,1,sha,
                             can_read=lambda:True,contract_sha256=CONTRACT)["state"],"NEEDS_REVIEW")
            with self.assertRaisesRegex(ValueError,"UNCERTAIN_COMMIT:PENDING"):
                journal.claim(f.root,req,plan,snapshot=snapshot,now=101,
                              authorized=lambda:True,contract_sha256=CONTRACT)
            with self.assertRaisesRegex(ValueError,"PROFILE_MISMATCH"):
                journal.status(f.root,pair,sid,"0"*64,contract_sha256=CONTRACT)
            self.assertEqual(snapshot(),before)
            self.assertEqual((f.root/journal.NAME).read_bytes(),after)
            self.assertEqual(f.computations,0)
            print("CQ02_G2_PENDING_MISMATCH_BLOCKED fixture_only",flush=True)
        finally:f.doCleanups()


    def test_receiver_contention_and_authority_loss(self):
        import threading
        import cq02_g2_receiver_candidate as receiver
        for mode in ("normal","effect_mismatch","authority_loss","contention"):
            f=fixture.SyntheticCycleTests(
                "test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute")
            f.setUp()
            try:
                rt=v2_validators.bind_runtime(capacity.existing.scope)
                (f.root/cycles.SESSION).write_bytes(codec.canonical(f.session))
                pair="a"*32;sid=f.session["session_id"];profile=codec.PROFILE
                journal.provision(f.root,pair,sid,40,profile=profile,contract_sha256=CONTRACT)
                def snapshot():
                    return {name:(f.root/name).read_bytes() for name in planner.FILES
                            if (f.root/name).exists()}
                req=dict(capacity.request(1,None),v=2,profile_sha256=profile)
                raw=codec.sign(req,"request",key=capacity.KEY)
                plan=planner.project(snapshot(),f.session,rt,req,now=101,
                    authorized=True,key=capacity.KEY)
                lock=threading.Lock()
                calls=[];active=True
                def transition(answer):
                    nonlocal active
                    calls.append(answer)
                    if mode=="effect_mismatch":
                        (f.root/cycles.REVOKED).write_bytes(b"{}")
                    if mode=="authority_loss":active=False
                    return plan["result"]
                if mode=="contention":lock.acquire()
                before=(f.root/journal.NAME).read_bytes()
                args=dict(root=f.root,key=capacity.KEY,pairing=pair,session=f.session,
                    runtime=rt,now=lambda:101,pin=lambda:dict(profile_sha256=profile,contract_sha256=CONTRACT,pairing_id=pair,session_id=sid),
                    authorized=lambda:active,snapshot=snapshot,
                    transition=transition,mutation_lock=lock)
                reply=receiver.tick(raw,**args)
                body=codec.verify_response(reply,req,key=capacity.KEY,
                    pairing_id=pair,session_id=sid)["body"]
                stat=journal.status(f.root,pair,sid,profile,contract_sha256=CONTRACT)
                if mode=="contention":
                    self.assertEqual(body["reason"],"MUTATION_BUSY")
                    self.assertEqual(calls,[])
                    self.assertEqual(before,(f.root/journal.NAME).read_bytes())
                    lock.release()
                elif mode=="effect_mismatch":
                    self.assertEqual(body["state"],"NEEDS_REVIEW")
                    self.assertTrue(stat["pending_claim"])
                    with self.assertRaisesRegex(ValueError,"UNAUTHORIZED"):
                        # Persisted revoke prevents another projected transition.
                        receiver.tick(raw,**args)
                    self.assertEqual(len(calls),1)
                else:
                    self.assertFalse(stat["pending_claim"])
                    self.assertEqual(len(calls),1)
                    if mode=="authority_loss":
                        self.assertEqual(body["state"],"STOPPED")
                        self.assertEqual(journal.receipt(f.root,pair,sid,profile,1,
                            codec.request_digest(req),can_read=lambda:active,contract_sha256=CONTRACT)["state"],"METADATA_ONLY")
                    else:self.assertEqual(body,plan["result"])
                self.assertEqual(f.computations,0)
            finally:f.doCleanups()
        print("CQ02_G2_RECEIVER PASS contention effect_mismatch authority_loss normal fixture_only",flush=True)


    def test_dispatch_durable_replay_receipt_stop(self):
        import threading
        import cq02_g2_dispatch_candidate as dispatcher
        f=fixture.SyntheticCycleTests(
            "test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute")
        f.setUp()
        try:
            rt=v2_validators.bind_runtime(capacity.existing.scope)
            (f.root/cycles.SESSION).write_bytes(codec.canonical(f.session))
            pair="a"*32;sid=f.session["session_id"];profile=codec.PROFILE
            journal.provision(f.root,pair,sid,40,profile=profile,contract_sha256=CONTRACT)
            def snapshot():
                return {name:(f.root/name).read_bytes() for name in planner.FILES
                        if (f.root/name).exists()}
            req=dict(capacity.request(1,None),v=2,profile_sha256=profile)
            plan=planner.project(snapshot(),f.session,rt,req,now=101,
                authorized=True,key=capacity.KEY)
            lock=threading.Lock();cancel=threading.Event()
            calls=[];revokes=[]
            def transition(answer):
                calls.append(answer)
                return plan["result"]
            def revoke():
                revokes.append(True)
                return True
            args=dict(root=f.root,key=capacity.KEY,pairing=pair,session=f.session,
                runtime=rt,now=lambda:101,pin=lambda:dict(profile_sha256=profile,contract_sha256=CONTRACT,pairing_id=pair,session_id=sid),authorized=lambda:True,
                can_read=lambda:True,snapshot=snapshot,transition=transition,
                mutation_lock=lock,cancel=cancel,revoke=revoke,
                public_status=lambda:dict(state="NEED_DECISION",reason=None,completed_cycles=0),
                app_version="CQ2_FIXTURE")
            def exchange(request):
                raw=codec.sign(request,"request",key=capacity.KEY)
                reply=dispatcher.dispatch(raw,**args)
                return codec.verify_response(reply,request,key=capacity.KEY,
                    pairing_id=pair,session_id=sid)["body"]
            original_pin=args['pin']
            args['pin']=lambda:dict(original_pin(),contract_sha256='d'*64)
            before_db=(f.root/journal.NAME).read_bytes()
            with self.assertRaisesRegex(ValueError,'PROFILE_MISMATCH'):
                exchange(req)
            self.assertEqual((f.root/journal.NAME).read_bytes(),before_db)
            self.assertEqual(calls,[])
            args['pin']=original_pin
            self.assertEqual(exchange(req),plan["result"])
            self.assertEqual(len(calls),1)
            # All reads reopen SQLite. Duplicate IDs are rejected across
            # a fresh process-local cancellation/dispatcher state.
            args["cancel"]=threading.Event()
            with self.assertRaisesRegex(ValueError,"STALE:REPLAY"):
                exchange(req)
            receipt=dict(req,op="receipt",seq=None,request_id="2"*32,
                body=dict(seq=1,request_sha256=codec.request_digest(req)))
            self.assertEqual(exchange(receipt)["result"],plan["result"])
            status=dict(req,op="status",seq=None,request_id="3"*32,body={})
            self.assertEqual(exchange(status)["next_seq"],2)
            before=snapshot()
            stop=dict(req,op="stop",seq=None,request_id="4"*32,body={})
            with lock:
                self.assertEqual(exchange(stop)["state"],"STOPPED")
                self.assertTrue(args["cancel"].is_set())
            self.assertEqual(len(revokes),1)
            self.assertEqual(exchange(stop)["reason"],"STOP_REPLAY")
            self.assertEqual(len(revokes),1)
            args["cancel"]=threading.Event()
            self.assertTrue(journal.stopped(f.root,pair,sid,profile,contract_sha256=CONTRACT))
            self.assertEqual(exchange(dict(receipt,request_id="5"*32))["state"],"METADATA_ONLY")
            self.assertEqual(exchange(dict(status,request_id="6"*32))["state"],"STOPPED")
            self.assertEqual(exchange(dict(req,seq=2,request_id="7"*32))["state"],"STOPPED")
            self.assertEqual(len(calls),1)
            self.assertEqual(snapshot(),before)
            self.assertEqual(f.computations,0)
            print("CQ02_G4_DISPATCH PASS durable_replay receipt_metadata stop_busy_lock restart_latch fixture_only",flush=True)
        finally:f.doCleanups()
