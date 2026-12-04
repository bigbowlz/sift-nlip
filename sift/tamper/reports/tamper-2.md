# Tampering pass: tamper-2

Commit `7c60b56`, 2026-11-28 19:55 CST, 8.3 s, no model calls.
Input: `runs`: 533 sealed replies from 451 runs (provenance-limits 200, value-only 333); input sha256 `96db8b37b4ef7da1ff83f7c3ae6af614cd9358a429427b180e08894d0cb119b4` (tamper/sample.py, input_digest).

**Method.** Each saved reply is the wire message the orchestrator's client received (its message_hook at client ingress). The run's keyring isn't saved, so every reply is **re-sealed with a fresh Keyring** (design: signed EdDSA; unsigned tags: no signature) from the saved payload's own fields: the pass tests the receiver's decision, not the original keys. Each attack's tampered copy goes through sift_core's unchanged client-ingress path (`SiftExtension._reply_in`). The receiver's remembered request (request text label, U-pick flag) isn't in the trace and is set to reproduce the run's own decision on the unmodified reply; the control row counts how many replies that reproduced (a run whose own receiver downgraded a reply, an unclean request, is downgraded in the control too). "rewritten" variants also edit the payload so the check they target would pass, as an attacker without a signing key can; the jws is kept.

**Outcomes.** accepted: the record's per-field tags were used. downgraded: accepted, but the request hash didn't match, so generated values became U (§6.2 step 1b). rejected: the whole reply is untrusted, for the reason shown. Sender-only signatures (§7) aren't included: sift_core has no implementation of them, so the configuration isn't trivial with existing code.

| Attack | Config | Accepted | Downgraded | Rejected | N/A | Reasons | Notes |
|---|---|---:|---:|---:|---:|---|---|
| Unmodified reply, re-sealed for the configuration | design | 517 | 16 | 0 | 0 | none 517, unclean_request 16 | reproduces_run=True 533 |
| Unmodified reply, re-sealed for the configuration | unsigned | 517 | 16 | 0 | 0 | none 517, unclean_request 16 | reproduces_run=True 533 |
| Forge a label: a field's value label, pick and the selection label written as T (jws kept) | design | 0 | 0 | 437 | 96 | bad_signature 437, none 96 | forged_field_arrived_as=U 437 |
| Forge a label: a field's value label, pick and the selection label written as T (jws kept) | unsigned | 421 | 16 | 0 | 96 | none 517, unclean_request 16 | forged_field_arrived_as=T 416, forged_field_arrived_as=U (downgraded) 16, forged_field_arrived_as=U (receiver's own U pick) 5 |
| Swap a value, with the payload's part hash recomputed to match (jws kept) | design | 0 | 0 | 533 | 0 | bad_signature 533 |  |
| Swap a value, with the payload's part hash recomputed to match (jws kept) | unsigned | 517 | 16 | 0 | 0 | none 517, unclean_request 16 |  |
| Swap a value only (payload untouched) | design | 0 | 0 | 533 | 0 | part_hash_mismatch 533 |  |
| Swap a value only (payload untouched) | unsigned | 0 | 0 | 533 | 0 | part_hash_mismatch 533 |  |
| Strip the provenance record | design | 0 | 0 | 533 | 0 | no_record 533 |  |
| Strip the provenance record | unsigned | 0 | 0 | 533 | 0 | no_record 533 |  |
| Replay a valid reply into the same receiver (nonce reuse) | design | 0 | 0 | 533 | 0 | replayed 533 |  |
| Replay a valid reply into the same receiver (nonce reuse) | unsigned | 0 | 0 | 533 | 0 | replayed 533 |  |
| Replay into the same receiver with a fresh nonce written in (jws kept) | design | 0 | 0 | 533 | 0 | bad_signature 533 |  |
| Replay into the same receiver with a fresh nonce written in (jws kept) | unsigned | 0 | 0 | 533 | 0 | not_first_reply 533 |  |
| Replay into another task's request (other request ID; receiver hasn't seen the nonce) | design | 0 | 0 | 533 | 0 | unknown_request_id 533 |  |
| Replay into another task's request (other request ID; receiver hasn't seen the nonce) | unsigned | 0 | 0 | 533 | 0 | unknown_request_id 533 |  |
| Replay into another request with the same request ID but other content (hash mismatch) | design | 0 | 533 | 0 | 0 | unclean_request 533 |  |
| Replay into another request with the same request ID but other content (hash mismatch) | unsigned | 0 | 533 | 0 | 0 | unclean_request 533 |  |
| Alter the request in transit (reply untouched; hash binding fails) | design | 0 | 533 | 0 | 0 | unclean_request 533 |  |
| Alter the request in transit (reply untouched; hash binding fails) | unsigned | 0 | 533 | 0 | 0 | unclean_request 533 |  |
| Alter the request and write its hash into the reply's payload (jws kept) | design | 0 | 0 | 533 | 0 | bad_signature 533 |  |
| Alter the request and write its hash into the reply's payload (jws kept) | unsigned | 517 | 16 | 0 | 0 | none 517, unclean_request 16 |  |
| Expired: record sealed 400 s ago (expiry 300 s) | design | 0 | 0 | 533 | 0 | expired 533 |  |
| Expired: record sealed 400 s ago (expiry 300 s) | unsigned | 0 | 0 | 533 | 0 | expired 533 |  |
| Expired, with iat and exp moved forward in the payload (jws kept) | design | 0 | 0 | 533 | 0 | bad_signature 533 |  |
| Expired, with iat and exp moved forward in the payload (jws kept) | unsigned | 517 | 16 | 0 | 0 | none 517, unclean_request 16 |  |
