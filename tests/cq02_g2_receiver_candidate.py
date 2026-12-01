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


def read_binding(pin,pairing,session):
    value=pin()
    if (type(value) is not dict or set(value)!={"profile_sha256","contract_sha256","pairing_id","session_id"}
            or value["profile_sha256"]!=codec.PROFILE
            or value["pairing_id"]!=pairing or value["session_id"]!=session
            or not codec._hex(value["contract_sha256"],64)):
        raise ValueError("PROFILE_MISMATCH")
    return dict(value)


def tick(raw, *, root, key, pairing, session, runtime, now, pin, authorized,
         snapshot, transition, mutation_lock, fixed_result_bound=None):
    req=codec.verify_request(raw,key=key,pairing_id=pairing,
                             session_id=session["session_id"],now=now())
    if req["op"]!="tick":
        raise ValueError("MALFORMED:OP")
    def signed(result):
        return codec.sign(planner._envelope(req,result),"response",key=key)
    binding=read_binding(pin,pairing,session['session_id'])
    contract=binding['contract_sha256']
    def live():
        return read_binding(pin,pairing,session['session_id'])==binding and authorized() is True
    if not mutation_lock.acquire(blocking=False):
        return signed(dict(state="BLOCKED",reason="MUTATION_BUSY",completed_cycles=None))
    try:
        if read_binding(pin,pairing,session["session_id"])!=binding:raise ValueError("PROFILE_MISMATCH")
        if not live():raise ValueError("UNAUTHORIZED")
        moment=now()
        before=snapshot()
        plan=planner.project(before,session,runtime,req,now=moment,
            authorized=live(),key=key,fixed_result_bound=fixed_result_bound)
        def commit_authority():
            t=now()
            return live() and type(t) is int and session["issued"]<=t<session["expires"] and abs(t-req["issued"])<=60
        journal.claim(root,req,plan,snapshot=snapshot,now=moment,authorized=commit_authority,contract_sha256=contract)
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
            if current!=dict(before,**dict(plan["writes"])):
                raise ValueError("UNCERTAIN_COMMIT:EFFECT_MISMATCH")
            journal.save_receipt(root,req,result,contract_sha256=contract)
            if not commit_authority():
                return signed(dict(state="STOPPED",reason="AUTHORITY_INACTIVE",
                                   completed_cycles=result.get("completed_cycles")))
            return signed(result)
        except Exception:
            return signed(dict(state="NEEDS_REVIEW",reason="TRANSITION_UNCERTAIN",
                               completed_cycles=None))
    finally:
        mutation_lock.release()
