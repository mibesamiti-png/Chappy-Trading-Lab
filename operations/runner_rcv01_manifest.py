"""RCV-01 proposed offline manifest codec. Not an installed authorization path.

Only compare independently verified local evidence and finite candidate consent.
No I/O, cryptographic authentication, durable claim, grant, import or execution.
"""
import hashlib
import hmac
import runner_hlt_v2_wire as wire

def require(ok, reason):
    if not ok:raise ValueError(reason)

def exact(value, fields):
    return type(value) is dict and set(value)==set(fields.split())

def integer(value,low,high):
    return type(value) is int and low<=value<=high

def digest(domain, value):
    return hashlib.sha256(domain.encode("ascii")+b"\x00"+wire.canonical(value)).hexdigest()

def identity(value):
    require(exact(value,"profile_sha256 pairing_id session_id contract_sha256")
        and value["profile_sha256"]==wire.PROFILE
        and wire._hex(value["pairing_id"],32) and wire._hex(value["session_id"],32)
        and wire._hex(value["contract_sha256"],64),"RCV_MANIFEST_IDENTITY")
    return dict(value)

def parent_identity(checkpoint):
    return identity({k:checkpoint[k] for k in
        ("profile_sha256","pairing_id","session_id","contract_sha256")})

def parent_use_id(parent):
    # Stable for this exact parent, independent of proposed child, consent,
    # remaining quotas, evidence digest or attempt. Durable use registry TBD.
    return digest("RCV01-PARENT-CONSUMPTION-V1",identity(parent))

def quota(value, *, schema=1):
    require(type(schema) is int and schema in (1,2),"RCV_MANIFEST_SCHEMA")
    fields="policy issued expires mutations_limit judgments_limit tokens_limit mutations_used judgments_used tokens_used unknown_liability"
    if schema==2:fields+=" reservations_limit reservations_used"
    require(exact(value,fields)
        and value["policy"] in ("STRICT_PRE_SEND_TOTAL","REPORTED_USAGE_STOP")
        and integer(value["issued"],1,2**63-1)
        and integer(value["expires"],value["issued"]+1,min(value["issued"]+1800,2**63-1))
        and integer(value["mutations_limit"],1,40)
        and integer(value["judgments_limit"],1,10)
        and integer(value["tokens_limit"],1,30000)
        and integer(value["mutations_used"],0,value["mutations_limit"])
        and integer(value["judgments_used"],0,value["judgments_limit"])
        and integer(value["tokens_used"],0,2**63-1)
        and type(value["unknown_liability"]) is bool,"RCV_MANIFEST_QUOTA")
    require(not value["unknown_liability"],"RCV_MANIFEST_UNKNOWN_LIABILITY")
    require(value["policy"]!="STRICT_PRE_SEND_TOTAL" or value["tokens_used"]<=value["tokens_limit"],
        "RCV_MANIFEST_STRICT_OVERSHOOT")
    names=("mutations","judgments","tokens")
    if schema==2:
        require(integer(value["reservations_limit"],2,11)
            and value["reservations_limit"]==value["judgments_limit"]+1
            and integer(value["reservations_used"],0,value["reservations_limit"])
            and value["reservations_used"]==value["judgments_used"],
            "RCV_MANIFEST_RESERVATION_LINEAGE")
        names+=("reservations",)
    # Reported threshold may have been exceeded by the final response.
    return {name:max(0,value[name+"_limit"]-value[name+"_used"]) for name in names}

def checkpoint_evidence(checkpoint, *, common, provider_lineage_sha256,
                        kernel_sha256, storage_binding_sha256, budget, schema=1):
    """Proposed immutable evidence; caller independently verifies local inputs.
    First-generation child only until ancestry audit/claim design is approved.
    """
    require(type(checkpoint) is dict and type(checkpoint.get("schema")) is int
        and checkpoint["schema"]==1
        and checkpoint.get("kind")=="LOCAL_CHECKPOINT_CANDIDATE"
        and checkpoint.get("authority")=="NOT_ESTABLISHED"
        and all(k in checkpoint for k in ("profile_sha256","pairing_id","session_id","contract_sha256")),
        "RCV_MANIFEST_CHECKPOINT")
    p=parent_identity(checkpoint)
    require(exact(common,"schema committed common_prefix_sha256")
        and type(common["schema"]) is int and common["schema"]==1
        and integer(common["committed"],1,40)
        and integer(checkpoint.get("committed"),1,40)
        and common["committed"]==checkpoint["committed"]
        and wire._hex(common["common_prefix_sha256"],64)
        and common["common_prefix_sha256"]==checkpoint.get("common_prefix_sha256"),
        "RCV_MANIFEST_PREFIX")
    require(wire._hex(provider_lineage_sha256,64) and wire._hex(kernel_sha256,64)
        and (storage_binding_sha256 is None or wire._hex(storage_binding_sha256,64)),
        "RCV_MANIFEST_EVIDENCE")
    remaining=quota(budget,schema=schema)
    require(integer(checkpoint.get("saved_decisions"),0,10)
        and integer(checkpoint.get("original_mutation_limit"),1,40)
        and budget["mutations_used"]==common["committed"]
        and budget["mutations_limit"]==checkpoint["original_mutation_limit"]
        and budget["judgments_used"]>=checkpoint["saved_decisions"],
        "RCV_MANIFEST_CUMULATIVE")
    if schema==2:
        require(budget["judgments_used"]==checkpoint["saved_decisions"],
            "RCV_MANIFEST_RESERVATION_LINEAGE")
    result=dict(schema=schema,purpose="RCV01_FIXED_SYNTHETIC_CHECKPOINT",
        parent=p,parent_use_sha256=parent_use_id(p),
        checkpoint_sha256=digest("RCV01-LOCAL-CHECKPOINT-V1",checkpoint),
        common=dict(common),kernel_sha256=kernel_sha256,
        storage_binding_sha256=storage_binding_sha256,
        provider_lineage_sha256=provider_lineage_sha256,
        budget=dict(budget),remaining=remaining)
    return result

def child_authorization(evidence, child, *, consent_sha256, issued, expires,
                        allowances, now, consumed_parent_ids):
    """Pure comparison fixture only; no claims or authorization created.

    Registry snapshot is hypothetical trusted local state. A production
    durable atomic claim and independent authenticated evidence are required.
    """
    require(exact(evidence,"schema purpose parent parent_use_sha256 checkpoint_sha256 common kernel_sha256 storage_binding_sha256 provider_lineage_sha256 budget remaining")
        and type(evidence["schema"]) is int and evidence["schema"] in (1,2)
        and evidence["purpose"]=="RCV01_FIXED_SYNTHETIC_CHECKPOINT",
        "RCV_MANIFEST_EVIDENCE_SHAPE")
    p=identity(evidence["parent"]);c=identity(child)
    require(all(c[k]!=p[k] for k in ("pairing_id","session_id","contract_sha256")),
        "RCV_MANIFEST_FRESH_CHILD")
    require(evidence["parent_use_sha256"]==parent_use_id(p),"RCV_MANIFEST_PARENT_USE")
    require(type(consumed_parent_ids) is frozenset and all(wire._hex(x,64) for x in consumed_parent_ids),
        "RCV_MANIFEST_CLAIMS")
    require(evidence["parent_use_sha256"] not in consumed_parent_ids,
        "RCV_MANIFEST_PARENT_CONSUMED")
    schema=evidence["schema"]
    remain=quota(evidence["budget"],schema=schema)
    count_fields="mutations judgments tokens"+(" reservations" if schema==2 else "")
    require(exact(evidence["remaining"],count_fields)
        and all(type(evidence["remaining"][k]) is int and evidence["remaining"][k]==remain[k]
                for k in remain),"RCV_MANIFEST_REMAINING")
    common=evidence["common"]
    require(exact(common,"schema committed common_prefix_sha256")
        and type(common["schema"]) is int and common["schema"]==1
        and integer(common["committed"],1,40)
        and common["committed"]==evidence["budget"]["mutations_used"]
        and wire._hex(common["common_prefix_sha256"],64)
        and all(wire._hex(evidence[k],64) for k in
                ("checkpoint_sha256","kernel_sha256","provider_lineage_sha256"))
        and (evidence["storage_binding_sha256"] is None or wire._hex(evidence["storage_binding_sha256"],64)),
        "RCV_MANIFEST_EVIDENCE_VALUES")
    require(wire._hex(consent_sha256,64)
        and integer(now,1,2**63-1)
        and integer(issued,evidence["budget"]["issued"],now)
        and integer(expires,now+1,evidence["budget"]["expires"]),
        "RCV_MANIFEST_EXPIRED_OR_CONSENT")
    # Conservative initial scope: no new dispatch if any quota is exhausted.
    # Closure-only operations are separately authorized; not covered here.
    require(exact(allowances,count_fields)
        and all(integer(allowances[k],1,remain[k]) for k in remain),
        "RCV_MANIFEST_EXHAUSTED_OR_EXPANDED")
    if schema==2:
        require(allowances["reservations"]<=allowances["judgments"],
            "RCV_MANIFEST_RESERVATION_ALLOWANCE")
    return dict(schema=schema,purpose="RCV01_CHILD_AUTHORIZATION_CANDIDATE",
        parent_use_sha256=evidence["parent_use_sha256"],
        checkpoint_evidence_sha256=digest("RCV01-CHECKPOINT-EVIDENCE-V%d"%schema,evidence),
        child=c,consent_sha256=consent_sha256,issued=issued,expires=expires,
        allowances=dict(allowances),authority="NOT_ESTABLISHED")

def fixture_claim_record(rows, evidence, child, **kwargs):
    """Pure offline HOLD record matching Hub fixture, not durable authority.

    Caller owns transaction and storage. Never releases a consumed parent.
    No production registry, no effect/import, no consent granted here.
    """
    require(type(rows) is dict and len(rows)<=40,"RCV_FIXTURE_CLAIMS")
    for key,row in rows.items():
        require(wire._hex(key,64) and exact(row,"schema state parent_use_sha256 child_candidate_sha256 record_sha256")
            and type(row["schema"]) is int and row["schema"]==1
            and row["state"]=="HOLD_REVIEW" and row["parent_use_sha256"]==key
            and wire._hex(row["child_candidate_sha256"],64)
            and row["record_sha256"]==digest("RCV01-FIXTURE-CLAIM-V1",
                {k:v for k,v in row.items() if k!="record_sha256"}),"RCV_FIXTURE_CLAIMS")
    candidate=child_authorization(evidence,child,consumed_parent_ids=frozenset(rows),**kwargs)
    row=dict(schema=1,state="HOLD_REVIEW",parent_use_sha256=candidate["parent_use_sha256"],
        child_candidate_sha256=digest("RCV01-CHILD-AUTHORIZATION-V%d"%candidate["schema"],candidate))
    row["record_sha256"]=digest("RCV01-FIXTURE-CLAIM-V1",row)
    return row

def _fixture_proof_body(evidence,candidate,*,role,challenge,now,consumed_parent_ids):
    require(role in ("HUB","LAB") and wire._hex(challenge,32)
        and challenge!="0"*32,"RCV_PROOF_CHALLENGE")
    require(type(evidence) is dict and evidence.get("schema")==2
        and type(candidate) is dict and candidate.get("schema")==2,
        "RCV_PROOF_SCHEMA")
    require(exact(candidate,"schema purpose parent_use_sha256 checkpoint_evidence_sha256 child consent_sha256 issued expires allowances authority"),
        "RCV_PROOF_CANDIDATE")
    expected=child_authorization(evidence,candidate["child"],
        consent_sha256=candidate["consent_sha256"],issued=candidate["issued"],
        expires=candidate["expires"],allowances=candidate["allowances"],
        now=now,consumed_parent_ids=consumed_parent_ids)
    require(wire.canonical(expected)==wire.canonical(candidate),"RCV_PROOF_CANDIDATE")
    return dict(schema=1,purpose="RCV01_FRESH_CHILD_PROOF_FIXTURE",
        role=role,challenge=challenge,child=expected["child"],
        parent_use_sha256=expected["parent_use_sha256"],
        evidence_sha256=expected["checkpoint_evidence_sha256"],
        candidate_sha256=digest("RCV01-CHILD-AUTHORIZATION-V2",expected))

def fixture_child_proof(evidence,candidate,*,key,role,challenge,now,consumed_parent_ids):
    """Offline role-bound canonical HMAC proof; NOT a new wire or grant.

    Existing wire canonical serializer and HMAC-SHA256 construction reused.
    Fresh protected key, independently verified evidence, challenge lifecycle
    and durable claim remain external prerequisites.
    """
    require(type(key) is bytes and len(key)==32,"RCV_PROOF_KEY")
    body=_fixture_proof_body(evidence,candidate,role=role,challenge=challenge,
        now=now,consumed_parent_ids=consumed_parent_ids)
    domain=("RCV01-FRESH-CHILD-PROOF-"+role+"-V1").encode("ascii")
    return dict(body=body,mac=hmac.new(key,domain+b"\x00"+wire.canonical(body),
        hashlib.sha256).hexdigest())

def verify_fixture_child_proof(proof,evidence,candidate,*,key,role,challenge,now,consumed_parent_ids):
    """Constant-time tag verification against independently reproduced bytes.

    Does not consume a challenge, acquire a claim, install authority or
    establish that the caller's key belongs to a protected fresh pairing.
    """
    expected=fixture_child_proof(evidence,candidate,key=key,role=role,
        challenge=challenge,now=now,consumed_parent_ids=consumed_parent_ids)
    require(exact(proof,"body mac") and wire._hex(proof["mac"],64)
        and wire.canonical(proof["body"])==wire.canonical(expected["body"])
        and hmac.compare_digest(proof["mac"],expected["mac"]),"RCV_PROOF_MISMATCH")
    return dict(state="PROOF_MATCH_FIXTURE_ONLY",authority="NOT_ESTABLISHED",
        automatic_retry=False)

def _validate_challenges(rows):
    require(type(rows) is dict and len(rows)<=40,"RCV_CHALLENGE_REGISTRY")
    for parent,row in rows.items():
        require(wire._hex(parent,64)
            and exact(row,"schema parent_use_sha256 candidate_sha256 hub_challenge lab_challenge issued expires state record_sha256")
            and type(row["schema"]) is int and row["schema"]==1
            and row["parent_use_sha256"]==parent
            and wire._hex(row["candidate_sha256"],64)
            and all(wire._hex(row[k],32) and row[k]!="0"*32 for k in ("hub_challenge","lab_challenge"))
            and row["hub_challenge"]!=row["lab_challenge"]
            and integer(row["issued"],1,2**63-1)
            and integer(row["expires"],row["issued"]+1,min(row["issued"]+60,2**63-1))
            and row["state"] in ("ISSUED","CONSUMED")
            and row["record_sha256"]==digest("RCV01-FIXTURE-CHALLENGE-V1",
                {k:v for k,v in row.items() if k!="record_sha256"}),
            "RCV_CHALLENGE_REGISTRY")

def fixture_challenge_record(rows,claims,evidence,candidate,*,hub_challenge,lab_challenge,now):
    """Pure matching challenge row; caller supplies fresh random nonces.
    Caller owns transaction and storage; this function cannot grant work.
    """
    _validate_challenges(rows)
    require(type(claims) is dict,"RCV_FIXTURE_CLAIMS")
    body=_fixture_proof_body(evidence,candidate,role="HUB",challenge=hub_challenge,
        now=now,consumed_parent_ids=frozenset(claims))
    parent=body["parent_use_sha256"]
    require(parent not in rows and len(rows)<40,"RCV_CHALLENGE_ALREADY_ISSUED")
    require(wire._hex(lab_challenge,32) and lab_challenge!="0"*32
        and hub_challenge!=lab_challenge,"RCV_PROOF_CHALLENGE")
    row=dict(schema=1,parent_use_sha256=parent,candidate_sha256=body["candidate_sha256"],
        hub_challenge=hub_challenge,lab_challenge=lab_challenge,issued=now,
        expires=min(candidate["expires"],now+60),state="ISSUED")
    row["record_sha256"]=digest("RCV01-FIXTURE-CHALLENGE-V1",row)
    return row

def fixture_verify_hold_records(rows,claims,evidence,candidate,*,key,hub_proof,lab_proof,now):
    """Pure pair of records to commit together, never actual authority.

    The transaction owner MUST read and write both tables under one
    exclusive durable transaction. No release/reissue or retry.
    """
    _validate_challenges(rows)
    require(type(claims) is dict,"RCV_FIXTURE_CLAIMS")
    require(type(evidence) is dict,"RCV_PROOF_SCHEMA")
    parent=evidence.get("parent_use_sha256")
    require(wire._hex(parent,64) and parent in rows,"RCV_CHALLENGE_MISSING")
    row=dict(rows[parent])
    require(row["state"]=="ISSUED" and integer(now,row["issued"],row["expires"]-1),
        "RCV_CHALLENGE_UNAVAILABLE")
    require(row["candidate_sha256"]==digest("RCV01-CHILD-AUTHORIZATION-V2",candidate),
        "RCV_CHALLENGE_CANDIDATE")
    for role,proof,k in (("HUB",hub_proof,"hub_challenge"),("LAB",lab_proof,"lab_challenge")):
        verify_fixture_child_proof(proof,evidence,candidate,key=key,role=role,
            challenge=row[k],now=now,consumed_parent_ids=frozenset(claims))
    hold=fixture_claim_record(claims,evidence,candidate["child"],
        consent_sha256=candidate["consent_sha256"],issued=candidate["issued"],
        expires=candidate["expires"],allowances=candidate["allowances"],now=now)
    row["state"]="CONSUMED"
    row["record_sha256"]=digest("RCV01-FIXTURE-CHALLENGE-V1",
        {k:v for k,v in row.items() if k!="record_sha256"})
    return row,hold
