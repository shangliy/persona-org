"""Fixtures check the scorer only. They are not reviewer responses."""
import importlib.util
import json
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("calibration", ROOT / "benchmarks/architecture/calibration.py")
cal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cal)


def test_replay_keeps_the_two_historical_failures_separate():
    reports = cal.history()
    original, control = reports["first_judgments"], reports["format_diagnostic"]
    assert original["packets"] == 10 and original["typed_packets"] == 0
    assert original["disagreements"] == [] and original["comparable_pairs"] == 0
    assert control["typed_packets"] == 10
    assert control["disagreements"] == ["AutoResearch", "GTM", "README", "porg"]
    assert control["missing_reason"] == ["paper"]
    assert control["stable_with_reason"] == 0
    assert control["first_only"] == 7 and control["second_only"] == 0
    assert control["accuracy"] is None


@pytest.fixture
def run(tmp_path):
    folder = tmp_path / "run"
    cal.prepare(folder)
    return folder


def fill(run, mutate=None):
    for key, item in cal.packets().items():
        reply = {}
        for side in "AB":
            case = item[side]
            reply[side] = dict(verdict=case["expected"], quote=case["anchor"],
                               reason="The cited line addresses the supplied requirement.")
        if mutate:
            mutate(item, reply)
        (run / "responses" / f"{key}.json").write_text(json.dumps(reply))


def test_register_before_scoring_and_keep_missing_in_denominator(run):
    assert len(list((run / "prompts").glob("*.txt"))) == 20
    for file in (run / "prompts").glob("*.txt"):
        assert '"expected":' not in file.read_text() and '"anchor":' not in file.read_text()
    with pytest.raises(FileExistsError):
        cal.prepare(run)
    report = cal.score(run)
    assert report["cases"] == 20 and report["missing_packets"] == 20
    assert report["resolved"] == 0 and report["accuracy_on_resolved"] is None
    assert report["independent_acceptance"] is None


def test_control_key_can_pass_in_both_orders(run):
    fill(run)
    report = cal.score(run)
    assert report["resolved"] == report["correct"] == 20
    assert report["accuracy_on_resolved"] == 1
    assert report["correct_abstentions"] == 5
    assert set(report["families"]) == {"porg", "README", "paper", "AutoResearch", "GTM"}
    assert report["independent_acceptance"] is None


def test_first_position_bias_is_not_accuracy(run):
    def prefer_first(item, votes):
        votes["A"]["verdict"], votes["B"]["verdict"] = "PASS", "FAIL"
    fill(run, prefer_first)
    result = cal.score(run)
    assert result["order_conflicts"] == 20
    assert result["resolved"] == 0 and result["correct"] == 0


def test_consistent_wrong_answers_and_abstention_are_visible(run):
    def invert(item, votes):
        for vote in votes.values():
            vote["verdict"] = {"PASS": "FAIL", "FAIL": "PASS", "ABSTAIN": "PASS"}[vote["verdict"]]
    fill(run, invert)
    result = cal.score(run)
    assert result["resolved"] == 20 and result["correct"] == 0
    assert result["false_rejections"] > 0 and result["missed_defects"] > 0
    assert result["unsupported_decisions"] == 5


@pytest.mark.parametrize("field,value,issue", [
    ("verdict", True, "invalid_format"), ("reason", "   ", "missing_reason"),
    ("reason", "logic_bug", "missing_reason"), ("reason", ["why"], "invalid_format"),
    ("quote", "invented", "quote_not_found"),
])
def test_no_vote_credit_for_bad_responses(run, field, value, issue):
    fill(run, lambda item, votes: votes["A"].update({field: value}))
    report = cal.score(run)
    assert report["issues"][issue] == 20
    assert report["resolved"] == 0


def test_malformed_json_or_wrong_quote_cannot_drop_registered_cases(run):
    fill(run)
    key, item = next(iter(cal.packets().items()))
    path = run / "responses" / f"{key}.json"
    vote = json.loads(path.read_text())
    vote["A"]["quote"] = next(line for line in item["A"]["answer"].splitlines()
                             if line != item["A"]["anchor"])
    path.write_text(json.dumps(vote))
    assert cal.score(run)["issues"]["wrong_evidence"] == 1
    path.write_text("{")
    report = cal.score(run)
    assert report["resolved"] == 18 and report["cases"] == 20
    assert report["issues"]["invalid_format"] == 2


def test_modified_prompt_or_new_response_is_not_another_attempt(run):
    (run / "responses" / "retry.json").write_text("{}")
    with pytest.raises(ValueError, match="unexpected"):
        cal.score(run)
    (run / "responses" / "retry.json").unlink()
    next((run / "prompts").glob("*.txt")).write_text("different task")
    with pytest.raises(ValueError, match="prompt"):
        cal.score(run)


def test_private_history_rejects_changed_raw_data_or_projection(tmp_path):
    (tmp_path/"objects").mkdir()
    response = json.dumps({"A": False, "B": True, "reason": "A omits the command."})
    raw = json.dumps({"message": {"content": response}}).encode()
    row = dict(A=False, B=True, reason_present=True, raw=cal.sha(raw))
    path = tmp_path/"objects"/row["raw"]
    path.write_bytes(raw)
    cal.verify_raw(row, tmp_path)
    with pytest.raises(ValueError, match="projection"):
        cal.verify_raw(dict(row, A=True), tmp_path)
    path.write_bytes(b"{}")
    with pytest.raises(ValueError, match="Changed review"):
        cal.verify_raw(row, tmp_path)


def test_equivocation_or_schema_drift_cannot_earn_credit(run):
    fill(run)
    key = next(iter(cal.packets()))
    path = run / "responses" / f"{key}.json"
    path.write_text('{"A":null,' + path.read_text()[1:])
    report = cal.score(run)
    assert report["typed_votes"] == 38 and report["resolved"] == 18
    assert report["reference_counts"] == {"PASS": 7, "FAIL": 8, "ABSTAIN": 5}
    (run/"schema.json").write_text("{}")
    with pytest.raises(ValueError, match="schema"):
        cal.score(run)


def test_runner_pins_model_preserves_failed_calls_and_never_retries(tmp_path, monkeypatch):
    import io
    import urllib.request
    monkeypatch.syspath_prepend(str(ROOT / "benchmarks/architecture"))
    import run_calibration as trial

    model = trial.POLICY["critic"]
    digest = json.loads(cal.ARCHIVE.read_text())["paired-b"]["models"]["critic"]
    installed = {model: "changed"}
    def fake_tags(url, timeout):
        return io.BytesIO(json.dumps(dict(models=[dict(name=model, digest=installed[model])])).encode())

    calls = []
    def fake_chat(folder, kind, prompt, seed, *, schema):
        calls.append(prompt)
        assert schema == cal.SCHEMA and kind == "critic"
        return {"ok": False, "error": "timeout"}

    monkeypatch.setattr(urllib.request, "urlopen", fake_tags)
    monkeypatch.setattr(trial, "chat", fake_chat)
    run = tmp_path / "trial"
    with pytest.raises(ValueError, match="reviewer"):
        trial.run(run)
    assert not run.exists() and not calls
    installed[model] = digest
    result = trial.run(run)
    assert result["missing_packets"] == 20
    assert result["accuracy_on_resolved"] is None
    assert len(calls) == len(set(calls)) == 20
    with pytest.raises(FileExistsError):
        trial.run(run)
    assert len(calls) == 20
