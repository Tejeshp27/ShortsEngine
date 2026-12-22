# =============================================================
# The golden layout tests (docs/CLIP_MASTER_PLAN.md, section 9).
#
# Each case in tests/golden/expected.yaml is rendered through the real
# detection, renderer and quality gate; the detected layouts must match
# the expected ones and the gate must pass. Slow (about a minute per
# case), so it only runs when asked:  pytest -m golden
# Make the sources first:  python -m src.clips.golden sources
# Contact sheets and report: output/golden/
# =============================================================

import pytest

from src.clips import golden

pytestmark = pytest.mark.golden
SETTINGS = golden.load_cases()


def case_name(case):
    """Name each test after its golden case (shown by pytest)."""
    return case["name"]


@pytest.mark.parametrize("case", SETTINGS["cases"], ids=case_name)
def test_golden_case(case):
    """The case gets its expected layouts and passes the quality gate."""
    if not golden.source_path(case).is_file():
        pytest.skip("no source video; run `python -m src.clips.golden sources`")
    result = golden.run_case(case, SETTINGS["tolerance"], SETTINGS["min_segment"])
    assert result["layout_ok"], result["layout_problems"]
    assert result["gate_passed"], result["gate_problems"]


def test_the_gate_fails_a_deliberately_broken_render():
    """Phase 5 proof: a hidden 30% crop and captions over the face are caught, with reasons."""
    case = SETTINGS["cases"][0]
    if not golden.source_path(case).is_file():
        pytest.skip("no source video; run `python -m src.clips.golden sources`")
    result = golden.run_broken_proof(case["name"])
    assert not result["passed"]
    problems = " ".join(result["problems"])
    assert "cropped frame" in problems           # the pixel check saw the hidden crop
    assert "cover the facecam" in problems       # the captions sit on the face
