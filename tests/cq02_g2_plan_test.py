"""Finite G2 projection acceptance; no production host wiring."""
import json
import os
import types
import unittest

import cq01_capacity_candidates as capacity
import cq02_g1_codec_candidate as codec
import cq02_g2_plan_candidate as planner
import runner_synthetic_cycles as cycles
import test_runner_zip_synthetic_cycles as fixture


class Projection(unittest.TestCase):
    def test_fixed_two_cycles_without_shadow_copy_or_preview_compute(self):
        f=fixture.SyntheticCycleTests(
            "test_two_cycles_one_revision_saved_evaluation_and_restart_without_recompute")
        f.setUp()
        try:
            f.s=capacity.experiment_scope(65536,32768,canonical=codec.canonical)
            original_compute=f.s["pilot_compare"]
            def compute():
                f.computations+=1
                return original_compute()
            f.s["pilot_compare"]=compute
            (f.root/cycles.SESSION).write_bytes(codec.canonical(f.session))
            def snapshot():
                return {name:(f.root/name).read_bytes() for name in planner.FILES
                        if (f.root/name).exists()}
            def read(path):
                return codec.decode(path.read_bytes())
            def once(path,value):
                raw=codec.canonical(value)
                if len(raw)>codec.LIMIT:raise ValueError("CAPACITY:RECORD")
                with path.open("xb") as stream:
                    stream.write(raw);stream.flush();os.fsync(stream.fileno())
            class Json:
                def dumps(self,obj,**kwargs):
                    kwargs.setdefault("ensure_ascii",False)
                    return json.dumps(obj,**kwargs)
            tick=types.FunctionType(cycles.tick.__code__,
                dict(vars(cycles),_read=read,_once=once,json=Json()),cycles.tick.__name__,
                cycles.tick.__defaults__)
            tick.__kwdefaults__=cycles.tick.__kwdefaults__
            key=capacity.KEY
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
                out=tick(f.root,f.session,f.s,now=lambda:101,authorized=lambda _:True,
                    execution_lock=f.lock,response=answer)
                self.assertEqual(out,plan["result"])
                self.assertEqual(snapshot(),dict(before,**dict(plan["writes"])))
                self.assertEqual(f.computations-count,len(plan["compute_intents"]))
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
            print("CQ02_G2_PURE_PLAN "+json.dumps(dict(steps=steps,cycles=2,
                actual_compute=f.computations,preview_compute=0,unknown_bound_refusals=unknown_refusals,
                max_envelope=maximum,fixture_only=True,production_rpc=False),sort_keys=True),flush=True)
        finally:f.doCleanups()
