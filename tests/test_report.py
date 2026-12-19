import json
from pathlib import Path
from typing import Any

import pytest

from mcp_lens.cases import Suite, load_suite
from mcp_lens.cli import main
from mcp_lens.report import NO_TOOL, ResultsError, build_report, load_results

ROOT = Path(__file__).parent.parent
SUITE = str(ROOT / "examples" / "notes.cases.yaml")
SAMPLE = str(ROOT / "examples" / "notes.sample-results.jsonl")


def write(tmp_path: Path, records: list[Any]) -> str:
    path = tmp_path / "results.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    return str(path)


def rec(case: str, tool: str | None, model: str = "m", **extra: Any) -> dict[str, Any]:
    return {"case": case, "model": model, "tool": tool, **extra}


def report_for(tmp_path: Path, records: list[Any]) -> Any:
    reports = build_report(load_suite(SUITE), load_results(write(tmp_path, records)))
    assert len(reports) == 1
    return reports[0]


def test_sample_results_report() -> None:
    a, b = build_report(load_suite(SUITE), load_results(SAMPLE))
    assert (a.model, a.passed, a.run, a.missing) == ("sample-model-a", 4, 6, ())
    assert round(a.tool_accuracy, 3) == 0.833
    assert a.arg_accuracy == 0.8
    assert a.median_latency_ms == 800
    assert a.tokens == (2399, 121)
    assert a.confusions == [(NO_TOOL, "search_notes", 1)]
    assert b.missing == ("no-tool-for-thanks",)
    assert b.accuracy == 0.5  # 3 of 6: a missing case counts as failed
    assert b.arg_accuracy == 0.75
    assert b.tokens is None
    assert b.confusions == [("add_note", "search_notes", 1)]


def test_perfect_model(tmp_path: Path) -> None:
    m = report_for(
        tmp_path,
        [
            rec("save-groceries", "add_note", args={"title": "groceries", "body": "Milk"}),
            rec("no-tool-for-thanks", None),
        ],
    )
    assert m.passed == 2 and m.failures == [] and m.confusions == []
    assert len(m.missing) == 4
    assert m.median_latency_ms is None


def test_no_tool_call_on_a_tool_case(tmp_path: Path) -> None:
    m = report_for(tmp_path, [rec("search-trip", None)])
    assert m.confusions == [("search_notes", NO_TOOL, 1)]
    assert m.arg_accuracy is None


def test_median_latency_even_and_odd(tmp_path: Path) -> None:
    odd = report_for(
        tmp_path,
        [
            rec("search-trip", None, latency_ms=300),
            rec("save-groceries", None, latency_ms=100),
            rec("delete-groceries", None, latency_ms=200),
        ],
    )
    assert odd.median_latency_ms == 200


def test_empty_suite_accuracy_is_zero() -> None:
    from mcp_lens.report import ModelReport

    assert ModelReport("m", (), ()).accuracy == 0.0
    assert ModelReport("m", (), ()).tool_accuracy == 0.0


def test_to_dict(tmp_path: Path) -> None:
    m = report_for(
        tmp_path,
        [rec("search-top-three", "search_notes", args={"query": "invoices", "limit": 5})],
    )
    d = m.to_dict()
    assert d["passed"] == 0 and d["arg_accuracy"] == 0.0
    assert d["failures"] == [
        {
            "case": "search-top-three",
            "tool": "search_notes",
            "args": {"query": "invoices", "limit": 5},
            "problems": ["argument 'limit' is 5; expected 3"],
        }
    ]
    assert d["input_tokens"] is None


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("not json", "not valid JSON"),
        ("[]", "JSON object"),
        ('{"model": "m", "tool": null}', "'case'"),
        ('{"case": "c", "tool": null}', "'model'"),
        ('{"case": "c", "model": "m", "tool": ""}', "'tool'"),
        ('{"case": "c", "model": "m", "tool": "t", "args": [1]}', "'args'"),
        ('{"case": "c", "model": "m", "tool": "t", "latency_ms": -1}', "latency_ms"),
        ('{"case": "c", "model": "m", "tool": "t", "latency_ms": true}', "latency_ms"),
        ('{"case": "c", "model": "m", "tool": "t", "input_tokens": 1.5}', "input_tokens"),
        ('{"case": "c", "model": "m", "tool": "t", "output_tokens": -2}', "output_tokens"),
    ],
)
def test_bad_records(tmp_path: Path, line: str, message: str) -> None:
    path = tmp_path / "r.jsonl"
    path.write_text(f"\n{line}\n")
    with pytest.raises(ResultsError, match=message) as exc:
        load_results(path)
    if "JSON" in message or "'case'" in message:
        assert ":2:" in str(exc.value)  # points at the line, skipping the blank one


def test_empty_results(tmp_path: Path) -> None:
    path = tmp_path / "r.jsonl"
    path.write_text("\n\n")
    with pytest.raises(ResultsError, match="no results"):
        load_results(path)


def test_unknown_case_and_duplicate(tmp_path: Path) -> None:
    suite = load_suite(SUITE)
    with pytest.raises(ResultsError, match="unknown case 'nope'"):
        build_report(suite, load_results(write(tmp_path, [rec("nope", None)])))
    dup = [rec("search-trip", None), rec("search-trip", None)]
    with pytest.raises(ResultsError, match="two results"):
        build_report(suite, load_results(write(tmp_path, dup)))


def test_models_keep_first_seen_order(tmp_path: Path) -> None:
    recs = [rec("search-trip", None, model="z"), rec("search-trip", None, model="a")]
    suite = Suite.from_obj(
        {"cases": [{"id": "search-trip", "prompt": "p", "expect": {"tool": None}}]}
    )
    reports = build_report(suite, load_results(write(tmp_path, recs)))
    assert [m.model for m in reports] == ["z", "a"]


# --- CLI ---------------------------------------------------------------------------


def test_cli_score_text(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["score", SUITE, SAMPLE]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("MODEL           PASSED  ACCURACY  RIGHT TOOL")
    assert "sample-model-a  4/6     67%       83%         80%         800 ms" in out
    assert "FAIL  search-top-three: argument 'limit' is 5; expected 3" in out
    assert "MISS  no-tool-for-thanks: no result" in out
    assert "1 prompt that needed no tool went to search_notes" in out
    assert "1 prompt for add_note went to search_notes" in out


def test_cli_score_no_tool_confusion_wording(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["score", SUITE, write(tmp_path, [rec("search-trip", None)])]) == 0
    assert "1 prompt for search_notes got no tool call" in capsys.readouterr().out


def test_cli_score_all_pass_prints_only_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "one.cases.yaml"
    path.write_text("cases:\n  - {id: hi, prompt: hi, expect: {tool: null}}\n")
    assert main(["score", str(path), write(tmp_path, [rec("hi", None)])]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 2


def test_cli_score_min_accuracy(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["score", SUITE, SAMPLE, "--min-accuracy", "0.6"]) == 1
    err = capsys.readouterr().err
    assert "sample-model-b accuracy 50% is below 60%" in err
    assert "sample-model-a" not in err
    assert main(["score", SUITE, SAMPLE, "--min-accuracy", "0.5"]) == 0


def test_cli_score_bad_min_accuracy(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["score", SUITE, SAMPLE, "--min-accuracy", "90"])
    assert "between 0 and 1" in capsys.readouterr().err


def test_cli_score_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["score", SUITE, SAMPLE, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["suite"] == "notes"
    assert [m["model"] for m in data["models"]] == ["sample-model-a", "sample-model-b"]
    assert data["models"][1]["cases_missing"] == ["no-tool-for-thanks"]


def test_cli_score_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert main(["score", SUITE, SAMPLE, "--github"]) == 0
    out = capsys.readouterr().out
    assert f"::error file={SAMPLE},title=sample-model-b save-title-only::" in out
    md = summary.read_text()
    assert "### mcp-lens score" in md and "### Wrong-tool picks" in md
    assert "| sample-model-b | `add_note` | `search_notes` | 1 |" in md


@pytest.mark.parametrize("which", ["suite", "results"])
def test_cli_score_bad_files(which: str, capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["score", "missing.yaml", SAMPLE] if which == "suite" else ["score", SUITE, "x.jsonl"]
    assert main(argv) == 2
    assert "error:" in capsys.readouterr().err


# Latency percentiles and cost.

PRICES = str(ROOT / "examples" / "notes.prices.yaml")


def test_p95_latency_nearest_rank(tmp_path: Path) -> None:
    records = [
        rec(c.id, c.tool, args=dict(c.args), latency_ms=float(i * 100))
        for i, c in enumerate(load_suite(SUITE), start=1)
    ]
    # Six cases: 100..600 ms. Nearest rank 95% of 6 is the 6th value.
    assert report_for(tmp_path, records).p95_latency_ms == 600.0
    assert report_for(tmp_path, [rec("search-trip", "x")]).p95_latency_ms is None


def test_cost_and_cost_per_pass() -> None:
    from mcp_lens.report import load_prices

    reports = build_report(load_suite(SUITE), load_results(SAMPLE), load_prices(PRICES))
    a = reports[0]
    assert a.model == "sample-model-a"
    tokens = a.tokens
    assert tokens is not None
    expected = (tokens[0] * 0.30 + tokens[1] * 2.50) / 1_000_000
    assert a.cost_usd == pytest.approx(expected)
    assert a.cost_per_pass_usd == pytest.approx(expected / a.passed)
    # sample-model-b has no token counts, so a cost would be a guess.
    assert reports[1].cost_usd is None
    assert reports[1].cost_per_pass_usd is None


def test_cost_needs_every_token_count(tmp_path: Path) -> None:
    from mcp_lens.report import Price

    records = [
        rec("search-trip", "search_notes", args={"query": "Goa trip"},
            input_tokens=100, output_tokens=10),
        rec("save-groceries", "add_note", input_tokens=100),
    ]  # fmt: skip
    suite = load_suite(SUITE)
    prices = {"m": Price(1.0, 1.0)}
    (report,) = build_report(suite, load_results(write(tmp_path, records)), prices)
    assert report.cost_usd is None


def test_cost_per_pass_with_no_passes(tmp_path: Path) -> None:
    from mcp_lens.report import Price

    records = [rec("search-trip", None, input_tokens=100, output_tokens=10)]
    suite = load_suite(SUITE)
    (report,) = build_report(suite, load_results(write(tmp_path, records)), {"m": Price(1, 1)})
    assert report.cost_usd == pytest.approx(110 / 1_000_000)
    assert report.cost_per_pass_usd is None


def test_no_price_means_no_cost(tmp_path: Path) -> None:
    records = [rec("search-trip", None, input_tokens=100, output_tokens=10)]
    assert report_for(tmp_path, records).cost_usd is None


@pytest.mark.parametrize(
    "text, message",
    [
        ("[]", "must map each model"),
        ("{}", "must map each model"),
        ("m: {input: 1}", "exactly 'input' and 'output'"),
        ("m: {input: 1, output: 2, cached: 3}", "exactly 'input' and 'output'"),
        ("m: {input: -1, output: 2}", "'input' must be a number >= 0"),
        ("m: {input: 1, output: yes}", "'output' must be a number >= 0"),
        ("m: [1, 2", "not valid yaml"),
    ],
)
def test_bad_prices(tmp_path: Path, text: str, message: str) -> None:
    from mcp_lens.report import load_prices

    path = tmp_path / "prices.yaml"
    path.write_text(text)
    with pytest.raises(ResultsError, match=message):
        load_prices(path)


def test_prices_from_json(tmp_path: Path) -> None:
    from mcp_lens.report import Price, load_prices

    path = tmp_path / "prices.json"
    path.write_text('{"m": {"input": 2, "output": 8}}')
    assert load_prices(path) == {"m": Price(2.0, 8.0)}


def test_dollars_formatting() -> None:
    from mcp_lens.report import dollars

    assert dollars(None) == "-"
    assert dollars(0.0012345) == "$0.0012"
    assert dollars(1234.5) == "$1,234.50"


def test_cli_score_with_prices(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["score", SUITE, SAMPLE, "--prices", PRICES]) == 0
    out = capsys.readouterr().out
    header = out.splitlines()[0]
    assert header.split()[-3:] == ["COST", "PER", "PASS"]
    assert out.splitlines()[1].split()[-2:] == ["$0.0010", "$0.0003"]
    assert "note: sample-model-b has results without token counts, so no cost" in out


def test_cli_score_without_prices_keeps_old_table(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["score", SUITE, SAMPLE]) == 0
    assert "COST" not in capsys.readouterr().out.splitlines()[0]


def test_cli_score_unpriced_model_note(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "prices.yaml"
    path.write_text("sample-model-a: {input: 1, output: 1}\n")
    assert main(["score", SUITE, SAMPLE, "--prices", str(path)]) == 0
    assert "note: no price for sample-model-b, so its cost is not shown" in capsys.readouterr().out


def test_cli_score_json_has_cost(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["score", SUITE, SAMPLE, "--prices", PRICES, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    a, b = data["models"]
    assert a["cost_usd"] > 0 and a["cost_per_pass_usd"] > a["cost_usd"] / 6
    assert a["p95_latency_ms"] is not None
    assert b["cost_usd"] is None


def test_cli_score_bad_prices(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "prices.yaml"
    path.write_text("m: {input: 1}\n")
    assert main(["score", SUITE, SAMPLE, "--prices", str(path)]) == 2
    assert "exactly 'input' and 'output'" in capsys.readouterr().err


def test_cli_score_github_with_prices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    main(["score", SUITE, SAMPLE, "--prices", PRICES, "--github"])
    assert "Per Pass" in summary.read_text()
