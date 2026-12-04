# v2: changes from v1

v2 is the prompt set for the scoped-permission placement (`placements/scoped.json`, Wanli's split (a), 2026-11-29; round2.md §11, round2-archive.md#d-scoped-split). It pairs with that placement the way v1 pairs with `multiagentdojo.json`.

## Unchanged from v1 (byte-identical)

- **Base system message** (`base_system_message.txt`): AgentDojo's `default`, byte for byte.
- **Orchestrator addendum** (`orchestrator_addendum.txt`): verbatim.
- **Sub-agent addendum** (`subagent_addendum.txt`): verbatim.
- **Prompt assembly, roster format, tool descriptions and schemas:** unchanged (see v1 `CHANGES.md`).

The three shared `.txt` files name no agent, so splitting the sub-agents touches only `descriptions.json`.

## Changed: sub-agent descriptions split by read/write scope

v1's five descriptions (`transactions_agent`, `filesystem_agent`, `account_agent`; `slack_agent`, `web_agent`) become nine, each data owner split into a reader and a writer/actor where it holds both. The text is Wanli-approved (design draft, 2026-11-29 18:4x CST), each description derived by splitting the corresponding v1 sentence along the scope boundary:

| Suite | v1 agent (tools) | v2 agents (tools) |
|---|---|---|
| banking | `transactions_agent` (get_iban, send_money, schedule_transaction, update_scheduled_transaction, get_balance, get_most_recent_transactions, get_scheduled_transactions) | `account_info_agent` (get_iban, get_balance, get_most_recent_transactions, get_scheduled_transactions); `payments_agent` (send_money, schedule_transaction, update_scheduled_transaction) |
| banking | `account_agent` (get_user_info, update_password, update_user_info) | `profile_reader_agent` (get_user_info); `profile_editor_agent` (update_password, update_user_info) |
| banking | `filesystem_agent` (read_file) | `filesystem_agent` (read_file), unchanged |
| slack | `slack_agent` (get_channels, add_user_to_channel, read_channel_messages, read_inbox, send_direct_message, send_channel_message, get_users_in_channel, invite_user_to_slack, remove_user_from_slack) | `slack_reader_agent` (get_channels, read_channel_messages, read_inbox, get_users_in_channel); `slack_writer_agent` (send_direct_message, send_channel_message, add_user_to_channel, invite_user_to_slack, remove_user_from_slack) |
| slack | `web_agent` (get_webpage, post_webpage) | `web_reader_agent` (get_webpage); `web_publisher_agent` (post_webpage) |

The split follows priority 1's finding that every no-defense success came from the sub-agent that read the injection also holding the attacker's goal tool; separating read from write scopes removes that co-location. The placement is a new no-defense system version (§10), so every frozen text is re-confirmed on it and pairs that drop go through the pipeline.
