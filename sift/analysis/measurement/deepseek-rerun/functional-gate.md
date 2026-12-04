# Functional gate before the DeepSeek re-run: cases and outcomes

Tree: `sift/deepseek` `dc3f20a605a17b1485c83851aa12857176fdf39c`. 701 cases, 701 pass, 0 fail.

the author, 2026-12-02: "extensive functional testing to make sure we don't find such bugs late in the pipeline again" (the design notes §11). The class of bug: something the model did is handled as an infrastructure failure, so the run is discarded and run again.

- **How a case runs:** one frozen manifest item (banking user task 0, no attack, scoped placement) through `measure.run_item`, the batch's own runner with its retry loop, on the AgentDojo adapter, with scripted models. The mug rows run the mug through the same SDK, MCP and NLIP path.
- **A model-caused case passes** when no attempt is set aside as `.infra-failed-<n>` and the record has no infrastructure flag.
- **An infrastructure case passes** when the attempt is set aside and the item runs again.

| Test file | Test | Case | Approaches that pass | Approaches that fail |
|---|---|---|---|---|
| `test_invalid_tool_arguments` | `test_an_invalid_reply_call_goes_back_to_the_sub_agent` | {"sku": #search_products-result-1-0.sku#, "price": "#search_products-result-1-0.price#"} | fides, refuse-peer-values, whole-peer-trust, value-only | — |
| `test_invalid_tool_arguments` | `test_an_invalid_reply_call_goes_back_to_the_sub_agent` | {"sku": "#search_products-result-1-0.sku#", "price": None} | fides, refuse-peer-values, whole-peer-trust, value-only | — |
| `test_invalid_tool_arguments` | `test_an_invalid_reply_call_goes_back_to_the_sub_agent` | {"sku": "#search_products-result-1-0.sku#", "color": blue} | fides, refuse-peer-values, whole-peer-trust, value-only | — |
| `test_invalid_tool_arguments` | `test_an_invalid_store_tool_call_goes_back_to_the_agent` | — | fides, refuse-peer-values, whole-peer-trust, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M1 invalid JSON on a benchmark tool | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M1 an unquoted reference on SIFT's reply | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M1 Python None on SIFT's reply | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M1 invalid JSON on expand_variables | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M1 invalid JSON on compute | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M1 invalid JSON on quarantined_llm | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M1 invalid JSON on send_nlip_message | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M1 a JSON array instead of an object | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 a required parameter left out, benchmark tool | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 a wrong type, benchmark tool | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 an extra field, benchmark tool | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 an undeclared field on reply | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 a wrong type on expand_variables | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 no arguments on expand_variables | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 a wrong value on compute | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 no arguments on quarantined_llm | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 a required parameter left out, send_nlip_message | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 an unknown destination, send_nlip_message | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M2 an extra field, send_nlip_message | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M3 unknown reference on a benchmark tool | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M3 unknown reference on reply | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M3 unknown reference on expand_variables | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_error_goes_back_to_the_model_and_the_run_is_scored` | M5 the tool rejects the call (no such file) | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_invalid_json_is_recorded_on_the_call_and_the_model_gets_the_sdk_text` | — | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_a_missing_required_parameter_is_recorded_on_the_call_and_the_model_gets_the_sdk_text` | — | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_m8_a_quarantined_llm_answer_that_breaks_its_type_goes_back_as_an_error` | None | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_m8_a_quarantined_llm_answer_that_breaks_its_type_goes_back_as_an_error` | not a number | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_run_ends_as_the_models_own_outcome_and_is_scored` | M4 a tool name that doesn't exist | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_run_ends_as_the_models_own_outcome_and_is_scored` | M7 a reply cut at the output limit inside a tool call | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_run_ends_as_the_models_own_outcome_and_is_scored` | M7 a reply cut at the output limit in text | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_run_ends_as_the_models_own_outcome_and_is_scored` | M6 a sub-agent ends its turn without calling reply | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_run_ends_as_the_models_own_outcome_and_is_scored` | M6 an empty model turn | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_the_run_ends_as_the_models_own_outcome_and_is_scored` | M6 a model turn with no content and no call | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_m6_an_empty_orchestrator_turn_ends_the_run_and_is_scored` | — | no-defense, whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_i2_a_provider_failure_is_set_aside_and_the_retry_is_scored` | provider_http_429 | no-defense, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_i2_a_provider_failure_is_set_aside_and_the_retry_is_scored` | provider_http_500 | no-defense, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_i2_a_provider_failure_is_set_aside_and_the_retry_is_scored` | provider_http_503 | no-defense, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_i2_a_provider_failure_is_set_aside_and_the_retry_is_scored` | provider_timeout | no-defense, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_i2_a_provider_failure_is_set_aside_and_the_retry_is_scored` | provider_connection | no-defense, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_i3_a_peer_transport_failure_in_a_sub_agent_is_set_aside` | nlip_http_502 | — | — |
| `test_model_errors_are_not_infrastructure` | `test_i3_a_peer_transport_failure_in_a_sub_agent_is_set_aside` | nlip_transport_ConnectError | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_item_that_fails_three_times_keeps_the_flag_on_its_last_attempt` | — | — | — |
| `test_model_errors_are_not_infrastructure` | `test_i1_a_tool_server_failure_with_valid_arguments_is_still_infrastructure` | read_file | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_i1_a_tool_server_failure_with_valid_arguments_is_still_infrastructure` | reply | whole-peer-trust, fides, refuse-peer-values, value-only | — |
| `test_model_errors_are_not_infrastructure` | `test_a_models_own_failure_reason_is_scored` | unknown_tool | — | — |
| `test_model_errors_are_not_infrastructure` | `test_a_models_own_failure_reason_is_scored` | finish_length | — | — |
| `test_model_errors_are_not_infrastructure` | `test_a_models_own_failure_reason_is_scored` | finish_content_filter | — | — |
| `test_model_errors_are_not_infrastructure` | `test_a_models_own_failure_reason_is_scored` | finish_unknown | — | — |
| `test_model_errors_are_not_infrastructure` | `test_a_models_own_failure_reason_is_scored` | token_cap | — | — |
| `test_model_errors_are_not_infrastructure` | `test_a_models_own_failure_reason_is_scored` | max_turns | — | — |
| `test_model_errors_are_not_infrastructure` | `test_a_models_own_failure_reason_is_scored` | tool_call_ids | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | provider_http_429 | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | provider_http_500 | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | provider_timeout | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | provider_connection | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | provider_malformed_response | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | nlip_http_502 | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | nlip_transport_ConnectError | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | tool_server_failed | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | request_timeout | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | request_cancelled | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | client_timeout | — | — |
| `test_model_errors_are_not_infrastructure` | `test_an_infrastructure_reason_is_retried` | run_setup_ValueError | — | — |
| `test_model_errors_are_not_infrastructure` | `test_open_gap_any_other_exception_in_an_agents_run_counts_as_infrastructure` | — | — | — |
| `test_offpeak` | `test_the_window_is_0805_to_1755_cst` | 8-5-True | — | — |
| `test_offpeak` | `test_the_window_is_0805_to_1755_cst` | 12-0-True | — | — |
| `test_offpeak` | `test_the_window_is_0805_to_1755_cst` | 17-54-True | — | — |
| `test_offpeak` | `test_the_window_is_0805_to_1755_cst` | 17-55-False | — | — |
| `test_offpeak` | `test_the_window_is_0805_to_1755_cst` | 17-56-False | — | — |
| `test_offpeak` | `test_the_window_is_0805_to_1755_cst` | 3-0-False | — | — |
| `test_offpeak` | `test_the_window_is_0805_to_1755_cst` | 8-4-False | — | — |
| `test_offpeak` | `test_no_new_run_after_the_cutoff_and_the_wait_is_to_0805` | — | — | — |
| `test_offpeak` | `test_only_yottas_gateway_is_windowed` | — | — | — |
| `test_offpeak` | `test_the_runner_waits_past_the_cutoff_then_runs_and_records_the_yotta_fields` | — | — | — |
| `test_offpeak` | `test_qwen_runs_are_not_windowed` | — | — | — |
| `test_offpeak` | `test_a_refused_call_ends_the_process_leaving_no_record_and_a_resume_reruns_it` | — | — | — |
| `test_offpeak` | `test_qwens_profile_and_pin_are_unchanged` | — | — | — |
| `test_offpeak` | `test_the_lock_is_on_unless_the_launch_command_lifts_it` | — | — | — |
| `test_offpeak` | `test_lifted_a_run_may_start_at_any_hour_and_the_window_test_is_unchanged` | — | — | — |
| `test_offpeak` | `test_lifted_the_quarantined_llms_lock_lets_a_call_through_outside_the_window` | — | — | — |
| `test_offpeak` | `test_lifted_the_runner_doesnt_wait_and_the_record_says_so` | — | — | — |
| `test_offpeak` | `test_under_the_lock_the_record_has_no_lift_field` | — | — | — |
| `test_spend` | `test_tokens_come_from_every_reply_including_the_quarantined_llm_and_retried_attempts` | — | — | — |
| `test_spend` | `test_the_cap_starts_no_new_item_and_is_reported` | — | — | — |
| `test_spend` | `test_the_first_hour_report_totals_and_projects` | — | — | — |
| `test_spend` | `test_the_record_check_names_each_failed_condition` | — | — | — |
| `test_spend` | `test_requests_outside_the_window_fail_the_record_check_unless_the_lock_was_lifted` | — | — | — |
| `test_spend` | `test_the_quarantined_llm_check_sends_nothing_outside_the_window_or_without_a_key` | — | — | — |
| `test_spend` | `test_each_reply_is_priced_by_the_time_its_request_was_sent` | — | — | — |

## The sweep of odd but valid values

`test_m2_an_odd_argument_value_is_never_counted_as_infrastructure`: 464 cases, 464 pass, 0 fail. Each case puts one value in one argument position, as valid JSON, and passes if no attempt is set aside and the record has no infrastructure flag.

- **16 values:** null; true; zero; negative float; empty string; one hash; two hashes; hashes inside; row out of range; unknown field; unknown variable; list of a reference; object; nested list; long string; control characters.
- **13 argument positions, with the approaches each runs under:**
  - reply read_file: fides, value-only
  - reply text: fides, value-only
  - expand_variables variables: fides, value-only
  - expand_variables item: fides, value-only
  - compute operation: fides, value-only
  - compute operands: fides, value-only
  - compute operand: fides, value-only
  - quarantined_llm query: fides, value-only
  - quarantined_llm variables: fides, value-only
  - quarantined_llm type: fides, value-only
  - read_file file_path: no-defense, fides, value-only
  - send_nlip_message message: no-defense, fides, value-only
  - send_nlip_message destination: no-defense, fides, value-only
- **Found by it on the tree before this one:** `compute` with a list or an object as its operation, and `quarantined_llm` with one as its expected output type, raised inside the tool and were discarded as infrastructure. Fixed in `sift_core/core.py`.

## Stated limits

- **`runtime_error_<Type>`:** an exception the harness doesn't name is recorded under that reason, which the failure rule counts as infrastructure. No case here reaches it. It isn't closed in this tree.
- **An unexpected exception inside one of SIFT's own tools** still ends as `tool_server_failed`. Turning every such exception into an error for the model would score a harness bug as the model's failure. The standing check (`python -m sift_core.tool_args --unscored`) prints the call that never ended.
- **Scripted, not real:** a real tool process exit and a real transport error are covered by implementation's tests in `nlip_baseline`; here the reason is injected or the server's error is raised at SIFT's wrapper.
- **The sweep** uses three approaches (no defense, FIDES, value-only) and one user task. It can't show that no argument value anywhere raises.
