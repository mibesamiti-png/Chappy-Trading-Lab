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

This is repository-side Runner integration. The current signed desktop has
a fixed six-file release manifest; this new module is not in that package.
Do not advertise v0.8.46 as containing this adapter, enable a live additional
window, or ask the user to install it manually. Next: reviewed packaging into
the existing signed update path and connection to the real host lock and
saved-consent validator, followed by CI and bounded real-PC acceptance once
the necessary additional scope is explicitly authorized. D4 remains partial;
D1 restart/update acceptance, D3 original Work identity, private result path,
D5 two-cycle integration and Hub acceptance remain open. PR47 receives no new
commands from this work; its original 12/12 execution grant remains exhausted.
