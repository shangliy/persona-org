from pathlib import Path
import runpy

import pytest

score = runpy.run_path(str(Path(__file__).parents[1] / "benchmarks/architecture/paired.py"))["score"]


def test_missing_pairs_and_regressions_stay_visible():
    assert score([])["review_coverage"] is None
    result = score([{"reviewed": True, "before": True, "after": False}, {"reviewed": False}])
    assert result["registered_per_arm"] == 2
    assert result["paired"] == {"before": 1, "after": 0, "tie": 0, "unresolved": 1}
    assert result["review_coverage"] == 0.5
    assert result["independent_acceptance"] is None
    with pytest.raises(ValueError):
        score([{"reviewed": True, "before": "true", "after": True}])


def test_swapping_labels_exposes_position_bias():
    module = runpy.run_path(str(Path(__file__).parents[1] / "benchmarks/architecture/paired.py"))
    sample = dict(A=True, B=False, reason="missing evidence in one")
    assert not module["stable"](sample, sample)
    assert module["stable"](sample, dict(sample, A=False, B=True))
    assert not module["stable"](sample, {})


@pytest.mark.parametrize("reason", ["   ", ["claim"], True, "logic_bug"])
def test_swap_requires_a_real_reason_string(reason):
    stable = runpy.run_path(str(Path(__file__).parents[1] / "benchmarks/architecture/paired.py"))["stable"]
    assert not stable(dict(A=True, B=False, reason=reason), dict(A=False, B=True, reason="No install step."))


def test_pair_scoring_never_accepts_truthy_status_strings():
    with pytest.raises(ValueError):
        score([dict(reviewed="false", before=True, after=False)])


def test_critic_request_constrains_types_before_generation(tmp_path, monkeypatch):
    import json
    import io
    import urllib.request
    module = runpy.run_path(str(Path(__file__).parents[1] / "benchmarks/architecture/paired.py"))
    sent = []

    def capture(request, timeout):
        sent.append(json.loads(request.data))
        return io.BytesIO(json.dumps(dict(message={"content": "{}"}, prompt_eval_count=2,
                                           eval_count=1, done_reason="stop")).encode())

    monkeypatch.setattr(urllib.request, "urlopen", capture)
    module["chat"](tmp_path/"capture", "critic", "Check the answers.", 1)
    assert len(sent) == 1
    assert sent[0]["format"] == module["POLICY"]["critic_schema"]
    assert sent[0]["format"]["properties"]["A"]["type"] == "boolean"
