# D5 finite local synthetic cycle session

`runner_synthetic_cycles` connects the existing proposal, critique, single
revision/reassessment, fixed-fixture computation and result interpretation
validators. It runs at most two artificial cycles under one saved finite
local session (at most 30 minutes), with immutable stage responses and terminal
status. Each controller response is bound to cycle, stage and request hash.
A tick without a decision returns the same request and never invokes an AI.
No AI API or network transport is introduced.

The second plan must match the preceding evaluation's proposed question,
method, evidence, stop condition and reduced-or-equal budget. An unresolved
reassessment stops rather than requesting a second revision. A stop decision
also stops the session. The same existing four/six-minute session-boundary
fixture is measured once and reused in both cycles; this checks the control
flow, not two independent scientific experiments. The original proposal's
scientific evaluation remains NOT_PERFORMED, original validators' dispatch
locks stay unchanged, and reviewer independence remains UNVERIFIED.

There is no automatic session grant. `create_session` is a trusted local host
interface requiring explicit scoped authorization; it cannot reset an existing
session. This session permission is separate from the consumed twelve-job
legacy grant and the optional 24-job continuation, neither of which authorizes
new scientific/data/AI access or D5 remote plan publication.

v0.8.48 bundles the module in the same signed six-file update. The kernel can
be used by a trusted local controller with existing project permissions. No
live Hub or desktop model-controller wiring is claimed. Existing PR47 cannot
carry these new messages under its consumed permission; no such post is made.

## Measured acceptance and remaining gate

Four targeted scenarios use the real existing validators and fixed computation
with invented controller decisions and local temporary artifacts. They verify:
two cycles, one revision, reassessment, validated second plan, saved evaluation
and terminal stop; one shared calculation across both cycles and restored state;
failed review stopping before computation; wrong response, revoked/expired
authority and interrupted computation claim refusing automatic replay.
No owner action occurs between stages in the simulated authorized session.

This is local simulated two-cycle integration. It does not establish two
independent AI scientific reviews, new market results, original Work identity,
PC restart acceptance or final D5 completion. Remaining: authorized real
ChatGPT/Hub-to-host local control binding, actual finite-session acceptance
and review provenance. Keep D3/D6/data/AI/privacy gates intact.

The existing listener button also shows expired/revoked/ungranted scope and
the research lock without adding a new GUI row or normal operation.
