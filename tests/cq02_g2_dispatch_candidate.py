"""G4 isolated dispatcher. No listener or real pairing creation.
Trusted pin reader and existing authority/stop callbacks required.
"""
import cq02_g1_codec_candidate as codec
import cq02_g2_plan_candidate as planner
import cq02_g2_journal_candidate as journal
import cq02_g2_receiver_candidate as receiver


def dispatch(raw,*,root,key,pairing,session,runtime,now,pin,authorized,
             can_read,snapshot,transition,mutation_lock,cancel,revoke,
             public_status,app_version,fixed_result_bound=None):
    sid=session["session_id"]
    req=codec.verify_request(raw,key=key,pairing_id=pairing,session_id=sid,now=now())
    profile=codec.PROFILE
    def signed(body):
        return codec.sign(planner._envelope(req,body),"response",key=key)
    binding=receiver.read_binding(pin,pairing,sid)
    contract=binding['contract_sha256']
    def pin_ok():
        return receiver.read_binding(pin,pairing,sid)==binding
    def pinned():
        if not pin_ok():raise ValueError('PROFILE_MISMATCH')
        return dict(binding)
    # Invalid or unavailable new pin does not activate v1 tick. The existing
    # independently authenticated v1 stop remains a separate host route.
    if not pin_ok():raise ValueError("PROFILE_MISMATCH")
    if req["op"]=="stop":
        # Authentication and current pin checked. Latch cancellation before
        # touching SQLite or the research mutation lock. No research grant.
        cancel.set()
        try:
            if not journal.accept_fresh(root,req,now=now(),contract_sha256=contract):
                return signed(dict(state="STOP_PENDING",reason="STOP_REPLAY"))
            journal.latch_stop(root,pairing,sid,profile,contract_sha256=contract)
            done=revoke() is True
            return signed(dict(state="STOPPED" if done else "STOP_PENDING",
                               reason="REVOKED" if done else "REVOCATION_PENDING"))
        except Exception:
            return signed(dict(state="NEEDS_REVIEW",reason="REVOCATION_UNCERTAIN"))
    if not journal.accept_fresh(root,req,now=now(),contract_sha256=contract):
        raise ValueError("STALE:REPLAY")
    def live():
        moment=now()
        return (not cancel.is_set() and pin_ok() and authorized() is True
                and type(moment) is int and session["issued"]<=moment<session["expires"]
                and not journal.stopped(root,pairing,sid,profile,contract_sha256=contract))
    def readable():
        return live() and can_read() is True
    if req["op"]=="status":
        stat=journal.status(root,pairing,sid,profile,contract_sha256=contract)
        current=public_status()
        active=live()
        pending=stat["pending_claim"]
        state="NEEDS_REVIEW" if pending else current["state"] if active else "STOPPED"
        reason="PENDING_CLAIM" if pending else current["reason"] if active else "AUTHORITY_INACTIVE"
        return signed(dict(state=state,app="Chappy-Trading-Lab",app_version=app_version,
            capabilities=["status","tick","receipt","stop"],scope="LOCAL_FIXED_SYNTHETIC_CYCLES_ONLY",
            authorized=active,expires=session["expires"],max_ticks=stat["max_ticks"],
            next_seq=stat["next_seq"],completed_cycles=current["completed_cycles"],
            last_receipt=stat["last_receipt"],reason=reason,research_access="LOCKED",holdout="LOCKED"))
    if req["op"]=="receipt":
        seq=req["body"]["seq"];sha=req["body"]["request_sha256"]
        # Avoid nested SQLite access inside journal.receipt callback.
        permitted=readable()
        out=journal.receipt(root,pairing,sid,profile,seq,sha,can_read=lambda:permitted,contract_sha256=contract)
        if out["state"]=="FOUND" and not readable():
            out=dict(state="METADATA_ONLY",seq=seq,request_sha256=sha)
        return signed(out)
    if not readable():
        return signed(dict(state="STOPPED",reason="AUTHORITY_INACTIVE",completed_cycles=None))
    # The transaction-time authority callback cannot read the same ledger:
    # claim itself checks its durable stop latch under the write transaction.
    def current_authority():
        moment=now()
        return (not cancel.is_set() and pin_ok() and authorized() is True and can_read() is True
                and type(moment) is int and session["issued"]<=moment<session["expires"])
    return receiver.tick(raw,root=root,key=key,pairing=pairing,session=session,
        runtime=runtime,now=now,pin=pinned,authorized=current_authority,snapshot=snapshot,
        transition=transition,mutation_lock=mutation_lock,fixed_result_bound=fixed_result_bound)
