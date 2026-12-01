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
