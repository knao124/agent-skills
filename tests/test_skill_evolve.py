from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / "skills" / "skill-evolve"
LEDGER_SCRIPT = SKILL_DIR / "scripts" / "evolve_ledger.py"

DEFAULT_AXES = [
    "Output Quality & Structure",
    "Reproducibility & Gate Rigor",
    "Cross-Domain Versatility",
    "Visual / UX / Readability",
    "End-to-End Pipeline Coherence",
]


def run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(LEDGER_SCRIPT), *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=False,
    )


def make_scores(val: float = 8.0, axes: list[str] | None = None) -> dict[str, float]:
    return {axis: val for axis in (axes or DEFAULT_AXES)}


def write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def init_ledger(
    tmp_path: Path,
    *,
    gen_cases: list[str] | None = None,
    min_avg: float = 7.5,
    max_rounds: int = 5,
    min_gen_cases: int | None = None,
) -> Path:
    state = tmp_path / "ledger" / "state.json"
    cases = gen_cases if gen_cases is not None else ["Case B (Domain 1)", "Case C (Domain 2)"]
    cmd = [
        "init",
        "--state",
        str(state),
        "--skill",
        "skill-alpha",
        "--skill",
        "skill-beta",
        "--anchor",
        "Case A (Anchor)",
        "--anchor-min-avg",
        str(min_avg),
        "--max-rounds",
        str(max_rounds),
    ]
    if min_gen_cases is not None:
        cmd.extend(["--min-generalization-cases", str(min_gen_cases)])
    for case in cases:
        cmd.extend(["--generalization", case])
    res = run_cli(*cmd)
    assert res.returncode == 0, res.stderr
    return state


def base_round(round_num: int = 1, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "round": round_num,
        "phase": "anchor",
        "reviewer_id": f"child-critic-{round_num}",
        "read_only_verified": True,
        "cases_evaluated": ["Case A (Anchor)"],
        "scores": make_scores(8.0),
        "tests_passed": True,
        "visual_check": "pass",
        "hygiene_clean": True,
        "verdict": "NEEDS_IMPROVEMENT",
        "findings": [],
    }
    if round_num >= 2:
        data["dispositions"] = {}
    data.update(overrides)
    return data


def _init_git_repo(repo: Path) -> Any:
    repo.mkdir(parents=True, exist_ok=True)

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            text=True,
        )

    git("init", "-b", "main")
    git("config", "user.name", "Test Bot")
    git("config", "user.email", "test@example.com")
    return git


# ---------------------------------------------------------------------------
# 1. init subcommand tests (incl. R1-P1-3 overwrite guard & min_gen_cases)
# ---------------------------------------------------------------------------


def test_init_supports_multi_arg_and_repeatable_flags(tmp_path: Path) -> None:
    state = tmp_path / "nested" / "dir" / "ledger.json"
    res = run_cli(
        "init",
        "--state",
        str(state),
        "--skill",
        "skill-1",
        "skill-2",
        "--skill",
        "skill-3",
        "--anchor",
        "Case A",
        "--generalization",
        "Case B",
        "Case C",
        "--generalization",
        "Case D",
        "--max-rounds",
        "6",
        "--anchor-min-avg",
        "8.0",
    )
    assert res.returncode == 0, res.stderr
    data = json.loads(state.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0"
    assert data["skills"] == ["skill-1", "skill-2", "skill-3"]
    assert data["anchor_case"] == "Case A"
    assert data["generalization_cases"] == ["Case B", "Case C", "Case D"]
    assert data["axes"] == DEFAULT_AXES
    assert data["max_rounds"] == 6
    assert data["anchor_min_avg"] == 8.0
    assert data["min_generalization_cases"] == 2
    assert data["promotions"] == {}
    assert data["rounds"] == []
    assert data["created_at"].endswith("Z")


def test_init_rejects_overwrite_without_force_and_allows_with_force(tmp_path: Path) -> None:
    state = init_ledger(tmp_path)
    r1 = write_json(tmp_path / "r1.json", base_round(1))
    assert run_cli("record-round", "--state", str(state), "--input", str(r1)).returncode == 0

    # Without --force: must fail closed and preserve history (R1-P1-3 / P19)
    res_no_force = run_cli("init", "--state", str(state), "--skill", "s1", "--anchor", "A")
    assert res_no_force.returncode == 2
    assert "--force" in res_no_force.stderr
    assert len(json.loads(state.read_text(encoding="utf-8"))["rounds"]) == 1

    # With --force: succeeds and resets state
    res_force = run_cli("init", "--state", str(state), "--skill", "s1", "--anchor", "A", "--force")
    assert res_force.returncode == 0, res_force.stderr
    assert json.loads(state.read_text(encoding="utf-8"))["rounds"] == []


def test_init_custom_axes_and_validation_failures(tmp_path: Path) -> None:
    state = tmp_path / "custom.json"
    res = run_cli(
        "init",
        "--state",
        str(state),
        "--skill",
        "s1",
        "--anchor",
        "A",
        "--axis",
        "Accuracy",
        "Clarity",
        "--axis",
        "Speed",
        "--min-generalization-cases",
        "0",
    )
    assert res.returncode == 0, res.stderr
    loaded = json.loads(state.read_text(encoding="utf-8"))
    assert loaded["axes"] == ["Accuracy", "Clarity", "Speed"]
    assert loaded["min_generalization_cases"] == 0

    # Duplicate axis rejected
    assert (
        run_cli(
            "init",
            "--state",
            str(tmp_path / "dup.json"),
            "--skill",
            "s1",
            "--anchor",
            "A",
            "--axis",
            "Accuracy",
            "Accuracy",
        ).returncode
        != 0
    )

    # max-rounds < 1 rejected
    assert (
        run_cli("init", "--state", str(tmp_path / "mr.json"), "--skill", "s1", "--anchor", "A", "--max-rounds", "0").returncode
        != 0
    )

    # min-generalization-cases < 0 rejected
    assert (
        run_cli(
            "init",
            "--state",
            str(tmp_path / "mg.json"),
            "--skill",
            "s1",
            "--anchor",
            "A",
            "--min-generalization-cases",
            "-1",
        ).returncode
        != 0
    )

    # anchor-min-avg out of range or nan/inf rejected (P14)
    for bad_avg in ("-0.1", "10.5", "nan", "inf"):
        assert (
            run_cli(
                "init",
                "--state",
                str(tmp_path / f"avg_{bad_avg}.json"),
                "--skill",
                "s1",
                "--anchor",
                "A",
                "--anchor-min-avg",
                bad_avg,
            ).returncode
            != 0
        )

    # anchor duplicated in generalization rejected
    assert (
        run_cli(
            "init",
            "--state",
            str(tmp_path / "ov.json"),
            "--skill",
            "s1",
            "--anchor",
            "Case A",
            "--generalization",
            "Case A",
        ).returncode
        != 0
    )


# ---------------------------------------------------------------------------
# 2. record-round validation & adversarial bypass tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_id",
    [
        "self",
        "SELF",
        " builder ",
        "Author",
        "parent",
        "SAME",
        "",
        "self-review",
        "self_eval",
        "builder_agent",
        "builder-1",
        "parent-session",
        "author-check",
        "same-session",
        "self (r1)",
    ],
)
def test_record_round_rejects_self_and_compound_forbidden_reviewers(tmp_path: Path, bad_id: str) -> None:
    """R1-P1-1 / P04: reject exact and compound forbidden reviewer IDs."""
    state = init_ledger(tmp_path)
    inp = write_json(tmp_path / "r1.json", base_round(1, reviewer_id=bad_id))
    res = run_cli("record-round", "--state", str(state), "--input", str(inp))
    assert res.returncode == 2


@pytest.mark.parametrize("good_id", ["independent-critic-r1", "child-critic-1", "visual-critic-r2", "auditor_ext_3"])
def test_record_round_allows_valid_independent_reviewers(tmp_path: Path, good_id: str) -> None:
    state = init_ledger(tmp_path)
    inp = write_json(tmp_path / "r1.json", base_round(1, reviewer_id=good_id))
    res = run_cli("record-round", "--state", str(state), "--input", str(inp))
    assert res.returncode == 0, res.stderr


def test_record_round_enforces_sequential_and_max_rounds(tmp_path: Path) -> None:
    """R1-P1-3 / P08: enforce sequential rounds AND max_rounds unless --allow-over-max."""
    state = init_ledger(tmp_path, max_rounds=2)

    # Round 2 before round 1 -> rejected
    r2_early = write_json(tmp_path / "r2_early.json", base_round(2))
    assert run_cli("record-round", "--state", str(state), "--input", str(r2_early)).returncode == 2

    # Boolean True must not masquerade as int 1
    r_bool = write_json(tmp_path / "r_bool.json", base_round(1, round=True))
    assert run_cli("record-round", "--state", str(state), "--input", str(r_bool)).returncode == 2

    # Valid round 1 & round 2
    r1 = write_json(tmp_path / "r1.json", base_round(1))
    assert run_cli("record-round", "--state", str(state), "--input", str(r1)).returncode == 0
    assert run_cli("record-round", "--state", str(state), "--input", str(r1)).returncode == 2  # duplicate

    r2 = write_json(tmp_path / "r2.json", base_round(2))
    assert run_cli("record-round", "--state", str(state), "--input", str(r2)).returncode == 0

    # Round 3 exceeds max_rounds=2 -> rejected without --allow-over-max
    r3 = write_json(tmp_path / "r3.json", base_round(3))
    res_over = run_cli("record-round", "--state", str(state), "--input", str(r3))
    assert res_over.returncode == 2
    assert "max_rounds" in res_over.stderr

    # With explicit --allow-over-max -> accepted and remains valid on reload
    res_allow = run_cli("record-round", "--state", str(state), "--input", str(r3), "--allow-over-max")
    assert res_allow.returncode == 0, res_allow.stderr
    assert run_cli("check-gate", "--state", str(state), "--target", "generalization").returncode == 0


def test_record_round_rejects_malformed_and_nonfinite_scores(tmp_path: Path) -> None:
    state = init_ledger(tmp_path)

    # Missing axis
    missing = make_scores(8.0)
    del missing[DEFAULT_AXES[0]]
    assert (
        run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "m.json", base_round(1, scores=missing)))).returncode
        == 2
    )

    # Extra axis
    extra = make_scores(8.0)
    extra["Invented Axis"] = 9.0
    assert (
        run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "e.json", base_round(1, scores=extra)))).returncode
        == 2
    )

    # Boolean, string, out-of-range, and raw NaN/Infinity scores (P14)
    for label, raw_val in [("bool", "true"), ("str", '"8.0"'), ("neg", "-0.1"), ("hi", "10.01"), ("nan", "NaN"), ("inf", "Infinity"), ("ninf", "-Infinity")]:
        body = json.dumps(base_round(1)).replace("8.0", raw_val, 1)
        f = tmp_path / f"bad_{label}.json"
        f.write_text(body, encoding="utf-8")
        assert run_cli("record-round", "--state", str(state), "--input", str(f)).returncode == 2


@pytest.mark.parametrize(
    "case_name,override",
    [
        ("p0_present", {"findings": [{"id": "F1", "severity": "P0", "scope": "skill", "summary": "Blocker"}]}),
        ("p1_present", {"findings": [{"id": "F1", "severity": "P1", "scope": "skill", "summary": "Major"}]}),
        ("read_only_false", {"read_only_verified": False}),
        ("tests_failed", {"tests_passed": False}),
        ("visual_fail", {"visual_check": "fail"}),
        ("hygiene_dirty", {"hygiene_clean": False}),
    ],
)
def test_anti_rubber_stamp_rejects_invalid_pass_verdict(
    tmp_path: Path, case_name: str, override: dict[str, Any]
) -> None:
    state = init_ledger(tmp_path)
    payload = base_round(1, verdict="PASS", **override)
    res = run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / f"{case_name}.json", payload)))
    assert res.returncode == 2
    assert "anti-rubber-stamp" in res.stderr.lower()


def test_pass_verdict_allows_p2_and_visual_na_when_min_gen_zero(tmp_path: Path) -> None:
    state = init_ledger(tmp_path, gen_cases=[], min_gen_cases=0)
    payload = base_round(
        1,
        phase="final",
        verdict="PASS",
        visual_check="na",
        findings=[{"id": "R1-P2", "severity": "P2", "scope": "skill", "summary": "Minor polish", "promoted_to": "doc"}],
    )
    res = run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r1.json", payload)))
    assert res.returncode == 0, res.stderr
    gate = run_cli("check-gate", "--state", str(state), "--target", "ship")
    assert gate.returncode == 0
    assert json.loads(gate.stdout)["allowed"] is True


def test_disposition_tracking_prevents_silent_drop_whitespace_collision_and_carries_forward(tmp_path: Path) -> None:
    """R1-P1-1 / P15 + carry-forward across 3 rounds."""
    state = init_ledger(tmp_path)

    r1 = base_round(
        1,
        verdict="FAIL",
        findings=[
            {"id": "F-P0", "severity": "P0", "scope": "skill", "summary": "Gate bypass", "promoted_to": "gate"},
            {"id": "F-P1", "severity": "P1", "scope": "skill", "summary": "Edge defect", "promoted_to": "test"},
            {"id": "F-P2", "severity": "P2", "scope": "case", "summary": "Minor typo"},
        ],
    )
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r1.json", r1))).returncode == 0

    # Omitting dispositions key on round 2 -> rejected
    r2_no_disp = base_round(2)
    del r2_no_disp["dispositions"]
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r2_nd.json", r2_no_disp))).returncode == 2

    # Whitespace key collision ("F-P0" vs " F-P0 ") -> rejected (R1-P1-1 / P15)
    r2_ws = base_round(
        2,
        verdict="PASS",
        dispositions={"F-P0": "STILL_OPEN", " F-P0 ": "FIXED", "F-P1": "FIXED"},
    )
    res_ws = run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r2_ws.json", r2_ws)))
    assert res_ws.returncode == 2
    assert "duplicate" in res_ws.stderr.lower()

    # Silently dropping F-P1 -> rejected
    r2_drop = base_round(2, dispositions={"F-P0": "FIXED"})
    res_drop = run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r2_drop.json", r2_drop)))
    assert res_drop.returncode == 2
    assert "F-P1" in res_drop.stderr

    # Unknown ID -> rejected
    r2_unk = base_round(2, dispositions={"F-P0": "FIXED", "F-P1": "FIXED", "F-FAKE": "FIXED"})
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r2_unk.json", r2_unk))).returncode == 2

    # Valid R2: F-P0 FIXED, F-P1 PARTIAL, plus new R2-P1
    r2 = base_round(
        2,
        phase="generalization",
        verdict="NEEDS_IMPROVEMENT",
        cases_evaluated=["Case A (Anchor)", "Case B (Domain 1)"],
        scores=make_scores(8.4),
        dispositions={"F-P0": "FIXED", "F-P1": "PARTIAL"},
        findings=[{"id": "R2-P1", "severity": "P1", "scope": "skill", "summary": "Generalization gap", "promoted_to": "lint"}],
    )
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r2.json", r2))).returncode == 0

    # R3 dropping carried-forward F-P1 -> rejected
    r3_drop_carry = base_round(
        3,
        phase="final",
        verdict="PASS",
        cases_evaluated=["Case A (Anchor)", "Case B (Domain 1)", "Case C (Domain 2)"],
        scores=make_scores(9.2),
        dispositions={"R2-P1": "FIXED"},
    )
    res_carry = run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r3_bad.json", r3_drop_carry)))
    assert res_carry.returncode == 2
    assert "F-P1" in res_carry.stderr

    # Valid R3 closing both F-P1 and R2-P1 -> ship gate PASSES
    r3 = base_round(
        3,
        phase="final",
        verdict="PASS",
        cases_evaluated=["Case A (Anchor)", "Case B (Domain 1)", "Case C (Domain 2)"],
        scores=make_scores(9.5),
        dispositions={"F-P1": "FIXED", "R2-P1": "FIXED"},
    )
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r3.json", r3))).returncode == 0
    gate = run_cli("check-gate", "--state", str(state), "--target", "ship")
    assert gate.returncode == 0
    assert json.loads(gate.stdout)["allowed"] is True


# ---------------------------------------------------------------------------
# 3. check-gate & tampered-state tests (incl. R1-P0-2 & R1-P1-3)
# ---------------------------------------------------------------------------


def test_check_gate_generalization_blocks_fail_verdict_and_visual_fail(tmp_path: Path) -> None:
    """R1-P0-2 (P16) & R1-P1-3 (P05): generalization blocks FAIL verdict and visual_check='fail'."""
    state = init_ledger(tmp_path, min_avg=7.5)

    # Empty state blocks both gates
    for target in ("generalization", "ship"):
        res = run_cli("check-gate", "--state", str(state), "--target", target)
        assert res.returncode == 1
        assert json.loads(res.stdout)["allowed"] is False

    # R1: verdict='FAIL' with 0 findings and 9.5 scores -> generalization MUST block (P16)
    r1 = base_round(1, verdict="FAIL", scores=make_scores(9.5), visual_check="na")
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r1.json", r1))).returncode == 0
    g1 = run_cli("check-gate", "--state", str(state), "--target", "generalization")
    assert g1.returncode == 1
    assert any("FAIL" in r for r in json.loads(g1.stdout)["reasons"])

    # R2: visual_check='fail' with 0 findings and 8.5 scores -> generalization MUST block (P05)
    r2 = base_round(2, verdict="NEEDS_IMPROVEMENT", scores=make_scores(8.5), visual_check="fail")
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r2.json", r2))).returncode == 0
    g2 = run_cli("check-gate", "--state", str(state), "--target", "generalization")
    assert g2.returncode == 1
    assert any("visual_check" in r for r in json.loads(g2.stdout)["reasons"])

    # R3: visual_check='pass', avg=8.0, 0 P0, 1 P1 -> generalization PASSES, ship BLOCKED
    r3 = base_round(
        3,
        verdict="NEEDS_IMPROVEMENT",
        scores=make_scores(8.0),
        visual_check="pass",
        findings=[{"id": "R3-P1", "severity": "P1", "scope": "skill", "summary": "Minor edge"}],
    )
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r3.json", r3))).returncode == 0
    assert run_cli("check-gate", "--state", str(state), "--target", "generalization").returncode == 0
    assert run_cli("check-gate", "--state", str(state), "--target", "ship").returncode == 1


def test_check_gate_ship_blocks_low_avg_score_and_too_few_generalization_cases(tmp_path: Path) -> None:
    """R1-P0-2 (P06) & R1-P1-3 (P07): ship enforces avg_score >= anchor_min_avg and min_generalization_cases."""
    # P06: avg_score=0.0 < anchor_min_avg=7.5 -> ship MUST block even with verdict='PASS'
    state_low = init_ledger(tmp_path / "low", min_avg=7.5)
    r1_low = base_round(
        1,
        phase="final",
        verdict="PASS",
        cases_evaluated=["Case A (Anchor)", "Case B (Domain 1)", "Case C (Domain 2)"],
        scores=make_scores(0.0),
    )
    assert run_cli("record-round", "--state", str(state_low), "--input", str(write_json(tmp_path / "low_r1.json", r1_low))).returncode == 0
    ship_low = run_cli("check-gate", "--state", str(state_low), "--target", "ship")
    assert ship_low.returncode == 1
    assert any("anchor_min_avg" in r for r in json.loads(ship_low.stdout)["reasons"])

    # P07: 0 generalization cases with default min_generalization_cases=2 -> ship MUST block
    state_few = init_ledger(tmp_path / "few", gen_cases=[])
    r1_few = base_round(1, phase="final", verdict="PASS", cases_evaluated=["Case A (Anchor)"], scores=make_scores(9.5))
    assert run_cli("record-round", "--state", str(state_few), "--input", str(write_json(tmp_path / "few_r1.json", r1_few))).returncode == 0
    ship_few = run_cli("check-gate", "--state", str(state_few), "--target", "ship")
    assert ship_few.returncode == 1
    assert any("min_generalization_cases" in r for r in json.loads(ship_few.stdout)["reasons"])


def test_check_gate_ship_blocks_when_generalization_case_missing(tmp_path: Path) -> None:
    state = init_ledger(tmp_path, gen_cases=["Case B (Domain 1)", "Case C (Domain 2)"])
    r1 = base_round(
        1,
        phase="final",
        verdict="PASS",
        cases_evaluated=["Case A (Anchor)", "Case B (Domain 1)"],
        scores=make_scores(9.5),
    )
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r1.json", r1))).returncode == 0
    ship = run_cli("check-gate", "--state", str(state), "--target", "ship")
    assert ship.returncode == 1
    assert any("Case C (Domain 2)" in r for r in json.loads(ship.stdout)["reasons"])


def test_tampered_state_always_fails_closed_without_traceback(tmp_path: Path) -> None:
    """R1-P0-2 / P17: tampered reviewer_id, forged avg_score, or corrupt round exits 2 cleanly."""
    state = init_ledger(tmp_path)
    r1 = base_round(
        1,
        phase="final",
        verdict="PASS",
        cases_evaluated=["Case A (Anchor)", "Case B (Domain 1)", "Case C (Domain 2)"],
        scores=make_scores(9.0),
    )
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r1.json", r1))).returncode == 0
    original = json.loads(state.read_text(encoding="utf-8"))

    # Case 1: tampered reviewer_id = 'self'
    t_self = json.loads(json.dumps(original))
    t_self["rounds"][0]["reviewer_id"] = "self"
    p_self = write_json(tmp_path / "t_self.json", t_self)
    res_self = run_cli("check-gate", "--state", str(p_self), "--target", "ship")
    assert res_self.returncode == 2 and "Traceback" not in res_self.stderr

    # Case 2: tampered partial round {"round": 1}
    t_corrupt = json.loads(json.dumps(original))
    t_corrupt["rounds"] = [{"round": 1}]
    p_corrupt = write_json(tmp_path / "t_corrupt.json", t_corrupt)
    res_corrupt = run_cli("check-gate", "--state", str(p_corrupt), "--target", "ship")
    assert res_corrupt.returncode == 2 and "Traceback" not in res_corrupt.stderr

    # Case 3: tampered avg_score inconsistent with scores
    t_avg = json.loads(json.dumps(original))
    t_avg["rounds"][0]["avg_score"] = 10.0
    p_avg = write_json(tmp_path / "t_avg.json", t_avg)
    res_avg = run_cli("check-gate", "--state", str(p_avg), "--target", "ship")
    assert res_avg.returncode == 2 and "avg_score" in res_avg.stderr

    # Case 4: tampered unknown finding ID in promotions
    t_prom = json.loads(json.dumps(original))
    t_prom["promotions"] = {"GHOST-ID": {"promoted_to": "gate", "note": "", "recorded_at": "2026-01-01T00:00:00Z"}}
    p_prom = write_json(tmp_path / "t_prom.json", t_prom)
    res_prom = run_cli("check-gate", "--state", str(p_prom), "--target", "ship")
    assert res_prom.returncode == 2 and "GHOST-ID" in res_prom.stderr


# ---------------------------------------------------------------------------
# 4. record-promotion tests (R1-P1-5)
# ---------------------------------------------------------------------------


def test_record_promotion_updates_top_level_without_mutating_rounds(tmp_path: Path) -> None:
    state = init_ledger(tmp_path)
    r1 = base_round(
        1,
        verdict="FAIL",
        findings=[{"id": "R1-P0-1", "severity": "P0", "scope": "skill", "summary": "Diff blinding", "promoted_to": "none"}],
    )
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r1.json", r1))).returncode == 0
    rounds_before = json.loads(state.read_text(encoding="utf-8"))["rounds"]

    # Reject unknown finding ID
    bad = run_cli("record-promotion", "--state", str(state), "--finding", "UNKNOWN-99", "--promoted-to", "gate")
    assert bad.returncode == 2

    # Record valid promotion
    ok = run_cli(
        "record-promotion",
        "--state",
        str(state),
        "--finding",
        "R1-P0-1",
        "--promoted-to",
        "gate",
        "--note",
        "Hunk-aware diff parser + regression test",
    )
    assert ok.returncode == 0, ok.stderr

    loaded = json.loads(state.read_text(encoding="utf-8"))
    # Evaluator rounds MUST remain immutable!
    assert loaded["rounds"] == rounds_before
    assert loaded["promotions"]["R1-P0-1"]["promoted_to"] == "gate"
    assert loaded["promotions"]["R1-P0-1"]["note"] == "Hunk-aware diff parser + regression test"

    md = run_cli("render-summary", "--state", str(state)).stdout
    assert "Recorded Promotions" in md
    assert "`R1-P0-1`: `gate`" in md
    assert "Hunk-aware diff parser + regression test" in md


# ---------------------------------------------------------------------------
# 5. hygiene-scan tests (incl. R1-P0-1, R1-P1-2, R1-P2-1)
# ---------------------------------------------------------------------------


def test_hygiene_scan_fails_closed_on_missing_args_or_empty_terms(tmp_path: Path) -> None:
    target = tmp_path / "clean.txt"
    target.write_text("clean content\n", encoding="utf-8")

    assert run_cli("hygiene-scan", "--builtin-patterns").returncode == 2
    assert run_cli("hygiene-scan", "--paths", str(target)).returncode == 2
    empty_terms = tmp_path / "terms.txt"
    empty_terms.write_text("# comment only\n\n   \n", encoding="utf-8")
    assert run_cli("hygiene-scan", "--paths", str(target), "--terms-file", str(empty_terms)).returncode == 2
    assert run_cli("hygiene-scan", "--paths", str(tmp_path / "missing.txt"), "--builtin-patterns").returncode == 2


def test_hygiene_scan_files_dirs_terms_binary_skip_and_non_utf8_fallback(tmp_path: Path) -> None:
    """R1-P2-1 / P20: skip real binaries, scan cp932/Shift-JIS text files for ASCII leaks."""
    scan_dir = tmp_path / "workspace"
    scan_dir.mkdir()
    (scan_dir / "ok.md").write_text("Generic Case A benchmark documentation.\n", encoding="utf-8")
    (scan_dir / "blob.bin").write_bytes(b"\x00\x01\x02SecretProject\x00")
    for hidden in (".git", "__pycache__"):
        d = scan_dir / hidden
        d.mkdir()
        (d / "ignored.txt").write_text("SecretProject\n", encoding="utf-8")

    terms_file = tmp_path / "forbidden.txt"
    terms_file.write_text("# forbidden list\nSecretProject\n\nConfidentialAlpha\n", encoding="utf-8")

    clean_res = run_cli("hygiene-scan", "--paths", str(scan_dir), "--terms-file", str(terms_file))
    assert clean_res.returncode == 0, clean_res.stderr
    assert json.loads(clean_res.stdout) == {"clean": True, "hits": []}

    # Non-UTF-8 (cp932) file containing an ASCII AWS key must be caught!
    aws_key = "AK" + "IA" + "0123456789ABCDEF"
    sjis_file = tmp_path / "sjis_leak.txt"
    sjis_file.write_bytes(("機密情報 " + aws_key + "\n").encode("cp932"))
    sjis_res = run_cli("hygiene-scan", "--paths", str(sjis_file), "--builtin-patterns")
    assert sjis_res.returncode == 1
    assert json.loads(sjis_res.stdout)["hits"][0]["pattern"] == "builtin:secret_aws_akia"


def test_hygiene_scan_builtin_patterns_domain_neutral_and_modern_secrets(tmp_path: Path) -> None:
    """R1-P1-2 / P12: domain-agnostic built-in patterns (no M&A FP) + modern secret/path formats."""
    # Non-M&A e-commerce / supply-chain Japanese doc MUST pass --builtin-patterns!
    ecom_file = tmp_path / "ecom.md"
    ecom_file.write_text("受注システムで" + "未" + "納品ステータスと" + "提示" + "価格を検証する手順。\n", encoding="utf-8")
    ecom_res = run_cli("hygiene-scan", "--paths", str(ecom_file), "--builtin-patterns")
    assert ecom_res.returncode == 0, ecom_res.stdout
    assert json.loads(ecom_res.stdout)["clean"] is True

    # All modern secret & home-path formats MUST be caught!
    samples = [
        ("/Us" + "ers/demo_user/secret.yaml", "builtin:local_home_path_unix"),
        ("C:\\Us" + "ers\\demo_user\\secret.yaml", "builtin:local_home_path_windows"),
        ("c:\\us" + "ers\\demo_user\\secret.env", "builtin:local_home_path_windows"),
        ("C:/Us" + "ers/demo_user/secret.env", "builtin:local_home_path_windows"),
        ("AK" + "IA" + "0123456789ABCDEF", "builtin:secret_aws_akia"),
        ("gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1", "builtin:secret_github_token"),
        ("git" + "hub_pat_" + "11ABCDEFG0123456789_abcdefghijklmnop", "builtin:secret_github_token"),
        ("s" + "k-" + "A1b2C3d4E5f6G7h8I9j0K1", "builtin:secret_api_sk_key"),
        ("s" + "k-proj-" + "aBcDeFgHiJkLmNoPqRsTuVwXyZ123456", "builtin:secret_api_sk_key"),
        ("s" + "k-ant-api03-" + "aBcDeFgHiJkLmNoPqRsTuVwXyZ123456", "builtin:secret_api_sk_key"),
        ("-----BE" + "GIN RSA PRIVATE KEY-----", "builtin:secret_private_key_pem"),
    ]
    leak_file = tmp_path / "modern_leaks.txt"
    leak_file.write_text("\n".join(text for text, _ in samples) + "\n", encoding="utf-8")
    res = run_cli("hygiene-scan", "--paths", str(leak_file), "--builtin-patterns")
    assert res.returncode == 1
    report = json.loads(res.stdout)
    assert len(report["hits"]) == len(samples)
    for idx, (_, expected_pat) in enumerate(samples, 1):
        matching = [h for h in report["hits"] if h["line"] == idx and h["pattern"] == expected_pat]
        assert matching, f"Line {idx} did not match expected pattern {expected_pat}: {report['hits']}"


def test_hygiene_scan_git_diff_hunk_blinding_untracked_unicode_and_flag_injection(tmp_path: Path) -> None:
    """R1-P0-1 (P09, P10, P11, P13): hunk-aware parser, untracked files, quotepath=false, flag injection."""
    repo = tmp_path / "repo"
    git = _init_git_repo(repo)

    doc = repo / "doc.md"
    doc.write_text("line 1\n", encoding="utf-8")
    git("add", "doc.md")
    git("commit", "-m", "init")
    git("checkout", "-b", "feat/probes")

    # P13: Git flag injection MUST be rejected with exit 2 and never write file!
    pwn_file = tmp_path / "pwn..txt"
    for bad_ref in (f"--output={pwn_file}", "-n", "main..--output=x", "--foo...HEAD", "main..HEAD..extra"):
        res_inj = run_cli("hygiene-scan", "--git-diff", bad_ref, "--repo", str(repo), "--builtin-patterns")
        assert res_inj.returncode == 2
    assert not pwn_file.exists()

    # P10: Added '++ SecretAlpha' and '++ /dev/null' followed by leaks MUST NOT blind parser!
    aws_key = "AK" + "IA" + "0123456789ABCDEF"
    doc.write_text(f"line 1\n++ /dev/null\n++ SecretAlpha\nSecretBeta\n{aws_key}\n", encoding="utf-8")
    res_p10 = run_cli(
        "hygiene-scan",
        "--git-diff",
        "main",
        "--repo",
        str(repo),
        "--term",
        "SecretAlpha",
        "--term",
        "SecretBeta",
        "--builtin-patterns",
    )
    assert res_p10.returncode == 1
    p10_hits = json.loads(res_p10.stdout)["hits"]
    p10_patterns = {h["pattern"] for h in p10_hits}
    assert p10_patterns == {"term:SecretAlpha", "term:SecretBeta", "builtin:secret_aws_akia"}
    assert all(h["source"] == "git-diff:doc.md" for h in p10_hits)

    # Restore clean doc.md
    doc.write_text("line 1\n", encoding="utf-8")

    # P09: Untracked new file with leaks MUST be caught by --git-diff main!
    untracked = repo / "untracked_new.md"
    fake_home = "/Us" + "ers/alice/private.txt"
    untracked.write_text(f"SecretClientCorp {aws_key} {fake_home}\n", encoding="utf-8")
    res_p09 = run_cli(
        "hygiene-scan",
        "--git-diff",
        "main",
        "--repo",
        str(repo),
        "--term",
        "SecretClientCorp",
        "--builtin-patterns",
    )
    assert res_p09.returncode == 1
    p09_hits = json.loads(res_p09.stdout)["hits"]
    assert len(p09_hits) == 3
    assert all(h["source"] == "git-untracked:untracked_new.md" for h in p09_hits)
    untracked.unlink()

    # P11 / R1-P2-1: Non-ASCII filename renders cleanly without octal escaping!
    jp_file = repo / "日本語ファイル.md"
    jp_file.write_text("LeakyTermHere\n", encoding="utf-8")
    git("add", "日本語ファイル.md")
    git("commit", "-m", "add jp file")
    res_p11 = run_cli("hygiene-scan", "--git-diff", "main", "--repo", str(repo), "--term", "LeakyTermHere")
    assert res_p11.returncode == 1
    p11_hits = json.loads(res_p11.stdout)["hits"]
    assert p11_hits[0]["source"] == "git-diff:日本語ファイル.md"

    # Explicit A...B range works and scans only committed range
    res_range = run_cli("hygiene-scan", "--git-diff", "main...HEAD", "--repo", str(repo), "--term", "LeakyTermHere")
    assert res_range.returncode == 1


# ---------------------------------------------------------------------------
# 6. render-summary (incl. R1-P1-4 Markdown injection) & --selftest
# ---------------------------------------------------------------------------


def test_render_summary_escapes_markdown_table_and_heading_injection(tmp_path: Path) -> None:
    """R1-P1-4 / P18: pipes, newlines, and backticks never break tables or inject headings."""
    state = tmp_path / "md_inj.json"
    res_init = run_cli(
        "init",
        "--state",
        str(state),
        "--skill",
        "s`injected`",
        "--anchor",
        "Case A | FakeCol",
        "--axis",
        "Axis | One",
        "Axis\nTwo",
        "--min-generalization-cases",
        "0",
    )
    assert res_init.returncode == 0, res_init.stderr

    r1 = {
        "round": 1,
        "phase": "anchor",
        "reviewer_id": "critic|1",
        "read_only_verified": True,
        "cases_evaluated": ["Case A | FakeCol"],
        "scores": {"Axis | One": 9.0, "Axis\nTwo": 9.0},
        "tests_passed": True,
        "visual_check": "na",
        "hygiene_clean": True,
        "verdict": "NEEDS_IMPROVEMENT",
        "findings": [{"id": "F1", "severity": "P1", "scope": "skill", "summary": "Line1\n## Injected Heading"}],
        "dispositions": {},
    }
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r1.json", r1))).returncode == 0
    assert (
        run_cli(
            "record-promotion",
            "--state",
            str(state),
            "--finding",
            "F1",
            "--promoted-to",
            "gate",
            "--note",
            "Note1 | pipe\n## Fake Promo Heading",
        ).returncode
        == 0
    )

    md_res = run_cli("render-summary", "--state", str(state))
    assert md_res.returncode == 0, md_res.stderr
    md_lines = md_res.stdout.splitlines()

    # No injected Markdown heading lines
    assert not any(line.startswith("## Injected Heading") for line in md_lines)
    assert not any(line.startswith("## Fake Promo Heading") for line in md_lines)

    # Unescaped pipe counts match exact column counts in both tables
    unescaped_pipe = re.compile(r"(?<!\\)\|")
    r1_rows = [line for line in md_lines if line.startswith("| R1 |")]
    assert len(r1_rows) == 1
    assert len(unescaped_pipe.findall(r1_rows[0])) == 9

    axis_rows = [line for line in md_lines if line.startswith("| Axis")]
    assert len(axis_rows) == 3  # header + 2 sanitized axis rows
    for row in axis_rows:
        assert len(unescaped_pipe.findall(row)) == 4


def test_render_summary_empty_and_multi_round(tmp_path: Path) -> None:
    state = init_ledger(tmp_path, gen_cases=["Case B", "Case C"])

    empty_res = run_cli("render-summary", "--state", str(state))
    assert empty_res.returncode == 0
    assert "No evaluation rounds recorded yet." in empty_res.stdout
    assert "BLOCKED" in empty_res.stdout

    r1 = base_round(
        1,
        verdict="NEEDS_IMPROVEMENT",
        scores=make_scores(7.0),
        findings=[{"id": "R1-P1", "severity": "P1", "scope": "skill", "summary": "Fix lint"}],
    )
    r2 = base_round(
        2,
        phase="final",
        verdict="PASS",
        cases_evaluated=["Case A (Anchor)", "Case B", "Case C"],
        scores=make_scores(9.2),
        dispositions={"R1-P1": "FIXED"},
    )
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r1.json", r1))).returncode == 0
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r2.json", r2))).returncode == 0

    out_md = tmp_path / "out" / "summary.md"
    res = run_cli("render-summary", "--state", str(state), "--out", str(out_md))
    assert res.returncode == 0
    md = out_md.read_text(encoding="utf-8")
    assert "Delta (R1->R2)" in md
    assert "+2.20" in md
    assert "| R1 | anchor | `child-critic-1` |" in md
    assert "| R2 | final | `child-critic-2` |" in md
    assert "- **`ship`**: **PASS**" in md
    assert "Open P0/P1 findings: **None (0)**" in md


def test_evolve_ledger_selftest_passes() -> None:
    res = run_cli("--selftest")
    assert res.returncode == 0, res.stderr
    assert "SELFTEST OK" in res.stdout


# ---------------------------------------------------------------------------
# 7. skills/skill-evolve/ structural & hygiene integrity tests
# ---------------------------------------------------------------------------


def _parse_frontmatter(skill_md: Path) -> dict[str, Any]:
    text = skill_md.read_text(encoding="utf-8")
    assert text.startswith("---\n"), "SKILL.md must start with YAML frontmatter"
    parts = text.split("---\n", 2)
    assert len(parts) >= 3, "SKILL.md frontmatter must be closed with ---"
    fm = yaml.safe_load(parts[1])
    assert isinstance(fm, dict)
    return fm


def test_skill_evolve_structure_and_frontmatter() -> None:
    skill_md = SKILL_DIR / "SKILL.md"
    assert skill_md.is_file()
    fm = _parse_frontmatter(skill_md)
    assert fm.get("name") == "skill-evolve"
    desc = fm.get("description")
    assert isinstance(desc, str) and 20 <= len(desc) <= 1024
    assert fm.get("license") == "MIT"

    assert (SKILL_DIR / "references" / "evaluator-brief-template.md").is_file()
    assert (SKILL_DIR / "references" / "rubric-and-gates.md").is_file()
    assert LEDGER_SCRIPT.is_file()
    assert os.access(LEDGER_SCRIPT, os.X_OK), "evolve_ledger.py must be executable"


def test_skill_evolve_evals_and_repo_hooks() -> None:
    triggers = json.loads((SKILL_DIR / "evals" / "trigger-queries.json").read_text(encoding="utf-8"))
    assert isinstance(triggers, list)
    positives = [item for item in triggers if item.get("should_trigger") is True]
    negatives = [item for item in triggers if item.get("should_trigger") is False]
    assert len(positives) >= 8
    assert len(negatives) >= 8

    evals = json.loads((SKILL_DIR / "evals" / "evals.json").read_text(encoding="utf-8"))
    assert evals.get("skill_name") == "skill-evolve"
    assert isinstance(evals.get("evals"), list) and len(evals["evals"]) >= 3

    sync_sh = (REPO_ROOT / "scripts" / "sync-skills.sh").read_text(encoding="utf-8")
    assert "skill-evolve" in sync_sh
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "`skill-evolve`" in readme
    assert "gh skill preview knao124/agent-skills skill-evolve" in readme


def test_skill_evolve_directory_passes_builtin_hygiene_scan() -> None:
    res = run_cli("hygiene-scan", "--paths", str(SKILL_DIR), str(Path(__file__)), "--builtin-patterns")
    assert res.returncode == 0, f"Hygiene hits detected:\n{res.stdout}\n{res.stderr}"
    assert json.loads(res.stdout)["clean"] is True


def test_evaluator_brief_template_three_round_examples_replay_end_to_end(tmp_path: Path) -> None:
    """R1-P1-5 / P01: verify all 3 JSON examples in evaluator-brief-template.md replay cleanly."""
    brief = (SKILL_DIR / "references" / "evaluator-brief-template.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)\n```", brief, flags=re.DOTALL)
    assert len(blocks) == 3, f"Expected 3 JSON examples in evaluator-brief-template.md, got {len(blocks)}"
    rounds = [json.loads(b) for b in blocks]

    state = tmp_path / "doc_replay.json"
    assert (
        run_cli(
            "init",
            "--state",
            str(state),
            "--skill",
            "doc-skill",
            "--anchor",
            "Case A (Anchor)",
            "--generalization",
            "Case B (Non-Listed Manufacturing)",
            "--generalization",
            "Case C (Multi-Store Service)",
        ).returncode
        == 0
    )

    # R1 Anchor FAIL -> generalization gate BLOCKED
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r1.json", rounds[0]))).returncode == 0
    assert run_cli("check-gate", "--state", str(state), "--target", "generalization").returncode == 1
    assert run_cli("record-promotion", "--state", str(state), "--finding", "R1-P0-1", "--promoted-to", "gate", "--note", "Added gate").returncode == 0

    # R2 Anchor NEEDS_IMPROVEMENT -> generalization gate PASS, ship gate BLOCKED
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r2.json", rounds[1]))).returncode == 0
    assert run_cli("check-gate", "--state", str(state), "--target", "generalization").returncode == 0
    assert run_cli("check-gate", "--state", str(state), "--target", "ship").returncode == 1
    assert run_cli("record-promotion", "--state", str(state), "--finding", "R1-P1-1", "--promoted-to", "lint", "--note", "Added lint").returncode == 0

    # R3 Final PASS across all 3 cases -> ship gate PASS
    assert run_cli("record-round", "--state", str(state), "--input", str(write_json(tmp_path / "r3.json", rounds[2]))).returncode == 0
    assert run_cli("check-gate", "--state", str(state), "--target", "ship").returncode == 0
    assert run_cli("render-summary", "--state", str(state)).returncode == 0
