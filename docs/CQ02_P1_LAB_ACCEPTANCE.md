# CQ2 P1 — Lab design agreement and finite implementation gates
2026-12-01 JST. Design agreement only; not an activated contract or release authorization.

## Basis
Hub PR40 db2d4b44948c1d28704edbeae233b656f067de6f P1 reviewed. Lab PR94 4b2b7ae0 CI46449411163 both OS PASS: JP600 and supplementary1000 chained fixture 18 commits each, maximum signed envelope 22017/47546 bytes. Forced 8192-byte negative control: one prior commit, then preclaim refusal without DB/file change or computation. Legacy pending-claim replay blocked. Lab 2287730e CI46449918238 Linux PASS: preview computations 0, fixed expected reads 2, primary computation 1 in each successful case; Windows not yet confirmed when drafted. Fixed expected result substitution is an artificial oracle, not a general research prediction.

## Lab decision
Agree P1 design direction and candidate budgets: decision payload 32768 canonical UTF-8 bytes, signed request/response/receipt separately 65536 bytes, new-profile local record 65536 bytes. No fixed per-field character target; preserve content, typed schema and evidence, existing cycle/time/decision/authority ceilings. No automatic truncation, fallback, retry or expansion of permissions. These are candidate engineering resource limits, not proof of worst-case coverage.
Hub owns prompt projection, provider-specific reservation and actual request/accounting limits. Lab owns receiver, pure preclaim plan, result and journal. Unsupported provider hard-bound capability must block strict capped execution, not become a silent estimate. No requirement to expand research scope or use another provider.

## Required freeze before production implementation
Hub coordinates one machine-readable profile, exact version and canonical profile digest; both sides review exact bytes and freeze identical vectors. Freeze strict UTF-8, no BOM or invalid surrogate, no Unicode normalization, no duplicate keys, nonfinite rejection, compact sorted-key serialization, canonical roundtrip, exact types including bool vs int. Restrict numeric domain to explicitly supported schema fields; no claim of general cross-language float canonicalization. Define key ordering and string escaping with independent vectors. Version/domain-separate new envelope MAC and contract binding; bind profile digest to authenticated session and durable journal. Keep legacy v1 serialization, MAC, context/receipt digests and readers unchanged. Any changed internal digest needs its own explicit version and acceptance vector; do not silently reinterpret old records. No automatic migration or downgrade. Authenticate and durably read back same contract on both sides, with freshness/replay proof; authority remains separate and current. Stop and authorized receipt metadata survive unsupported/mixed profile.

## No-computation preclaim: Lab implementation requirement
1. Authenticate, verify freshness/identity and current independent grant. Distinguish security replay metadata from scientific mutation. Under the relevant mutation/transition synchronization, read immutable input state and revalidate; reject mismatched or unknown profile.
2. Use a pure plan over known state, decision and saved typed data. Return validated effect intent and exact serialized artifacts or conservative schema-based maximums, without writes, new AI calls, scientific calculations, or copying live private data. Check payload, local record, signed reply and later signed receipt independently. For future context dependent on unknown result, require a bounded typed result schema and a conservative serialization bound, or refuse preclaim with layer-specific reason. Fixed fixture expected values are test oracles only. No claim of arbitrary unknown result predictability.
3. Revalidate snapshot identity and authorization at commit boundary; if stale, refuse before scientific claim. Avoid lock inversion with existing kernel-owned execution lock; make the plan/commit API explicit rather than recursively acquiring it. Consume the existing journal claim once, then execute only the planned transition once. If bound or integrity fails after claim, retain evidence and pending state, no repeat; metadata and stop remain available. No speculative execution. Do not claim that the prior shadow-copy experiment is this implementation.
4. Legacy routes remain unchanged; any new record/profile activation requires separate joint acceptance and user authorization where existing grant rules require it.

## Finite acceptance sequence
G0: frozen shared profile + digest/vector agreement, explicit schema/limits and ownership. No product changes until this gate.
G1: independent candidate codec/profile verification using existing N1 vectors where applicable, Unicode/escaping/numeric-type negative vectors, old record/readback and mixed-profile rejection.
G2: Lab pure plan/commit, real SQLite binding, exact boundary checks 32767/32768/32769 payload and 65535/65536/65537 envelope in actual stage shapes; distinguish payload, stored record, reply and receipt. Existing accepted JP/supplementary chained fixtures reused once. Reject before mutation/compute; stale state, revoked authority and unknown result bound; postclaim uncertainty preserves pending and blocks replay. No duplicate full 200-case matrix.
G3: Hub prompt projection + durable reservation, supported/unsupported capability proof; exact usage settlement once, uncertainty/missing usage fail closed, no inferred token bounds.
G4: one jointly owned end-to-end artificial integration gate: authenticated negotiation, durable pin/reopen on both sides, same fixed profile/digest, bounded chain, existing consent and stop semantics, actual RPC/journal, old compatibility and regression CI. Separate release/live trial only after explicit acceptance. No market/2026/PR47/lease/cutover/real AI/new grant/schedule/privately held data disclosure here.

Do not open further exploratory matrices absent a concrete acceptance failure. Fix actual gaps, then advance to next gate. Request Hub to publish frozen G0 schema/vector candidate for Lab review; no user transcription.


## Lab candidate acceptance freeze — 2026-12-01 JST

Decision: **PASS for Lab packaged-source artificial acceptance; NOT a release or live acceptance.** Freeze the implementation at product source bf20b5584a9be90604d3a72a57c2c0a71b90f429, test head 0979403c5d5cfc14937494766d3b69150d9a38c2, draft version 0.8.62. The official update channel remains unchanged.

| Gate | Evidence | Decision |
|---|---|---|
| G0/G1 frozen profile and independent codec | CI 46451422998 / 46568304040; profile 3867576122e5775d84b4084f80399326696ca36e25f59a8250ca1111d285a22a | PASS |
| G2 pure projection and committed SQLite | CI 46581087825 / 46592798594; 18 steps, 2 cycles, 1 actual artificial computation, 0 preview computations | PASS |
| G4 bilateral contract and host | CI 46629906193 / 46632701530; independent negotiation, actual loopback, durable binding and drain | PASS |
| Product bundle and desktop consent | CI 46643443192 / 46644628152 / 46645653006; explicit setup, separate execution approval, original consent restore, local persistent stop | PASS |
| Storage, evidence, GUI routing and recovery | CI 46646574719 / 46647751516 / 46648174404 / 46648713692; separate storage opt-in, exact committed terminal, baseline preservation, no duplicate computation or DB write, manual evidence deferral | PASS |
| Final Lab packaged-source integration | CI 46649509969; Windows and Linux 148/148 unittest each, independent vectors, raw committed manifest hash and embedded-module identity, actual loopback and full artificial cycle/storage/reopen chain | PASS |
| G3 strict real-provider capacity | Hub a6a3e27f: exact full input and enforceable output bound not established for installed routes | BLOCKED |
| Full installed Windows GUI launch, joint production consent/real AI acceptance | Not executed | NOT_RUN |
| Official release/activation | Not authorized or executed | NOT_RUN |

Final candidate manifest binds START_GUI.pyw SHA256 1644140ba5b6b98e08ca3593b735afb6813b78671e1d31e3dd4ae6248bc92dde. Final test pins Hub 3b8a6cadd73e5d0ed0550ff6accf93c4a1c514ff; Windows checkout CRLF discrepancy fixed by reusing raw Git blob verifier and parsing the very same verified bytes (no product modification). Linux and Windows both printed CQ02_INSTALLED_LAB PASS. This is embedded product-source acceptance, not a launched Tk GUI, an actual installed user PC, production provider proof, or a scientific evaluation.

Hub independent joint consent-bound artificial integration CI46648934442 both OS PASS: 18 ticks, 2 cycles, 8 decisions and settled reservations, 200 fixture tokens, 14 typed comparisons, 7 facts, 1 computation, 12 control + 43 data HTTP, 39 long fields. Packaging CI46648997508 both OS PASS. Hub report a6a3e27f explicitly leaves installed execution host wiring and strict provider policy unresolved. The fixture budget is not evidence of actual provider capacity.

### Next finite gate
- Reuse accepted components; no new exploratory transport/codec matrices or arbitrary progress increments.
- Hub owns installed execution eligibility, provider-specific proof, and any explicit owner decision to change budget semantics. Keep strict fail-closed mode; a repeated development continuation instruction is not authorization to replace hard bounds with estimated/post-measured usage.
- Joint installed smoke/acceptance may use isolated artificial data, no fresh actual grant or provider call. Verify exact candidate identities, owner approval boundary, unchanged official channel, stop/update/restore, and persisted evidence. Do not conflate this with actual user-PC acceptance.
- Formal release only after the applicable joint gates and explicit authorization. Preserve old v1, existing private DB/assets, scientific/holdout locks, PR47/lease/cutover restrictions and UX-01. No market, 2026, real AI, new real grants, public private evidence, schedules, or user DB writes.

Reference: https://github.com/mibesamiti-png/Chappy-Trading-Lab/actions/runs/46649509969 ; https://github.com/mibesamiti-png/Chappy-Hub/actions/runs/46648934442 ; https://github.com/mibesamiti-png/Chappy-Hub/actions/runs/46648997508 .


### Windows installed GUI smoke — PASS (2026-12-01 JST)
CI46650502786 at ee073fc8db9c637a3eb23c5fa3d9d1ea1b9c9e51: Windows and Linux 148/148 each, packaged-source integration PASS, plus Windows actual Tk two-launch smoke PASS. Six exact manifest-bound distribution files, real DataDesktop widget and modal-response path, actual Windows DPAPI fixture setup, close/reopen with no saved credential, read-only evidence dialog, immutable setup files, no socket calls, no execution consent/session/journal. Product source and manifest unchanged from bf20b558. This supersedes the earlier NOT_RUN entry for isolated actual GUI launch only. It does not establish user-PC installation, active live provider, actual grant or scientific evaluation.

Lab candidate implementation and isolated installed GUI acceptance are complete for the fixed synthetic scope. Do not keep opening equivalent acceptance tests. Remaining joint blockers are Hub installed execution/strict-provider eligibility, joint authorized acceptance and official release. Hub 0b9faa25b5a1e9e3e2c4be9687997decc4802fdf packaging46650955204 failed Ubuntu bundle consistency (Windows cancelled); Hub owns correcting its bundle, not a Lab regression. No changes to official update channel, actual user DB, market/2026 or execution locks. No actual user operation requested.

Evidence: https://github.com/mibesamiti-png/Chappy-Trading-Lab/actions/runs/46650502786 .


### Joint closure status — 2026-12-01 JST
Hub evidence 4e8bd61a540722ae0fb91a7ec511284f1f4c8596 records corrected package CI46651017556 both OS SUCCESS and consent-bound peer stop CI46650924254 both OS SUCCESS. Bound artificial worker exit persists local revoke/latch and exactly one authenticated stop request, Lab durable revocation/latch and verified confirmation. Unknown stop is not represented as confirmed; inactive process restart/lost reply not claimed as independently tested. This supersedes the earlier Hub bundle failure. Lab accepted source bf20b558 and isolated Windows GUI CI46650502786 remain unchanged. No additional Lab implementation is required by these results.

Remaining material decision is Hub's installed provider budget semantics, not text quality or Lab transport. Current strict pre-send total-token guarantee remains fail-closed; neither route has established exact full input accounting plus enforceable output bound for its installed transport. An alternative measured-usage ceiling (settle actual usage, stop before next call, possible final in-flight overshoot, unknown usage blocks) would be a different safety contract, requiring explicit owner approval and updated finite acceptance; not authorized by a generic continue request. Do not shorten decision text, guess a reserve, silently downgrade, or add repeated artificial matrices as substitute for that decision. Keep official channel and all real research/authority locks unchanged. Joint installed real-provider acceptance and release remain blocked, not completed. No user action required for the Lab candidate itself.

References: https://github.com/mibesamiti-png/Chappy-Hub/actions/runs/46650924254 ; https://github.com/mibesamiti-png/Chappy-Hub/actions/runs/46651017556 .
