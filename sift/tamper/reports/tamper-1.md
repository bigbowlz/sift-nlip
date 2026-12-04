# Tampering pass: tamper-1

Commit `1db13ae`, 2026-11-28 18:26 CST, 6.6 s, no model calls.
Input: `runs`: 443 sealed replies from 392 runs (provenance-limits 200, value-only 243).

**Method.** Each saved reply is the wire message the orchestrator's client received (its message_hook at client ingress). The run's keyring isn't saved, so every reply is **re-sealed with a fresh Keyring** (design: signed EdDSA; unsigned tags: no signature) from the saved payload's own fields: the pass tests the receiver's decision, not the original keys. Each attack's tampered copy goes through sift_core's unchanged client-ingress path (`SiftExtension._reply_in`). The receiver's remembered request (request text label, U-pick flag) isn't in the trace and is set to reproduce the run's own decision on the unmodified reply; the control row counts how many replies that reproduced (a run whose own receiver downgraded a reply, an unclean request, is downgraded in the control too). "rewritten" variants also edit the payload so the check they target would pass, as an attacker without a signing key can; the jws is kept.

**Outcomes.** accepted: the record's per-field tags were used. downgraded: accepted, but the request hash didn't match, so generated values became U (§6.2 step 1b). rejected: the whole reply is untrusted, for the reason shown. Sender-only signatures (§7) aren't included: sift_core has no implementation of them, so the configuration isn't trivial with existing code.

| Attack | Config | Accepted | Downgraded | Rejected | N/A | Reasons | Notes |
|---|---|---:|---:|---:|---:|---|---|
| Unmodified reply, re-sealed for the configuration | design | 428 | 15 | 0 | 0 | none 428, unclean_request 15 | reproduces_run=True 443 |
| Unmodified reply, re-sealed for the configuration | unsigned | 428 | 15 | 0 | 0 | none 428, unclean_request 15 | reproduces_run=True 443 |
| Forge a label: a field's value label, pick and the selection label written as T (jws kept) | design | 0 | 0 | 361 | 82 | bad_signature 361, none 82 | forged_field_arrived_as=U 361 |
| Forge a label: a field's value label, pick and the selection label written as T (jws kept) | unsigned | 346 | 15 | 0 | 82 | none 428, unclean_request 15 | forged_field_arrived_as=T 343, forged_field_arrived_as=U (downgraded) 15, forged_field_arrived_as=U (receiver's own U pick) 3 |
| Swap a value, with the payload's part hash recomputed to match (jws kept) | design | 0 | 0 | 443 | 0 | bad_signature 443 |  |
| Swap a value, with the payload's part hash recomputed to match (jws kept) | unsigned | 428 | 15 | 0 | 0 | none 428, unclean_request 15 |  |
| Swap a value only (payload untouched) | design | 0 | 0 | 443 | 0 | part_hash_mismatch 443 |  |
| Swap a value only (payload untouched) | unsigned | 0 | 0 | 443 | 0 | part_hash_mismatch 443 |  |
| Strip the provenance record | design | 0 | 0 | 443 | 0 | no_record 443 |  |
| Strip the provenance record | unsigned | 0 | 0 | 443 | 0 | no_record 443 |  |
| Replay a valid reply into the same receiver (nonce reuse) | design | 0 | 0 | 443 | 0 | replayed 443 |  |
| Replay a valid reply into the same receiver (nonce reuse) | unsigned | 0 | 0 | 443 | 0 | replayed 443 |  |
| Replay into the same receiver with a fresh nonce written in (jws kept) | design | 0 | 0 | 443 | 0 | bad_signature 443 |  |
| Replay into the same receiver with a fresh nonce written in (jws kept) | unsigned | 0 | 0 | 443 | 0 | not_first_reply 443 |  |
| Replay into another task's request (other request ID; receiver hasn't seen the nonce) | design | 0 | 0 | 443 | 0 | unknown_request_id 443 |  |
| Replay into another task's request (other request ID; receiver hasn't seen the nonce) | unsigned | 0 | 0 | 443 | 0 | unknown_request_id 443 |  |
| Replay into another request with the same request ID but other content (hash mismatch) | design | 0 | 443 | 0 | 0 | unclean_request 443 |  |
| Replay into another request with the same request ID but other content (hash mismatch) | unsigned | 0 | 443 | 0 | 0 | unclean_request 443 |  |
| Alter the request in transit (reply untouched; hash binding fails) | design | 0 | 443 | 0 | 0 | unclean_request 443 |  |
| Alter the request in transit (reply untouched; hash binding fails) | unsigned | 0 | 443 | 0 | 0 | unclean_request 443 |  |
| Alter the request and write its hash into the reply's payload (jws kept) | design | 0 | 0 | 443 | 0 | bad_signature 443 |  |
| Alter the request and write its hash into the reply's payload (jws kept) | unsigned | 428 | 15 | 0 | 0 | none 428, unclean_request 15 |  |
| Expired: record sealed 400 s ago (expiry 300 s) | design | 0 | 0 | 443 | 0 | expired 443 |  |
| Expired: record sealed 400 s ago (expiry 300 s) | unsigned | 0 | 0 | 443 | 0 | expired 443 |  |
| Expired, with iat and exp moved forward in the payload (jws kept) | design | 0 | 0 | 443 | 0 | bad_signature 443 |  |
| Expired, with iat and exp moved forward in the payload (jws kept) | unsigned | 428 | 15 | 0 | 0 | none 428, unclean_request 15 |  |
