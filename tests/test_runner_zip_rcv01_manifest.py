"""Offline manifest proposal fixtures, no provider, file import or grant."""
import unittest
import runner_rcv01_manifest as manifest
import runner_hlt_v2_wire as wire

class RcvManifest(unittest.TestCase):
    def setUp(self):
        self.parent=dict(profile_sha256=wire.PROFILE,pairing_id="a"*32,
            session_id="b"*32,contract_sha256="c"*64)
        self.child=dict(profile_sha256=wire.PROFILE,pairing_id="d"*32,
            session_id="e"*32,contract_sha256="f"*64)
        self.common=dict(schema=1,committed=9,common_prefix_sha256="1"*64)
        self.cp=dict(self.parent,schema=1,kind="LOCAL_CHECKPOINT_CANDIDATE",
            authority="NOT_ESTABLISHED",committed=9,common_prefix_sha256="1"*64,
            original_mutation_limit=40,saved_decisions=4,
            next_step=dict(kind="NEED_DECISION",cycle=1,stage="ANALYSIS",context_sha256="2"*64))
        self.budget=dict(policy="REPORTED_USAGE_STOP",issued=100,expires=1900,
            mutations_limit=40,judgments_limit=10,tokens_limit=30000,
            mutations_used=9,judgments_used=4,tokens_used=100,unknown_liability=False)
    def evidence(self,**changes):
        return manifest.checkpoint_evidence(self.cp,common=self.common,
            provider_lineage_sha256="3"*64,kernel_sha256="4"*64,
            storage_binding_sha256=None,budget=dict(self.budget,**changes))
    def child_auth(self,e=None,**changes):
        params=dict(consent_sha256="5"*64,issued=200,expires=900,now=201,
            allowances=dict(mutations=31,judgments=6,tokens=29900),consumed_parent_ids=frozenset())
        params.update(changes)
        return manifest.child_authorization(e or self.evidence(),self.child,**params)
    def test_separate_evidence_and_consent_binding(self):
        e=self.evidence()
        a=self.child_auth(e)
        self.assertEqual(a["authority"],"NOT_ESTABLISHED")
        self.assertEqual(e["remaining"],dict(mutations=31,judgments=6,tokens=29900))
        self.assertNotEqual(a,self.child_auth(e,consent_sha256="6"*64))
        self.assertEqual(a["parent_use_sha256"],e["parent_use_sha256"])
        self.assertNotEqual(a["checkpoint_evidence_sha256"],e["checkpoint_sha256"])
    def test_competing_child_cannot_change_consumption_identity(self):
        e=self.evidence()
        a=self.child_auth(e)
        self.child=dict(self.child,session_id="9"*32)
        self.assertEqual(self.child_auth(e)["parent_use_sha256"],a["parent_use_sha256"])
        with self.assertRaisesRegex(ValueError,"RCV_MANIFEST_PARENT_CONSUMED"):
            self.child_auth(e,consumed_parent_ids=frozenset({e["parent_use_sha256"]}))
        self.child=dict(self.child,pairing_id=self.parent["pairing_id"])
        with self.assertRaisesRegex(ValueError,"RCV_MANIFEST_FRESH_CHILD"):self.child_auth(e)
    def test_unknown_and_expanded_or_expired_budget_refused(self):
        with self.assertRaisesRegex(ValueError,"UNKNOWN_LIABILITY"):self.evidence(unknown_liability=True)
        for params in (dict(expires=1901),dict(now=1900),dict(allowances=dict(mutations=32,judgments=6,tokens=29900))):
            with self.assertRaises(ValueError):self.child_auth(**params)
        for used in (30000,30001):
            e=self.evidence(tokens_used=used)
            with self.assertRaisesRegex(ValueError,"EXHAUSTED_OR_EXPANDED"):self.child_auth(e)
        with self.assertRaisesRegex(ValueError,"CUMULATIVE"):self.evidence(mutations_used=8)
        with self.assertRaisesRegex(ValueError,"CUMULATIVE"):self.evidence(judgments_used=3)
    def test_checkpoint_and_common_digest_mismatch(self):
        e=self.evidence()
        self.cp=dict(self.cp,next_step=dict(self.cp["next_step"],stage="PLAN"))
        self.assertNotEqual(self.evidence()["checkpoint_sha256"],e["checkpoint_sha256"])
        self.common=dict(self.common,committed=8)
        with self.assertRaisesRegex(ValueError,"RCV_MANIFEST_PREFIX"):self.evidence()

    def test_schema_numbers_are_not_bools_or_negative_counts(self):
        original=dict(self.cp)
        for changed in (dict(schema=True),dict(committed=True),dict(saved_decisions=-1),
                        dict(saved_decisions=True),dict(original_mutation_limit=True)):
            self.cp=dict(original,**changed)
            with self.assertRaises(ValueError):self.evidence()
        self.cp=dict(original)
        del self.cp["pairing_id"]
        with self.assertRaises(ValueError):self.evidence()
        self.cp=original
        # Python bool equals integer one; canonical JSON does not.
        e=self.evidence(tokens_used=29999)
        bad=dict(e,remaining=dict(e["remaining"],tokens=True))
        with self.assertRaisesRegex(ValueError,"RCV_MANIFEST_REMAINING"):
            self.child_auth(bad,allowances=dict(mutations=1,judgments=1,tokens=1))
    def test_child_rechecks_digest_shapes_and_common_count(self):
        e=self.evidence()
        for changed in (dict(checkpoint_sha256="invalid"),dict(kernel_sha256=None),
                        dict(provider_lineage_sha256="x"*64),dict(storage_binding_sha256=True),
                        dict(common=dict(e["common"],committed=8)),
                        dict(common=dict(e["common"],schema=True)),
                        dict(common=dict(e["common"],common_prefix_sha256="x"*64))):
            with self.assertRaisesRegex(ValueError,"RCV_MANIFEST_EVIDENCE_VALUES"):
                self.child_auth(dict(e,**changed))
        self.assertEqual(self.child_auth(e)["authority"],"NOT_ESTABLISHED")

    def test_strict_overshoot_is_invalid_not_reported_threshold(self):
        with self.assertRaisesRegex(ValueError,"STRICT_OVERSHOOT"):
            self.evidence(policy="STRICT_PRE_SEND_TOTAL",tokens_used=30001)
        e=self.evidence(policy="STRICT_PRE_SEND_TOTAL",tokens_used=30000)
        with self.assertRaisesRegex(ValueError,"EXHAUSTED_OR_EXPANDED"):self.child_auth(e)
        self.assertEqual(self.evidence(tokens_used=30001)["remaining"]["tokens"],0)
    def test_offline_claim_matches_hub_record_and_persists_hold(self):
        import tempfile,os
        from pathlib import Path
        from runner_hlt_journal import _connection_path
        e=self.evidence()
        params=dict(consent_sha256="5"*64,issued=200,expires=900,now=201,
            allowances=dict(mutations=31,judgments=6,tokens=29900))
        # Disposable test DB only. Reuse existing BEGIN IMMEDIATE / FULL sync.
        # Never access research_store.sqlite or install a runtime claim path.
        with tempfile.TemporaryDirectory() as tmp:
            dbpath=Path(tmp).resolve()/"fixture.sqlite3"
            os.close(os.open(dbpath,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600))
            with _connection_path(dbpath,write=True) as db:
                db.execute("CREATE TABLE fixture_claim (parent TEXT PRIMARY KEY, raw BLOB NOT NULL)")
            def claim(child):
                with _connection_path(dbpath,write=True) as db:
                    rows={key:wire.decode(raw) for key,raw in db.execute("SELECT parent,raw FROM fixture_claim")}
                    record=manifest.fixture_claim_record(rows,e,child,**params)
                    db.execute("INSERT INTO fixture_claim VALUES (?,?)",
                        (record["parent_use_sha256"],wire.canonical(record)))
                return record
            record=claim(self.child)
            self.assertEqual(record["state"],"HOLD_REVIEW")
            self.assertEqual(record["child_candidate_sha256"],
                manifest.digest("RCV01-CHILD-AUTHORIZATION-V1",self.child_auth(e)))
            # Simulate loss after durable commit; reopen, do not clear.
            with self.assertRaisesRegex(ValueError,"PARENT_CONSUMED"):claim(self.child)
            with self.assertRaisesRegex(ValueError,"PARENT_CONSUMED"):
                claim(dict(self.child,session_id="9"*32))
            with _connection_path(dbpath) as db:
                self.assertEqual(db.execute("SELECT raw FROM fixture_claim").fetchall(),[(wire.canonical(record),)])
            with self.assertRaisesRegex(ValueError,"RCV_FIXTURE_CLAIMS"):
                manifest.fixture_claim_record({record["parent_use_sha256"]:dict(record,state="READY")},
                    e,self.child,**params)
            print("RCV01_FIXTURE_HOLD PASS durable disposable claim reopen duplicate child refused",flush=True)

    def test_disposable_claim_competing_connections_and_failed_transaction(self):
        import tempfile,os,threading
        from pathlib import Path
        from concurrent.futures import ThreadPoolExecutor
        from runner_hlt_journal import _connection_path
        e=self.evidence()
        params=dict(consent_sha256="5"*64,issued=200,expires=900,now=201,
            allowances=dict(mutations=31,judgments=6,tokens=29900))
        with tempfile.TemporaryDirectory() as tmp:
            dbpath=Path(tmp).resolve()/"fixture.sqlite3"
            os.close(os.open(dbpath,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600))
            with _connection_path(dbpath,write=True) as db:
                db.execute("CREATE TABLE fixture_claim (parent TEXT PRIMARY KEY, raw BLOB NOT NULL)")
            def claim(child,fail=False):
                with _connection_path(dbpath,write=True) as db:
                    rows={key:wire.decode(raw) for key,raw in db.execute("SELECT parent,raw FROM fixture_claim")}
                    row=manifest.fixture_claim_record(rows,e,child,**params)
                    db.execute("INSERT INTO fixture_claim VALUES (?,?)",
                        (row["parent_use_sha256"],wire.canonical(row)))
                    if fail:raise RuntimeError("before transaction commit")
                return row
            with self.assertRaisesRegex(RuntimeError,"before transaction commit"):
                claim(self.child,fail=True)
            with _connection_path(dbpath) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM fixture_claim").fetchone(),(0,))
            # No shared Python lock. Separate connections contend for the
            # existing SQLite BEGIN IMMEDIATE write transaction.
            barrier=threading.Barrier(2)
            def compete(child):
                barrier.wait(timeout=10)
                try:return ("HOLD",claim(child))
                except ValueError as exc:return ("REFUSED",str(exc))
            other=dict(self.child,session_id="9"*32)
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(compete,x) for x in (self.child,other)]
                outcomes=[x.result(timeout=15) for x in futures]
            self.assertEqual(sorted(x[0] for x in outcomes),["HOLD","REFUSED"])
            winner=next(x[1] for x in outcomes if x[0]=="HOLD")
            self.assertEqual(next(x[1] for x in outcomes if x[0]=="REFUSED"),"RCV_MANIFEST_PARENT_CONSUMED")
            with _connection_path(dbpath) as db:
                self.assertEqual(db.execute("SELECT raw FROM fixture_claim").fetchall(),[(wire.canonical(winner),)])
            # A committed HOLD cannot be reused even if acknowledgement lost.
            for child in (self.child,other):
                with self.assertRaisesRegex(ValueError,"PARENT_CONSUMED"):claim(child)
            print("RCV01_CLAIM_CONTENTION PASS rollback_before_commit one_winner two_connections no_reclaim",flush=True)

    def evidence_v2(self, **changes):
        budget=dict(self.budget,reservations_limit=11,reservations_used=4)
        budget.update(changes)
        return manifest.checkpoint_evidence(self.cp,common=self.common,
            provider_lineage_sha256="3"*64,kernel_sha256="4"*64,
            storage_binding_sha256=None,budget=budget,schema=2)
    def params_v2(self):
        return dict(consent_sha256="5"*64,issued=200,expires=900,now=201,
            allowances=dict(mutations=31,judgments=6,tokens=29900,reservations=6))
    def test_v2_reservations_distinct_and_canonical_domains(self):
        import hashlib,json
        v1=self.evidence()
        v2=self.evidence_v2()
        self.assertEqual(v2["schema"],2)
        self.assertEqual(v2["remaining"],dict(mutations=31,judgments=6,tokens=29900,reservations=7))
        self.assertEqual(v1["parent_use_sha256"],v2["parent_use_sha256"])
        self.assertEqual(v1["checkpoint_sha256"],v2["checkpoint_sha256"])
        candidate=manifest.child_authorization(v2,self.child,
            consumed_parent_ids=frozenset(),**self.params_v2())
        self.assertEqual(candidate["schema"],2)
        self.assertEqual(candidate["authority"],"NOT_ESTABLISHED")
        raw=json.dumps(v2,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")
        self.assertEqual(candidate["checkpoint_evidence_sha256"],
            hashlib.sha256(b"RCV01-CHECKPOINT-EVIDENCE-V2\x00"+raw).hexdigest())
        self.assertNotEqual(candidate["checkpoint_evidence_sha256"],
            self.child_auth(v1)["checkpoint_evidence_sha256"])
        # No reset or bypass of the old stable single-use parent identifier.
        p1=dict(consent_sha256="5"*64,issued=200,expires=900,now=201,
            allowances=dict(mutations=31,judgments=6,tokens=29900))
        row1=manifest.fixture_claim_record({},v1,self.child,**p1)
        row2=manifest.fixture_claim_record({},v2,self.child,**self.params_v2())
        self.assertEqual(row1["parent_use_sha256"],row2["parent_use_sha256"])
        self.assertNotEqual(row1["child_candidate_sha256"],row2["child_candidate_sha256"])
        self.assertEqual(row2["child_candidate_sha256"],
            manifest.digest("RCV01-CHILD-AUTHORIZATION-V2",candidate))
        for row,evidence,params in ((row1,v2,self.params_v2()),(row2,v1,p1)):
            with self.assertRaisesRegex(ValueError,"PARENT_CONSUMED"):
                manifest.fixture_claim_record({row["parent_use_sha256"]:row},evidence,self.child,**params)
    def test_v2_rejects_unresolved_or_inconsistent_reservations(self):
        for changes in (dict(reservations_limit=12),dict(reservations_limit=True),
                        dict(reservations_used=5),dict(reservations_used=3),
                        dict(reservations_used=True),dict(judgments_used=5,reservations_used=5)):
            with self.assertRaisesRegex(ValueError,"RESERVATION_LINEAGE"):
                self.evidence_v2(**changes)
        with self.assertRaisesRegex(ValueError,"UNKNOWN_LIABILITY"):
            self.evidence_v2(unknown_liability=True)
        e=self.evidence_v2()
        for extra in (0,7,True):
            p=self.params_v2()
            p["allowances"]["reservations"]=extra
            with self.assertRaises(ValueError):
                manifest.child_authorization(e,self.child,consumed_parent_ids=frozenset(),**p)
        p=self.params_v2()
        del p["allowances"]["reservations"]
        with self.assertRaises(ValueError):
            manifest.child_authorization(e,self.child,consumed_parent_ids=frozenset(),**p)
    def test_schema_downgrade_and_mixed_budget_refused(self):
        v1=self.evidence();v2=self.evidence_v2()
        for evidence in (dict(v2,schema=1),dict(v1,schema=2),dict(v2,schema=True)):
            with self.assertRaises(ValueError):
                manifest.child_authorization(evidence,self.child,consumed_parent_ids=frozenset(),**self.params_v2())
        with self.assertRaises(ValueError):
            manifest.quota(v2["budget"],schema=1)
        with self.assertRaises(ValueError):
            manifest.quota(v1["budget"],schema=2)

    def proof_inputs(self):
        e=self.evidence_v2()
        candidate=manifest.child_authorization(e,self.child,
            consumed_parent_ids=frozenset(),**self.params_v2())
        params=dict(key=b"k"*32,role="HUB",challenge="8"*32,now=201,
            consumed_parent_ids=frozenset())
        return e,candidate,params
    def test_fresh_proof_matches_independent_hmac_bytes(self):
        import hashlib,hmac,json
        e,c,p=self.proof_inputs()
        body=dict(schema=1,purpose="RCV01_FRESH_CHILD_PROOF_FIXTURE",
            role="HUB",challenge=p["challenge"],child=c["child"],
            parent_use_sha256=c["parent_use_sha256"],
            evidence_sha256=c["checkpoint_evidence_sha256"],
            candidate_sha256=manifest.digest("RCV01-CHILD-AUTHORIZATION-V2",c))
        raw=json.dumps(body,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")
        tag=hmac.new(p["key"],b"RCV01-FRESH-CHILD-PROOF-HUB-V1\x00"+raw,
            hashlib.sha256).hexdigest()
        proof=manifest.fixture_child_proof(e,c,**p)
        self.assertEqual(proof,dict(body=body,mac=tag))
        self.assertEqual(manifest.verify_fixture_child_proof(proof,e,c,**p),
            dict(state="PROOF_MATCH_FIXTURE_ONLY",authority="NOT_ESTABLISHED",automatic_retry=False))
        lp=dict(p,role="LAB")
        other=manifest.fixture_child_proof(e,c,**lp)
        self.assertNotEqual(other["mac"],tag)
        self.assertEqual(manifest.verify_fixture_child_proof(other,e,c,**lp)["authority"],"NOT_ESTABLISHED")
    def test_fresh_proof_refuses_wrong_key_role_challenge_and_state(self):
        e,c,p=self.proof_inputs()
        proof=manifest.fixture_child_proof(e,c,**p)
        for changed in (dict(key=b"z"*32),dict(key=b"z"*31),dict(role="LAB"),
                        dict(role="INVALID"),dict(challenge="9"*32),dict(challenge="0"*32),
                        dict(now=c["expires"]),dict(consumed_parent_ids=frozenset({c["parent_use_sha256"]}))):
            with self.subTest(changed=tuple(changed)):
                with self.assertRaises(ValueError):
                    manifest.verify_fixture_child_proof(proof,e,c,**dict(p,**changed))
        for bad in (dict(proof,mac="0"*64),
                    dict(proof,body=dict(proof["body"],evidence_sha256="0"*64)),
                    dict(proof,body=dict(proof["body"],schema=True)),
                    dict(proof,extra=True)):
            with self.assertRaises(ValueError):
                manifest.verify_fixture_child_proof(bad,e,c,**p)
        for bad in (dict(c,authority="GRANTED"),dict(c,expires=c["expires"]-1),
                    dict(c,checkpoint_evidence_sha256="0"*64)):
            with self.assertRaises(ValueError):
                manifest.verify_fixture_child_proof(proof,e,bad,**p)
        v1=self.evidence()
        with self.assertRaisesRegex(ValueError,"RCV_PROOF_SCHEMA"):
            manifest.fixture_child_proof(v1,self.child_auth(v1),**p)

    def test_atomic_challenge_consumption_and_hold_disposable_sqlite(self):
        import os,secrets,tempfile
        from pathlib import Path
        from runner_hlt_journal import _connection_path
        e,c,p=self.proof_inputs()
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp).resolve()/"fixture.sqlite3"
            os.close(os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600))
            with _connection_path(path,write=True) as db:
                for table in ("challenges","claims"):
                    db.execute("CREATE TABLE "+table+" (parent TEXT PRIMARY KEY, raw BLOB NOT NULL)")
            def read(db,table):
                return {k:wire.decode(v) for k,v in db.execute("SELECT parent,raw FROM "+table)}
            def issue():
                with _connection_path(path,write=True) as db:
                    row=manifest.fixture_challenge_record(read(db,"challenges"),read(db,"claims"),e,c,
                        hub_challenge=secrets.token_hex(16),lab_challenge=secrets.token_hex(16),now=201)
                    db.execute("INSERT INTO challenges VALUES (?,?)",(row["parent_use_sha256"],wire.canonical(row)))
                return row
            challenge=issue()
            self.assertEqual(challenge["expires"],261)
            with self.assertRaisesRegex(ValueError,"ALREADY_ISSUED"):issue()
            hp=manifest.fixture_child_proof(e,c,**dict(p,challenge=challenge["hub_challenge"]))
            lp=manifest.fixture_child_proof(e,c,**dict(p,role="LAB",challenge=challenge["lab_challenge"]))
            def hold(*,key=p["key"],now=202,fail=False,lab_proof=lp):
                with _connection_path(path,write=True) as db:
                    consumed,claim=manifest.fixture_verify_hold_records(read(db,"challenges"),read(db,"claims"),
                        e,c,key=key,hub_proof=hp,lab_proof=lab_proof,now=now)
                    db.execute("UPDATE challenges SET raw=? WHERE parent=?",
                        (wire.canonical(consumed),consumed["parent_use_sha256"]))
                    if fail:raise RuntimeError("injected before second write")
                    db.execute("INSERT INTO claims VALUES (?,?)",(claim["parent_use_sha256"],wire.canonical(claim)))
                return consumed,claim
            for opts in (dict(key=b"z"*32),dict(now=261),dict(lab_proof=hp)):
                with self.assertRaises(ValueError):hold(**opts)
            with self.assertRaisesRegex(RuntimeError,"injected"):hold(fail=True)
            with _connection_path(path) as db:
                self.assertEqual(read(db,"challenges"),{challenge["parent_use_sha256"]:challenge})
                self.assertEqual(read(db,"claims"),{})
            consumed,claim=hold()
            self.assertEqual((consumed["state"],claim["state"]),("CONSUMED","HOLD_REVIEW"))
            with self.assertRaisesRegex(ValueError,"CHALLENGE_UNAVAILABLE"):hold()
            with _connection_path(path) as db:
                self.assertEqual(read(db,"challenges"),{consumed["parent_use_sha256"]:consumed})
                self.assertEqual(read(db,"claims"),{claim["parent_use_sha256"]:claim})
            print("RCV01_ATOMIC_CHALLENGE_HOLD PASS disposable sqlite two records rollback replay refused",flush=True)
