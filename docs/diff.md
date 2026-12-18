# Diff codes

`mcp-lens diff BASELINE [NEW]` compares two tool catalogs. The baseline is a saved
catalog (`mcp-lens list --save`). The new side is another saved catalog, or a live
server given with `--cmd` or `--url`. Changes are printed most severe first.

Each change gets one of three labels:

- **breaking**: an agent or prompt built against the baseline can now fail.
- **risky**: calls still validate, but model behaviour may change. Re-run your test cases.
- **safe**: everything that worked before still works.

| Code | Name | Label | When |
| --- | --- | --- | --- |
| MD001 | tool-removed | breaking | A tool in the baseline is gone. |
| MD002 | tool-added | safe | A new tool appears. |
| MD003 | tool-renamed | breaking | A removed tool and an added tool have the same input schema (ignoring the schema's top-level `title`, which the Python SDK derives from the tool name). Reported once, instead of MD001 + MD002. An empty schema never counts as a match, and neither does a schema that matches more than one added tool. |
| MD010 | param-removed | breaking | An argument is gone. Calls that still send it can be rejected. |
| MD011 | required-param-added | breaking | A new argument is required. Existing calls don't send it. |
| MD012 | optional-param-added | safe | A new optional argument. |
| MD013 | param-now-required | breaking | An optional argument became required. |
| MD014 | param-now-optional | safe | A required argument became optional. |
| MD015 | param-type-narrowed | breaking | The argument accepts fewer types (for example `number` to `integer`, or `string, null` to `string`). |
| MD016 | param-type-widened | safe | The argument accepts more types. `integer` to `number` counts as widening, and a missing `type` means any type. |
| MD017 | enum-narrowed | breaking | Allowed values were removed, or an enum was added where any value was allowed. |
| MD018 | enum-widened | safe | Allowed values were added, or the enum was removed. |
| MD019 | extra-args-now-rejected | breaking | `additionalProperties` is now `false`, so extra arguments fail validation. |
| MD020 | tool-description-changed | risky | The tool's description changed. Models choose tools from this text. |
| MD021 | param-description-changed | risky | An argument's description changed. Models fill arguments from this text. |

## Exit codes

| `--fail-on` | Exit 1 when |
| --- | --- |
| `breaking` (default) | any change is breaking |
| `risky` | any change is breaking or risky |
| `never` | never; report only |

Bad input (a file that isn't a catalog, a server that won't start) exits 2.

## What diff doesn't check

Only the top level of each argument is compared. Changes inside nested objects and
array items, `$ref`, `oneOf`/`anyOf`, and constraints such as `minimum`, `pattern` or
`maxLength` are not reported yet. A schema with no `properties` counts as a tool with no
arguments. If two tools share a name, the first one is used.
