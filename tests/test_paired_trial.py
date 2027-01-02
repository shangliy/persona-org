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
