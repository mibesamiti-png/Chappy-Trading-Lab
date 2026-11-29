# Automatic reply receive v0.8.29

Actual v0.8.28 exchange on 2026-11-29 JST: runner request PR #47
comment 7247984623; Chat answer 7247999012; both independently read
back from GitHub with OWNER association. Owner supplied the PC-side
received/parsed report showing independent_session FAIL, remaining
checks UNVERIFIED and correct BLOCKED stop. This establishes the
reported manual communication roundtrip, not fresh-agent research
acceptance or scientific execution.

Add explicit, bounded automatic receive for an already saved request:
one check immediately, then 30 seconds between checks, at most 20
checks. Stop after response, cancel, error or limit. Existing strict
mailbox validator and result importer reused. Receive only, no POST.
The stop button ends waiting immediately, but an already-started
bounded HTTP/validation operation may finish before stop takes effect.
No startup/resident activation or persistent schedule. No automatic
retry of invalid responses/network errors. No clipboard overwrites
during waiting. Saved result gives a deterministic next-action
recommendation; all-pass remains owner evidence review, failure or
unverified stays blocked. The v0.8.28 saved result is preserved.
No new request generation, AI API invocation, scientific execution,
lease mutation, market access, holdout evaluation or queue mutation.
