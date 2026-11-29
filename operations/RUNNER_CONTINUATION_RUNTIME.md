# D4 trusted Runner continuation adapter

The repository adapter `runner_continuation_runtime.runner_tick` binds the
existing finite-window service to the existing Runner functions, fixed PR47
transport, saved consent, authentication check and the host's exclusive
execution lock. Each tick reloads the same immutable grant and receipts.
It creates no grant and performs no installation, consent dialog, timer,
registry discovery or market access. Missing, expired or revoked consent
stops before transport. Authorization is checked again before every request;
only queue/lease reads and V2 READY/RESULT on PR47 are permitted. A Runner
cannot post controller COMMAND messages through this adapter.

The host supplies the actual existing runtime, authenticated `dual_api`,
cancel event, clock, current scoped authorization validator and common
execution lock. Those bindings are trusted host code, never model arguments.
Exceptions must reach the host's existing latched stop handler. This adapter
does not replace the scientific shared CAS + common RunGuard or qualify D3.

UX-01: no routine user operation is required by a tick or restoration. A
future authorized continuation reuses its saved grant across all batches;
the consumed legacy grant is never reset. Development fixtures are simulated
consent and transport, not actual owner approval or PC acceptance.

## Acceptance and remaining boundary

Five targeted tests cover restored state and finite completion with the real
V2 service, immutable legacy receipts, no network without valid authority,
wrong mailbox/grant rejection, authorization loss during a read, endpoint
restriction, and release of the execution lock on error. The continuation
fixture computes only invented data in temporary directories.

v0.8.47 packages these reviewed modules inside START_GUI.pyw, keeping the
existing fixed six-file manifest and signed automatic updater. The build
script and CI verify exact source equality, with no runtime installation.
DataDesktop restores the separate saved continuation grant, uses its saved
DPAPI-token flow, holds its execution lock while busy/parquet flags block
other operations and updates, and persists continuation revocation through
the existing stop button. An explicit additional-budget choice can create a
single 24-job/24-hour grant only after all legacy receipts reconcile. It is
never created on startup or by a remote command, and consumed/revoked grants
cannot be recreated. This development does not grant that additional scope.

Results are also bound immutably by grant, session, sequence and command hash
in private_runner_results.local. The local reader requires the exact binding
and verifies the object digest. No result object or private reference is sent
to GitHub or an external AI by this path. Scientific result handling still
requires D3 and separate scientific/data/AI permissions; this is an initial
local result route, not an approved market-data executor.

Actual desktop methods, state restoration, cancellation, auth loss and update
exclusion are tested with simulated GUI/authentication/transport. Full real-PC
restart/update and extra-scope acceptance are still unverified. D4 remains partial;
D1 restart/update acceptance, D3 original Work identity, private result path,
D5 two-cycle integration and Hub acceptance remain open. PR47 receives no new
commands from this work; its original 12/12 execution grant remains exhausted.
