# Operational result intake v0.8.27

Extend the existing CTL-001 request with a deterministic request ID
and strict seven-check JSON response template (no arbitrary text).
Owner explicitly imports clipboard JSON, verifies current normalized
queue and idle lease and saved request identity. Accept only fixed
PASS/FAIL/UNVERIFIED categories; reject extra fields, mismatched IDs,
duplicate JSON keys, malformed data, unapproved import and busy lease.
Store one immutable local result; identical re-import is idempotent.
A different subsequent result requires a separately reviewed request
revision, not overwrite. The job manager displays waiting or saved
result status and copies a sanitized summary. All-pass is REVIEW_REQUIRED,
not CTL-001 completion; any missing/failing check is BLOCKED.
Every imported result is owner-imported, agent-self-reported and not
independently verified. No LLM API, automatic agent launch, private
artifact certification, scientific execution, lease mutation, queue
write, scheduling, market read or holdout evaluation. Existing request
record from v0.8.26 remains valid; re-export to get the JSON template.
Next: independent evidence review and approved dispatcher contract.
