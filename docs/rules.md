# Lint rules

`mcp-lens lint` checks the three things a model sees when it chooses a tool: the
**name**, the **description** and the **input schema**. Every rule is a plain function
over the catalog, so linting needs no network access and no model calls.

Run `mcp-lens lint --rules` to print this list. Skip a rule with `--ignore ML011`.

| Rule | Name | Severity | What it catches |
| --- | --- | --- | --- |
| ML001 | invalid-name | error | Name is not 1-128 characters of `A-Z a-z 0-9 . - _` (the MCP naming rule, SEP-986). Spaces, commas and slashes break clients. |
| ML002 | duplicate-name | error | Two tools share a name. Only one of them can ever be called. |
| ML003 | mixed-name-style | info | Most names are `snake_case` but one is `camelCase` (or the other way round). Single-word names count as any style. |
| ML004 | similar-names | warning | Two names are at least 85% similar (`get_user` / `get_users`). Models mix these up. |
| ML010 | missing-description | error | No description. The model has only the name to go on. |
| ML011 | short-description | warning | Under 20 characters. Too short to say what the tool does and when to use it. |
| ML012 | long-description | info | Over 1,024 characters. Every description is sent with every request, so this costs tokens on every call. |
| ML013 | similar-descriptions | warning | Two descriptions share at least 80% of their words (Jaccard, ignoring stop words). Say how the tools differ. |
| ML020 | schema-not-object | error | `inputSchema` is missing, or its `type` is not `"object"`, which MCP requires. |
| ML021 | required-not-defined | error | `required` names an argument that `properties` doesn't define. Calls will fail validation. |
| ML022 | param-missing-type | warning | An argument has no `type` (and no `enum`, `const`, `anyOf`, `oneOf`, `allOf` or `$ref`). |
| ML023 | param-missing-description | warning | An argument has no description, so the model guesses the format. |
| ML030 | large-catalog | info | More than 40 tools. More definitions per request, and more chances to pick wrong. |

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No finding at or above `--fail-on` (default `error`) |
| 1 | At least one such finding, or the server could not be reached |
| 2 | Bad arguments or an unreadable catalog file |

`--fail-on warning` makes warnings fail the run too, and `--fail-on never` always
exits 0, which is useful when you only want the report.
