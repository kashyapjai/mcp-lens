# Test cases

A test case is a prompt and what a good model should do with it: call a given tool
with given arguments, or call no tool at all. A suite is a YAML (or JSON) file with a
list of cases. See [examples/notes.cases.yaml](../examples/notes.cases.yaml) for a
full one.

```yaml
cases:
  - id: search-top-three          # short slug, unique in the file
    prompt: "Show me just the top 3 notes that mention invoices"
    expect:
      tool: search_notes          # or null: the model should answer without a tool
      args:
        query: {$contains: invoice}
        limit: 3
      strict: false               # true: extra arguments fail the case
    tags: [arguments]             # optional, for filtering reports later
```

## Matching arguments

A model rarely writes an argument exactly the way you would, so each expected value can
be a literal or a matcher.

| You write | It passes when the model's value |
| --- | --- |
| `groceries`, `3`, `true` | equals it. Numbers compare as JSON numbers, so `3` matches `3.0`, but `1` never matches `true`. |
| `{$contains: milk}` | is text containing "milk", ignoring case |
| `{$regex: "(?i)^goa"}` | is text the regular expression matches (Python `re.search`) |
| `{$one_of: [metric, imperial]}` | equals any item in the list |
| `{$any: true}` | is present, whatever it is |

Arguments you don't list are not checked, unless the case is `strict`.

## Scoring

A case passes when the model calls the expected tool (or none, for `tool: null`) and
every listed argument matches. A result records the tool and the arguments separately,
so a report can tell "picked the wrong tool" apart from "right tool, wrong arguments".

## Checking a suite before a model run

Model runs cost money, so `mcp-lens cases` first checks the suite against the server's
real tool list and reports every case that could never pass:

| Code | Severity | Meaning |
| --- | --- | --- |
| CS001 | error | The expected tool isn't on the server (renamed or removed). |
| CS002 | error | An expected argument isn't in the tool's input schema. |
| CS003 | error | A literal expected value breaks the argument's JSON Schema (wrong type, outside `enum` or `minimum`/`maximum`). Checked with `jsonschema`. |
| CS004 | error | A `strict` case leaves out a required argument, so a correct call would fail. |
| CS010 | info | A tool on the server has no case at all. |

It exits 1 if there are any errors, so it can run in CI whenever the server's tools
change.
