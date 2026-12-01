"""G2 isolated receiver candidate, not a released host or HTTP endpoint.

The trusted host provides a pinned profile reader, authority, snapshot and
transition callbacks. The same mutation lock must protect every writer of
the fixture state. The kernel owns its separate execution lock. Stop must
latch independently of that mutation lock. Security replay bookkeeping and
full response semantic validation are separate G4 tasks.
"""
import cq02_g1_codec_candidate as codec
import cq02_g2_plan_candidate as planner
import cq02_g2_journal_candidate as journal


def tick(raw, *, root, key, pairing, session, runtime, now, pin, authorized,
         snapshot, transition, mutation_lock, fixed_result_bound=None):
    req=codec.verify_request(raw,key=key,pairing_id=pairing,
                             session_id=session["session_id"],now=now())
    if req["op"]!="tick":
        raise ValueError("MALFORMED:OP")
    def signed(result):
        return codec.sign(planner._envelope(req,result),"response",key=key)
    def live():
        return pin()==codec.PROFILE and authorized() is True
    if not mutation_lock.acquire(blocking=False):
        return signed(dict(state="BLOCKED",reason="MUTATION_BUSY",completed_cycles=None))
    try:
        if pin()!=codec.PROFILE:raise ValueError("PROFILE_MISMATCH")
        if not live():raise ValueError("UNAUTHORIZED")
        moment=now()
        plan=planner.project(snapshot(),session,runtime,req,now=moment,
            authorized=live(),key=key,fixed_result_bound=fixed_result_bound)
        def commit_authority():
            t=now()
            return live() and type(t) is int and session["issued"]<=t<session["expires"] and abs(t-req["issued"])<=60
        journal.claim(root,req,plan,snapshot=snapshot,now=moment,authorized=commit_authority)
        try:
            if not commit_authority():
                raise ValueError("UNAUTHORIZED:AFTER_CLAIM")
            result=transition(req["body"]["response"])
            if codec.canonical(result)!=codec.canonical(plan["result"]):
                raise ValueError("UNCERTAIN_COMMIT:RESULT_MISMATCH")
            planner._capacity(req,result,key)
            # Verify actual immutable effects, not only the return value.
            current=snapshot()
            # The trusted snapshot reader is called under the same lock.
            # Plan snapshot digest was verified before claim.
            for path,raw_value in plan["writes"]:
                if current.get(path)!=raw_value:
                    raise ValueError("UNCERTAIN_COMMIT:EFFECT_MISMATCH")
            journal.save_receipt(root,req,result)
            if not commit_authority():
                return signed(dict(state="STOPPED",reason="AUTHORITY_INACTIVE",
                                   completed_cycles=result.get("completed_cycles")))
            return signed(result)
        except Exception:
            return signed(dict(state="NEEDS_REVIEW",reason="TRANSITION_UNCERTAIN",
                               completed_cycles=None))
    finally:
        mutation_lock.release()
