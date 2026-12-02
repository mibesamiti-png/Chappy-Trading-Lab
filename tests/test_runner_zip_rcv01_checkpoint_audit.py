"""RCV-01 candidate fixtures: committed prefix verification, zero real compute replay."""
import unittest
import threading
from unittest.mock import patch
import runner_hlt_v2_plan as plan
import runner_hlt_v2_wire as wire
import runner_hlt_v2_journal as journal
import runner_hlt_v2_validators as validators
import runner_hlt_v2_records as records
import runner_synthetic_cycles as cycles
import runner_rcv01_checkpoint_audit as audit
import test_runner_zip_synthetic_cycles as fixture

class Rcv01Audit(unittest.TestCase):
    def setUp(self):
        self.f=fixture.SyntheticCycleTests("test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root=self.f.root
        self.runtime=validators.bind_runtime(self.f.s)
        self.pair="a"*32
        self.sid=self.f.session["session_id"]
        self.contract="b"*64
        self.io=records.RecordIO(self.root)
        (self.root/cycles.SESSION).write_bytes(wire.canonical(self.f.session))
        journal.provision(self.root,self.pair,self.sid,40,profile=wire.PROFILE,contract_sha256=self.contract)
        self.seq=0
        self.last=None
    def tick(self,response=None,claim_only=False):
        self.seq+=1
        req=dict(v=2,kind="request",profile_sha256=wire.PROFILE,pairing_id=self.pair,
            session_id=self.sid,request_id="%032x"%self.seq,issued=101,op="tick",
            seq=self.seq,body={"response":response})
        p=plan.project(self.io.snapshot(),self.f.session,self.runtime,req,now=101,
            authorized=True,key=b"x"*32,fixed_result_bound=self.runtime["pilot_expected"]())
        journal.claim(self.root,req,p,snapshot=self.io.snapshot,now=101,authorized=lambda:True,contract_sha256=self.contract)
        if claim_only:return
        self.last=cycles.tick(self.root,self.f.session,self.runtime,now=lambda:101,
            authorized=lambda _:True,execution_lock=self.f.lock,response=response,record_io=self.io)
        self.assertEqual(self.last,p["result"])
        journal.save_receipt(self.root,req,self.last,contract_sha256=self.contract)
        return self.last
    def drive(self,stop_at_fixture=False):
        for _ in range(30):
            out=self.tick()
            if out["state"]=="NEED_DECISION":
                self.tick(self.f.answer(out))
            elif out.get("stage")=="FIXED_COMPUTATION" and stop_at_fixture:
                return out
            elif out["state"] in ("COMPLETE","STOPPED"):
                return out
        self.fail("bounded fixture did not finish")
    def read(self):
        return audit.audit_prefix(self.root,self.runtime,pairing_id=self.pair,
            session_id=self.sid,contract_sha256=self.contract)
    def bytes(self):
        return {p.relative_to(self.root).as_posix():p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
    def test_committed_fixture_reused_and_remote_stop_classified(self):
        self.drive(stop_at_fixture=True)
        self.assertEqual(self.f.computations,1)
        journal.latch_stop(self.root,self.pair,self.sid,wire.PROFILE,contract_sha256=self.contract)
        self.io.once(self.root/cycles.REVOKED,{"session_sha256":audit._digest(self.f.session)})
        before=self.bytes()
        result=self.read()
        self.assertEqual(result["state"],"PREFIX_VERIFIED_LOCAL_ONLY")
        self.assertTrue(result["fixed_result_present"])
        self.assertFalse(result["terminal"])
        self.assertEqual(result["authority"],"NOT_ESTABLISHED")
        self.assertEqual(result["request_identity"],"HUB_RECONCILIATION_REQUIRED")
        self.assertEqual(audit.classify_closure(self.root,result,setup_stop_verified=False,listener_drained=True),
            "REMOTE_STOP_SETUP_LATCH_MISSING")
        self.assertEqual(audit.classify_closure(self.root,result,setup_stop_verified=False,listener_drained=False),"HOLD_REVIEW")
        self.assertEqual(self.read(),result)
        self.assertEqual(self.bytes(),before)
        self.assertEqual(self.f.computations,1)
    def test_pending_claim_never_inferred_or_replayed(self):
        self.tick(claim_only=True)
        before=self.bytes()
        result=self.read()
        self.assertEqual((result["state"],result["reason"],result["committed"]),("HOLD_REVIEW","PENDING_MUTATION",0))
        self.assertEqual(self.bytes(),before)
        self.assertEqual(self.f.computations,0)
    def test_extra_record_refused(self):
        self.tick()
        path=self.root/"synthetic_cycle_01"/"plan.local.json"
        self.io.once(path,{"request_sha256":"0"*64,"value":{}})
        before=self.bytes()
        with self.assertRaisesRegex(ValueError,"RCV_UNCOMMITTED_RECORD"):self.read()
        self.assertEqual(self.bytes(),before)
    def test_completed_two_cycles_audit_does_not_compute_again(self):
        self.drive()
        before=self.bytes()
        result=self.read()
        self.assertEqual(result["state"],"PREFIX_VERIFIED_LOCAL_ONLY")
        self.assertTrue(result["terminal"] and result["fixed_result_present"])
        self.assertEqual(self.f.computations,1)
        self.assertEqual(self.bytes(),before)

    def make_host(self):
        from runner_hlt_v2_host import Host
        if not hasattr(self,"cancel"):
            self.cancel=threading.Event()
            self.mutation=threading.Lock()
            self.clock=101
            self.rid=1000
        def status():
            path=self.root/"synthetic_cycle_terminal.local.json"
            if not self.io.exists(path):
                return dict(state="WAITING",reason=None,completed_cycles=None)
            result=self.io.read(path)
            return {k:result[k] for k in ("state","reason","completed_cycles")}
        def allowed():
            return not self.cancel.is_set() and not self.io.exists(self.root/cycles.REVOKED)
        def revoke():
            self.io.once(self.root/cycles.REVOKED,{"session_sha256":audit._digest(self.f.session)})
            return not self.mutation.locked()
        def transition(answer):
            return cycles.tick(self.root,self.f.session,self.runtime,now=lambda:self.clock,
                authorized=lambda _:allowed(),execution_lock=self.f.lock,response=answer,record_io=self.io)
        return Host(root=self.root,key=b"x"*32,pairing=self.pair,session=self.f.session,
            runtime=self.runtime,now=lambda:self.clock,
            pin=lambda:dict(profile_sha256=wire.PROFILE,contract_sha256=self.contract,
                pairing_id=self.pair,session_id=self.sid),
            authorized=allowed,can_read=allowed,snapshot=self.io.snapshot,transition=transition,
            mutation_lock=self.mutation,cancel=self.cancel,revoke=revoke,public_status=status,
            app_version="0.8.63",fixed_result_bound=self.runtime["pilot_expected"]())
    def request(self,op,body,seq=None):
        self.rid+=1
        return dict(v=2,kind="request",profile_sha256=wire.PROFILE,pairing_id=self.pair,
            session_id=self.sid,request_id="%032x"%self.rid,issued=self.clock,op=op,seq=seq,body=body)
    def call(self,host,req):
        raw=host.dispatch(wire.sign(req,"request",key=b"x"*32))
        return wire.verify_response(raw,req,key=b"x"*32,pairing_id=self.pair,session_id=self.sid)["body"]
    def cursor(self,host):
        return self.call(host,self.request("status",{}))
    def host_tick(self,host,answer=None):
        self.seq+=1
        req=self.request("tick",{"response":answer},self.seq)
        return req,self.call(host,req)
    def lookup(self,host,req):
        return self.call(host,self.request("receipt",dict(seq=req["seq"],request_sha256=wire.request_digest(req))))
    def effects(self):
        with journal._connection(self.root) as db:
            return journal._inspect(db,self.pair,self.sid,wire.PROFILE,self.contract)[2],self.io.snapshot()
    def test_lost_committed_compute_reply_reconciles_without_reexecution(self):
        host=self.make_host()
        for _ in range(20):
            req,result=self.host_tick(host)
            if result["state"]=="NEED_DECISION":
                self.host_tick(host,self.f.answer(result))
            elif result.get("stage")=="FIXED_COMPUTATION":
                break
        else:self.fail("fixture did not compute")
        # The peer loses the complete signed reply after Lab has committed.
        # Recreate host from durable state; retain only original request identity.
        self.assertEqual(self.f.computations,1)
        before=self.effects()
        del host
        host=self.make_host()
        cursor=self.cursor(host)
        self.assertEqual(cursor["next_seq"],req["seq"]+1)
        self.assertEqual(cursor["last_receipt"],dict(seq=req["seq"],request_sha256=wire.request_digest(req)))
        found=self.lookup(host,req)
        self.assertEqual(found["state"],"FOUND")
        self.assertEqual(found["result"],result)
        with self.assertRaises(ValueError):self.call(host,req)
        self.assertEqual(self.effects(),before)
        self.assertEqual(self.f.computations,1)
        _,next_result=self.host_tick(host)
        self.assertEqual(next_result["request"]["stage"],"ANALYSIS")
        self.assertEqual(self.f.computations,1)
        self.assertEqual(self.read()["state"],"PREFIX_VERIFIED_LOCAL_ONLY")
    def test_crash_after_effect_before_receipt_remains_pending(self):
        host=self.make_host()
        _,question=self.host_tick(host)
        answer=self.f.answer(question)
        self.seq+=1
        req=self.request("tick",{"response":answer},self.seq)
        # Actual kernel writes the decision, then simulated durable receipt failure.
        with patch.object(journal,"save_receipt",side_effect=OSError("fixture")):
            result=self.call(host,req)
        self.assertEqual(result["state"],"NEEDS_REVIEW")
        self.assertTrue(self.io.exists(self.root/"synthetic_cycle_01"/"plan.local.json"))
        before=self.effects()
        del host
        host=self.make_host()
        self.assertEqual(self.cursor(host)["state"],"NEEDS_REVIEW")
        self.assertEqual(self.lookup(host,req)["state"],"NEEDS_REVIEW")
        with self.assertRaises(ValueError):
            self.call(host,self.request("tick",{"response":answer},self.seq))
        self.assertEqual(self.effects(),before)
        self.assertEqual(self.read()["reason"],"PENDING_MUTATION")
        self.assertEqual(self.f.computations,0)
    def test_expiry_or_remote_stop_wins_before_recovery(self):
        host=self.make_host()
        req,result=self.host_tick(host)
        self.clock=self.f.session["expires"]
        before=self.effects()
        status=self.cursor(host)
        self.assertFalse(status["authorized"])
        self.assertEqual(self.lookup(host,req)["state"],"METADATA_ONLY")
        self.assertEqual(self.call(host,self.request("tick",{"response":None},2))["state"],"STOPPED")
        self.assertEqual(self.effects(),before)
        # Even at the same current time, remote stop latches durable revocation.
        stop=self.call(host,self.request("stop",{}))
        self.assertEqual(stop["state"],"STOPPED")
        after=self.effects()
        self.assertEqual(after[0],before[0])
        self.assertTrue(self.io.exists(self.root/cycles.REVOKED))
        self.assertTrue(journal.stopped(self.root,self.pair,self.sid,wire.PROFILE,contract_sha256=self.contract))
        host=self.make_host()
        self.assertFalse(self.cursor(host)["authorized"])
        self.assertEqual(self.lookup(host,req)["state"],"METADATA_ONLY")
        self.assertEqual(self.effects(),after)
        self.assertEqual(self.f.computations,0)
    def test_changed_fixture_result_detected_without_recomputation(self):
        self.drive(stop_at_fixture=True)
        path=self.root/"synthetic_cycle_fixture.local.json"
        original=self.io.read(path)
        path.write_bytes(wire.canonical(dict(original,unexpected="fixture")))
        before=self.bytes()
        with self.assertRaisesRegex(ValueError,"RCV_RECORD_MISMATCH"):
            self.read()
        self.assertEqual(self.bytes(),before)
        self.assertEqual(self.f.computations,1)

    def test_common_prefix_matches_independent_canonical_encoding(self):
        import hashlib,json
        self.drive(stop_at_fixture=True)
        before=self.bytes()
        result=self.read()
        rows,_=self.effects()
        entries=[dict(seq=row[0],request_sha256=row[2],result_sha256=row[6]) for row in rows]
        body=dict(schema=1,profile_sha256=wire.PROFILE,pairing_id=self.pair,
            session_id=self.sid,contract_sha256=self.contract,entries=entries)
        raw=json.dumps(body,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")
        expected=hashlib.sha256(b"RCV01-COMMITTED-PREFIX-V1\x00"+raw).hexdigest()
        self.assertEqual(result["common_prefix_sha256"],expected)
        self.assertEqual(self.bytes(),before)
        self.assertEqual(self.f.computations,1)

    def test_common_prefix_binds_order_count_result_and_contract(self):
        def proof(entries,contract=None):
            return audit.common_prefix_proof(pairing_id=self.pair,session_id=self.sid,
                contract_sha256=self.contract if contract is None else contract,entries=entries)
        first=dict(seq=1,request_sha256="1"*64,result_sha256="2"*64)
        second=dict(seq=2,request_sha256="3"*64,result_sha256="4"*64)
        entries=[first,second]
        full=proof(entries)
        self.assertNotEqual(full,proof(entries[:1]))
        self.assertNotEqual(full,proof(entries,"c"*64))
        self.assertNotEqual(full,proof([first,dict(second,result_sha256="5"*64)]))
        self.assertNotEqual(full,proof([first,dict(second,request_sha256="6"*64)]))
        for invalid in ([second,first],[first,first],[dict(first,seq=True)],
                        [dict(first,result_sha256=None)],[dict(first,extra=1)]):
            with self.assertRaisesRegex(ValueError,"RCV_COMMON_ENTRY"):proof(invalid)

    def test_pending_audit_never_emits_common_prefix_proof(self):
        self.tick(claim_only=True)
        self.assertNotIn("common_prefix_sha256",self.read())

    def revoke_for_descriptor(self):
        journal.latch_stop(self.root,self.pair,self.sid,wire.PROFILE,contract_sha256=self.contract)
        self.io.once(self.root/cycles.REVOKED,{"session_sha256":audit._digest(self.f.session)})
    def descriptor(self):
        return audit.audit_prefix(self.root,self.runtime,pairing_id=self.pair,
            session_id=self.sid,contract_sha256=self.contract,describe=True)
    def test_checkpoint_after_fixed_result_binds_original_receipt_and_next_stage(self):
        import hashlib
        self.drive(stop_at_fixture=True)
        self.revoke_for_descriptor()
        before=self.bytes()
        cp=self.descriptor()["checkpoint"]
        self.assertEqual(cp["authority"],"NOT_ESTABLISHED")
        self.assertEqual(cp["next_step"]["stage"],"ANALYSIS")
        self.assertEqual(cp["next_step"]["cycle"],1)
        self.assertEqual(cp["saved_decisions"],4)
        self.assertEqual(cp["saved_analyses"],0)
        self.assertEqual(cp["fixed_result"]["receipt"]["seq"],self.seq)
        rows,_=self.effects()
        self.assertEqual(cp["fixed_result"]["receipt"]["result_sha256"],rows[-1][6])
        for name,digest in cp["inheritable_records"].items():
            self.assertEqual(digest,hashlib.sha256(before[name]).hexdigest())
        self.assertNotIn(cycles.SESSION,cp["inheritable_records"])
        self.assertNotIn(cycles.REVOKED,cp["inheritable_records"])
        self.assertEqual(cp["budget_verification"],"REQUIRED")
        self.assertEqual(self.descriptor()["checkpoint"],cp)
        self.assertEqual(self.f.computations,1)
        self.assertEqual(self.bytes(),before)
    def test_checkpoint_before_compute_is_not_a_completed_result(self):
        for _ in range(8):
            out=self.tick()
            if out["state"]=="NEED_DECISION":
                self.tick(self.f.answer(out))
                if out["request"]["stage"]=="REASSESS":break
        self.revoke_for_descriptor()
        before=self.bytes()
        cp=self.descriptor()["checkpoint"]
        self.assertEqual(cp["next_step"]["kind"],"FIXED_COMPUTATION")
        self.assertIsNone(cp["fixed_result"])
        self.assertEqual(self.f.computations,0)
        self.assertEqual(self.bytes(),before)
    def test_checkpoint_requires_revoked_nonterminal_parent(self):
        self.tick()
        before=self.bytes()
        with self.assertRaisesRegex(ValueError,"RCV_CHECKPOINT_PARENT"):self.descriptor()
        self.assertEqual(self.bytes(),before)
        self.drive()
        self.revoke_for_descriptor()
        before=self.bytes()
        with self.assertRaisesRegex(ValueError,"RCV_CHECKPOINT_PARENT"):self.descriptor()
        self.assertEqual(self.bytes(),before)
        self.assertEqual(self.f.computations,1)

    def test_pure_continuation_at_every_nonterminal_boundary_matches_reference(self):
        """Feasibility only: new in-memory identity, no import, grant or journal.
        Use the same existing pure planner for uninterrupted and resumed paths.
        A synthetic answer is supplied only for the next unresolved question;
        provider delivery/accounting still require independent Hub proof.
        """
        import hashlib
        original=self.bytes()
        def run_projection(snapshot,session,pair,answer,seq):
            req=dict(v=2,kind="request",profile_sha256=wire.PROFILE,pairing_id=pair,
                session_id=session["session_id"],request_id="%032x"%seq,
                issued=101,op="tick",seq=seq,body={"response":answer})
            projection=plan.project(snapshot,session,self.runtime,req,now=101,
                authorized=True,key=b"x"*32,fixed_result_bound=self.runtime["pilot_expected"]())
            return projection,dict(snapshot,**dict(projection["writes"]))
        def logical(snapshot):
            return {k:v for k,v in snapshot.items() if k not in (cycles.SESSION,cycles.REVOKED)}
        states=[self.io.snapshot()]
        results=[]
        compute_counts=[0]
        answer=None
        for seq in range(1,41):
            step,snapshot=run_projection(states[-1],self.f.session,self.pair,answer,seq)
            result=step["result"]
            states.append(snapshot)
            results.append(result)
            compute_counts.append(compute_counts[-1]+len(step["compute_intents"]))
            if result["state"] in ("COMPLETE","STOPPED"):break
            answer=self.f.answer(result) if result["state"]=="NEED_DECISION" else None
        self.assertEqual(results[-1]["completed_cycles"],2)
        self.assertEqual(len(results),18)
        self.assertEqual(compute_counts[-1],1)
        child=dict(self.f.session,session_id="d"*32)
        self.assertNotEqual(child["session_id"],self.sid)
        # Fresh transport sequence starts at one. Logical decisions and
        # fixed artifact provenance stay at the parent's committed position.
        for cut in range(1,len(results)):
            with self.subTest(committed=cut):
                inherited=logical(states[cut])
                frozen={n:hashlib.sha256(raw).hexdigest() for n,raw in inherited.items()}
                memory=dict(inherited,**{cycles.SESSION:wire.canonical(child)})
                prior=results[cut-1]
                answer=self.f.answer(prior) if prior["state"]=="NEED_DECISION" else None
                resumed=[]
                intents=0
                for child_seq in range(1,40-cut+1):
                    step,memory=run_projection(memory,child,"c"*32,answer,child_seq)
                    result=step["result"]
                    resumed.append(result)
                    intents+=len(step["compute_intents"])
                    if result["state"] in ("COMPLETE","STOPPED"):break
                    answer=self.f.answer(result) if result["state"]=="NEED_DECISION" else None
                self.assertEqual(resumed,results[cut:])
                self.assertEqual(logical(memory),logical(states[-1]))
                self.assertEqual(compute_counts[cut]+intents,1)
                self.assertLessEqual(cut+len(resumed),40)
                self.assertEqual(frozen,{n:hashlib.sha256(memory[n]).hexdigest() for n in inherited})
                self.assertNotIn(cycles.REVOKED,memory)
        # The released Hub work loop begins from its own empty journal.
        # At NEED_DECISION boundaries it first requests the same question
        # with no response. This creates one extra transport mutation but
        # no new logical effect or AI decision. Account for the extra tick.
        repeated_questions=0
        for cut in range(1,len(results)):
            if results[cut-1]["state"]!="NEED_DECISION":continue
            with self.subTest(fresh_question_at=cut):
                repeated_questions+=1
                memory=dict(logical(states[cut]),**{cycles.SESSION:wire.canonical(child)})
                step,after=run_projection(memory,child,"c"*32,None,1)
                self.assertEqual(step["result"],results[cut-1])
                self.assertEqual(step["writes"],())
                self.assertEqual(step["compute_intents"],())
                self.assertEqual(after,memory)
                remaining_exact=len(results)-cut
                # Original exact remaining allowance is insufficient for
                # an additional question acquisition; do not hide the cost.
                answer=self.f.answer(step["result"])
                resumed=[]
                intents=0
                for child_seq in range(2,40-cut+1):
                    step,memory=run_projection(memory,child,"c"*32,answer,child_seq)
                    result=step["result"]
                    resumed.append(result)
                    intents+=len(step["compute_intents"])
                    if result["state"] in ("COMPLETE","STOPPED"):break
                    answer=self.f.answer(result) if result["state"]=="NEED_DECISION" else None
                self.assertEqual(resumed,results[cut:])
                self.assertEqual(logical(memory),logical(states[-1]))
                self.assertEqual(compute_counts[cut]+intents,1)
                actual_child_ticks=1+len(resumed)
                self.assertEqual(actual_child_ticks,remaining_exact+1)
                self.assertGreater(actual_child_ticks,remaining_exact)
                self.assertLessEqual(cut+actual_child_ticks,40)
        self.assertEqual(repeated_questions,8)
        print("RCV01_FRESH_QUESTION PASS 8 boundaries one additional charged tick no duplicate logical effect",flush=True)
        self.assertEqual(self.f.computations,0)
        self.assertEqual(self.bytes(),original)
        print("RCV01_PURE_CONTINUATION PASS 17 boundaries logical equality single projected compute no real compute no writes",flush=True)

    def preview_inputs(self, *, mutations=20):
        import runner_rcv01_manifest as manifest
        parent=self.descriptor()["checkpoint"]
        common=dict(schema=1,committed=parent["committed"],common_prefix_sha256=parent["common_prefix_sha256"])
        budget=dict(policy="REPORTED_USAGE_STOP",issued=100,expires=700,
            mutations_limit=40,judgments_limit=10,tokens_limit=30000,reservations_limit=11,
            mutations_used=parent["committed"],judgments_used=parent["saved_decisions"],
            reservations_used=parent["saved_decisions"],tokens_used=100,unknown_liability=False)
        evidence=manifest.checkpoint_evidence(parent,common=common,
            provider_lineage_sha256="3"*64,kernel_sha256="4"*64,storage_binding_sha256=None,
            budget=budget,schema=2)
        child=dict(profile_sha256=wire.PROFILE,pairing_id="c"*32,session_id="d"*32,contract_sha256="f"*64)
        auth=manifest.child_authorization(evidence,child,consent_sha256="5"*64,
            issued=102,expires=699,now=103,allowances=dict(mutations=mutations,judgments=1,tokens=100,reservations=1),
            consumed_parent_ids=frozenset())
        session=dict(self.f.session,session_id=child["session_id"],issued=102,expires=699)
        return dict(pairing_id=self.pair,session_id=self.sid,contract_sha256=self.contract,
            evidence=evidence,candidate=auth,child_session=session,now=103)
    def test_preview_inherited_baseline_keeps_fixed_result_and_next_question(self):
        self.drive(stop_at_fixture=True)
        self.revoke_for_descriptor()
        args=self.preview_inputs()
        before=self.bytes()
        result=audit.preview_child_baseline(self.root,self.runtime,**args)
        self.assertEqual(result["state"],"BASELINE_PREVIEW_ONLY")
        self.assertEqual(result["authority"],"NOT_ESTABLISHED")
        self.assertEqual(result["next_step"]["stage"],"ANALYSIS")
        self.assertTrue(result["fixed_result_reused"])
        self.assertEqual(result["minimum_next_mutations"],2)
        self.assertEqual(result["repeated_question_ticks"],0)
        self.assertEqual(self.f.computations,1)
        self.assertEqual(self.bytes(),before)
        for changed in (dict(child_session=dict(args["child_session"],queue_record={})),
                        dict(child_session=dict(args["child_session"],expires=700)),
                        dict(evidence=dict(args["evidence"],checkpoint_sha256="0"*64)),
                        dict(candidate=dict(args["candidate"],authority="GRANTED"))):
            with self.assertRaises(ValueError):
                audit.preview_child_baseline(self.root,self.runtime,**dict(args,**changed))
            self.assertEqual(self.bytes(),before)
        self.assertEqual(self.f.computations,1)
    def test_preview_repeated_question_charged_and_insufficient_ticks_refused(self):
        self.tick()
        self.revoke_for_descriptor()
        before=self.bytes()
        result=audit.preview_child_baseline(self.root,self.runtime,**self.preview_inputs(mutations=2))
        self.assertEqual(result["next_step"]["stage"],"PLAN")
        self.assertEqual(result["repeated_question_ticks"],1)
        self.assertEqual(result["minimum_next_mutations"],2)
        self.assertFalse(result["fixed_result_reused"])
        with self.assertRaisesRegex(ValueError,"RCV_PREVIEW_INSUFFICIENT_NEXT_TICKS"):
            audit.preview_child_baseline(self.root,self.runtime,**self.preview_inputs(mutations=1))
        self.assertEqual(self.bytes(),before)
        self.assertEqual(self.f.computations,0)

    def test_storage_preview_original_opt_in_read_only_and_fail_closed(self):
        import runner_hlt_v2_desktop as desktop
        import runner_hlt_v2_evidence as evidence
        import runner_research_store as store
        import test_runner_migration_preflight as migration
        from pathlib import Path
        source=migration.PreflightTests("test_lab_owned_store_direct_pair_no_intermediate")
        source.setUp();self.addCleanup(source.doCleanups)
        base=Path(source.root).resolve()
        root=base/desktop.FOLDER;root.mkdir()
        io=records.RecordIO(root)
        io.once(root/cycles.SESSION,self.f.session)
        args=(base,root,self.f.session,self.contract)
        db=base/"research_store.sqlite"
        # No opt-in: do not access even a missing database.
        with patch.object(store,"store_binding",side_effect=AssertionError("not opted in")):
            self.assertEqual(audit.preview_storage_baseline(*args)["state"],"NOT_BOUND")
        outputs,data=source.output_pair()
        store.import_pair(source.path,outputs,db,approved=True,approved_artifacts=list(data))
        baseline=store.store_binding(db)
        consent=root/evidence.STORAGE
        io_before=(root/cycles.SESSION).read_bytes()
        consent.write_bytes(wire.canonical(evidence.storage_record(self.f.session,self.contract,baseline)))
        before=(db.read_bytes(),consent.read_bytes())
        result=audit.preview_storage_baseline(*args)
        self.assertEqual(result,dict(state="BASELINE_MATCH_LOCAL_ONLY",
            storage_binding_sha256=baseline,authority="NOT_ESTABLISHED",physical_file_identity="NOT_VERIFIED"))
        self.assertEqual((db.read_bytes(),consent.read_bytes()),before)
        self.assertEqual((root/cycles.SESSION).read_bytes(),io_before)
        # Different validly shaped recorded baseline must not be accepted.
        changed="0"*64 if baseline!="0"*64 else "1"*64
        consent.write_bytes(wire.canonical(evidence.storage_record(self.f.session,self.contract,changed)))
        with self.assertRaisesRegex(ValueError,"RCV_STORAGE_BASELINE_CHANGED"):
            audit.preview_storage_baseline(*args)
        consent.write_bytes(before[1])
        dirty=Path(str(db)+"-journal");dirty.write_bytes(b"fixture")
        with self.assertRaisesRegex(ValueError,"RCV_STORAGE_DIRTY"):
            audit.preview_storage_baseline(*args)
        dirty.unlink()
        moved=base/"fixture-held.sqlite";db.rename(moved)
        with self.assertRaisesRegex(ValueError,"RCV_STORAGE_UNAVAILABLE"):
            audit.preview_storage_baseline(*args)
        moved.rename(db)
        self.assertEqual((db.read_bytes(),consent.read_bytes()),before)
        self.assertEqual(audit.preview_storage_baseline(*args),result)
        self.assertEqual(self.f.computations,0)
        print("RCV01_STORAGE_BASELINE PASS opt_in fixed_path read_only missing_dirty_mismatch_refused",flush=True)

    def test_staged_nonempty_baseline_real_child_journal_bounded_progress(self):
        """Disposable continuation, not an installed activation or authority."""
        import tempfile,hashlib
        from pathlib import Path
        import runner_rcv01_manifest as manifest
        self.drive(stop_at_fixture=True)
        self.revoke_for_descriptor()
        self.assertEqual(self.f.computations,1)
        before=self.bytes()
        cp=self.descriptor()["checkpoint"]
        args=self.preview_inputs(mutations=2)
        e=args["evidence"];c=args["candidate"];session=args["child_session"]
        child=c["child"];now=args["now"]
        preview=audit.preview_child_baseline(self.root,self.runtime,**args)
        self.assertEqual(preview["next_step"]["stage"],"ANALYSIS")
        inherited={name:self.io.snapshot()[name] for name in cp["inheritable_records"]}
        self.assertTrue(inherited)
        self.assertIn("synthetic_cycle_fixture.local.json",inherited)
        pp=dict(key=b"x"*32,now=now,consumed_parent_ids=frozenset())
        ch=manifest.fixture_challenge_record({}, {},e,c,
            hub_challenge="a"*32,lab_challenge="b"*32,now=now)
        hp=manifest.fixture_child_proof(e,c,role="HUB",challenge=ch["hub_challenge"],**pp)
        lp=manifest.fixture_child_proof(e,c,role="LAB",challenge=ch["lab_challenge"],**pp)
        used,hold=manifest.fixture_verify_hold_records({ch["parent_use_sha256"]:ch},{},e,c,
            key=pp["key"],hub_proof=hp,lab_proof=lp,now=now)
        header=audit._stage_header(dict(checkpoint=cp),e,c,dict(preview=preview),used,hold,now)
        self.assertEqual(header["records"],{name:hashlib.sha256(raw).hexdigest()
            for name,raw in inherited.items()})
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            stage=base/"stage";stage.mkdir()
            # Construct a disposable stage from independently audited bytes.
            # Actual protected-child staging is covered in the peer fixture.
            for name,raw in inherited.items():
                p=stage/name;p.parent.mkdir(exist_ok=True);p.write_bytes(raw)
            with self.assertRaisesRegex(ValueError,"RCV_STAGE_INCOMPLETE"):
                audit.inspect_stage_fixture(stage,header,session)
            (stage/audit.STAGE_MARKER).write_bytes(wire.canonical(header))
            self.assertEqual(audit.inspect_stage_fixture(stage,header,session),inherited)
            name=next(iter(inherited));p=stage/name
            p.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError,"RCV_STAGE_RECORD_DIGEST"):
                audit.inspect_stage_fixture(stage,header,session)
            p.write_bytes(inherited[name])
            extra=stage/"unexpected.local.json";extra.write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError,"RCV_STAGE_RECORD_SET"):
                audit.inspect_stage_fixture(stage,header,session)
            extra.unlink()
            root=base/"child";root.mkdir()
            for name,raw in audit.inspect_stage_fixture(stage,header,session).items():
                p=root/name;p.parent.mkdir(exist_ok=True);p.write_bytes(raw)
            (root/cycles.SESSION).write_bytes(wire.canonical(session))
            io=records.RecordIO(root)
            self.assertEqual(plan.snapshot_digest(io.snapshot()),header["baseline_sha256"])
            pair,sid,sha=child["pairing_id"],child["session_id"],child["contract_sha256"]
            ceiling=c["allowances"]["mutations"]
            journal.provision(root,pair,sid,ceiling,profile=wire.PROFILE,contract_sha256=sha)
            # The fixture's consent is not a product grant. The existing
            # journal enforces the child mutation allowance, not a renewed cap.
            runtime=dict(self.runtime)
            def forbidden_compute(*a,**k):raise AssertionError("inherited result recomputed")
            runtime["pilot_compare"]=forbidden_compute
            def request(seq,response):
                return dict(v=2,kind="request",profile_sha256=wire.PROFILE,pairing_id=pair,
                    session_id=sid,request_id="%032x"%seq,issued=now,op="tick",seq=seq,
                    body={"response":response})
            def project(req):
                return plan.project(io.snapshot(),session,runtime,req,now=now,
                    authorized=True,key=pp["key"],fixed_result_bound=runtime["pilot_expected"]())
            def tick(req):
                projection=project(req)
                self.assertEqual(projection["compute_intents"],())
                journal.claim(root,req,projection,snapshot=io.snapshot,now=now,
                    authorized=lambda:True,contract_sha256=sha)
                result=cycles.tick(root,session,runtime,now=lambda:now,authorized=lambda _:True,
                    execution_lock=threading.Lock(),response=req["body"]["response"],record_io=io)
                self.assertEqual(result,projection["result"])
                journal.save_receipt(root,req,result,contract_sha256=sha)
                return result
            q=tick(request(1,None))
            self.assertEqual(q["state"],"NEED_DECISION")
            self.assertEqual(q["request"]["stage"],"ANALYSIS")
            answer=self.f.answer(q)
            replay_projection=project(request(2,answer))
            result=tick(request(2,answer))
            self.assertEqual((result["state"],result["stage"]),("SAVED","ANALYSIS"))
            with journal._connection(root) as db:
                limit,_,rows=journal._inspect(db,pair,sid,wire.PROFILE,sha)
            self.assertEqual(limit,2)
            self.assertEqual(len(rows),2)
            self.assertTrue(all(row[5] is not None for row in rows))
            self.assertEqual(e["budget"]["mutations_used"]+len(rows),
                e["budget"]["mutations_used"]+c["allowances"]["mutations"])
            self.assertLessEqual(e["budget"]["mutations_used"]+len(rows),e["budget"]["mutations_limit"])
            self.assertEqual(e["budget"]["judgments_used"]+1,
                e["budget"]["judgments_used"]+c["allowances"]["judgments"])
            current=io.snapshot()
            self.assertEqual({k:current[k] for k in inherited},inherited)
            self.assertEqual(set(current)-set(inherited)-{cycles.SESSION},
                {"synthetic_cycle_01/analysis.local.json"})
            # A lost response is read back from the committed child journal.
            req=request(2,answer)
            receipt=journal.receipt(root,pair,sid,wire.PROFILE,2,wire.request_digest(req),
                can_read=lambda:True,contract_sha256=sha)
            self.assertEqual(receipt["result"],result)
            db_before=(root/journal.NAME).read_bytes()
            with self.assertRaisesRegex(ValueError,"STALE:SEQUENCE"):
                journal.claim(root,req,replay_projection,snapshot=io.snapshot,now=now,
                    authorized=lambda:True,contract_sha256=sha)
            # Sequence 3 would otherwise be a valid logical transition.
            req3=request(3,None)
            with self.assertRaisesRegex(ValueError,"STALE:SEQUENCE"):
                journal.claim(root,req3,project(req3),snapshot=io.snapshot,now=now,
                    authorized=lambda:True,contract_sha256=sha)
            self.assertEqual((root/journal.NAME).read_bytes(),db_before)
            self.assertEqual(io.snapshot(),current)
            self.assertEqual(audit.inspect_stage_fixture(stage,header,session),inherited)
            audit_args=dict(evidence=e,candidate=c,child_session=session,challenge=used,hold=hold,header=header)
            # An ordinary fresh-session audit cannot reconstruct inherited bytes.
            with self.assertRaisesRegex(ValueError,"RCV_SNAPSHOT_PREFIX"):
                audit.audit_prefix(root,runtime,pairing_id=pair,session_id=sid,contract_sha256=sha)
            proof=audit.audit_staged_child_fixture(self.root,stage,root,runtime,**audit_args)
            self.assertEqual(proof["state"],"INHERITED_PREFIX_VERIFIED_LOCAL_ONLY")
            self.assertEqual(proof["child_prefix"]["committed"],2)
            self.assertEqual(proof["child_prefix"]["snapshot_sha256"],plan.snapshot_digest(current))
            self.assertEqual(proof["new_saved_decisions"],1)
            self.assertEqual(proof["cumulative_saved_decisions"],cp["saved_decisions"]+1)
            self.assertEqual(proof["cumulative_mutations"],cp["committed"]+2)
            self.assertEqual(proof["provider_accounting"],"REQUIRED")
            self.assertEqual(proof["further_continuation"],"NOT_AUTHORIZED")
            self.assertEqual((root/journal.NAME).read_bytes(),db_before)
            # Tamper a copied logical record; no silent reconstruction/repair.
            target=root/next(iter(inherited))
            target.write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError,"RCV_INHERITED_BASELINE"):
                audit.audit_staged_child_fixture(self.root,stage,root,runtime,**audit_args)
            target.write_bytes(inherited[target.relative_to(root).as_posix()])
            self.assertEqual(audit.audit_staged_child_fixture(self.root,stage,root,runtime,**audit_args),proof)
            print("RCV01_INHERITED_PREFIX_AUDIT PASS original stage child receipts cumulative local proof no authority",flush=True)
        self.assertEqual(self.bytes(),before)
        self.assertEqual(self.f.computations,1)
        print("RCV01_CHILD_JOURNAL_FIXTURE PASS staged fixed result reused two receipts cumulative cap replay refused",flush=True)
