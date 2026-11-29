# GitHub agent mailbox v0.8.28

Manual send/receive using existing authenticated GitHub connection and
PR #47 as a fixed public coordination mailbox. The owner explicitly
approves sending only the fixed CTL-001 operational request, including
its existing deterministic request ID and response schema. A separate
agent can read that comment and post CTL_MAIL_RESULT_V1 followed by
the exact JSON response. The runner uses existing strict result
validation and local immutable result storage. Trusted GitHub author
association is necessary but does not prove independent AI identity.
Reject duplicates, unmatched IDs, untrusted tagged comments, full
comment page, or stale/busy queue. Reuse an existing exact request
instead of reposting. Network ambiguity requires manual reconciliation;
no automatic retry, and no claim of atomic global exactly-once posting.
No private paths, credentials, arbitrary text, data, result values
outside enumerated statuses or executable code are sent by the runner.
No automatic AI launch, API inference, scheduling, research, holdout,
queue mutation or lease mutation. Manual clipboard path remains.
CI uses mock transport; actual GitHub send/receive requires owner
acceptance. Do not publish sensitive information in the public PR.
