# AI research plan proposal intake v0.8.31

A distinct one-request mailbox on PR #47, bound to the live normalized
revision 2 queue, requests at most one proposal or a no-proposal stop.
The runner publishes only a fixed public-safe request, never local
research results. AI answers via fixed JSON with a question, novelty,
method, expected evidence, stop rule, references and finite budget.
Kinds: synthesis, synthetic_method, descriptive_research, no_proposal.
Budget defaults chosen for this draft contract: <=30 minutes and <=3
comparisons. Descriptive proposal scope is pre2026 only; other kinds
require no market data. Existing tasks may be references, not targets.
The schema validates categories, sizes, request identity and budget;
it does NOT establish substantive novelty, feasibility, scientific
value, privacy of arbitrary AI prose, or correctness of claims.
AI is instructed to publish only safe material; local UI displays
untrusted plain text and never executes it or republishes it.
One immutable proposal, manual send/receive, owner-approved transport.
NO_PROPOSAL_STOP or OWNER_SCOPE_AND_NOVELTY_REVIEW are terminal
draft outcomes. Not a queue addition or research approval. CTL-001
remains blocked; completed revisions are not rerun; predictive
branch remains no-go; holdout stays locked. No automatic AI
invocation, research execution, scheduling, lease/queue mutation.
Mock transport tests; real UI/mailbox acceptance pending.
