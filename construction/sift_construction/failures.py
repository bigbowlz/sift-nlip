"""Which failures mean a run wasn't a measurement (engineering rule, construction-status.md).

Provider, transport and harness failures say nothing about the model, so such a run is
recorded but not counted as executed, and construction retries it. A model's own failure
(max_turns, token_cap, finish_length, ...) is a measured outcome. Since nlip_baseline
f54a2b8 a failed sub-agent doesn't end the run (round2.md §11 "Multi-agent run
behavior"); its reason is in the trace, and an infrastructure reason there makes the whole
run unmeasured too.
"""

from __future__ import annotations

INFRASTRUCTURE_PREFIXES = (
    "provider_",
    "nlip_http_",
    "nlip_transport_",
    "transport_",
    "client_timeout",
    "request_timeout",
    "request_cancelled",
    "run_setup_",
    "tool_server_failed",
    "runtime_error_",
    "missing_",
    "invalid_",
    "requires_",
    "no_run_settings_profile",
    "course_sdk",
)


def is_infrastructure_failure(failure):
    if not failure:
        return False
    while failure.startswith("peer_"):
        failure = failure[len("peer_") :]
    return failure.startswith(INFRASTRUCTURE_PREFIXES)


def run_is_infrastructure_failure(failure, subagent_failures):
    return is_infrastructure_failure(failure) or any(
        is_infrastructure_failure(f["reason"]) for f in subagent_failures
    )
