"""Explicit HLT v2 capacity policy for the existing stage validators.

Only a trusted host chooses the frozen policy; model payloads cannot select
it. Semantic checks, fixed research scope, budgets and hashes remain in the
shared existing functions. Legacy callers omit the optional capacity argument.
Not included in the released desktop bundle yet.
"""
from functools import partial
import runner_hlt_v2_wire as wire

class _Capacity:
    raw_limit=wire.LIMIT

    @staticmethod
    def check_payload(value):
        if type(value) is not dict:
            raise ValueError("MALFORMED:PAYLOAD")
        if len(wire.canonical(value))>wire.PAYLOAD_LIMIT:
            raise ValueError("CAPACITY:PAYLOAD")

POLICY=_Capacity()
POLICY_FUNCTIONS=("plan_validate","plan_review","critique_evaluate","revision_evaluate",
                  "reassess_evaluate","pilot_analysis_evaluate","critique_record",
                  "revision_record","reassess_record")

def bind_runtime(runtime):
    bound=dict(runtime)
    for name in POLICY_FUNCTIONS:
        bound[name]=partial(runtime[name],capacity=POLICY)
    return bound
