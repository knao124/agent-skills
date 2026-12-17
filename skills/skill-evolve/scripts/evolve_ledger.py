#!/usr/bin/env python3
"""Deterministic state ledger, gate checker, and hygiene scanner for skill-evolve.

Python 3.10+ stdlib only. Fails closed on malformed, incomplete, or adversarial inputs.

Subcommands:
  init              Initialize a new skill-evolve ledger state JSON file.
  record-round      Validate and append a sequential independent evaluation round.
  record-promotion  Record Builder Phase 4 promotion metadata without mutating rounds.
  check-gate        Evaluate `generalization` or `ship` promotion/exit gates.
  hygiene-scan      Scan files/dirs and/or git diff (+ untracked) for forbidden leaks.
  render-summary    Render a Markdown progress & gate summary from the ledger.
  --selftest        Run built-in self-contained verification tests.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"

DEFAULT_AXES: tuple[str, ...] = (
    "Output Quality & Structure",
    "Reproducibility & Gate Rigor",
    "Cross-Domain Versatility",
    "Visual / UX / Readability",
    "End-to-End Pipeline Coherence",
)

ALLOWED_PHASES = frozenset({"anchor", "generalization", "final"})
FORBIDDEN_REVIEWER_IDS = frozenset({"self", "builder", "author", "parent", "same"})
ALLOWED_VISUAL_CHECKS = frozenset({"pass", "fail", "na"})
ALLOWED_VERDICTS = frozenset({"PASS", "NEEDS_IMPROVEMENT", "FAIL"})
ALLOWED_SEVERITIES = frozenset({"P0", "P1", "P2"})
ALLOWED_SCOPES = frozenset({"skill", "case"})
ALLOWED_PROMOTED_TO = frozenset({"gate", "lint", "test", "doc", "parity", "none"})
ALLOWED_DISPOSITIONS = frozenset({"FIXED", "PARTIAL", "STILL_OPEN"})

SKIP_DIRS = frozenset({".git", "__pycache__"})
DIFF_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
REVIEWER_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")


def _build_builtin_patterns() -> list[tuple[str, re.Pattern[str]]]:
    """Return strictly domain-agnostic hygiene patterns (home paths & secrets)."""
    return [
        ("builtin:local_home_path_unix", re.compile(r"(?<![A-Za-z]:)/(?:Users|home)/[A-Za-z0-9._-]+/")),
        ("builtin:local_home_path_windows", re.compile(r"[A-Za-z]:[/\\]Users[/\\][A-Za-z0-9._-]+[/\\]", re.IGNORECASE)),
        ("builtin:secret_aws_akia", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
        ("builtin:secret_github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
        ("builtin:secret_api_sk_key", re.compile(r"\bsk-(?:proj-|ant-api\d+-)?[A-Za-z0-9_-]{20,}\b")),
        ("builtin:secret_private_key_pem", re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    ]


BUILTIN_PATTERNS: list[tuple[str, re.Pattern[str]]] = _build_builtin_patterns()


class LedgerError(ValueError):
    """Raised when input, state, or invariants fail closed."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _flatten_args(groups: list[list[str]] | None) -> list[str]:
    if not groups:
        return []
    out: list[str] = []
    for group in groups:
        out.extend(group)
    return out


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _validate_unique_non_empty_strings(items: Any, field_name: str, *, allow_empty: bool = False) -> list[str]:
    if not isinstance(items, list):
        raise LedgerError(f"{field_name} must be a list of strings")
    cleaned: list[str] = []
    seen: set[str] = set()
    for idx, raw in enumerate(items):
        if not isinstance(raw, str) or not raw.strip():
            raise LedgerError(f"{field_name}[{idx}] must be a non-empty string")
        val = raw.strip()
        if val in seen:
            raise LedgerError(f"{field_name} contains duplicate entry: {val!r}")
        seen.add(val)
        cleaned.append(val)
    if not allow_empty and not cleaned:
        raise LedgerError(f"{field_name} must not be empty")
    return cleaned


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.tmp.",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    if not path.exists():
        raise LedgerError(f"{label} file not found: {path}")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LedgerError(f"Failed to read {label} file {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LedgerError(f"{label} file {path} contains invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LedgerError(f"{label} JSON must be an object")
    return data


def _collect_finding_index(rounds: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for rnd in rounds:
        rnum = rnd["round"]
        for finding in rnd.get("findings", []):
            fid = finding["id"]
            index[fid] = {
                "id": fid,
                "severity": finding["severity"],
                "scope": finding["scope"],
                "summary": finding["summary"],
                "promoted_to": finding.get("promoted_to", "none"),
                "introduced_round": rnum,
            }
    return index


def _compute_open_p0_p1(rounds: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Compute all P0/P1 findings still open after the given sequence of rounds.

    Tracks:
      - Every P0/P1 introduced in a round.
      - Removes a finding when a subsequent round marks its disposition as FIXED.
      - Keeps (or re-tracks) any P0/P1 whose latest recorded disposition is PARTIAL or STILL_OPEN.
    """
    finding_index = _collect_finding_index(rounds)
    open_map: dict[str, dict[str, Any]] = {}

    for rnd in rounds:
        rnum = rnd["round"]
        dispositions = rnd.get("dispositions", {})
        for fid, disp in dispositions.items():
            if disp == "FIXED":
                open_map.pop(fid, None)
            elif disp in {"PARTIAL", "STILL_OPEN"}:
                meta = finding_index.get(fid)
                if meta and meta["severity"] in {"P0", "P1"}:
                    entry = dict(meta)
                    entry["status"] = disp
                    entry["last_round"] = rnum
                    open_map[fid] = entry

        for finding in rnd.get("findings", []):
            if finding["severity"] in {"P0", "P1"}:
                open_map[finding["id"]] = {
                    "id": finding["id"],
                    "severity": finding["severity"],
                    "scope": finding["scope"],
                    "summary": finding["summary"],
                    "promoted_to": finding.get("promoted_to", "none"),
                    "introduced_round": rnum,
                    "status": "OPEN",
                    "last_round": rnum,
                }

    return open_map


def _validate_reviewer_id(raw_reviewer_id: Any) -> str:
    if not isinstance(raw_reviewer_id, str) or not raw_reviewer_id.strip():
        raise LedgerError("reviewer_id must be a non-empty string")
    reviewer_clean = raw_reviewer_id.strip()
    tokens = [tok for tok in REVIEWER_TOKEN_SPLIT_RE.split(reviewer_clean.lower()) if tok]
    if not tokens:
        raise LedgerError(f"reviewer_id {reviewer_clean!r} must contain alphanumeric characters")
    bad_tokens = sorted(tok for tok in set(tokens) if tok in FORBIDDEN_REVIEWER_IDS)
    if bad_tokens:
        raise LedgerError(
            f"reviewer_id {reviewer_clean!r} is forbidden (independent evaluator required; "
            f"matched disallowed token(s): {bad_tokens})"
        )
    return reviewer_clean


def _validate_and_normalize_round(
    state: dict[str, Any],
    payload: dict[str, Any],
    *,
    allow_over_max: bool = False,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise LedgerError("round entry must be an object")

    prior_rounds: list[dict[str, Any]] = state["rounds"]
    expected_round = len(prior_rounds) + 1

    round_num = payload.get("round")
    if not _is_strict_int(round_num) or round_num != expected_round:
        raise LedgerError(f"round must be sequential integer {expected_round}, got {round_num!r}")

    if expected_round > state["max_rounds"] and not allow_over_max:
        raise LedgerError(
            f"round {expected_round} exceeds max_rounds ({state['max_rounds']}); "
            "escalate to user or pass --allow-over-max after explicit user approval"
        )

    phase = payload.get("phase")
    if not isinstance(phase, str) or phase not in ALLOWED_PHASES:
        raise LedgerError(f"phase must be one of {sorted(ALLOWED_PHASES)}, got {phase!r}")

    reviewer_clean = _validate_reviewer_id(payload.get("reviewer_id"))

    read_only_verified = payload.get("read_only_verified")
    if not isinstance(read_only_verified, bool):
        raise LedgerError("read_only_verified must be a strict boolean")

    cases_evaluated = _validate_unique_non_empty_strings(payload.get("cases_evaluated"), "cases_evaluated")

    scores = payload.get("scores")
    if not isinstance(scores, dict):
        raise LedgerError("scores must be an object mapping every configured axis to a score in [0.0, 10.0]")
    expected_axes = set(state["axes"])
    actual_axes = set(scores.keys())
    if actual_axes != expected_axes:
        missing = sorted(expected_axes - actual_axes)
        extra = sorted(actual_axes - expected_axes)
        raise LedgerError(f"scores keys must exactly match configured axes (missing={missing}, extra={extra})")

    normalized_scores: dict[str, float] = {}
    for axis in state["axes"]:
        val = scores[axis]
        if not _is_strict_number(val):
            raise LedgerError(f"scores[{axis!r}] must be an int or float (not bool), got {val!r}")
        fval = float(val)
        if not (0.0 <= fval <= 10.0):
            raise LedgerError(f"scores[{axis!r}] must be within [0.0, 10.0], got {fval}")
        normalized_scores[axis] = round(fval, 2)
    avg_score = round(sum(normalized_scores.values()) / len(normalized_scores), 2)

    if "avg_score" in payload:
        stored_avg = payload["avg_score"]
        if not _is_strict_number(stored_avg) or round(float(stored_avg), 2) != avg_score:
            raise LedgerError(
                f"stored avg_score {stored_avg!r} does not match computed score average {avg_score:.2f}"
            )

    tests_passed = payload.get("tests_passed")
    if not isinstance(tests_passed, bool):
        raise LedgerError("tests_passed must be a strict boolean")

    visual_check = payload.get("visual_check")
    if not isinstance(visual_check, str) or visual_check not in ALLOWED_VISUAL_CHECKS:
        raise LedgerError(f"visual_check must be one of {sorted(ALLOWED_VISUAL_CHECKS)}, got {visual_check!r}")

    hygiene_clean = payload.get("hygiene_clean")
    if not isinstance(hygiene_clean, bool):
        raise LedgerError("hygiene_clean must be a strict boolean")

    verdict = payload.get("verdict")
    if not isinstance(verdict, str) or verdict not in ALLOWED_VERDICTS:
        raise LedgerError(f"verdict must be one of {sorted(ALLOWED_VERDICTS)}, got {verdict!r}")

    raw_findings = payload.get("findings")
    if not isinstance(raw_findings, list):
        raise LedgerError("findings must be a list of finding objects")

    prior_index = _collect_finding_index(prior_rounds)
    prior_all_ids = set(prior_index.keys())
    seen_new_ids: set[str] = set()
    normalized_findings: list[dict[str, str]] = []

    for idx, item in enumerate(raw_findings):
        if not isinstance(item, dict):
            raise LedgerError(f"findings[{idx}] must be an object")
        raw_id = item.get("id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise LedgerError(f"findings[{idx}].id must be a non-empty string")
        fid = raw_id.strip()
        if fid in seen_new_ids:
            raise LedgerError(f"findings contains duplicate id within round: {fid!r}")
        if fid in prior_all_ids:
            raise LedgerError(f"findings[{idx}].id {fid!r} duplicates a finding ID from a prior round")
        seen_new_ids.add(fid)

        sev = item.get("severity")
        if not isinstance(sev, str) or sev not in ALLOWED_SEVERITIES:
            raise LedgerError(f"findings[{idx}].severity must be one of {sorted(ALLOWED_SEVERITIES)}, got {sev!r}")

        scope = item.get("scope")
        if not isinstance(scope, str) or scope not in ALLOWED_SCOPES:
            raise LedgerError(f"findings[{idx}].scope must be one of {sorted(ALLOWED_SCOPES)}, got {scope!r}")

        summary = item.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise LedgerError(f"findings[{idx}].summary must be a non-empty string")

        promoted_to = item.get("promoted_to", "none")
        if not isinstance(promoted_to, str) or promoted_to not in ALLOWED_PROMOTED_TO:
            raise LedgerError(
                f"findings[{idx}].promoted_to must be one of {sorted(ALLOWED_PROMOTED_TO)}, got {promoted_to!r}"
            )

        normalized_findings.append(
            {
                "id": fid,
                "severity": sev,
                "scope": scope,
                "summary": summary.strip(),
                "promoted_to": promoted_to,
            }
        )

    # Dispositions validation & carry-forward enforcement
    if round_num == 1:
        raw_dispositions = payload.get("dispositions", {})
    else:
        if "dispositions" not in payload:
            raise LedgerError("dispositions is required for round >= 2 (default {} is only allowed on round 1)")
        raw_dispositions = payload["dispositions"]

    if not isinstance(raw_dispositions, dict):
        raise LedgerError("dispositions must be an object")

    normalized_dispositions: dict[str, str] = {}
    for raw_fid, disp in raw_dispositions.items():
        if not isinstance(raw_fid, str) or not raw_fid.strip():
            raise LedgerError(f"dispositions key must be a non-empty string, got {raw_fid!r}")
        fid = raw_fid.strip()
        if fid in normalized_dispositions:
            raise LedgerError(f"dispositions contains duplicate finding ID after stripping whitespace: {fid!r}")
        if fid not in prior_all_ids:
            raise LedgerError(f"dispositions contains unknown finding ID: {fid!r}")
        if not isinstance(disp, str) or disp not in ALLOWED_DISPOSITIONS:
            raise LedgerError(
                f"dispositions[{fid!r}] must be one of {sorted(ALLOWED_DISPOSITIONS)}, got {disp!r}"
            )
        normalized_dispositions[fid] = disp

    if round_num >= 2:
        required_open = _compute_open_p0_p1(prior_rounds)
        missing_disps = sorted(set(required_open.keys()) - set(normalized_dispositions.keys()))
        if missing_disps:
            raise LedgerError(
                f"dispositions missing required prior open P0/P1 finding ID(s): {missing_disps}"
            )

    # Anti-rubber-stamp consistency checks for PASS verdict
    if verdict == "PASS":
        pass_violations: list[str] = []
        blocking_findings = [f["id"] for f in normalized_findings if f["severity"] in {"P0", "P1"}]
        if blocking_findings:
            pass_violations.append(f"P0/P1 findings present: {blocking_findings}")
        unfixed_disps = sorted(fid for fid, disp in normalized_dispositions.items() if disp != "FIXED")
        if unfixed_disps:
            pass_violations.append(f"non-FIXED dispositions present: {unfixed_disps}")
        if read_only_verified is not True:
            pass_violations.append("read_only_verified is not True")
        if tests_passed is not True:
            pass_violations.append("tests_passed is not True")
        if visual_check == "fail":
            pass_violations.append("visual_check is 'fail'")
        if hygiene_clean is not True:
            pass_violations.append("hygiene_clean is not True")
        if pass_violations:
            raise LedgerError("Anti-rubber-stamp rejection for verdict='PASS': " + "; ".join(pass_violations))

    recorded_at = payload.get("recorded_at")
    if not isinstance(recorded_at, str) or not recorded_at.strip():
        recorded_at = _utc_now_iso()

    entry: dict[str, Any] = {
        "round": round_num,
        "recorded_at": recorded_at.strip(),
        "phase": phase,
        "reviewer_id": reviewer_clean,
        "read_only_verified": read_only_verified,
        "cases_evaluated": cases_evaluated,
        "scores": normalized_scores,
        "avg_score": avg_score,
        "tests_passed": tests_passed,
        "visual_check": visual_check,
        "hygiene_clean": hygiene_clean,
        "verdict": verdict,
        "findings": normalized_findings,
        "dispositions": normalized_dispositions,
    }
    if expected_round > state["max_rounds"] and allow_over_max:
        entry["over_max_allowed"] = True
    return entry


def _load_state(path: Path) -> dict[str, Any]:
    state = _load_json_object(path, "state")
    if state.get("schema_version") != SCHEMA_VERSION:
        raise LedgerError(f"Unsupported or missing schema_version: {state.get('schema_version')!r}")

    skills = _validate_unique_non_empty_strings(state.get("skills"), "state.skills")
    anchor = state.get("anchor_case")
    if not isinstance(anchor, str) or not anchor.strip():
        raise LedgerError("state.anchor_case must be a non-empty string")
    anchor_clean = anchor.strip()

    gen_cases = _validate_unique_non_empty_strings(
        state.get("generalization_cases"), "state.generalization_cases", allow_empty=True
    )
    if anchor_clean in gen_cases:
        raise LedgerError(f"state.anchor_case {anchor_clean!r} must not also appear in state.generalization_cases")

    axes = _validate_unique_non_empty_strings(state.get("axes"), "state.axes")

    max_rounds = state.get("max_rounds")
    if not _is_strict_int(max_rounds) or max_rounds < 1:
        raise LedgerError("state.max_rounds must be an integer >= 1")

    anchor_min_avg = state.get("anchor_min_avg")
    if not _is_strict_number(anchor_min_avg) or not (0.0 <= float(anchor_min_avg) <= 10.0):
        raise LedgerError("state.anchor_min_avg must be a number in [0.0, 10.0]")

    min_gen_cases = state.get("min_generalization_cases")
    if not _is_strict_int(min_gen_cases) or min_gen_cases < 0:
        raise LedgerError("state.min_generalization_cases must be an integer >= 0")

    raw_rounds = state.get("rounds")
    if not isinstance(raw_rounds, list):
        raise LedgerError("state.rounds must be a list")

    validated_state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "created_at": state.get("created_at", ""),
        "skills": skills,
        "anchor_case": anchor_clean,
        "generalization_cases": gen_cases,
        "axes": axes,
        "max_rounds": max_rounds,
        "anchor_min_avg": round(float(anchor_min_avg), 2),
        "min_generalization_cases": min_gen_cases,
        "promotions": {},
        "rounds": [],
    }
    if not isinstance(validated_state["created_at"], str) or not validated_state["created_at"].strip():
        raise LedgerError("state.created_at must be a non-empty string")

    for idx, raw_round in enumerate(raw_rounds, 1):
        if not isinstance(raw_round, dict):
            raise LedgerError(f"state.rounds[{idx - 1}] must be an object")
        over_max_flag = raw_round.get("over_max_allowed") is True
        try:
            validated_round = _validate_and_normalize_round(
                validated_state, raw_round, allow_over_max=over_max_flag
            )
        except LedgerError as exc:
            raise LedgerError(f"Tampered or invalid state.rounds[{idx - 1}]: {exc}") from exc
        validated_state["rounds"].append(validated_round)

    raw_promotions = state.get("promotions")
    if not isinstance(raw_promotions, dict):
        raise LedgerError("state.promotions must be an object")
    known_finding_ids = set(_collect_finding_index(validated_state["rounds"]).keys())
    validated_promotions: dict[str, dict[str, str]] = {}
    for raw_fid, pinfo in raw_promotions.items():
        if not isinstance(raw_fid, str) or not raw_fid.strip():
            raise LedgerError(f"state.promotions key must be a non-empty string, got {raw_fid!r}")
        fid = raw_fid.strip()
        if fid in validated_promotions:
            raise LedgerError(f"state.promotions contains duplicate finding ID: {fid!r}")
        if fid not in known_finding_ids:
            raise LedgerError(f"state.promotions references unknown finding ID: {fid!r}")
        if not isinstance(pinfo, dict):
            raise LedgerError(f"state.promotions[{fid!r}] must be an object")
        promoted_to = pinfo.get("promoted_to")
        if not isinstance(promoted_to, str) or promoted_to not in ALLOWED_PROMOTED_TO:
            raise LedgerError(
                f"state.promotions[{fid!r}].promoted_to must be one of {sorted(ALLOWED_PROMOTED_TO)}, got {promoted_to!r}"
            )
        note = pinfo.get("note", "")
        if not isinstance(note, str):
            raise LedgerError(f"state.promotions[{fid!r}].note must be a string")
        rec_at = pinfo.get("recorded_at")
        if not isinstance(rec_at, str) or not rec_at.strip():
            raise LedgerError(f"state.promotions[{fid!r}].recorded_at must be a non-empty string")
        validated_promotions[fid] = {
            "promoted_to": promoted_to,
            "note": note.strip(),
            "recorded_at": rec_at.strip(),
        }
    validated_state["promotions"] = validated_promotions

    return validated_state


def cmd_init(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    if state_path.exists() and not args.force:
        raise LedgerError(f"State file already exists: {state_path} (pass --force to overwrite)")

    skills = _validate_unique_non_empty_strings(_flatten_args(args.skill), "--skill")
    anchor = args.anchor.strip() if isinstance(args.anchor, str) else ""
    if not anchor:
        raise LedgerError("--anchor must be a non-empty string")
    gen_cases = _validate_unique_non_empty_strings(
        _flatten_args(args.generalization), "--generalization", allow_empty=True
    )
    if anchor in gen_cases:
        raise LedgerError(f"--anchor {anchor!r} must not also appear in --generalization")

    raw_axes = _flatten_args(args.axis)
    if raw_axes:
        axes = _validate_unique_non_empty_strings(raw_axes, "--axis")
    else:
        axes = list(DEFAULT_AXES)

    if not _is_strict_int(args.max_rounds) or args.max_rounds < 1:
        raise LedgerError("--max-rounds must be an integer >= 1")
    if not _is_strict_number(args.anchor_min_avg) or not (0.0 <= float(args.anchor_min_avg) <= 10.0):
        raise LedgerError("--anchor-min-avg must be between 0.0 and 10.0")
    if not _is_strict_int(args.min_generalization_cases) or args.min_generalization_cases < 0:
        raise LedgerError("--min-generalization-cases must be an integer >= 0")

    state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "created_at": _utc_now_iso(),
        "skills": skills,
        "anchor_case": anchor,
        "generalization_cases": gen_cases,
        "axes": axes,
        "max_rounds": args.max_rounds,
        "anchor_min_avg": round(float(args.anchor_min_avg), 2),
        "min_generalization_cases": args.min_generalization_cases,
        "promotions": {},
        "rounds": [],
    }
    _atomic_write_json(state_path, state)
    print(
        json.dumps(
            {
                "status": "initialized",
                "state": str(state_path),
                "skills": skills,
                "anchor_case": anchor,
                "generalization_cases": gen_cases,
                "axes": axes,
                "max_rounds": state["max_rounds"],
                "anchor_min_avg": state["anchor_min_avg"],
                "min_generalization_cases": state["min_generalization_cases"],
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_record_round(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    input_path = Path(args.input)
    state = _load_state(state_path)
    payload = _load_json_object(input_path, "round input")

    round_entry = _validate_and_normalize_round(state, payload, allow_over_max=bool(args.allow_over_max))
    state["rounds"].append(round_entry)
    _atomic_write_json(state_path, state)

    open_after = _compute_open_p0_p1(state["rounds"])
    counts = {
        sev: sum(1 for f in round_entry["findings"] if f["severity"] == sev)
        for sev in ("P0", "P1", "P2")
    }
    print(
        json.dumps(
            {
                "status": "recorded",
                "round": round_entry["round"],
                "phase": round_entry["phase"],
                "reviewer_id": round_entry["reviewer_id"],
                "avg_score": round_entry["avg_score"],
                "verdict": round_entry["verdict"],
                "finding_counts": counts,
                "open_p0_p1_after": sorted(open_after.keys()),
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_record_promotion(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    state = _load_state(state_path)

    fid = args.finding.strip() if isinstance(args.finding, str) else ""
    if not fid:
        raise LedgerError("--finding must be a non-empty string")
    finding_index = _collect_finding_index(state["rounds"])
    if fid not in finding_index:
        raise LedgerError(f"Unknown finding ID: {fid!r} (not found in recorded rounds)")

    promoted_to = args.promoted_to
    if promoted_to not in ALLOWED_PROMOTED_TO:
        raise LedgerError(f"--promoted-to must be one of {sorted(ALLOWED_PROMOTED_TO)}, got {promoted_to!r}")

    note = args.note.strip() if isinstance(args.note, str) else ""
    recorded_at = _utc_now_iso()
    state["promotions"][fid] = {
        "promoted_to": promoted_to,
        "note": note,
        "recorded_at": recorded_at,
    }
    _atomic_write_json(state_path, state)
    print(
        json.dumps(
            {
                "status": "recorded",
                "finding": fid,
                "promoted_to": promoted_to,
                "note": note,
                "recorded_at": recorded_at,
            },
            ensure_ascii=False,
        )
    )
    return 0


def evaluate_gate(state: dict[str, Any], target: str) -> dict[str, Any]:
    if target not in {"generalization", "ship"}:
        raise LedgerError(f"Unknown gate target: {target!r}")

    rounds: list[dict[str, Any]] = state["rounds"]
    if not rounds:
        return {
            "allowed": False,
            "target": target,
            "latest_round": None,
            "avg_score": None,
            "reasons": ["No evaluation rounds recorded yet"],
        }

    latest = rounds[-1]
    open_after = _compute_open_p0_p1(rounds)
    latest_p0 = [f["id"] for f in latest["findings"] if f["severity"] == "P0"]
    latest_p1 = [f["id"] for f in latest["findings"] if f["severity"] == "P1"]
    prior_open_p0 = sorted(
        fid for fid, info in open_after.items() if info["severity"] == "P0" and info["introduced_round"] < latest["round"]
    )
    prior_open_p1 = sorted(
        fid for fid, info in open_after.items() if info["severity"] == "P1" and info["introduced_round"] < latest["round"]
    )
    unfixed_disps = sorted(fid for fid, disp in latest.get("dispositions", {}).items() if disp != "FIXED")

    reasons: list[str] = []

    if target == "generalization":
        if latest["verdict"] == "FAIL":
            reasons.append("Latest round verdict is 'FAIL'")
        if latest_p0:
            reasons.append(f"Latest round has P0 finding(s): {latest_p0}")
        if prior_open_p0:
            reasons.append(f"Unfixed prior P0 finding(s) remain open: {prior_open_p0}")
        if latest["read_only_verified"] is not True:
            reasons.append("Latest round read_only_verified is not True")
        if latest["tests_passed"] is not True:
            reasons.append("Latest round tests_passed is not True")
        if latest["visual_check"] not in {"pass", "na"}:
            reasons.append(f"Latest round visual_check is {latest['visual_check']!r}, expected 'pass' or 'na'")
        if latest["hygiene_clean"] is not True:
            reasons.append("Latest round hygiene_clean is not True")
        if state["anchor_case"] not in latest["cases_evaluated"]:
            reasons.append(f"Anchor case {state['anchor_case']!r} not in latest cases_evaluated")
        if float(latest["avg_score"]) < float(state["anchor_min_avg"]):
            reasons.append(
                f"Latest avg_score {latest['avg_score']:.2f} is below anchor_min_avg {state['anchor_min_avg']:.2f}"
            )
    else:  # ship
        if latest["verdict"] != "PASS":
            reasons.append(f"Latest round verdict is {latest['verdict']!r}, expected 'PASS'")
        if latest_p0:
            reasons.append(f"Latest round has P0 finding(s): {latest_p0}")
        if latest_p1:
            reasons.append(f"Latest round has P1 finding(s): {latest_p1}")
        if prior_open_p0 or prior_open_p1:
            reasons.append(f"Unresolved prior P0/P1 finding(s) remain open: {sorted(prior_open_p0 + prior_open_p1)}")
        if unfixed_disps:
            reasons.append(f"Latest round has non-FIXED disposition(s): {unfixed_disps}")
        if latest["read_only_verified"] is not True:
            reasons.append("Latest round read_only_verified is not True")
        if latest["tests_passed"] is not True:
            reasons.append("Latest round tests_passed is not True")
        if latest["visual_check"] not in {"pass", "na"}:
            reasons.append(f"Latest round visual_check is {latest['visual_check']!r}, expected 'pass' or 'na'")
        if latest["hygiene_clean"] is not True:
            reasons.append("Latest round hygiene_clean is not True")
        if float(latest["avg_score"]) < float(state["anchor_min_avg"]):
            reasons.append(
                f"Latest avg_score {latest['avg_score']:.2f} is below anchor_min_avg {state['anchor_min_avg']:.2f}"
            )
        min_gen = state["min_generalization_cases"]
        if len(state["generalization_cases"]) < min_gen:
            reasons.append(
                f"Configured generalization_cases count ({len(state['generalization_cases'])}) "
                f"is below min_generalization_cases ({min_gen})"
            )
        required_cases = [state["anchor_case"], *state["generalization_cases"]]
        evaluated_set = set(latest["cases_evaluated"])
        missing_cases = [c for c in required_cases if c not in evaluated_set]
        if missing_cases:
            reasons.append(f"Missing required case(s) in latest cases_evaluated: {missing_cases}")

    return {
        "allowed": len(reasons) == 0,
        "target": target,
        "latest_round": latest["round"],
        "avg_score": latest["avg_score"],
        "reasons": reasons,
    }


def cmd_check_gate(args: argparse.Namespace) -> int:
    state = _load_state(Path(args.state))
    result = evaluate_gate(state, args.target)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["allowed"] else 1


def _load_terms_file(path: Path) -> list[str]:
    if not path.exists() or not path.is_file():
        raise LedgerError(f"terms-file not found or not a file: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LedgerError(f"Failed to read terms-file {path}: {exc}") from exc
    terms: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        terms.append(line)
    return terms


def _is_binary_bytes(sample: bytes) -> bool:
    return b"\x00" in sample


def _scan_lines(
    source_label: str,
    numbered_lines: list[tuple[int, str]],
    patterns: list[tuple[str, re.Pattern[str]]],
) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for lineno, line in numbered_lines:
        for pat_name, pat in patterns:
            if pat.search(line):
                snippet = line.strip()
                if len(snippet) > 200:
                    snippet = snippet[:197] + "..."
                hits.append(
                    {
                        "source": source_label,
                        "line": lineno,
                        "pattern": pat_name,
                        "snippet": snippet,
                    }
                )
    return hits


def _scan_file(
    file_path: Path,
    patterns: list[tuple[str, re.Pattern[str]]],
    *,
    source_label: str | None = None,
) -> list[dict[str, Any]]:
    try:
        raw = file_path.read_bytes()
    except OSError as exc:
        raise LedgerError(f"Failed to read file {file_path}: {exc}") from exc
    if _is_binary_bytes(raw[:8192]):
        return []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    numbered = list(enumerate(text.splitlines(), 1))
    return _scan_lines(source_label if source_label is not None else str(file_path), numbered, patterns)


def _iter_path_files(target: Path) -> list[Path]:
    if not target.exists():
        raise LedgerError(f"Scan path does not exist: {target}")
    if target.is_file():
        return [target]
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fname in sorted(filenames):
            if fname.endswith(".pyc"):
                continue
            files.append(Path(dirpath) / fname)
    return files


def _run_git(repo: Path, git_args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=false", *git_args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        raise LedgerError(f"git {' '.join(git_args)} failed in {repo}: {err}")
    return proc.stdout


def _extract_added_lines_from_diff(diff_text: str) -> list[tuple[str, int, str]]:
    """Parse unified diff strictly using hunk line counters.

    Inside an active hunk (remaining_old > 0 or remaining_new > 0), lines starting
    with `+++ `, `--- `, or `diff --git` are treated purely as hunk payload rather
    than file headers, preventing parser-blinding attacks such as added `++ /dev/null`.
    """
    added: list[tuple[str, int, str]] = []
    current_file: str | None = None
    current_line = 0
    remaining_old = 0
    remaining_new = 0

    for raw_line in diff_text.splitlines():
        if remaining_old > 0 or remaining_new > 0:
            if raw_line.startswith("+"):
                if current_file is not None:
                    added.append((current_file, current_line, raw_line[1:]))
                current_line += 1
                remaining_new = max(0, remaining_new - 1)
            elif raw_line.startswith("-"):
                remaining_old = max(0, remaining_old - 1)
            elif raw_line.startswith("\\"):
                # "\ No newline at end of file" does not consume hunk line counts.
                continue
            else:
                current_line += 1
                remaining_old = max(0, remaining_old - 1)
                remaining_new = max(0, remaining_new - 1)
            continue

        if raw_line.startswith("diff --git "):
            current_file = None
            continue
        if raw_line.startswith("+++ "):
            target = raw_line[4:].strip()
            if target == "/dev/null":
                current_file = None
            elif target.startswith("b/"):
                current_file = target[2:]
            else:
                current_file = target
            continue
        if raw_line.startswith("--- "):
            continue
        m = DIFF_HUNK_RE.match(raw_line)
        if m:
            remaining_old = int(m.group(2)) if m.group(2) is not None else 1
            current_line = int(m.group(3))
            remaining_new = int(m.group(4)) if m.group(4) is not None else 1

    return added


def _validate_git_ref_token(ref: str, label: str) -> str:
    if not ref or ref.startswith("-") or "\x00" in ref or any(ch.isspace() for ch in ref):
        raise LedgerError(f"Invalid {label}: {ref!r} (must be non-empty, no leading '-', no whitespace)")
    return ref


def _scan_git_diff(repo: Path, base_ref: str, patterns: list[tuple[str, re.Pattern[str]]]) -> list[dict[str, Any]]:
    if not repo.exists() or not repo.is_dir():
        raise LedgerError(f"Git repo path does not exist or is not a directory: {repo}")
    _validate_git_ref_token(base_ref, "--git-diff ref")
    _run_git(repo, ["rev-parse", "--is-inside-work-tree"])

    diff_outputs: list[str] = []
    scan_untracked = False

    if ".." in base_ref:
        sep = "..." if "..." in base_ref else ".."
        parts = base_ref.split(sep)
        if len(parts) != 2 or any(".." in p for p in parts):
            raise LedgerError(f"Invalid --git-diff range: {base_ref!r}")
        left = _validate_git_ref_token(parts[0], "--git-diff range start")
        right = _validate_git_ref_token(parts[1], "--git-diff range end")
        _run_git(repo, ["rev-parse", "--verify", left])
        _run_git(repo, ["rev-parse", "--verify", right])
        diff_outputs.append(_run_git(repo, ["diff", "--no-color", "-U0", f"{left}{sep}{right}", "--"]))
    else:
        _run_git(repo, ["rev-parse", "--verify", base_ref])
        diff_outputs.append(_run_git(repo, ["diff", "--no-color", "-U0", f"{base_ref}...HEAD", "--"]))
        diff_outputs.append(_run_git(repo, ["diff", "--no-color", "-U0", "HEAD", "--"]))
        scan_untracked = True

    hits: list[dict[str, Any]] = []
    seen_hits: set[tuple[str, int, str, str]] = set()
    for diff_text in diff_outputs:
        for rel_file, lineno, content in _extract_added_lines_from_diff(diff_text):
            for hit in _scan_lines(f"git-diff:{rel_file}", [(lineno, content)], patterns):
                key = (hit["source"], hit["line"], hit["pattern"], hit["snippet"])
                if key not in seen_hits:
                    seen_hits.add(key)
                    hits.append(hit)

    if scan_untracked:
        untracked_out = _run_git(repo, ["ls-files", "--others", "--exclude-standard", "-z"])
        for relpath in sorted(p for p in untracked_out.split("\x00") if p):
            full_path = repo / relpath
            if not full_path.is_file():
                continue
            for hit in _scan_file(full_path, patterns, source_label=f"git-untracked:{relpath}"):
                key = (hit["source"], hit["line"], hit["pattern"], hit["snippet"])
                if key not in seen_hits:
                    seen_hits.add(key)
                    hits.append(hit)

    return hits


def cmd_hygiene_scan(args: argparse.Namespace) -> int:
    raw_paths = _flatten_args(args.paths)
    git_diff_ref = args.git_diff.strip() if isinstance(args.git_diff, str) and args.git_diff.strip() else None

    if not raw_paths and not git_diff_ref:
        print(
            "ERROR: hygiene-scan requires at least one scan target (--paths and/or --git-diff).",
            file=sys.stderr,
        )
        return 2

    terms: list[str] = []
    if args.terms_file:
        terms.extend(_load_terms_file(Path(args.terms_file)))
    for t in _flatten_args(args.term):
        stripped = t.strip()
        if not stripped:
            print("ERROR: --term values must be non-empty strings.", file=sys.stderr)
            return 2
        terms.append(stripped)

    dedup_terms: list[str] = []
    seen_terms: set[str] = set()
    for t in terms:
        if t.lower() not in seen_terms:
            seen_terms.add(t.lower())
            dedup_terms.append(t)

    patterns: list[tuple[str, re.Pattern[str]]] = []
    for t in dedup_terms:
        patterns.append((f"term:{t}", re.compile(re.escape(t), re.IGNORECASE)))
    if args.builtin_patterns:
        patterns.extend(BUILTIN_PATTERNS)

    if not patterns:
        print(
            "ERROR: hygiene-scan requires at least one pattern source (--term, non-empty --terms-file, or --builtin-patterns).",
            file=sys.stderr,
        )
        return 2

    hits: list[dict[str, Any]] = []
    for p_str in raw_paths:
        for file_path in _iter_path_files(Path(p_str)):
            hits.extend(_scan_file(file_path, patterns))

    if git_diff_ref:
        hits.extend(_scan_git_diff(Path(args.repo), git_diff_ref, patterns))

    report = {
        "clean": len(hits) == 0,
        "hits": hits,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["clean"] else 1


def _md_sanitize_inline(value: str) -> str:
    """Flatten newlines and escape pipes/backticks for safe Markdown output."""
    flat = value.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return flat.replace("|", "\\|").replace("`", "\\`")


def _md_code_span(value: str, *, escape_pipes: bool = True) -> str:
    """Render an inline Markdown code span safe against newlines, pipes, and backticks."""
    flat = value.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    if escape_pipes:
        flat = flat.replace("|", "\\|")
    runs = re.findall(r"`+", flat)
    fence = "`" * (max((len(r) for r in runs), default=0) + 1)
    if flat.startswith("`") or flat.endswith("`") or flat.startswith(" ") or flat.endswith(" "):
        return f"{fence} {flat} {fence}"
    return f"{fence}{flat}{fence}"


def render_summary_markdown(state: dict[str, Any]) -> str:
    rounds: list[dict[str, Any]] = state["rounds"]
    axes: list[str] = state["axes"]
    promotions: dict[str, dict[str, str]] = state.get("promotions", {})
    gen_gate = evaluate_gate(state, "generalization")
    ship_gate = evaluate_gate(state, "ship")
    open_after = _compute_open_p0_p1(rounds)

    lines: list[str] = [
        "# Skill Evolution Ledger Summary",
        "",
        "## Configuration",
        "",
        f"- **Skills**: {', '.join(_md_code_span(s) for s in state['skills'])}",
        f"- **Anchor Case**: {_md_code_span(state['anchor_case'])}",
        "- **Generalization Cases**: "
        + (
            ", ".join(_md_code_span(c) for c in state["generalization_cases"])
            if state["generalization_cases"]
            else "(none configured)"
        ),
        f"- **Min Generalization Cases**: {state['min_generalization_cases']}",
        f"- **Max Rounds**: {state['max_rounds']}",
        f"- **Anchor Min Avg**: {state['anchor_min_avg']:.2f}",
        f"- **Created At**: {_md_code_span(str(state.get('created_at', 'unknown')))}",
        f"- **Rounds Recorded**: {len(rounds)}",
        "",
        "## 5-Axis Score Trajectory",
        "",
    ]

    if not rounds:
        lines.append("_No evaluation rounds recorded yet._")
    else:
        round_cols = [f"R{r['round']}" for r in rounds]
        delta_col = f"Delta (R1->R{rounds[-1]['round']})"
        header = ["Axis", *round_cols, delta_col]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("| " + " | ".join(["---", *["---:" for _ in round_cols], "---:"]) + " |")
        for axis in axes:
            vals = [float(r["scores"][axis]) for r in rounds]
            delta_str = f"{vals[-1] - vals[0]:+.2f}" if len(vals) >= 2 else "N/A"
            row = [_md_sanitize_inline(axis), *[f"{v:.2f}" for v in vals], delta_str]
            lines.append("| " + " | ".join(row) + " |")
        avgs = [float(r["avg_score"]) for r in rounds]
        avg_delta = f"{avgs[-1] - avgs[0]:+.2f}" if len(avgs) >= 2 else "N/A"
        lines.append("| " + " | ".join(["**Average**", *[f"**{a:.2f}**" for a in avgs], f"**{avg_delta}**"]) + " |")

    lines.extend(["", "## Round-by-Round History", ""])
    if not rounds:
        lines.append("_No evaluation rounds recorded yet._")
    else:
        lines.append("| Round | Phase | Reviewer | Cases | P0 | P1 | P2 | Verdict |")
        lines.append("| ---: | --- | --- | --- | ---: | ---: | ---: | --- |")
        for r in rounds:
            p0 = sum(1 for f in r["findings"] if f["severity"] == "P0")
            p1 = sum(1 for f in r["findings"] if f["severity"] == "P1")
            p2 = sum(1 for f in r["findings"] if f["severity"] == "P2")
            cases_str = ", ".join(_md_sanitize_inline(c) for c in r["cases_evaluated"])
            lines.append(
                f"| R{r['round']} | {r['phase']} | {_md_code_span(r['reviewer_id'])} | "
                f"{cases_str} | {p0} | {p1} | {p2} | **{r['verdict']}** |"
            )

    lines.extend(["", "## Gate Status", ""])
    for label, gate in (("generalization", gen_gate), ("ship", ship_gate)):
        status_str = "PASS" if gate["allowed"] else "BLOCKED"
        lines.append(f"- **`{label}`**: **{status_str}**")
        for reason in gate["reasons"]:
            lines.append(f"  - {_md_sanitize_inline(reason)}")

    lines.extend(["", "## Open Findings & Dispositions", ""])
    if not open_after:
        lines.append("- Open P0/P1 findings: **None (0)**")
    else:
        lines.append("### Open P0/P1 Findings")
        lines.append("")
        for fid in sorted(open_after.keys()):
            info = open_after[fid]
            lines.append(
                f"- {_md_code_span(fid)} [{info['severity']}] ({info['scope']}, introduced R{info['introduced_round']}, "
                f"status `{info['status']}`): {_md_sanitize_inline(info['summary'])}"
            )

    if rounds:
        latest = rounds[-1]
        disps = latest.get("dispositions", {})
        if disps:
            lines.extend(["", f"### Latest Round (R{latest['round']}) Dispositions", ""])
            for fid in sorted(disps.keys()):
                lines.append(f"- {_md_code_span(fid)}: `{disps[fid]}`")

    if promotions:
        lines.extend(["", "### Recorded Promotions (Builder Phase 4)", ""])
        for fid in sorted(promotions.keys()):
            pinfo = promotions[fid]
            note_part = f" — {_md_sanitize_inline(pinfo['note'])}" if pinfo.get("note") else ""
            lines.append(f"- {_md_code_span(fid)}: `{pinfo['promoted_to']}`{note_part}")

    lines.append("")
    return "\n".join(lines)


def cmd_render_summary(args: argparse.Namespace) -> int:
    state = _load_state(Path(args.state))
    md = render_summary_markdown(state)
    if args.out:
        out_path = Path(args.out)
        _atomic_write_text(out_path, md)
        print(json.dumps({"status": "rendered", "out": str(out_path)}, ensure_ascii=False))
    else:
        sys.stdout.write(md)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evolve_ledger.py",
        description="Deterministic state ledger, gate checker, and hygiene scanner for skill-evolve.",
    )
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="Run built-in self-contained verification tests and exit.",
    )

    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="Initialize a new evolution ledger state file.")
    p_init.add_argument("--state", required=True, help="Path to ledger JSON state file.")
    p_init.add_argument("--skill", action="append", nargs="+", required=True, help="Target skill name(s).")
    p_init.add_argument("--anchor", required=True, help="Anchor benchmark case name.")
    p_init.add_argument(
        "--generalization",
        action="append",
        nargs="+",
        default=None,
        help="Cross-domain generalization benchmark case name(s).",
    )
    p_init.add_argument(
        "--axis",
        action="append",
        nargs="+",
        default=None,
        help="Evaluation axis name(s). Defaults to the 5 standard axes.",
    )
    p_init.add_argument("--max-rounds", type=int, default=5, help="Target maximum rounds (default: 5).")
    p_init.add_argument(
        "--anchor-min-avg",
        type=float,
        default=7.5,
        help="Minimum average score required to pass generalization and ship gates (default: 7.5).",
    )
    p_init.add_argument(
        "--min-generalization-cases",
        type=int,
        default=2,
        help="Minimum number of generalization cases required at ship gate (default: 2; set 0 for single-domain).",
    )
    p_init.add_argument(
        "--force",
        action="store_true",
        help="Allow overwriting an existing state file.",
    )

    p_rec = sub.add_parser("record-round", help="Validate and record a sequential evaluation round.")
    p_rec.add_argument("--state", required=True, help="Path to ledger JSON state file.")
    p_rec.add_argument("--input", required=True, help="Path to evaluation round JSON file.")
    p_rec.add_argument(
        "--allow-over-max",
        action="store_true",
        help="Explicitly allow recording a round beyond max_rounds after user approval.",
    )

    p_prom = sub.add_parser("record-promotion", help="Record Builder Phase 4 defect promotion metadata.")
    p_prom.add_argument("--state", required=True, help="Path to ledger JSON state file.")
    p_prom.add_argument("--finding", required=True, help="Finding ID from a previously recorded round.")
    p_prom.add_argument(
        "--promoted-to",
        required=True,
        choices=sorted(ALLOWED_PROMOTED_TO),
        help="Enforcement level promoted to.",
    )
    p_prom.add_argument("--note", default="", help="Optional implementation note (e.g., gate/test file reference).")

    p_gate = sub.add_parser("check-gate", help="Evaluate generalization or ship gate.")
    p_gate.add_argument("--state", required=True, help="Path to ledger JSON state file.")
    p_gate.add_argument("--target", required=True, choices=["generalization", "ship"], help="Gate target.")

    p_hyg = sub.add_parser("hygiene-scan", help="Scan files/dirs and/or git diff for forbidden terms/patterns.")
    p_hyg.add_argument("--paths", action="append", nargs="+", default=None, help="File or directory path(s) to scan.")
    p_hyg.add_argument("--terms-file", default=None, help="UTF-8 file with one forbidden term per line.")
    p_hyg.add_argument("--term", action="append", nargs="+", default=None, help="Inline forbidden term(s).")
    p_hyg.add_argument("--git-diff", default=None, help="Git base ref or range whose added lines should be scanned.")
    p_hyg.add_argument("--repo", default=".", help="Git repository root for --git-diff (default: '.').")
    p_hyg.add_argument(
        "--builtin-patterns",
        action="store_true",
        help="Enable domain-agnostic home-path and secret hygiene patterns.",
    )

    p_sum = sub.add_parser("render-summary", help="Render a Markdown summary from the ledger.")
    p_sum.add_argument("--state", required=True, help="Path to ledger JSON state file.")
    p_sum.add_argument("--out", default=None, help="Optional output Markdown path (defaults to stdout).")

    return parser


def _invoke_cli_capture(argv: list[str]) -> tuple[int, str, str]:
    """Run main(argv) capturing stdout/stderr for self-testing."""
    import io
    from contextlib import redirect_stderr, redirect_stdout

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        try:
            rc = main(argv)
        except SystemExit as exc:
            rc = int(exc.code) if isinstance(exc.code, int) else 1
    return rc, out_buf.getvalue(), err_buf.getvalue()


def run_selftest() -> int:
    with tempfile.TemporaryDirectory(prefix="evolve_ledger_selftest_") as tmp:
        root = Path(tmp)
        state = root / "state" / "ledger.json"

        # 1. Init + overwrite guard without --force
        rc, out, err = _invoke_cli_capture(
            [
                "init",
                "--state",
                str(state),
                "--skill",
                "skill-a",
                "skill-b",
                "--skill",
                "skill-c",
                "--anchor",
                "Case A (Anchor)",
                "--generalization",
                "Case B (Domain 1)",
                "--generalization",
                "Case C (Domain 2)",
                "--max-rounds",
                "3",
            ]
        )
        assert rc == 0, f"init failed: {err}"
        init_data = json.loads(out)
        assert init_data["skills"] == ["skill-a", "skill-b", "skill-c"]
        assert init_data["min_generalization_cases"] == 2
        assert len(init_data["axes"]) == 5

        rc, _, err = _invoke_cli_capture(["init", "--state", str(state), "--skill", "s", "--anchor", "A"])
        assert rc == 2 and "--force" in err

        def write_round(name: str, obj: dict[str, Any]) -> Path:
            p = root / name
            p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
            return p

        def mk_scores(val: float) -> dict[str, float]:
            return {axis: val for axis in DEFAULT_AXES}

        # 2. Gate fails when no rounds recorded
        rc, out, _ = _invoke_cli_capture(["check-gate", "--state", str(state), "--target", "generalization"])
        assert rc == 1 and json.loads(out)["allowed"] is False

        # 3. Reject compound self-review IDs
        for bad_rev in ("Builder", "self-review", "builder_agent", "parent-session", "author-check"):
            bad_self = write_round(
                f"bad_{bad_rev}.json",
                {
                    "round": 1,
                    "phase": "anchor",
                    "reviewer_id": bad_rev,
                    "read_only_verified": True,
                    "cases_evaluated": ["Case A (Anchor)"],
                    "scores": mk_scores(8.0),
                    "tests_passed": True,
                    "visual_check": "pass",
                    "hygiene_clean": True,
                    "verdict": "PASS",
                    "findings": [],
                },
            )
            rc, _, err = _invoke_cli_capture(["record-round", "--state", str(state), "--input", str(bad_self)])
            assert rc == 2 and "forbidden" in err.lower(), f"failed to reject {bad_rev}"

        # 4. Reject rubber-stamp PASS with P1 present
        bad_pass = write_round(
            "bad_pass.json",
            {
                "round": 1,
                "phase": "anchor",
                "reviewer_id": "child-critic-1",
                "read_only_verified": True,
                "cases_evaluated": ["Case A (Anchor)"],
                "scores": mk_scores(8.0),
                "tests_passed": True,
                "visual_check": "pass",
                "hygiene_clean": True,
                "verdict": "PASS",
                "findings": [
                    {"id": "R1-F1", "severity": "P1", "scope": "skill", "summary": "Missing gate check"}
                ],
            },
        )
        rc, _, err = _invoke_cli_capture(["record-round", "--state", str(state), "--input", str(bad_pass)])
        assert rc == 2 and "anti-rubber-stamp" in err.lower()

        # 5. Record valid R1 with P0 and P1 + visual fail
        r1 = write_round(
            "r1.json",
            {
                "round": 1,
                "phase": "anchor",
                "reviewer_id": "child-critic-1",
                "read_only_verified": True,
                "cases_evaluated": ["Case A (Anchor)"],
                "scores": mk_scores(7.0),
                "tests_passed": True,
                "visual_check": "fail",
                "hygiene_clean": True,
                "verdict": "FAIL",
                "findings": [
                    {"id": "R1-P0", "severity": "P0", "scope": "skill", "summary": "Critical validator gap", "promoted_to": "gate"},
                    {"id": "R1-P1", "severity": "P1", "scope": "skill", "summary": "Layout clipping edge case", "promoted_to": "lint"},
                ],
            },
        )
        rc, _, err = _invoke_cli_capture(["record-round", "--state", str(state), "--input", str(r1)])
        assert rc == 0, f"R1 failed: {err}"

        # Record Phase 4 promotion + reject unknown finding ID
        rc, _, err = _invoke_cli_capture(
            ["record-promotion", "--state", str(state), "--finding", "R1-P0", "--promoted-to", "gate", "--note", "Added gate check"]
        )
        assert rc == 0, f"record-promotion failed: {err}"
        rc, _, _ = _invoke_cli_capture(
            ["record-promotion", "--state", str(state), "--finding", "NO-SUCH-ID", "--promoted-to", "gate"]
        )
        assert rc == 2

        # Generalization gate blocked by FAIL + P0 + visual_check=fail + score < 7.5
        rc, out, _ = _invoke_cli_capture(["check-gate", "--state", str(state), "--target", "generalization"])
        assert rc == 1 and json.loads(out)["allowed"] is False

        # 6. Reject dispositions whitespace collision
        bad_ws = write_round(
            "bad_ws.json",
            {
                "round": 2,
                "phase": "anchor",
                "reviewer_id": "child-critic-2",
                "read_only_verified": True,
                "cases_evaluated": ["Case A (Anchor)"],
                "scores": mk_scores(8.2),
                "tests_passed": True,
                "visual_check": "pass",
                "hygiene_clean": True,
                "verdict": "NEEDS_IMPROVEMENT",
                "findings": [],
                "dispositions": {"R1-P0": "STILL_OPEN", " R1-P0 ": "FIXED", "R1-P1": "PARTIAL"},
            },
        )
        rc, _, err = _invoke_cli_capture(["record-round", "--state", str(state), "--input", str(bad_ws)])
        assert rc == 2 and "duplicate" in err.lower()

        # 7. Record valid R2: R1-P0 FIXED, R1-P1 PARTIAL -> generalization PASS, ship BLOCKED
        r2 = write_round(
            "r2.json",
            {
                "round": 2,
                "phase": "anchor",
                "reviewer_id": "child-critic-2",
                "read_only_verified": True,
                "cases_evaluated": ["Case A (Anchor)"],
                "scores": mk_scores(8.2),
                "tests_passed": True,
                "visual_check": "pass",
                "hygiene_clean": True,
                "verdict": "NEEDS_IMPROVEMENT",
                "findings": [],
                "dispositions": {"R1-P0": "FIXED", "R1-P1": "PARTIAL"},
            },
        )
        rc, _, err = _invoke_cli_capture(["record-round", "--state", str(state), "--input", str(r2)])
        assert rc == 0, f"R2 failed: {err}"

        rc, out, _ = _invoke_cli_capture(["check-gate", "--state", str(state), "--target", "generalization"])
        assert rc == 0 and json.loads(out)["allowed"] is True
        rc, out, _ = _invoke_cli_capture(["check-gate", "--state", str(state), "--target", "ship"])
        assert rc == 1 and json.loads(out)["allowed"] is False

        # 8. Verify carry-forward of PARTIAL R1-P1 into R3 (dropping must fail)
        bad_carry = write_round(
            "bad_carry.json",
            {
                "round": 3,
                "phase": "final",
                "reviewer_id": "child-critic-3",
                "read_only_verified": True,
                "cases_evaluated": ["Case A (Anchor)", "Case B (Domain 1)", "Case C (Domain 2)"],
                "scores": mk_scores(9.3),
                "tests_passed": True,
                "visual_check": "pass",
                "hygiene_clean": True,
                "verdict": "PASS",
                "findings": [],
                "dispositions": {},
            },
        )
        rc, _, err = _invoke_cli_capture(["record-round", "--state", str(state), "--input", str(bad_carry)])
        assert rc == 2 and "R1-P1" in err

        # 9. Record valid R3 closing R1-P1 across all cases -> ship gate PASSES
        r3 = write_round(
            "r3.json",
            {
                "round": 3,
                "phase": "final",
                "reviewer_id": "child-critic-3",
                "read_only_verified": True,
                "cases_evaluated": ["Case A (Anchor)", "Case B (Domain 1)", "Case C (Domain 2)"],
                "scores": mk_scores(9.4),
                "tests_passed": True,
                "visual_check": "pass",
                "hygiene_clean": True,
                "verdict": "PASS",
                "findings": [],
                "dispositions": {"R1-P1": "FIXED"},
            },
        )
        rc, _, err = _invoke_cli_capture(["record-round", "--state", str(state), "--input", str(r3)])
        assert rc == 0, f"R3 failed: {err}"

        rc, out, _ = _invoke_cli_capture(["check-gate", "--state", str(state), "--target", "ship"])
        assert rc == 0 and json.loads(out)["allowed"] is True

        # 10. max_rounds=3 enforced unless --allow-over-max passed
        r4 = write_round(
            "r4.json",
            {
                "round": 4,
                "phase": "final",
                "reviewer_id": "child-critic-4",
                "read_only_verified": True,
                "cases_evaluated": ["Case A (Anchor)", "Case B (Domain 1)", "Case C (Domain 2)"],
                "scores": mk_scores(9.5),
                "tests_passed": True,
                "visual_check": "pass",
                "hygiene_clean": True,
                "verdict": "PASS",
                "findings": [],
                "dispositions": {},
            },
        )
        rc, _, err = _invoke_cli_capture(["record-round", "--state", str(state), "--input", str(r4)])
        assert rc == 2 and "max_rounds" in err

        # 11. Render summary (includes Recorded Promotions)
        summary_md = root / "summary.md"
        rc, _, err = _invoke_cli_capture(["render-summary", "--state", str(state), "--out", str(summary_md)])
        assert rc == 0, f"render-summary failed: {err}"
        md_text = summary_md.read_text(encoding="utf-8")
        assert "Delta (R1->R3)" in md_text and "+2.40" in md_text and "**PASS**" in md_text
        assert "Recorded Promotions" in md_text and "Added gate check" in md_text

        # 12. Tampered state fails closed (exit 2)
        tampered = root / "tampered.json"
        tampered_data = json.loads(state.read_text(encoding="utf-8"))
        tampered_data["rounds"][0]["reviewer_id"] = "self"
        tampered.write_text(json.dumps(tampered_data), encoding="utf-8")
        rc, _, _ = _invoke_cli_capture(["check-gate", "--state", str(tampered), "--target", "ship"])
        assert rc == 2

        # 13. Hygiene scan: fail-closed, domain neutrality, modern secrets, cp932 fallback
        rc, _, _ = _invoke_cli_capture(["hygiene-scan"])
        assert rc == 2
        rc, _, _ = _invoke_cli_capture(["hygiene-scan", "--paths", str(summary_md)])
        assert rc == 2

        clean_file = root / "clean.md"
        clean_file.write_text("Generic e-commerce order status check.\n", encoding="utf-8")
        rc, out, _ = _invoke_cli_capture(
            ["hygiene-scan", "--paths", str(clean_file), "--term", "SecretCodename", "--builtin-patterns"]
        )
        assert rc == 0 and json.loads(out)["clean"] is True

        leak_file = root / "leak.md"
        fake_path = "/Us" + "ers/demo_user/private.txt"
        fake_key = "s" + "k-proj-" + "A1b2C3d4E5f6G7h8I9j0K1"
        leak_file.write_text(f"Leaked SecretCodename {fake_path} {fake_key}\n", encoding="utf-8")
        rc, out, _ = _invoke_cli_capture(
            ["hygiene-scan", "--paths", str(leak_file), "--term", "SecretCodename", "--builtin-patterns"]
        )
        report = json.loads(out)
        assert rc == 1 and report["clean"] is False and len(report["hits"]) == 3

        # 14. Hunk-aware diff parser handles added '++ /dev/null' without blinding
        fake_diff = (
            "diff --git a/doc.md b/doc.md\n"
            "--- a/doc.md\n"
            "+++ b/doc.md\n"
            "@@ -1,0 +2,2 @@\n"
            "+++ /dev/null\n"
            "+SecretBeta\n"
        )
        extracted = _extract_added_lines_from_diff(fake_diff)
        assert extracted == [("doc.md", 2, "++ /dev/null"), ("doc.md", 3, "SecretBeta")]

    print("SELFTEST OK: evolve_ledger.py passed all checks")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.selftest:
        return run_selftest()

    if not args.command:
        parser.print_usage(sys.stderr)
        return 2

    try:
        if args.command == "init":
            return cmd_init(args)
        if args.command == "record-round":
            return cmd_record_round(args)
        if args.command == "record-promotion":
            return cmd_record_promotion(args)
        if args.command == "check-gate":
            return cmd_check_gate(args)
        if args.command == "hygiene-scan":
            return cmd_hygiene_scan(args)
        if args.command == "render-summary":
            return cmd_render_summary(args)
    except LedgerError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    parser.print_usage(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
