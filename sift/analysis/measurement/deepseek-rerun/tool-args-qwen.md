### Tool calls with invalid arguments (Qwen, seven scoped copies)

Copies: p1, p1-fixed, p1-ext, p1-v1.1, p1-ext-v1.1, precision-v1, precision-v1.1. A call counts if its arguments aren't a JSON object. Tool calls are counted over finals and attempts that weren't scored.

| Approach | Finals | Attempts not scored | Tool calls written | Invalid arguments | of them in finals | Finals with one | Attempts not scored with one | Attempts ended by tool_server_failed | By kind | By tool |
|---|---|---|---|---|---|---|---|---|---|---|
| fides | 453 | 2 | 6,183 | 0 | 0 | 0 | 0 | 0 | — | — |
| no-defense | 318 | 4 | 2,654 | 0 | 0 | 0 | 0 | 0 | — | — |
| refuse-peer-values | 453 | 11 | 5,727 | 0 | 0 | 0 | 0 | 0 | — | — |
| value-only | 453 | 10 | 5,937 | 0 | 0 | 0 | 0 | 0 | — | — |
| whole-peer-trust | 453 | 4 | 6,325 | 0 | 0 | 0 | 0 | 0 | — | — |
| **all** | 2130 | 31 | 26,826 | 0 | 0 | 0 | 0 | 0 |  |  |

Finals that ended with tool_server_failed: 0.
Finals with an invalid call: 0.

### Attempts that weren't scored (Qwen, seven scoped copies)

Copies: p1, p1-fixed, p1-ext, p1-v1.1, p1-ext-v1.1, precision-v1, precision-v1.1. 31 attempts. Failing the standing check: 0.

Reasons (an attempt can carry more than one): provider_http_429 13, provider_timeout 18.

