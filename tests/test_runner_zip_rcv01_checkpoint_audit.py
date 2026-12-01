"""RCV-01 candidate fixtures: committed prefix verification, zero real compute replay."""
import unittest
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
        return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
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
