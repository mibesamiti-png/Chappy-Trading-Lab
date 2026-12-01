# Issue 97 — v2 fresh trial recovery, candidate v0.8.63

Status: candidate only; no new publication or installed acceptance.

## Exact reviewed implementation
Baseline signed v0.8.62: 0a71037a1b62ca5760c4d95e54888f92f6cf8b12.
Implementation tested at fa04e3c7295d8534a25414a15e878ed31ff5d08f.
Runner CI 46697804438: Windows and Linux each 324 registration + 45 migration + 6 Parquet + 11 selection + 9 real Tk layout/desktop tests = 395 passed; bundle and raw manifest hash checks passed.
Independent peer CI 46697804461: both OS success, G4 eight tests; V2_FRESH_INDEPENDENT_HUB PASS (fresh contract, separate grant, stale peer refused, old evidence preserved). Windows exact-distribution Tk/DPAPI smoke passed.
Prior CI 46697213028 failed one stale fixture; corrected by 9d6824a7; no product constraint weakened.

## Local flow
1. With canceled v2 and valid saved local authentication, explicitly choose new connection trial.
2. Previous roots must be independently verified closed, listener drained, common lock obtained. New root hlt_v2_trials/trial-01 etc. Pairing file name/format/profile unchanged.
3. Copy encrypted pairing-file path through existing button; choose it once in Hub. Never delete/rename old roots or reuse previous keys.
4. New authenticated contract is setup only. Separate finite execution approval on Lab and separate Hub AI authorization remain mandatory.
5. Historical evidence remains root-specific; shared research_store.sqlite stays at original base.

## Limits and gates
Partial setup/control/execution, pending mutation, corrupt/gapped index remain review-only. No implicit grant, old protocol fallback, research access, market/2026, real trade, new AI egress, or scheduler.
Lab G2 automated accepted at reviewed SHA above; actual user PC not accepted. Joint Hub current-UX G3 two-cycle mocked-provider run remains Hub-owned (PR43), reuse the existing fixed-peer evidence; this new test reached first artificial decision only. Candidate bumps only app_version and matching manifest relative to reviewed implementation; exact-head CI required again. G4 coordinated publication requires separate owner authorization and verified signed official tip. No automatic promotion.
