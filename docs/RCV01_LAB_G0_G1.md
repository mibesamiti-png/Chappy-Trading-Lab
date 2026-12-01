# RCV-01 Lab G0/G1 candidate — frozen baseline v0.8.63
Lab #99 / Hub #45. Baseline 322d1ed64bc23aa10a17b6115b48250bf1c9d6bb signed; Hub Rev37 4bd67c6c. No new wire, installed code, authority or release.

## Source-backed boundary matrix
| Fault boundary | Released mechanism | Candidate rule |
|---|---|---|
| Response lost after commit | authenticated status / receipt + exact request digest | active same consent: bounded read-only reconciliation; never blindly repeat mutation |
| Claim exists without receipt | durable journal pending flag | HOLD_REVIEW, even if files appear saved; no duplicate compute |
| Fixed fixture claim without result | kernel exclusive claim | HOLD_REVIEW, no recomputation |
| Session revoked / expired | session REVOKED, independent time and pin gates | never renew automatically; historical receipt metadata only after revocation |
| Remote stop | journal stop + DesktopBinding.revoke, then poll drain; no SETUP_STOP guaranteed | detect missing latch; propose append-only closure finalization after verified binding/drain; no implementation until Hub agreement |
| New child | previous_closed + append-only roots | requires new independent explicit consent and verified lineage; no old credential/session/journal copying |
| Provider delivery or usage uncertain | Hub owns provider ledger | no Lab inference or automatic retry, HOLD_REVIEW |
| Private result store | original base research_store.sqlite binding | do not relocate, mutate or expose during this stage |

## Isolated local candidate
Reuse existing read-only SQLite inspection, RecordIO allowlist, pure planner and fixed expected result. Reconstruct committed logical effects in memory, verify per-seq snapshot/receipt/expected digest and exact saved bytes; reject orphan records and pending mutation. Never call actual pilot_compare; no filesystem or DB writes. Diagnostic digest is local only. Original request body/timestamp is not retained by Lab; replay uses synthetic envelope for logical validation only. It does not prove original request identity, provider delivery/usage, peer state or authority. Caller must independently verify protected pairing, pin and consent, hold common lock and drain/exclude all writers before observation. No network or GUI integration.

## Proposal pending Hub agreement
Versioned child manifest (not yet implemented): parent immutable identity/profile/contract/session digest, committed prefix digest and receipt references, allowed record hashes, stage/result and fixed claim proof, shared DB binding, dual verification of original request and provider ledger, cumulative finite remaining quota and fresh child consent. No terminal continuation, unresolved effects, pending mutation or mismatched compatibility. Do not allow arbitrary paths or raw model text in published records. Existing protocol is unchanged. Confirm schema and fault matrix with Hub before any production integration.

## Joint decision and G2 candidate
Hub #45 comment 7319964348 agrees append-only closure only after proved matching stop/revoke, no pending, drained listener and common lock. Lab G2 cd9c1757 CI46707726193 passed both OS. Added isolated closure-only function reusing current DesktopBinding, read-only evidence verification, pin and control checks, prefix audit, storage binding and existing previous_closed readback. It appends only SETUP_STOP, requires explicit closure approval, and allocates no trial or consent. Independent Hub client fixture now exercises actual remote stop, refusal before drain / without approval / busy lock, append-only byte preservation and idempotence. CI pending; not installed. Joint child manifest schema and any wire/import remain unapproved.

## Proposed common prefix digest v1 (Hub review requested)
After local independent full committed-prefix validation, both peers construct exact object:
{"schema":1,"profile_sha256":<existing v2 profile>,"pairing_id":<32 lowercase hex>,"session_id":<32 lowercase hex>,"contract_sha256":<64 lowercase hex>,"entries":[{"seq":1,"request_sha256":<64 lowercase hex>,"result_sha256":<64 lowercase hex>},...]}.
Entries ordered ascending contiguous 1..N, N=0..40, all receipts committed. No pending/truncation inference. Canonical encoding is existing v2 UTF-8 canonical JSON (sorted keys, compact separators, no ASCII escaping). Digest = SHA256(ASCII "RCV01-COMMITTED-PREFIX-V1" + NUL byte + canonical object), lowercase hex. Compare exact identity, count and digest, not merely one common shorter prefix; no request text, keys, paths or provider output exchanged. Lab-only snapshot digest remains separate since Hub lacks snapshot rows. This is proposed local proof serialization, not a new endpoint, signed manifest or authority. Hub separately verifies provider reservations, decision and accounting lineage. Neither side may authorize import from a matching digest alone.

## G3 proposal: immutable parent candidate (not a continuation grant)
Both OS joint CI 46709886319 at Hub b5a10038 / Lab 567e457b: independent full 18-row common digest MATCH. Lab exact CI 46709339053 / 46709339114 all four jobs passed. Hub agreed digest in #45 comment 7320265046.

Local optional audit descriptor (describe=True, no writes): requires revoked nonterminal verified parent, 1..ceiling-1 committed ticks, no pending; derive next logical step with existing pure planner without running computation. Record hashes include only permitted decision records and original fixed claim/result; no parent session/REVOKED/terminal copied. Fixed proof includes exact compute receipt seq/request/result digest and raw record SHA256. Next step is NEED_DECISION with cycle/stage/context_sha256, FIXED_COMPUTATION if genuinely not yet completed, or TERMINAL_FINALIZATION for existing decisions requiring only terminal write. Saved analysis count is not a claim of completed scientific cycles. All verification/approval gates remain REQUIRED; this local descriptor alone does not prove closure/pin/DB/peer/budget.

Proposed child manifest for joint review (not implemented):
- schema=1, purpose=RCV01_FIXED_SYNTHETIC_CONTINUATION, parent descriptor digest + parent exact profile/pairing/session/contract, common prefix count/digest, local snapshot/record hashes, queue digest, logical next step, fixed receipt proof; parent protected identity and previous_closed independently checked under common lock/drain.
- child fresh pairing/session/contract (all distinct), kernel compatibility via verified exact source/allowlisted build identity; preserve queue semantic digest, original fixed scope, max two logical cycles/one revision; no parent credentials, session/grant/revocation/journal copied.
- Hub verified provider lineage digest (ordered reservations/validated decision references and settled accounting); unknown liability or unresolved dispatch/response -> HOLD_REVIEW. Include original budget policy and cumulative consumed ticks/AI judgments/known usage, remaining bounded allowances, explicit new finite consent identity/expiry; time does not silently reset. Shared DB original binding independently verified read-only when opted in; no DB relocation.
- Compare canonical manifest on both peers before any import, explicitly authenticate fresh child binding; proposed domain RCV01-CHILD-CHECKPOINT-V1 + NUL + existing canonical JSON; exact final keys/budget schema/signing still subject to joint approval. No new wire, import, runtime integration or publication until agreed.
- Critical implementation dependency: child journal starts at seq 1 while logical history is inherited. Future audit must start from immutable imported baseline, not replay from empty state or copy old journal. Enforce cumulative parent+child quota independently, reject second use of parent continuation identity, preserve prior artifacts. No assumption that local prefix equality alone proves provider identity/accounting.
