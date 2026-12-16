"""v2.0 Logic-Tree & Dual-View Gate Tests (G1-G7), Declarative Packs, Overlays & Hygiene."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import jsonschema
import pymupdf
import pytest
import yaml
from pptx import Presentation
from research_case import load, write

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
FIXTURES = ROOT / "tests/fixtures_v2"
P, R, U, S, E, G = (
    "research-craft ssot-craft understanding-deck storyline-craft explanation-deck pptx-craft".split()
)


def run(script, *args, error=None, cwd=None):
    result = subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=cwd or script.parent,
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    text = result.stderr + result.stdout
    if error is None:
        assert result.returncode == 0, text
    else:
        assert result.returncode != 0 and error in text, f"Expected {error!r}, got:\n{text}"
    return text


def run_json(script, *args, cwd=None):
    result = subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=cwd or script.parent,
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    assert result.returncode == 0, result.stderr + result.stdout
    return json.loads(result.stdout)


def validate(skill_name, base, *opts, error=None):
    return run(
        SKILLS / skill_name / "scripts/validate.py",
        base / "input.yaml",
        base / "output.yaml",
        *opts,
        error=error,
    )


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_contract():
    return load_module("ssot_contract_v2", SKILLS / R / "scripts/contract.py")


def copy_v2_general(tmp_path, subdir="v2_case"):
    dst = tmp_path / subdir
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / "v2_general_case/research_input.yaml", dst / "input.yaml")
    shutil.copy(FIXTURES / "v2_general_case/research_output.yaml", dst / "output.yaml")
    shutil.copy(FIXTURES / "v2_general_case/design_output.yaml", dst / "design_output.yaml")
    return dst


def build_understanding_v2(tmp_path, evidence):
    """Build a valid v2.0 understanding-deck pair from a v2.0 Evidence ledger using paginate.py."""
    base = tmp_path / "understanding_v2"
    base.mkdir(parents=True, exist_ok=True)
    scripts = SKILLS / U / "scripts"
    sys.path.insert(0, str(scripts))
    try:
        from paginate import paginate
    finally:
        sys.path.remove(str(scripts))

    q_by_id = {q["id"]: q for q in evidence["questions"]}
    body_pages = []
    for qid in evidence["reading_order"]:
        q = q_by_id[qid]
        if q["coverage"] == "確認済":
            role = "事実"
            badge = "事実"
            fact_ids = list(q["refs"])
            message = q["answer"]
            bullets = [q["checked"]]
        elif q["coverage"] == "一部確認":
            role = "疑問"
            badge = "未検証"
            fact_ids = list(dict.fromkeys(q["refs"] + q.get("counter_refs", []) + q.get("context", [])))
            message = q["answer"]
            bullets = [q["purpose"], q["checked"], q["request"]]
        else:
            role = "疑問"
            badge = "未検証"
            fact_ids = list(q.get("context", []))
            message = q["question"]
            bullets = [q["purpose"], q["checked"], q["request"]]
        visual = dict(type="文章", reason="検証済みの事実と未確認点を端的に整理する。")
        page = dict(
            title=q["label"],
            message=message,
            bullets=bullets,
            caveats=list(q.get("caveats", [])),
            role=role,
            branch_id=q["branch_id"],
            question_ids=[qid],
            fact_ids=fact_ids,
            badge=badge,
            visual=visual,
        )
        if q.get("entity_id") == "ENT_MINOR":
            page["tier_rollup"] = True
        body_pages.append(page)

    pages = paginate(evidence, body_pages)
    gaps = [
        dict(
            question_id=q["id"],
            question=q["question"],
            period=q["period"],
            purpose=q["purpose"],
            checked=q["checked"],
            request=q["request"],
        )
        for q in evidence["questions"]
        if q["coverage"] != "確認済"
    ]

    inp = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="understanding.input",
        id="IN_U_V2",
        data=dict(
            reader="システム構成と障害耐性を初見で把握する担当者",
            scope="全件",
            stage="本編",
            evidence=deepcopy(evidence),
            important_sources=[],
            approved_pages=deepcopy(pages),
        ),
    )
    out = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="understanding.output",
        id="U_V2_1",
        input_id="IN_U_V2",
        input_revision="r1",
        state="完了",
        data=dict(pages=pages, gaps=gaps),
        files=[
            dict(format="pptx", path="understanding.pptx"),
            dict(format="pdf", path="understanding.pdf"),
            dict(format="md", path="understanding.md"),
        ],
        checks=[
            dict(
                item="N階層目次・本文順・反証表示の照合",
                result="合格",
                detail="コンテナ枝目次、本文順、クロスリンクを照合。",
            )
        ],
        remaining=["高負荷切替遅延と複製遅延の追加計測が未確認。"],
    )
    write(base / "input.yaml", inp)
    write(base / "output.yaml", out)
    return base, inp, out


# ---------------------------------------------------------------------------
# Baseline v2.0 valid case + web.py
# ---------------------------------------------------------------------------


def test_v2_valid_case_and_web(tmp_path):
    base = copy_v2_general(tmp_path)
    validate(R, base)
    run(SKILLS / R / "scripts/web.py", base / "input.yaml", base / "output.yaml")
    validate(R, base, "--check-files")
    html = (base / "research.html").read_text()
    assert '"example": false' in html
    assert "ENT_CORE" in html
    assert "B_LEGACY_EXCL" in html
    assert "causal_link" in html
    assert "機能仕様と性能実績の分離" in html
    assert "矛盾あり" in html


# ---------------------------------------------------------------------------
# Gate G1: Design-to-Execution Lineage & Backbone Accounting
# ---------------------------------------------------------------------------


def test_g1_design_ref_and_backbone(tmp_path):
    base = copy_v2_general(tmp_path)
    a, b = load(base / "input.yaml"), load(base / "output.yaml")

    # Missing design_ref in input.yaml under mode: 実査 -> DESIGN_REF
    a_no_ref = deepcopy(a)
    del a_no_ref["data"]["design_ref"]
    write(base / "input.yaml", a_no_ref)
    validate(R, base, error="DESIGN_REF")

    # Mismatched design_ref between input and output -> DESIGN_REF
    a_bad = deepcopy(a)
    a_bad["data"]["design_ref"] = "D_OTHER"
    write(base / "input.yaml", a_bad)
    validate(R, base, error="DESIGN_REF")

    # Missing design_ref in output.yaml -> DESIGN_REF
    write(base / "input.yaml", a)
    b_no_ref = deepcopy(b)
    del b_no_ref["data"]["design_ref"]
    write(base / "output.yaml", b_no_ref)
    validate(R, base, error="DESIGN_REF")

    # Missing mandatory backbone slot G2_MECHANISM_AND_LIMITS -> BACKBONE
    b_no_slot = deepcopy(b)
    for br in b_no_slot["data"]["branches"]:
        if br.get("slot_id") == "G2_MECHANISM_AND_LIMITS":
            del br["slot_id"]
    for q in b_no_slot["data"]["questions"]:
        if q.get("slot_id") == "G2_MECHANISM_AND_LIMITS":
            del q["slot_id"]
    write(base / "output.yaml", b_no_slot)
    validate(R, base, error="BACKBONE")

    # Accounting for the slot via scope_decisions restores pass
    b_no_slot["data"]["scope_decisions"].append(
        dict(
            target_id="G2_MECHANISM_AND_LIMITS",
            target_kind="backbone_slot",
            disposition="deferred",
            reason="次フェーズで障害例外の検証を実施する。",
        )
    )
    write(base / "output.yaml", b_no_slot)
    validate(R, base)

    # Strict trees check on corporate pack (missing 個別事象 -> TREE)
    corp_dir = tmp_path / "corp_strict"
    corp_dir.mkdir()
    shutil.copy(FIXTURES / "corporate_multi_bm/research_input.yaml", corp_dir / "input.yaml")
    run(SKILLS / R / "scripts/compose_design.py", corp_dir / "input.yaml", corp_dir / "output.yaml")
    c_out = load(corp_dir / "output.yaml")
    dropped_branches = {br["id"] for br in c_out["data"]["branches"] if br["tree"] == "個別事象"}
    c_out["data"]["branches"] = [br for br in c_out["data"]["branches"] if br["tree"] != "個別事象"]
    c_out["data"]["questions"] = [
        q for q in c_out["data"]["questions"] if q["branch_id"] not in dropped_branches
    ]
    c_out["data"]["reading_order"] = [q["id"] for q in c_out["data"]["questions"]]
    write(corp_dir / "output.yaml", c_out)
    validate(R, corp_dir, error="TREE")


def test_g1_reconcile_design_run_id(tmp_path):
    project = tmp_path / "proj_v2"
    project.mkdir()
    design_dir = project / "design"
    exec_dir = project / "research"
    design_dir.mkdir()
    exec_dir.mkdir()

    # Build a matched v2.0 design run (completed & reviewed) for v2_general_case
    design_out = load(FIXTURES / "v2_general_case/design_output.yaml")
    exec_in = load(FIXTURES / "v2_general_case/research_input.yaml")
    exec_out = load(FIXTURES / "v2_general_case/research_output.yaml")
    design_in = deepcopy(exec_in)
    design_in["id"] = design_out["input_id"]
    design_in["data"]["mode"] = "設計"
    design_in["data"]["web"] = False
    design_in["data"].pop("design_ref", None)
    design_in["data"].pop("materials", None)
    write(design_dir / "input.yaml", design_in)
    write(design_dir / "output.yaml", design_out)

    # Build a valid v2.0 execution run referencing design_out['id']
    exec_in["data"]["design_ref"] = design_out["id"]
    exec_out["data"]["design_ref"] = design_out["id"]
    write(exec_dir / "input.yaml", exec_in)
    write(exec_dir / "output.yaml", exec_out)
    run(SKILLS / R / "scripts/web.py", exec_dir / "input.yaml", exec_dir / "output.yaml")

    # Project input/output with design_run_id
    baseline = {
        "R01": dict(
            request="設計と実査の整合を確認する。",
            owner="research",
            acceptance="design_run_id と design_ref の一致",
            deliverable="台帳と閲覧版",
        )
    }
    write(project / "baseline.yaml", baseline)
    proj_in = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="project.input",
        id="IN_P_V2",
        data=dict(
            goal="設計から実査までの系譜を管理する。",
            scope="2025年上期と2026年上期",
            requested=["research"],
            review_order=["設計アウトラインを確認", "実査結果を確認"],
            exclude=[],
            extra_research=False,
            agreements=["設計ランを承認した。"],
            materials=deepcopy(exec_in["data"]["materials"]),
            reader="開発チーム",
            author_note="設計起点で実査を行う。",
            audiences=["開発チーム"],
            baseline="baseline.yaml",
        ),
    )
    reqs = {
        "R01": dict(
            request="設計と実査の整合を確認する。",
            owner="research",
            acceptance="design_run_id と design_ref の一致",
            deliverable="台帳と閲覧版",
            reason="設計起点の実査を保証するため。",
            evidence="research/output.yaml",
            decision="維持",
            status="例で確認",
        )
    }
    write(project / "requirements.yaml", reqs)
    proj_out = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="project.output",
        id="PJT_V2",
        input_id="IN_P_V2",
        input_revision="r1",
        state="完了",
        data=dict(
            runs=[
                dict(
                    id="RunDesign",
                    kind="research",
                    input_id=design_in["id"],
                    input_revision=design_in["revision"],
                    output_id=design_out["id"],
                    output_revision=design_out["revision"],
                    state=design_out["state"],
                    uses=[],
                    review="確認済",
                    deliverable="調査設計書",
                    receiver="依頼者",
                    access="社内",
                    acceptance="設計ツリー確認",
                    remaining=design_out["remaining"],
                    directory="design",
                ),
                dict(
                    id="RunExec",
                    kind="research",
                    input_id=exec_in["id"],
                    input_revision=exec_in["revision"],
                    output_id=exec_out["id"],
                    output_revision=exec_out["revision"],
                    state=exec_out["state"],
                    uses=[],
                    design_run_id="RunDesign",
                    review="確認済",
                    deliverable="台帳と閲覧版",
                    receiver="依頼者",
                    access="社内",
                    acceptance="対象と出典の照合",
                    remaining=exec_out["remaining"],
                    directory="research",
                ),
            ],
            deliveries=["RunExec"],
            next_actions=["未確認項目の追加計測を行う。"],
            decisions=["設計ランを起点に実査を完了した。"],
            requirements="requirements.yaml",
        ),
        files=[],
        checks=[dict(item="設計・実査系譜の照合", result="合格", detail="design_run_id を確認。")],
        remaining=["追加計測が未確認。"],
    )
    write(project / "input.yaml", proj_in)
    write(project / "output.yaml", proj_out)
    run(SKILLS / P / "scripts/reconcile.py", project)

    # Mismatched design_ref should fail reconcile
    exec_in["data"]["design_ref"] = "D_WRONG"
    exec_out["data"]["design_ref"] = "D_WRONG"
    write(exec_dir / "input.yaml", exec_in)
    write(exec_dir / "output.yaml", exec_out)
    run(SKILLS / P / "scripts/reconcile.py", project, error="DESIGN_REF")

    # Pointing design_run_id to a non-existent run should fail reconcile (FK)
    exec_in["data"]["design_ref"] = design_out["id"]
    exec_out["data"]["design_ref"] = design_out["id"]
    write(exec_dir / "input.yaml", exec_in)
    write(exec_dir / "output.yaml", exec_out)
    proj_out["data"]["runs"][1]["design_run_id"] = "RunMissing"
    write(project / "output.yaml", proj_out)
    run(SKILLS / P / "scripts/reconcile.py", project, error="FK")

    # Pointing design_run_id to a non-design research run (RunExec itself) should fail with DESIGN_REF
    proj_out["data"]["runs"][1]["design_run_id"] = "RunExec"
    write(project / "output.yaml", proj_out)
    run(SKILLS / P / "scripts/reconcile.py", project, error="DESIGN_REF")


# ---------------------------------------------------------------------------
# Gate G2: Orientation Entity Completeness & Tier Floors
# ---------------------------------------------------------------------------


def test_g2_orientation_entities_and_tier_floors(tmp_path):
    base = copy_v2_general(tmp_path)
    b = load(base / "output.yaml")

    # Missing orientation in v2.0 -> ENTITY_COV
    b1 = deepcopy(b)
    del b1["data"]["orientation"]
    write(base / "output.yaml", b1)
    validate(R, base, error="ENTITY_COV")

    # Ghost entity (unmapped, not in scope_decisions) -> ENTITY_COV
    b2 = deepcopy(b)
    b2["data"]["orientation"]["entities"].append(
        dict(
            id="ENT_GHOST",
            name="未配置サブシステム",
            kind="module",
            parent_entity_id=None,
            tier="minor",
            tier_reason="構成表に存在するが枝に未反映。",
        )
    )
    write(base / "output.yaml", b2)
    validate(R, base, error="ENTITY_COV")

    # Disposing ENT_GHOST in scope_decisions passes
    b2["data"]["scope_decisions"].append(
        dict(
            target_id="ENT_GHOST",
            target_kind="entity",
            disposition="deferred",
            reason="次期レビューで対象とする。",
        )
    )
    write(base / "output.yaml", b2)
    validate(R, base)

    # Under-floor core entity (ENT_CORE has 3 questions; remove 1 to drop to 2 < core floor 3) -> ENTITY_COV
    b3 = deepcopy(b)
    b3["data"]["questions"] = [q for q in b3["data"]["questions"] if q["id"] != "Q3"]
    b3["data"]["reading_order"] = [qid for qid in b3["data"]["reading_order"] if qid != "Q3"]
    write(base / "output.yaml", b3)
    validate(R, base, error="ENTITY_COV")

    # Broken parent_entity_id -> FK
    b4 = deepcopy(b)
    b4["data"]["orientation"]["entities"][0]["parent_entity_id"] = "ENT_NO_SUCH"
    write(base / "output.yaml", b4)
    validate(R, base, error="FK")

    # Cyclic parent_entity_id -> CYCLE
    b5 = deepcopy(b)
    b5["data"]["orientation"]["entities"][0]["parent_entity_id"] = "ENT_SUPP"
    b5["data"]["orientation"]["entities"][1]["parent_entity_id"] = "ENT_CORE"
    write(base / "output.yaml", b5)
    validate(R, base, error="CYCLE")


# ---------------------------------------------------------------------------
# Gate G3: Parent-Owned Decomposition, Placeholder Ban & Empty-Leaf Ban
# ---------------------------------------------------------------------------


def test_g3_parent_split_placeholder_and_empty_branch(tmp_path):
    base = copy_v2_general(tmp_path)
    b = load(base / "output.yaml")

    # Parent branch missing split_type / split_axis -> SPLIT
    b1 = deepcopy(b)
    for br in b1["data"]["branches"]:
        if br["id"] == "B_COMP_ROOT":
            del br["split_type"]
            del br["split_axis"]
    write(base / "output.yaml", b1)
    validate(R, base, error="SPLIT")

    # L3+ parent branch (depth >= 1) missing boundary_rule -> SPLIT
    b2 = deepcopy(b)
    for br in b2["data"]["branches"]:
        if br["id"] == "B_COMP_CORE":
            del br["boundary_rule"]
    write(base / "output.yaml", b2)
    validate(R, base, error="SPLIT")

    # Placeholder split_axis values -> PLACEHOLDER
    for bad_axis in ("確認対象", "その他", "TBD", "構成要素・構造", "サブシステム別の役割と実績"):
        b3 = deepcopy(b)
        for br in b3["data"]["branches"]:
            if br["id"] == "B_COMP_ROOT":
                br["split_axis"] = bad_axis
        write(base / "output.yaml", b3)
        validate(R, base, error="PLACEHOLDER")

    # Placeholder stop_when in v2.0 -> PLACEHOLDER
    b4 = deepcopy(b)
    b4["data"]["branches"][0]["stop_when"] = "根拠の所在または不足資料を特定する。"
    write(base / "output.yaml", b4)
    validate(R, base, error="PLACEHOLDER")

    # Empty leaf branch (no child branches and no questions) -> EMPTY_BRANCH
    b5 = deepcopy(b)
    b5["data"]["branches"].append(
        dict(
            id="B_EMPTY_LEAF",
            tree="構成要素・構造",
            parent_id="B_COMP_ROOT",
            label="空の末端枝",
            stop_when="明細を確認できた時点。",
        )
    )
    write(base / "output.yaml", b5)
    validate(R, base, error="EMPTY_BRANCH")


def test_g3_empty_branch_also_rejected_in_v1(tmp_path):
    base = shutil.copytree(SKILLS / R / "examples", tmp_path / "v1_empty")
    b = load(base / "output.yaml")
    b["data"]["branches"].append(
        dict(b["data"]["branches"][1], id="B_EMPTY_V1", label="空の枝")
    )
    write(base / "output.yaml", b)
    validate(R, base, error="EMPTY_BRANCH")


# ---------------------------------------------------------------------------
# Gate G4: Epistemic Integrity
# ---------------------------------------------------------------------------


def test_g4_epistemic_integrity(tmp_path):
    base = copy_v2_general(tmp_path)
    b = load(base / "output.yaml")
    contract = load_contract()

    # G4(a): counter_refs + coverage=確認済 -> rejected by JSON Schema (SCHEMA) AND check_evidence (CONFLICT)
    b1 = deepcopy(b)
    for q in b1["data"]["questions"]:
        if q["id"] == "Q_DYN_CONFLICT":
            q["coverage"] = "確認済"
            del q["request"]
    write(base / "output.yaml", b1)
    validate(R, base, error="SCHEMA")
    with pytest.raises(contract.Bad, match="CONFLICT"):
        contract.check_evidence(b1["data"])

    # G4(b): excluded without evidence_refs -> SCHEMA
    b2 = deepcopy(b)
    for sd in b2["data"]["scope_decisions"]:
        if sd["disposition"] == "excluded":
            del sd["evidence_refs"]
    write(base / "output.yaml", b2)
    validate(R, base, error="SCHEMA")

    # G4(b): excluded citing an unverified fact -> UNVERIFIED
    b3 = deepcopy(b)
    b3["data"]["facts"].append(
        dict(
            id="F_HEARSAY",
            status="未検証",
            subject="旧経路",
            metric="廃止状況",
            period="2026年上期",
            definition="旧経路の運用状態",
            value="口頭伝聞で廃止と聴取",
            access="社内",
            source_ids=[],
            missing="廃止完了の公式リリース記録が未入手。",
            notes=[],
            unassigned_reason="out_of_scope",
        )
    )
    for sd in b3["data"]["scope_decisions"]:
        if sd["disposition"] == "excluded":
            sd["evidence_refs"] = ["F_HEARSAY"]
    write(base / "output.yaml", b3)
    validate(R, base, error="UNVERIFIED")

    # G4(c): pending_prereq with missing prerequisite_question_id -> FK
    b4 = deepcopy(b)
    for sd in b4["data"]["scope_decisions"]:
        if sd["disposition"] == "pending_prereq":
            sd["prerequisite_question_id"] = "Q_DOES_NOT_EXIST"
    write(base / "output.yaml", b4)
    validate(R, base, error="FK")


# ---------------------------------------------------------------------------
# Gate G5: Orphan Fact Accounting
# ---------------------------------------------------------------------------


def test_g5_orphan_fact_accounting(tmp_path):
    base = copy_v2_general(tmp_path)
    b = load(base / "output.yaml")

    # Removing unassigned_reason from F_CTX_ONLY -> ORPHAN_FACT
    b1 = deepcopy(b)
    for f in b1["data"]["facts"]:
        if f["id"] == "F_CTX_ONLY":
            del f["unassigned_reason"]
    write(base / "output.yaml", b1)
    validate(R, base, error="ORPHAN_FACT")

    # All 3 valid unassigned_reason values pass
    for reason in ("context_only", "out_of_scope", "pending_tree_update"):
        b_ok = deepcopy(b)
        for f in b_ok["data"]["facts"]:
            if f["id"] == "F_CTX_ONLY":
                f["unassigned_reason"] = reason
        write(base / "output.yaml", b_ok)
        validate(R, base)

    # Transitive calculation.inputs: F1 & F2 ONLY referenced via F3.calculation.inputs -> passes!
    b2 = deepcopy(b)
    for q in b2["data"]["questions"]:
        if q["id"] in ("Q1", "Q2"):
            q["refs"] = ["F3"]
        elif q["id"] == "Q3":
            q["refs"] = ["F3"]
        elif q["id"] == "Q4":
            q["context"] = []
    # Also move excluded evidence_refs to F4_NEW so F1 is purely transitive via F3
    for sd in b2["data"]["scope_decisions"]:
        if sd["disposition"] == "excluded":
            sd["evidence_refs"] = ["F4_NEW"]
    write(base / "output.yaml", b2)
    validate(R, base)


# ---------------------------------------------------------------------------
# Gate G6: Lineage-Based Gap Evolution
# ---------------------------------------------------------------------------


def test_g6_verify_gaps_lineage_evolution(tmp_path):
    contract = load_contract()
    gap = dict(
        question_id="Q_OLD",
        question="旧設問の文言はいくらか。",
        purpose="旧目的を確認する。",
        period="2025年",
        checked="旧資料のみ。",
        request="旧資料明細",
    )

    # 1. Exact direct match
    q_direct = {
        "Q_OLD": dict(
            id="Q_OLD",
            question=gap["question"],
            purpose=gap["purpose"],
            period=gap["period"],
        )
    }
    contract.verify_gaps([gap], q_direct)

    # 2. In-place refinement via evolved_from + matching tree_changes
    q_refined = {
        "Q_OLD": dict(
            id="Q_OLD",
            question="精査後の新しい設問文言はいくらか。",
            purpose="精査後の目的。",
            period="2025年〜2026年",
            evolved_from=["Q_OLD"],
        )
    }
    contract.verify_gaps(
        [gap],
        q_refined,
        tree_changes=[dict(action="refine_question", target_id="Q_OLD", reason="文言を精査した。")],
    )

    # 3. In-place refinement via tree_changes
    q_tc = {
        "Q_OLD": dict(
            id="Q_OLD",
            question="改訂した設問文言はいくらか。",
            purpose="改訂目的。",
            period="2026年",
        )
    }
    contract.verify_gaps(
        [gap],
        q_tc,
        tree_changes=[dict(action="refine_question", target_id="Q_OLD", reason="単位を明確化。")],
    )

    # 4. Split into successor questions (Q_OLD removed, Q_NEW_A/B carry evolved_from=[Q_OLD] + tree_changes)
    q_split = {
        "Q_NEW_A": dict(
            id="Q_NEW_A",
            question="分解後の設問A",
            purpose="目的A",
            period="2025年",
            evolved_from=["Q_OLD"],
        ),
        "Q_NEW_B": dict(
            id="Q_NEW_B",
            question="分解後の設問B",
            purpose="目的B",
            period="2025年",
            evolved_from=["Q_OLD"],
        ),
    }
    contract.verify_gaps(
        [gap],
        q_split,
        tree_changes=[
            dict(
                action="split_question",
                target_id="Q_NEW_A",
                from_ids=["Q_OLD"],
                to_ids=["Q_NEW_A", "Q_NEW_B"],
                reason="2問へ分解した。",
            )
        ],
    )

    # 5. Explicit disposal via scope_decisions
    for disp in ("excluded", "merged", "subsumed", "deferred", "pending_prereq"):
        contract.verify_gaps(
            [gap],
            {},
            scope_decisions=[
                dict(target_id="Q_OLD", target_kind="gap", disposition=disp, reason="整理済み。")
            ],
        )

    # 6. Unaddressed / silently dropped gap -> GAP
    with pytest.raises(contract.Bad, match="GAP"):
        contract.verify_gaps([gap], {})

    # 7. Silently altered wording without lineage -> GAP
    with pytest.raises(contract.Bad, match="GAP"):
        contract.verify_gaps(
            [gap],
            {
                "Q_OLD": dict(
                    id="Q_OLD",
                    question="無断で書き換えた設問",
                    purpose=gap["purpose"],
                    period=gap["period"],
                )
            },
        )

    # CLI test with ssot-craft/scripts/validate.py using split successor in v2.0
    base = copy_v2_general(tmp_path)
    a, b = load(base / "input.yaml"), load(base / "output.yaml")
    a["data"]["gaps"] = [
        dict(
            question_id="Q_LEGACY_SPLIT",
            question="旧ゲートウェイの総合性能はどうか。",
            purpose="性能ボトルネックを把握する。",
            period="2026年上期",
            checked="年報に内訳なし。",
            request="遅延・受付件数ログ",
        )
    ]
    write(base / "input.yaml", a)
    validate(R, base, error="GAP")

    # Adding evolved_from: [Q_LEGACY_SPLIT] + matching tree_changes satisfies G6 via CLI!
    for q in b["data"]["questions"]:
        if q["id"] == "Q4":
            q["evolved_from"] = ["Q_LEGACY_SPLIT"]
    b["data"]["tree_changes"].append(
        dict(
            action="split_question",
            target_id="Q4",
            from_ids=["Q_LEGACY_SPLIT"],
            to_ids=["Q4"],
            reason="総合性能の問いを遅延計測へ具体化した。",
        )
    )
    write(base / "output.yaml", b)
    validate(R, base)


# ---------------------------------------------------------------------------
# Gate G7: Canonical N-Depth Tree <-> View Isomorphism & Dual-Web Viewer
# ---------------------------------------------------------------------------


def test_g7_branch_coverage_regression():
    contract = load_contract()
    branches = [
        dict(id="ROOT", tree="T", parent_id=None, label="親"),
        dict(id="C_MIX_UNV", tree="T", parent_id="ROOT", label="未調査と未確認"),
        dict(id="C_DONE", tree="T", parent_id="ROOT", label="全確認済"),
        dict(id="C_EMPTY_UNINV", tree="T", parent_id="ROOT", label="未調査のみ"),
        dict(id="C_CONFLICT", tree="T", parent_id="ROOT", label="反証あり"),
    ]
    questions = [
        dict(id="Q1", branch_id="C_MIX_UNV", coverage="未調査", counter_refs=[]),
        dict(id="Q2", branch_id="C_MIX_UNV", coverage="未確認", counter_refs=[]),
        dict(id="Q3", branch_id="C_DONE", coverage="確認済", counter_refs=[]),
        dict(id="Q4", branch_id="C_EMPTY_UNINV", coverage="未調査", counter_refs=[]),
        dict(id="Q5", branch_id="C_CONFLICT", coverage="一部確認", counter_refs=["F_C"]),
    ]
    # Critical regression: {"未調査", "未確認"} MUST be "未確認", NOT "一部確認"!
    assert contract.branch_coverage("C_MIX_UNV", branches, questions) == "未確認"
    assert contract.branch_coverage("C_DONE", branches, questions) == "確認済"
    assert contract.branch_coverage("C_EMPTY_UNINV", branches, questions) == "未調査"
    assert contract.branch_coverage("C_CONFLICT", branches, questions) == "矛盾あり"
    # Recursive container rollup: ROOT contains C_CONFLICT => "矛盾あり"
    assert contract.branch_coverage("ROOT", branches, questions) == "矛盾あり"

    # Without C_CONFLICT, ROOT has {未調査, 未確認, 確認済} => "一部確認"
    q_no_conflict = [q for q in questions if q["id"] != "Q5"]
    assert contract.branch_coverage("ROOT", branches, q_no_conflict) == "一部確認"

    # Container with only {未調査, 未確認} across children => "未確認"
    q_unverified_only = [q for q in questions if q["id"] in ("Q1", "Q2", "Q4")]
    assert contract.branch_coverage("ROOT", branches, q_unverified_only) == "未確認"


def test_g7_cross_links_intra_tree_smell_warning():
    contract = load_contract()
    evidence = load(FIXTURES / "v2_general_case/research_output.yaml")["data"]
    # Baseline has only 1 cross-tree link -> no intra-tree smell warning
    assert not contract.evidence_warnings(evidence)

    # Add 3 intra-tree cross_links inside 構成要素・構造 -> emits warning!
    ev_smell = deepcopy(evidence)
    ev_smell["cross_links"].extend(
        [
            dict(from_id="B_COMP_CORE_SPEC", to_id="B_COMP_SUPP", relation="see_also", note="関連1"),
            dict(from_id="B_COMP_CORE_PERF", to_id="B_COMP_SUPP", relation="see_also", note="関連2"),
            dict(from_id="B_COMP_SUPP", to_id="B_COMP_MINOR", relation="see_also", note="関連3"),
        ]
    )
    warnings = contract.evidence_warnings(ev_smell)
    assert len(warnings) >= 1


def test_g7_ndepth_deck_end_to_end_and_viewer(tmp_path):
    evidence = load(FIXTURES / "v2_general_case/research_output.yaml")["data"]
    base, inp, out = build_understanding_v2(tmp_path, evidence)

    # 1. Validate v2.0 understanding-deck (non-corporate, N-depth Container Branches, cross_links)
    validate(U, base)

    # Verify Container Branch TOC links point to direct child TOC pages
    pages_by_no = {p["page"]: p for p in out["data"]["pages"]}
    root_toc = next(p for p in out["data"]["pages"] if p["role"] == "目次" and p["branch_id"] == "B_COMP_ROOT")
    child_toc_targets = {pages_by_no[lk["page"]]["branch_id"] for lk in root_toc["links"]}
    assert {"B_COMP_CORE", "B_COMP_SUPP", "B_COMP_MINOR"} <= child_toc_targets

    # Verify canonical cross_link (B_COMP_CORE_PERF -> Q_DYN_FAIL) is wired into B_COMP_CORE_PERF's TOC
    perf_toc = next(
        p for p in out["data"]["pages"] if p["role"] == "目次" and p["branch_id"] == "B_COMP_CORE_PERF"
    )
    perf_target_qids = {
        qid
        for lk in perf_toc["links"]
        for qid in pages_by_no[lk["page"]].get("question_ids", [])
    }
    assert "Q_DYN_FAIL" in perf_target_qids

    # 2. Render PPTX + PDF + MD
    run(SKILLS / U / "scripts/render.py", base / "input.yaml", base / "output.yaml")
    validate(U, base, "--check-files")

    # 3. Verify PPTX lint passes with 0 FAIL
    lint = run(
        SKILLS / U / "scripts/pptx_lint.py",
        base / "understanding.pptx",
        "--deck-type",
        "understanding",
        "--pdf",
        base / "understanding.pdf",
        "--input",
        base / "input.yaml",
        "--output",
        base / "output.yaml",
    )
    assert "0 FAIL" in lint

    # 4. Verify PDF page count, bookmarks, clickable links, and hierarchical breadcrumb codes
    with pymupdf.open(base / "understanding.pdf") as pdf:
        prs = Presentation(base / "understanding.pptx")
        assert len(pdf) == len(prs.slides) == len(out["data"]["pages"])
        toc = pdf.get_toc()
        assert len(toc) == len(pdf)
        all_text = "\n".join(page.get_text() for page in pdf)
        # Hierarchical dot codes for L2/L3/L4 branches
        assert "2.1.1" in all_text
        assert "2.1.1.1" in all_text
        # Breadcrumb contains parent hierarchy on deep L4 body page
        l4_page = next(
            p for p in out["data"]["pages"] if p["role"] != "目次" and p["branch_id"] == "B_COMP_CORE_SPEC"
        )
        l4_text = pdf[l4_page["page"] - 1].get_text()
        assert "2.1.1.1" in l4_text
        assert "構成要素・構造" in l4_text

    # 5. Viewer generation (lightweight + standalone)
    viewer_out = base / "index.html"
    run(
        SKILLS / U / "scripts/viewer.py",
        base / "input.yaml",
        base / "output.yaml",
        "--out",
        viewer_out,
        "--research-url",
        "../research/research.html",
    )
    assert viewer_out.is_file() and viewer_out.stat().st_size > 1000
    v_html = viewer_out.read_text()
    assert "../research/research.html" in v_html
    assert "B_COMP_ROOT" in v_html
    assert "causal_link" in v_html
    assert "つばめ通信" not in v_html

    standalone_out = base / "standalone.html"
    run(
        SKILLS / U / "scripts/viewer.py",
        base / "input.yaml",
        base / "output.yaml",
        "--out",
        standalone_out,
        "--standalone",
    )
    assert standalone_out.is_file() and standalone_out.stat().st_size > viewer_out.stat().st_size


def test_g7_reading_order_violation(tmp_path):
    evidence = load(FIXTURES / "v2_general_case/research_output.yaml")["data"]
    base, inp, out = build_understanding_v2(tmp_path, evidence)

    # Swap Q2 and Q3 on their body pages (updating TOC link labels & approved_pages to isolate READING_ORDER)
    pages = out["data"]["pages"]
    p_q2 = next(p for p in pages if p.get("question_ids") == ["Q2"])
    p_q3 = next(p for p in pages if p.get("question_ids") == ["Q3"])
    for key in ("title", "message", "bullets", "caveats", "role", "question_ids", "fact_ids", "badge"):
        p_q2[key], p_q3[key] = p_q3[key], p_q2[key]
    by_no = {p["page"]: p for p in pages}
    for p in pages:
        if p["role"] == "目次":
            for lk in p["links"]:
                lk["label"] = by_no[lk["page"]]["title"]
    inp["data"]["approved_pages"] = deepcopy(pages)
    write(base / "input.yaml", inp)
    write(base / "output.yaml", out)
    validate(U, base, error="READING_ORDER")


# ---------------------------------------------------------------------------
# Declarative Packs, Overlays, compose_design.py & design.py
# ---------------------------------------------------------------------------


def test_packs_schema_self_validation():
    root = SKILLS / R / "assets/packs"
    schema = load(root / "pack.schema.yaml")
    jsonschema.Draft202012Validator.check_schema(schema)
    v = jsonschema.Draft202012Validator(schema)
    yamls = sorted(p for p in root.rglob("*.yaml") if p.name != "pack.schema.yaml")
    assert len(yamls) >= 12  # 5 packs + 7 bm overlays
    for p in yamls:
        v.validate(load(p))


@pytest.mark.parametrize(
    "fixture_rel,expected_pack,expected_slot",
    [
        ("corporate_multi_bm/research_input.yaml", "corporate", "C0_ENTITY_MAP"),
        ("sme_restaurant_mfg/research_input.yaml", "corporate", "C0_ENTITY_MAP"),
        ("general/research_input.yaml", "general", "G0_SCOPE_MAP"),
        ("book_synthesis/research_input.yaml", "book-synthesis", "BK0_ENTRY_TERMS"),
        ("tech_architecture/research_input.yaml", "tech-architecture", "TA0_CONTEXT_BOUNDARY"),
        ("market_industry/research_input.yaml", "market-industry", "MI0_MARKET_DEF"),
    ],
)
def test_compose_design_all_packs_and_outline(tmp_path, fixture_rel, expected_pack, expected_slot):
    work = tmp_path / fixture_rel.split("/")[0]
    work.mkdir()
    inp_path = work / "input.yaml"
    out_path = work / "output.yaml"
    outline_path = work / "outline.md"
    shutil.copy(FIXTURES / fixture_rel, inp_path)

    run(
        SKILLS / R / "scripts/compose_design.py",
        inp_path,
        out_path,
        "--outline",
        outline_path,
    )
    validate(R, work)
    out = load(out_path)
    assert out["schema_version"] == "2.0"
    assert out["state"] == "確認待ち"
    d = out["data"]
    assert d["domain_pack"] == expected_pack
    assert not d["facts"]
    assert all(q["coverage"] == "未調査" for q in d["questions"])
    slots = {x.get("slot_id") for x in (*d["branches"], *d["questions"]) if x.get("slot_id")}
    assert expected_slot in slots
    assert outline_path.is_file()
    outline = outline_path.read_text()
    assert expected_pack in outline
    assert len(outline.splitlines()) >= 10


def test_custom_overlay_adds_specializes_replaces_removes(tmp_path):
    work = tmp_path / "overlay_test"
    work.mkdir()
    inp_path = work / "input.yaml"
    out_path = work / "output.yaml"
    shutil.copy(FIXTURES / "corporate_multi_bm/research_input.yaml", inp_path)
    custom_overlay = FIXTURES / "corporate_multi_bm/custom_overlay.yaml"

    # Also validate custom_overlay itself against pack.schema.yaml
    schema = load(SKILLS / R / "assets/packs/pack.schema.yaml")
    jsonschema.Draft202012Validator(schema).validate(load(custom_overlay))

    run(
        SKILLS / R / "scripts/compose_design.py",
        inp_path,
        out_path,
        "--overlay",
        custom_overlay,
        "--entities",
        FIXTURES / "corporate_multi_bm/entities.yaml",
    )
    validate(R, work)
    d = load(out_path)["data"]
    slot_ids = {x.get("slot_id") for x in (*d["branches"], *d["questions"]) if x.get("slot_id")}
    # adds & specializes & replaces
    assert "OV_CUSTOM_CONCENTRATION" in slot_ids
    assert "OV_CUSTOM_PRICING" in slot_ids
    assert "OV_CUSTOM_CAPACITY" in slot_ids
    # replaces auto-logged subsumed ScopeDecision
    sds = d.get("scope_decisions", [])
    assert any(
        sd["target_id"] == "B_SUPPLY_CAPITAL"
        and sd["disposition"] == "subsumed"
        and sd.get("subsumed_by") == "OV_CUSTOM_CAPACITY"
        for sd in sds
    )
    # removes auto-logged deferred ScopeDecision and removed C5_CAPITAL_ALLOC from active slots
    assert "C5_CAPITAL_ALLOC" not in slot_ids
    assert any(
        sd["target_id"] == "C5_CAPITAL_ALLOC" and sd["disposition"] == "deferred"
        for sd in sds
    )


@pytest.mark.parametrize(
    "model", ["deli", "lease", "manufacturing", "projects", "restaurant", "saas", "sms"]
)
def test_design_py_all_seven_bm_models(tmp_path, model):
    base = shutil.copytree(SKILLS / R / "examples", tmp_path / f"bm_{model}")
    a = load(base / "input.yaml")
    a["data"].update(
        mode="設計",
        subject="かわせみ産業",
        scope="2026年",
        purpose="中立的な事実ベースで事業構造を確認する。",
        analysis="企業分析",
    )
    del a["data"]["materials"]
    write(base / "input.yaml", a)
    run(SKILLS / R / "scripts/design.py", base / "input.yaml", base / "draft.yaml", "--model", model)
    draft = load(base / "draft.yaml")["data"]
    assert not draft["facts"] and all(q["coverage"] == "未調査" for q in draft["questions"])
    assert {b["tree"] for b in draft["branches"]} == {"全社", "個別事業", "個別事象"}
    text = str(draft)
    for forbidden in ("つばめ通信", "買い手", "取得対価", "提示価格"):
        assert forbidden not in text


# ---------------------------------------------------------------------------
# Template, Schema Sync, Confidentiality & Skill Sync Hygiene
# ---------------------------------------------------------------------------


def test_template_hygiene_and_confidentiality():
    lease_text = (SKILLS / R / "assets/templates/business-models/lease.yaml").read_text()
    assert "lease-7" not in lease_text
    assert "lease-8" not in lease_text
    for bad in ("循環決済", "未納品", "返金", "買い手", "取得対価"):
        assert bad not in lease_text

    comp_text = (SKILLS / R / "assets/templates/research-trees/company-analysis.yaml").read_text()
    for bad in ("買い手", "買収後も", "取得対価", "提示価格"):
        assert bad not in comp_text

    forbidden_re = re.compile(r"(?<!売り手・)買い手|取得対価|提示価格|支配権変更|買収後も")
    for root in (SKILLS / R / "assets/packs", FIXTURES):
        for p in sorted(root.rglob("*.yaml")):
            text = p.read_text()
            assert not forbidden_re.search(text), f"Confidential/bias leak in {p}"
            assert not re.search("[①②③④]", text), f"Circled numeral in {p}"

    for skill_name in (P, R, U, S, E, G, "ssot-retro"):
        skill = SKILLS / skill_name
        for p in [
            skill / "SKILL.md",
            *skill.glob("references/*.schema.yaml"),
            *skill.glob("assets/**/*.yaml"),
        ]:
            if p.is_file():
                assert not re.search("[①②③④]", p.read_text()), f"Circled numeral in {p}"


def test_schema_v2_defs_synchronized_across_all_seven_embedding_schemas():
    embedding_schemas = [
        SKILLS / R / "references/input.schema.yaml",
        SKILLS / R / "references/output.schema.yaml",
        SKILLS / U / "references/input.schema.yaml",
        SKILLS / U / "references/output.schema.yaml",
        SKILLS / S / "references/input.schema.yaml",
        SKILLS / E / "references/input.schema.yaml",
        SKILLS / E / "references/output.schema.yaml",
    ]
    shared_defs = (
        "Evidence",
        "Orientation",
        "Entity",
        "BoundaryRule",
        "ScopeDecision",
        "CrossLink",
        "TreeChange",
        "Branch",
        "Fact",
        "Question",
        "Source",
        "Calculation",
    )
    baseline = load(embedding_schemas[0])["$defs"]
    for key in shared_defs:
        assert key in baseline, f"Missing $defs/{key} in {embedding_schemas[0]}"
    for path in embedding_schemas[1:]:
        defs = load(path)["$defs"]
        for key in shared_defs:
            assert defs.get(key) == baseline[key], f"$defs/{key} mismatch in {path}"

    # All 12 schemas accept schema_version 1.0 and 2.0
    for skill_name in (P, R, U, S, E, G):
        for kind in ("input", "output"):
            s = load(SKILLS / skill_name / f"references/{kind}.schema.yaml")
            assert s["properties"]["schema_version"]["enum"] == ["1.0", "2.0"]


def test_sync_skills_dry_run():
    script = ROOT / "scripts/sync-skills.sh"
    assert script.is_file() and os.access(script, os.X_OK)
    res = subprocess.run(
        ["bash", str(script), "--dry-run"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert res.returncode == 0, res.stderr + res.stdout
    assert "Synced 7 skills" in res.stdout


def test_ssot_retro_covers_v2_six_skills():
    retro_skill = (SKILLS / "ssot-retro/SKILL.md").read_text()
    retro_script = (SKILLS / "ssot-retro/scripts/extract_ssot_feedback.py").read_text()
    for token in ("research-craft", "ssot-craft", "understanding-deck", "compose_design.py", "viewer.py"):
        assert token in retro_skill or token in retro_script, f"Missing v2 token {token} in ssot-retro"



# ---------------------------------------------------------------------------
# Round 1 Adversarial Regression Tests (P0-1 through P1-10)
# ---------------------------------------------------------------------------


def test_p0_5_schema_version_downgrade_rejected(tmp_path):
    """P0-5: input schema_version='2.0' with output schema_version='1.0' MUST be rejected."""
    base = copy_v2_general(tmp_path, "p0_5")
    b = load(base / "output.yaml")
    b["schema_version"] = "1.0"
    write(base / "output.yaml", b)
    validate(R, base, error="VERSION")


def test_p0_6_unknown_pack_rejected_and_builtin_registry_cross_skill(tmp_path):
    """P0-6: unknown/typo domain_pack rejected (PACK_UNKNOWN) and non-ssot-craft skills still enforce built-in pack rules."""
    base = copy_v2_general(tmp_path, "p0_6")
    a, b = load(base / "input.yaml"), load(base / "output.yaml")

    for bad_pack in ("corp", "book_synthesis"):
        a_bad, b_bad = deepcopy(a), deepcopy(b)
        a_bad["data"]["domain_pack"] = bad_pack
        b_bad["data"]["domain_pack"] = bad_pack
        write(base / "input.yaml", a_bad)
        write(base / "output.yaml", b_bad)
        validate(R, base, error="PACK_UNKNOWN")

    # Non-ssot-craft skill (understanding-deck/validate.py) MUST still enforce BACKBONE via built-in registry
    evidence = load(FIXTURES / "v2_general_case/research_output.yaml")["data"]
    u_base, u_inp, u_out = build_understanding_v2(tmp_path, evidence)
    ev = u_inp["data"]["evidence"]
    for br in ev["branches"]:
        if br.get("slot_id") == "G2_MECHANISM_AND_LIMITS":
            del br["slot_id"]
    for q in ev["questions"]:
        if q.get("slot_id") == "G2_MECHANISM_AND_LIMITS":
            del q["slot_id"]
    write(u_base / "input.yaml", u_inp)
    validate(U, u_base, error="BACKBONE")


def test_p0_7_all_seven_gate_exploits_blocked(tmp_path):
    """P0-7: Close all 7 empirically reproduced gate-bypass loopholes in G1-G6 and reconcile.py."""
    base = copy_v2_general(tmp_path, "p0_7")
    a, b = load(base / "input.yaml"), load(base / "output.yaml")
    contract = load_contract()

    # 1. G1 BACKBONE: disposition='active' in scope_decisions MUST NOT satisfy missing mandatory slot
    b_active = deepcopy(b)
    for br in b_active["data"]["branches"]:
        if br.get("slot_id") == "G2_MECHANISM_AND_LIMITS":
            del br["slot_id"]
    for q in b_active["data"]["questions"]:
        if q.get("slot_id") == "G2_MECHANISM_AND_LIMITS":
            del q["slot_id"]
    b_active["data"]["scope_decisions"].append(
        dict(
            target_id="G2_MECHANISM_AND_LIMITS",
            target_kind="backbone_slot",
            disposition="active",
            reason="形だけのactive宣言",
        )
    )
    write(base / "output.yaml", b_active)
    validate(R, base, error="BACKBONE")

    # 2. G2 ENTITY_COV: orientation.entities=[] rejected when pack has entity_templates
    b_no_ent = deepcopy(b)
    b_no_ent["data"]["orientation"]["entities"] = []
    b_no_ent["data"]["scope_decisions"] = [
        sd for sd in b_no_ent["data"]["scope_decisions"] if sd["target_kind"] != "entity"
    ]
    write(base / "output.yaml", b_no_ent)
    validate(R, base, error="ENTITY_COV")

    # 3. G3 HYBRID_BRANCH: branch with both child branches AND direct questions rejected in v2.0
    b_hybrid = deepcopy(b)
    b_hybrid["data"]["questions"][0]["branch_id"] = "B_COMP_ROOT"
    write(base / "output.yaml", b_hybrid)
    validate(R, base, error="HYBRID_BRANCH")

    # 3b. G3 case-insensitive placeholder ("tbd", "todo") rejected
    for bad_axis in ("tbd", "todo"):
        b_ph = deepcopy(b)
        for br in b_ph["data"]["branches"]:
            if br["id"] == "B_COMP_ROOT":
                br["split_axis"] = bad_axis
        write(base / "output.yaml", b_ph)
        validate(R, base, error="PLACEHOLDER")

    # 4a. G4 SCOPE_DECISION: self-referential pending_prereq rejected
    b_self = deepcopy(b)
    for sd in b_self["data"]["scope_decisions"]:
        if sd["disposition"] == "pending_prereq":
            sd["target_id"] = "Q4"
            sd["prerequisite_question_id"] = "Q4"
    write(base / "output.yaml", b_self)
    validate(R, base, error="SCOPE_DECISION")

    # 4b. G4 SCOPE_DECISION: already-確認済 pending_prereq rejected
    b_done_prereq = deepcopy(b)
    for sd in b_done_prereq["data"]["scope_decisions"]:
        if sd["disposition"] == "pending_prereq":
            sd["prerequisite_question_id"] = "Q2"  # Q2 is 確認済
    write(base / "output.yaml", b_done_prereq)
    validate(R, base, error="SCOPE_DECISION")

    # 4c. G4 SCOPE_DECISION: dangling subsumed_by rejected
    b_dangling = deepcopy(b)
    b_dangling["data"]["scope_decisions"].append(
        dict(
            target_id="Q_OLD_X",
            target_kind="question",
            disposition="subsumed",
            subsumed_by="NO_SUCH_TARGET_999",
            reason="存在しない統合先",
        )
    )
    write(base / "output.yaml", b_dangling)
    validate(R, base, error="FK")

    # 4d. G4 SCOPE_DECISION: superseded fact (F4_OLD) in excluded.evidence_refs rejected
    b_sup = deepcopy(b)
    for sd in b_sup["data"]["scope_decisions"]:
        if sd["disposition"] == "excluded":
            sd["evidence_refs"] = ["F4_OLD"]
    write(base / "output.yaml", b_sup)
    validate(R, base, error="SCOPE_DECISION")

    # 5. G5: unassigned_reason on fact already cited in refs rejected
    b_cited_unassigned = deepcopy(b)
    for f in b_cited_unassigned["data"]["facts"]:
        if f["id"] == "F1":
            f["unassigned_reason"] = "context_only"
    write(base / "output.yaml", b_cited_unassigned)
    validate(R, base, error="ORPHAN_FACT")

    # 6a. G6 GAP: scope_decisions with wrong target_kind ('branch') MUST NOT satisfy a gap
    gap = dict(
        question_id="Q_DROP",
        question="落とした設問",
        purpose="確認目的",
        period="2026年",
        checked="未確認",
        request="追加資料",
    )
    with pytest.raises(contract.Bad, match="GAP"):
        contract.verify_gaps(
            [gap],
            {},
            scope_decisions=[
                dict(target_id="Q_DROP", target_kind="branch", disposition="deferred", reason="誤った種別")
            ],
        )

    # 6b. G6 GAP: evolved_from without matching tree_changes MUST fail with GAP
    with pytest.raises(contract.Bad, match="GAP"):
        contract.verify_gaps(
            [gap],
            {
                "Q_OTHER": dict(
                    id="Q_OTHER",
                    question="別の設問",
                    purpose="別の目的",
                    period="2026年",
                    evolved_from=["Q_DROP"],
                )
            },
            tree_changes=[],
        )


def test_p0_7_reconcile_enforces_design_ref_and_design_run_validation(tmp_path):
    """P0-7 reconcile.py: v2.0 実査 requires design_run_id & design_ref, validates RunDesign even in 確認待ち, and requires RunDesign review=確認済 on 完了 projects."""
    project = tmp_path / "proj_p07"
    project.mkdir()
    design_dir = project / "design"
    exec_dir = project / "research"
    design_dir.mkdir()
    exec_dir.mkdir()

    design_out = load(FIXTURES / "v2_general_case/design_output.yaml")
    exec_in = load(FIXTURES / "v2_general_case/research_input.yaml")
    exec_out = load(FIXTURES / "v2_general_case/research_output.yaml")
    design_in = deepcopy(exec_in)
    design_in["id"] = design_out["input_id"]
    design_in["data"]["mode"] = "設計"
    design_in["data"]["web"] = False
    design_in["data"].pop("design_ref", None)
    design_in["data"].pop("materials", None)
    write(design_dir / "input.yaml", design_in)
    write(design_dir / "output.yaml", design_out)

    exec_in["data"]["design_ref"] = design_out["id"]
    exec_out["data"]["design_ref"] = design_out["id"]
    write(exec_dir / "input.yaml", exec_in)
    write(exec_dir / "output.yaml", exec_out)
    run(SKILLS / R / "scripts/web.py", exec_dir / "input.yaml", exec_dir / "output.yaml")

    baseline = {
        "R01": dict(
            request="設計と実査の整合を確認する。",
            owner="research",
            acceptance="design_run_id と design_ref の一致",
            deliverable="台帳と閲覧版",
        )
    }
    write(project / "baseline.yaml", baseline)
    write(
        project / "requirements.yaml",
        {
            "R01": dict(
                request="設計と実査の整合を確認する。",
                owner="research",
                acceptance="design_run_id と design_ref の一致",
                deliverable="台帳と閲覧版",
                reason="設計起点の実査を保証するため。",
                evidence="research/output.yaml",
                decision="維持",
                status="例で確認",
            )
        },
    )
    proj_in = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="project.input",
        id="IN_P07",
        data=dict(
            goal="設計から実査までの系譜を管理する。",
            scope="2025年上期と2026年上期",
            requested=["research"],
            review_order=["設計確認", "実査確認"],
            exclude=[],
            extra_research=False,
            agreements=["設計ランを承認した。"],
            materials=deepcopy(exec_in["data"]["materials"]),
            reader="開発チーム",
            author_note="設計起点で実査を行う。",
            audiences=["開発チーム"],
            baseline="baseline.yaml",
        ),
    )
    proj_out = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="project.output",
        id="PJT_P07",
        input_id="IN_P07",
        input_revision="r1",
        state="完了",
        data=dict(
            runs=[
                dict(
                    id="RunDesign",
                    kind="research",
                    input_id=design_in["id"],
                    input_revision=design_in["revision"],
                    output_id=design_out["id"],
                    output_revision=design_out["revision"],
                    state=design_out["state"],
                    uses=[],
                    review="確認済",
                    deliverable="調査設計書",
                    receiver="依頼者",
                    access="社内",
                    acceptance="設計ツリー確認",
                    remaining=design_out["remaining"],
                    directory="design",
                ),
                dict(
                    id="RunExec",
                    kind="research",
                    input_id=exec_in["id"],
                    input_revision=exec_in["revision"],
                    output_id=exec_out["id"],
                    output_revision=exec_out["revision"],
                    state=exec_out["state"],
                    uses=[],
                    design_run_id="RunDesign",
                    review="確認済",
                    deliverable="台帳と閲覧版",
                    receiver="依頼者",
                    access="社内",
                    acceptance="対象と出典の照合",
                    remaining=exec_out["remaining"],
                    directory="research",
                ),
            ],
            deliveries=["RunExec"],
            next_actions=["未確認項目の追加計測を行う。"],
            decisions=["設計ランを起点に実査を完了した。"],
            requirements="requirements.yaml",
        ),
        files=[],
        checks=[dict(item="設計・実査系譜の照合", result="合格", detail="design_run_id を確認。")],
        remaining=["追加計測が未確認。"],
    )
    write(project / "input.yaml", proj_in)
    write(project / "output.yaml", proj_out)
    run(SKILLS / P / "scripts/reconcile.py", project)

    # 1. Missing design_run_id on v2.0 実査 run -> rejected (DESIGN_REF)
    p_no_did = deepcopy(proj_out)
    del p_no_did["data"]["runs"][1]["design_run_id"]
    write(project / "output.yaml", p_no_did)
    run(SKILLS / P / "scripts/reconcile.py", project, error="DESIGN_REF")

    # 2. Unreviewed RunDesign (review='未実施') on state='完了' project -> rejected
    p_unrev = deepcopy(proj_out)
    p_unrev["data"]["runs"][0]["review"] = "未実施"
    write(project / "output.yaml", p_unrev)
    run(SKILLS / P / "scripts/reconcile.py", project, error="DESIGN_REF")

    # 3. Corrupt RunDesign (EMPTY_BRANCH) MUST be caught even when RunDesign.state == '確認待ち' (on in-progress project)
    p_pending = deepcopy(proj_out)
    p_pending["state"] = "確認待ち"
    p_pending["usable"] = "設計・実査の進行中版"
    p_pending["resume_when"] = "設計確認完了後"
    p_pending["data"]["deliveries"] = []
    p_pending["data"]["runs"][0]["state"] = "確認待ち"
    write(project / "output.yaml", p_pending)
    d_bad = deepcopy(design_out)
    d_bad["state"] = "確認待ち"
    d_bad["usable"] = "設計案"
    d_bad["resume_when"] = "確認後"
    d_bad["remaining"] = ["設計確認待ち"]
    d_bad["data"]["branches"].append(
        dict(
            id="B_EMPTY_DESIGN",
            tree="対象全体像",
            parent_id=None,
            label="空の設計枝",
            stop_when="資料を確認できた時点。",
        )
    )
    write(design_dir / "output.yaml", d_bad)
    run(SKILLS / P / "scripts/reconcile.py", project, error="EMPTY_BRANCH")


def test_p0_3_design_ref_loaded_and_phantom_scope_decisions_rejected(tmp_path):
    """P0-3: ssot-craft/validate.py --check-files loads design_ref and rejects fabricated/phantom scope_decisions.target_id."""
    root = tmp_path / "p0_3"
    design_dir = root / "design"
    exec_dir = root / "research"
    design_dir.mkdir(parents=True)
    exec_dir.mkdir(parents=True)

    # Create a matching design file from v2_general_case (plus B_LEGACY_EXCL so baseline excluded decision is real)
    exec_in = load(FIXTURES / "v2_general_case/research_input.yaml")
    exec_out = load(FIXTURES / "v2_general_case/research_output.yaml")
    design_in = deepcopy(exec_in)
    design_in["id"] = "IN_DESIGN_1"
    design_in["data"]["mode"] = "設計"
    design_in["data"]["web"] = False
    design_in["data"].pop("design_ref", None)
    design_in["data"].pop("materials", None)
    design_out = deepcopy(exec_out)
    design_out["id"] = "D_V2_1"
    design_out["input_id"] = "IN_DESIGN_1"
    design_out["state"] = "確認待ち"
    design_out["files"] = []
    design_out["checks"] = []
    design_out["usable"] = "設計案"
    design_out["resume_when"] = "承認後"
    design_out["data"].pop("design_ref", None)
    design_out["data"]["facts"] = []
    design_out["data"]["sources"] = []
    design_out["data"]["scope_decisions"] = []
    design_out["data"]["branches"].append(
        dict(
            id="B_LEGACY_EXCL",
            tree="対象全体像",
            parent_id=None,
            label="旧経路の稼働確認",
            stop_when="旧経路の廃止有無を確認できた時点。",
        )
    )
    design_out["data"]["questions"].append(
        dict(
            id="Q_FUTURE",
            branch_id="B_LEGACY_EXCL",
            label="旧経路と帯域増設試算",
            question="旧経路の稼働と帯域増設要否はどうか。",
            period="2026年上期",
            purpose="旧経路の影響を確認する。",
            coverage="未調査",
            checked="確認前",
            refs=[],
            context=[],
            counter_refs=[],
            caveats=[],
            request="旧経路ログ",
        )
    )
    for q in design_out["data"]["questions"]:
        q["coverage"] = "未調査"
        q["refs"] = []
        q["context"] = []
        q["counter_refs"] = []
        q.pop("answer", None)
        q.pop("conflict", None)
        q["request"] = q.get("request") or "一次資料"
    design_out["data"]["reading_order"] = [q["id"] for q in design_out["data"]["questions"]]
    write(design_dir / "input.yaml", design_in)
    write(design_dir / "output.yaml", design_out)

    exec_in["data"]["design_ref"] = "../design/output.yaml"
    exec_out["data"]["design_ref"] = "../design/output.yaml"
    write(exec_dir / "input.yaml", exec_in)
    write(exec_dir / "output.yaml", exec_out)
    run(SKILLS / R / "scripts/web.py", exec_dir / "input.yaml", exec_dir / "output.yaml")

    # Baseline valid lineage passes --check-files
    validate(R, exec_dir, "--check-files")

    # Fabricated/phantom target_id in scope_decisions MUST fail --check-files
    bad_exec = deepcopy(exec_out)
    bad_exec["data"]["scope_decisions"].append(
        dict(
            target_id="PHANTOM_SLOT_DOES_NOT_EXIST",
            target_kind="backbone_slot",
            disposition="deferred",
            reason="設計にもパックにも存在しない架空ID。",
        )
    )
    write(exec_dir / "output.yaml", bad_exec)
    validate(R, exec_dir, "--check-files", error="SCOPE_DECISION")


def test_p0_4_and_p1_8_compose_design_compact_neutral_and_book_overlay(tmp_path):
    """P0-4 & P1-8: compact entity-leaf tree, 0 hybrid branches, removes(excluded) rejected, --pack mismatch fails, zero corporate leaks on non-corporate packs, non-corporate overlay works."""
    # 1. Corporate multi-BM: 0 hybrid branches, supporting/minor are leaf branches, outline rolls up segment Q counts
    corp_dir = tmp_path / "corp_compact"
    corp_dir.mkdir()
    shutil.copy(FIXTURES / "corporate_multi_bm/research_input.yaml", corp_dir / "input.yaml")
    run(
        SKILLS / R / "scripts/compose_design.py",
        corp_dir / "input.yaml",
        corp_dir / "output.yaml",
        "--outline",
        corp_dir / "outline.md",
    )
    validate(R, corp_dir)
    d = load(corp_dir / "output.yaml")["data"]
    contract = load_contract()
    children = contract.branch_children_map(d["branches"])
    q_by_br = {}
    for q in d["questions"]:
        q_by_br.setdefault(q["branch_id"], []).append(q)
    # Zero hybrid branches (no branch has both child branches and direct questions)
    for br in d["branches"]:
        assert not (children.get(br["id"]) and q_by_br.get(br["id"])), f"Hybrid branch: {br['id']}"
    # Supporting (ENT_LEASE) and Minor (ENT_LAB) should be compact leaf branches (no sub-branch explosion)
    lease_branches = [br for br in d["branches"] if br.get("entity_id") == "ENT_LEASE"]
    lab_branches = [br for br in d["branches"] if br.get("entity_id") == "ENT_LAB"]
    assert len(lease_branches) == 1 and not children.get(lease_branches[0]["id"])
    assert len(lab_branches) == 1 and not children.get(lab_branches[0]["id"])
    # Segment row in outline.md rolls up child questions (> 0, not "| 0 |")
    outline = (corp_dir / "outline.md").read_text()
    seg_line = next(line for line in outline.splitlines() if "`SEG_COM`" in line)
    assert not seg_line.rstrip().endswith("| 0 |")

    # 2. removes(disposition: excluded) MUST be rejected
    bad_ov = tmp_path / "bad_removes_excluded.yaml"
    write(
        bad_ov,
        dict(
            kind="domain_overlay",
            id="custom/bad-rm",
            title="不正削除オーバーレイ",
            applies_to=["corporate"],
            operations=[
                dict(
                    op="removes",
                    target_slot="C5_CAPITAL_ALLOC",
                    disposition="excluded",
                    reason="設計段階で根拠なし除外を試みる。",
                )
            ],
        ),
    )
    run(
        SKILLS / R / "scripts/compose_design.py",
        corp_dir / "input.yaml",
        corp_dir / "out_bad.yaml",
        "--overlay",
        bad_ov,
        error="OVERLAY",
    )

    # 3. --pack mismatch with input.yaml domain_pack MUST fail fast
    run(
        SKILLS / R / "scripts/compose_design.py",
        corp_dir / "input.yaml",
        corp_dir / "out_mismatch.yaml",
        "--pack",
        "book-synthesis",
        error="PACK",
    )

    # 4. Zero corporate wording leaks in book-synthesis & tech-architecture + non-corporate overlay support
    for fx_rel in ("book_synthesis/research_input.yaml", "tech_architecture/research_input.yaml"):
        w = tmp_path / fx_rel.split("/")[0]
        w.mkdir()
        shutil.copy(FIXTURES / fx_rel, w / "input.yaml")
        extra = (
            ["--overlay", "book/practical-guide"]
            if "book_synthesis" in fx_rel
            else []
        )
        run(
            SKILLS / R / "scripts/compose_design.py",
            w / "input.yaml",
            w / "output.yaml",
            "--outline",
            w / "outline.md",
            *extra,
        )
        validate(R, w)
        combined = (w / "output.yaml").read_text() + "\n" + (w / "outline.md").read_text()
        for leak in ("事業・構造・採算・リスク観点", "全社共通費", "収益式"):
            assert leak not in combined, f"Corporate wording leak {leak!r} in {fx_rel}"


def test_p0_8_p0_9_p1_2_p1_5_toc_ranges_accordion_double_toc_and_taxonomy(tmp_path):
    """P0-8/P0-9/P1-2/P1-5: container TOC end_page covers final descendant, wide 17-branch TOC uses focus-expanded accordion with 0 L1-01 WARNs, <=2-page leaves suppress double TOCs, and viewer taxonomy/dynamic #count."""
    # Build a synthetic v2.0 corporate-like wide tree with 17 branches under 個別事業 (3 segments x 4-5 entities)
    # including a multi-page (>=3 Qs) leaf and compact (1-2 Qs) leaves
    sources = [
        dict(
            id="S1",
            title="架空事業年報",
            revision="第1版",
            locator="p.1",
            access="社内",
            quote="各部門の実績は100百万円。",
        )
    ]
    facts = [
        dict(
            id="F1",
            status="事実",
            subject="架空グループ",
            metric="売上高",
            period="2026年上期",
            definition="連結売上高",
            value="100百万円",
            number=100,
            unit="百万円",
            access="社内",
            source_ids=["S1"],
            verification="年報p.1を照合。",
            notes=[],
        )
    ]
    branches = [
        dict(
            id="C_ROOT",
            tree="対象全体像",
            parent_id=None,
            label="全体像と境界",
            slot_id="G0_SCOPE_MAP",
            stop_when="全体像を確定できた時点。",
        ),
        dict(
            id="D_ROOT",
            tree="動態・論点・例外",
            parent_id=None,
            label="例外と制約",
            slot_id="G2_MECHANISM_AND_LIMITS",
            stop_when="制約を整理できた時点。",
        ),
    ]
    entities = []
    questions = [
        dict(
            id="Q_C1",
            branch_id="C_ROOT",
            slot_id="G0_SCOPE_MAP",
            label="全体規模の確認",
            question="全体の売上高はいくらか。",
            period="2026年上期",
            purpose="全体規模を把握する。",
            coverage="確認済",
            checked="年報p.1を確認。",
            answer="2026年上期の売上高は100百万円である。",
            refs=["F1"],
            context=[],
            counter_refs=[],
            caveats=[],
        ),
        dict(
            id="Q_D1",
            branch_id="D_ROOT",
            slot_id="G2_MECHANISM_AND_LIMITS",
            label="例外事項の把握",
            question="期中の例外事項はあるか。",
            period="2026年上期",
            purpose="例外の影響を切り分ける。",
            coverage="未確認",
            checked="年報に記載なし。",
            refs=[],
            context=[],
            counter_refs=[],
            caveats=[],
            request="例外事項の一覧表",
        ),
    ]

    # 3 container segments under 構成要素・構造 with 5 + 5 + 4 = 14 child leaves -> 17 branches in one L1 tree!
    seg_specs = [("SEG1", "第一部門群", 5), ("SEG2", "第二部門群", 5), ("SEG3", "第三部門群", 4)]
    for s_idx, (sid, slabel, n_leaves) in enumerate(seg_specs, 1):
        branches.append(
            dict(
                id=sid,
                tree="構成要素・構造",
                parent_id=None,
                label=slabel,
                slot_id="G1_COMPONENTS" if s_idx == 1 else None,
                is_container=True,
                split_type="entity_instance",
                split_axis=f"{slabel}の事業単位分解",
                stop_when=f"{slabel}の配下事業を確認できた時点。",
            )
        )
        if branches[-1]["slot_id"] is None:
            del branches[-1]["slot_id"]
        for l_idx in range(1, n_leaves + 1):
            bid = f"{sid}_L{l_idx}"
            eid = f"ENT_{sid}_{l_idx}"
            # Make SEG1_L1 have 3 Qs (keeps its own leaf TOC); make others have 1 Q (<=2 -> suppressed double TOC!)
            n_qs = 3 if (s_idx == 1 and l_idx == 1) else 1
            entities.append(
                dict(
                    id=eid,
                    name=f"{slabel}ユニット{l_idx}",
                    kind="module",
                    parent_entity_id=None,
                    tier="core" if n_qs >= 3 else "minor",
                    tier_reason="ワイドツリー検証用の架空構成単位。",
                )
            )
            branches.append(
                dict(
                    id=bid,
                    tree="構成要素・構造",
                    parent_id=sid,
                    entity_id=eid,
                    label=f"{slabel}ユニット{l_idx}",
                    stop_when="事業実績または不足資料を特定できた時点。",
                )
            )
            for q_idx in range(1, n_qs + 1):
                qid = f"Q_{bid}_{q_idx}"
                is_done = (q_idx == 1 and l_idx % 2 == 1)
                q_obj = dict(
                    id=qid,
                    branch_id=bid,
                    entity_id=eid,
                    label=f"{slabel}U{l_idx}論点{q_idx}",
                    question=f"{slabel}ユニット{l_idx}の論点{q_idx}の実績はどうか。",
                    period="2026年上期",
                    purpose="ユニット別の状況を確認する。",
                    coverage="確認済" if is_done else "未確認",
                    checked="年報p.1を確認。" if is_done else "詳細明細は未入手。",
                    refs=["F1"] if is_done else [],
                    context=[],
                    counter_refs=[],
                    caveats=[],
                )
                if is_done:
                    q_obj["answer"] = "年報p.1より100百万円を確認した。"
                else:
                    q_obj["request"] = "ユニット別の月次実績表"
                questions.append(q_obj)

    evidence = dict(
        id="E_WIDE",
        revision="r1",
        as_of="2026-03-31",
        scope="架空ワイドツリー検証",
        domain_pack="general",
        overlays=[],
        design_ref="D_WIDE",
        orientation=dict(
            summary="17枝ワイドツリーの検証用架空対象。",
            boundary="架空検証データのみ対象。",
            entities=entities,
        ),
        cross_links=[
            dict(
                from_id="SEG1_L1",
                to_id="Q_D1",
                relation="causal_link",
                note="例外事項の影響を相互参照する。",
            )
        ],
        sources=sources,
        branches=branches,
        facts=facts,
        questions=questions,
        reading_order=[q["id"] for q in questions],
        highlights=["ワイドツリー検証。"],
    )

    base, inp, out = build_understanding_v2(tmp_path, evidence)
    validate(U, base)

    pages = out["data"]["pages"]
    # P1-2: <=2-page leaf under container (e.g., SEG1_L2 has 1 body page) MUST NOT have a redundant leaf TOC
    toc_branches = {p["branch_id"] for p in pages if p["role"] == "目次"}
    assert "SEG1" in toc_branches
    assert "SEG1_L1" in toc_branches  # 3 body pages -> keeps leaf TOC
    assert "SEG1_L2" not in toc_branches  # 1 body page under container -> suppressed double TOC!

    # Render + lint
    run(SKILLS / U / "scripts/render.py", base / "input.yaml", base / "output.yaml")
    validate(U, base, "--check-files")
    lint_json = run_json(
        SKILLS / U / "scripts/pptx_lint.py",
        base / "understanding.pptx",
        "--deck-type",
        "understanding",
        "--pdf",
        base / "understanding.pdf",
        "--input",
        base / "input.yaml",
        "--output",
        base / "output.yaml",
        "--json",
    )
    assert lint_json["fail"] == 0, lint_json
    # P0-9: Focus-expanded accordion MUST produce 0 L1-01 WARNs on wide 17-branch TOCs!
    toc_page_nos = {p["page"] for p in pages if p["role"] == "目次"}
    toc_l1_01 = [
        i for i in lint_json["issues"] if i["rule"] == "L1-01" and i["slide"] in toc_page_nos
    ]
    assert not toc_l1_01, f"Unexpected L1-01 on wide TOC slides: {toc_l1_01}"

    # P0-8: Container TOC end_page MUST include the final descendant leaf body page!
    seg1_toc = next(p for p in pages if p["role"] == "目次" and p["branch_id"] == "SEG1")
    seg1_desc_ids = {f"SEG1_L{k}" for k in range(1, 6)}
    seg1_last_body = max(
        p["page"] for p in pages if p["role"] != "目次" and p["branch_id"] in seg1_desc_ids
    )
    with pymupdf.open(base / "understanding.pdf") as pdf:
        seg1_text = pdf[seg1_toc["page"] - 1].get_text()
        assert f"〜{seg1_last_body}" in seg1_text or f"p.{seg1_last_body}" in seg1_text, (
            f"Container TOC p.{seg1_toc['page']} missing final descendant page {seg1_last_body}:\n{seg1_text}"
        )

    # P1-5: viewer.html has unified taxonomy & dynamic #count update
    viewer_out = base / "index.html"
    run(
        SKILLS / U / "scripts/viewer.py",
        base / "input.yaml",
        base / "output.yaml",
        "--out",
        viewer_out,
    )
    v_html = viewer_out.read_text()
    assert "count" in v_html


def test_p0_10_storyline_text_includes_subject_and_no_double_period(tmp_path):
    """P0-10: storyline-craft/scripts/text.py prepends fact['subject'], uses '：' for sentence values, and emits zero '。。'."""
    base = shutil.copytree(SKILLS / S / "examples", tmp_path / "story_p010")
    a, b = load(base / "input.yaml"), load(base / "output.yaml")
    a["schema_version"] = b["schema_version"] = "2.0"
    a["example"] = b["example"] = False

    # Add two segment facts with distinct subjects + a full-sentence fact ending in 。
    ev = a["data"]["evidence"]
    ev["domain_pack"] = "general"
    ev["orientation"] = dict(
        summary="2部門の売上と説明記録を比べる架空事例。",
        boundary="2026年上期の実績のみ対象。",
        entities=[
            dict(
                id="ENT_A",
                name="通信部門",
                kind="business",
                parent_entity_id=None,
                tier="minor",
                tier_reason="テスト対象部門A。",
            )
        ],
    )
    for br in ev["branches"]:
        for legacy_k in ("axis", "grain", "granularity_level"):
            br.pop(legacy_k, None)
    ev["branches"][0]["slot_id"] = "G0_SCOPE_MAP"
    ev["branches"][1]["parent_id"] = None
    ev["branches"][1]["slot_id"] = "G1_COMPONENTS"
    ev["branches"][1]["entity_id"] = "ENT_A"
    ev["branches"].append(
        dict(
            id="B3",
            tree="動態・論点・例外",
            parent_id=None,
            label="例外・制約",
            slot_id="G2_MECHANISM_AND_LIMITS",
            stop_when="制約を整理できた時点。",
        )
    )
    ev["facts"].extend(
        [
            dict(
                id="F_SEG_A",
                status="事実",
                subject="通信部門",
                metric="外部売上高",
                period="2026年上期",
                definition="部門別外部売上高",
                value="300百万円",
                number=300,
                unit="百万円",
                access="社内",
                source_ids=["S8"],
                verification="年報p.8を照合。",
                notes=[],
            ),
            dict(
                id="F_SEG_B",
                status="事実",
                subject="開発部門",
                metric="外部売上高",
                period="2026年上期",
                definition="部門別外部売上高",
                value="120百万円",
                number=120,
                unit="百万円",
                access="社内",
                source_ids=["S8"],
                verification="年報p.8を照合。",
                notes=[],
            ),
            dict(
                id="F_SENT",
                status="事実",
                subject="つばめ通信",
                metric="開示注記",
                period="2026年上期",
                definition="取消分の集計方法に関する説明",
                value="同社は取消分も配信数に含めて集計すると説明した。",
                access="社内",
                source_ids=["S9"],
                verification="年報p.9を照合。",
                notes=[],
            ),
        ]
    )
    ev["questions"].append(
        dict(
            id="Q3",
            branch_id="B3",
            slot_id="G2_MECHANISM_AND_LIMITS",
            label="部門別売上と注記",
            question="部門別の外部売上高と注記内容はどうか。",
            period="2026年上期",
            purpose="部門構成と集計注記を明確にする。",
            coverage="確認済",
            checked="年報p.8〜9を確認。",
            answer="通信部門300百万円・開発部門120百万円であり、取消分を含む注記がある。",
            refs=["F_SEG_A", "F_SEG_B", "F_SENT"],
            context=[],
            counter_refs=[],
            caveats=[],
        )
    )
    ev["reading_order"].append("Q3")

    # Reference the 3 new facts in the adopted claim
    b["data"]["claims"][0]["fact_ids"].extend(["F_SEG_A", "F_SEG_B", "F_SENT"])
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)

    run(SKILLS / S / "scripts/text.py", base / "input.yaml", base / "output.yaml")
    validate(S, base, "--check-files")
    md = (base / "story.md").read_text()
    assert "通信部門" in md and "開発部門" in md
    assert "。。" not in md
    assert "：" in md


def test_p0_11_interleaved_reading_order_and_all_five_packs_viewer_hotspots(tmp_path):
    """P0-11: interleaved reading_order round-trips through paginate.py -> validate.py, AND viewer.py produces 3/3 L1 tree hotspots across ALL 5 packs."""
    # 1. Interleaved reading_order round-trip
    evidence = load(FIXTURES / "v2_general_case/research_output.yaml")["data"]
    ev_interleaved = deepcopy(evidence)
    # Interleave Q_DYN_FAIL (Tree 3) right after Q1 (Tree 1) before Q2 (Tree 2)
    ro = [q for q in ev_interleaved["reading_order"] if q != "Q_DYN_FAIL"]
    ro.insert(1, "Q_DYN_FAIL")
    ev_interleaved["reading_order"] = ro
    u_base, _, _ = build_understanding_v2(tmp_path / "interleaved", ev_interleaved)
    validate(U, u_base)

    # 2. All 5 packs rendered + viewer.py: verify page 1 has 3/3 L1 tree hotspots!
    pack_fixtures = [
        ("corporate", "corporate_multi_bm/research_input.yaml"),
        ("general", "general/research_input.yaml"),
        ("book-synthesis", "book_synthesis/research_input.yaml"),
        ("tech-architecture", "tech_architecture/research_input.yaml"),
        ("market-industry", "market_industry/research_input.yaml"),
    ]
    for pack_id, fx_rel in pack_fixtures:
        w = tmp_path / f"pack_hotspots_{pack_id}"
        w.mkdir()
        shutil.copy(FIXTURES / fx_rel, w / "input.yaml")
        run(SKILLS / R / "scripts/compose_design.py", w / "input.yaml", w / "output.yaml")
        ev = load(w / "output.yaml")["data"]
        u_dir, _, _ = build_understanding_v2(w, ev)
        validate(U, u_dir)
        run(SKILLS / U / "scripts/render.py", u_dir / "input.yaml", u_dir / "output.yaml")
        viewer_html = u_dir / "index.html"
        run(
            SKILLS / U / "scripts/viewer.py",
            u_dir / "input.yaml",
            u_dir / "output.yaml",
            "--out",
            viewer_html,
        )
        html_text = viewer_html.read_text()
        # Extract embedded JSON payload and check page-1 tree hotspot count == 3 (all 3 L1 trees)
        m = re.search(r"const\s+data\s*=\s*(\{.*?\});\s*\n", html_text, re.S)
        assert m, f"Could not locate embedded viewer payload for {pack_id}"
        payload = json.loads(m.group(1))
        assert len(payload["trees"]) == 3, f"{pack_id} expected 3 trees"
        # First TOC page (page 1) should have clickable areas covering all 3 L1 tree targets
        p1_areas = payload["pages"][0].get("areas") or payload.get("areas", {}).get("1", [])
        tree_first_pages = {t["nav_page"] for t in payload["trees"] if t.get("nav_page")}
        if not tree_first_pages:
            tree_first_pages = {t["branches"][0]["nav_page"] for t in payload["trees"]}
        area_targets = {a[0] for a in p1_areas}
        matched = tree_first_pages & area_targets
        assert len(matched) == len(tree_first_pages) == 3, (
            f"Pack {pack_id}: expected 3/3 L1 tree hotspots on page 1, got {len(matched)}/3 "
            f"(expected targets={tree_first_pages}, actual={area_targets})"
        )


def test_p1_9_scope_summary_tier_rollup_and_optional_cover(tmp_path):
    """P1-9 & P1-4: scope='要点' prunes empty branches cleanly, multi-Q tier_rollup works, and optional role='表紙' works."""
    evidence = load(FIXTURES / "v2_general_case/research_output.yaml")["data"]

    # 1. scope: '要点' with subset of body pages (only Q1 and Q2) + omissions for remaining facts
    scripts = SKILLS / U / "scripts"
    sys.path.insert(0, str(scripts))
    try:
        from paginate import paginate
    finally:
        sys.path.remove(str(scripts))

    q_by_id = {q["id"]: q for q in evidence["questions"]}
    subset_body = [
        dict(
            title=q_by_id["Q1"]["label"],
            message=q_by_id["Q1"]["answer"],
            bullets=[q_by_id["Q1"]["checked"]],
            caveats=list(q_by_id["Q1"]["caveats"]),
            role="事実",
            branch_id=q_by_id["Q1"]["branch_id"],
            question_ids=["Q1"],
            fact_ids=list(q_by_id["Q1"]["refs"]),
            badge="事実",
            visual=dict(type="文章", reason="要点確認。"),
        ),
        dict(
            title="補助モジュール横断サマリー",
            message="永続化ブローカーと監視エクスポーターはいずれも未確認論点を確認中。",
            bullets=["複製遅延の実績が未確認。", "監視設定ファイルは未受領。"],
            caveats=[],
            role="疑問",
            branch_id="B_COMP_SUPP",
            question_ids=["Q5", "Q6"],
            fact_ids=[],
            badge="未検証",
            tier_rollup=True,
            visual=dict(type="文章", reason="複数論点を1頁へ要約。"),
        ),
    ]
    # Add optional cover slide (role: 表紙)
    cover = dict(
        title="HarborMQ 要点サマリー",
        message="2026年上期の主要処理件数と未確認論点の要点整理。",
        bullets=["基準日: 2026-03-31", "対象: HarborMQ 本番クラスタ"],
        caveats=[],
        role="表紙",
        branch_id="B_OV",
        visual=dict(type="文章", reason="冒頭表紙。"),
    )
    pages = paginate(evidence, [cover, *subset_body], scope="要点")
    assert pages[0]["role"] == "表紙" and pages[0]["page"] == 1

    shown_facts = {fid for p in pages if p["role"] not in ("目次", "表紙") for fid in p.get("fact_ids", [])}
    q_facts = {
        fid
        for q in evidence["questions"]
        for g in ("refs", "counter_refs", "context")
        for fid in q[g]
    }
    omissions = [
        dict(id=fid, reason="要点版のため省略。", locator="research/output.yaml")
        for fid in sorted(q_facts - shown_facts)
    ]
    gaps = [
        dict(
            question_id=q["id"],
            question=q["question"],
            period=q["period"],
            purpose=q["purpose"],
            checked=q["checked"],
            request=q["request"],
        )
        for q in evidence["questions"]
        if q["coverage"] != "確認済"
    ]
    w = tmp_path / "summary_cover"
    w.mkdir()
    inp = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="understanding.input",
        id="IN_SUM",
        data=dict(
            reader="要点把握担当者",
            scope="要点",
            stage="本編",
            evidence=deepcopy(evidence),
            important_sources=[],
            approved_pages=deepcopy(pages),
        ),
    )
    out = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="understanding.output",
        id="U_SUM",
        input_id="IN_SUM",
        input_revision="r1",
        state="完了",
        data=dict(pages=pages, gaps=gaps, omissions=omissions),
        files=[
            dict(format="pptx", path="understanding.pptx"),
            dict(format="pdf", path="understanding.pdf"),
            dict(format="md", path="understanding.md"),
        ],
        checks=[dict(item="要点版・表紙・rollup照合", result="合格", detail="要点構成を確認。")],
        remaining=["未確認論点あり。"],
    )
    write(w / "input.yaml", inp)
    write(w / "output.yaml", out)
    validate(U, w)
    run(SKILLS / U / "scripts/render.py", w / "input.yaml", w / "output.yaml")
    validate(U, w, "--check-files")


def test_p1_10_all_templates_v2_and_zero_ma_buyer_bias():
    """P1-10: all 6 output.template.yaml default to '2.0', and ALL ssot-craft/assets/templates/**/*.yaml have zero M&A buyer bias."""
    for skill_name in (P, R, U, S, E, G):
        tpl = load(SKILLS / skill_name / "assets/output.template.yaml")
        assert tpl.get("schema_version") == "2.0", f"{skill_name}/assets/output.template.yaml must default to '2.0'"

    bias_re = re.compile(r"支配権変更|取得対価|(?<!売り手・)買い手|提示価格|買収後も")
    for p in sorted((SKILLS / R / "assets/templates").rglob("*.yaml")):
        text = p.read_text()
        assert not bias_re.search(text), f"M&A buyer bias found in {p}"


def test_p0_1_p0_2_p1_7_linter_numeric_metric_and_acronym_checks(tmp_path):
    """P0-1/P0-2/P1-7: pptx_lint catches hallucinated slide numbers, headline-vs-chart metric mismatch, and undefined acronyms without false positives."""
    # 1. Numeric prose-vs-fact check (P0-1) on understanding-deck
    base = shutil.copytree(SKILLS / U / "examples", tmp_path / "lint_num")
    a, b = load(base / "input.yaml"), load(base / "output.yaml")
    a["example"] = b["example"] = False
    # Inject a hallucinated percentage (42.6%) not matching any linked fact (100, 120, 20%)
    b["data"]["pages"][1]["bullets"].append("4〜6月は前年同期比42.6%減となった。")
    a["data"]["approved_pages"] = deepcopy(b["data"]["pages"])
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)
    run(SKILLS / U / "scripts/render.py", base / "input.yaml", base / "output.yaml")
    report = run_json(
        SKILLS / U / "scripts/pptx_lint.py",
        base / "understanding.pptx",
        "--deck-type",
        "understanding",
        "--pdf",
        base / "understanding.pdf",
        "--input",
        base / "input.yaml",
        "--output",
        base / "output.yaml",
        "--json",
    )
    assert any("42.6" in i["message"] for i in report["issues"]), (
        f"Expected numeric prose-vs-fact warning for 42.6%, got: {report['issues']}"
    )

    # 2. Headline-vs-chart metric mismatch (P0-2) on explanation-deck
    ebase = shutil.copytree(SKILLS / E / "examples", tmp_path / "lint_metric")
    ea, eb = load(ebase / "input.yaml"), load(ebase / "output.yaml")
    ea["example"] = eb["example"] = False
    # Fact F1/F2 metric is 配信数 (or rename to 売上高), headline talks about 増益 / 利益
    for f in ea["data"]["evidence"]["facts"]:
        if f["id"] in ("F1", "F2"):
            f["metric"] = "売上高"
    eb["data"]["pages"][0]["title"] = "利益基盤と増益の主因"
    eb["data"]["pages"][0]["message"] = "今期の増益は主力部門の利益拡大による。"
    ea["data"]["approved_pages"] = deepcopy(eb["data"]["pages"])
    ea["data"]["approved_titles"] = [p["title"] for p in eb["data"]["pages"]]
    write(ebase / "input.yaml", ea)
    write(ebase / "output.yaml", eb)
    run(SKILLS / E / "scripts/render.py", ebase / "input.yaml", ebase / "output.yaml")
    ereport = run_json(
        SKILLS / E / "scripts/pptx_lint.py",
        ebase / "explanation.pptx",
        "--deck-type",
        "explanation",
        "--pdf",
        ebase / "explanation.pdf",
        "--input",
        ebase / "input.yaml",
        "--output",
        ebase / "output.yaml",
        "--json",
    )
    assert any("利益" in i["message"] or "売上" in i["message"] for i in ereport["issues"]), (
        f"Expected headline-vs-chart metric mismatch warning, got: {ereport['issues']}"
    )

    # 3. L1-13 acronym check + false-positive elimination (P1-7)
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    s1.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(1)).text = (
        "GW 経由の ZMS 案件を 監査等委員会が 補足資料20頁 で確認。"
    )
    s1.shapes.add_textbox(Inches(1), Inches(2.5), Inches(8), Inches(0.8)).text = "PDF p.12"
    p_path = tmp_path / "acronym.pptx"
    prs.save(p_path)
    areport = run_json(
        SKILLS / G / "scripts/pptx_lint.py", p_path, "--deck-type", "understanding", "--json"
    )
    l1_13 = [i["message"] for i in areport["issues"] if i["rule"] == "L1-13"]
    assert any("GW" in m or "ZMS" in m for m in l1_13), f"Expected acronym L1-13 for GW/ZMS: {l1_13}"
    assert not any("PDF p.12" in m for m in l1_13), f"False positive on PDF p.12: {l1_13}"
    assert not any("補足資料20頁" in i["message"] for i in areport["issues"] if i["rule"] == "L1-02")
    assert not any("監査等委員会が" in i["message"] for i in areport["issues"] if i["rule"] == "L1-12")


# ---------------------------------------------------------------------------
# Round 2 Adversarial Regression Tests (R2-P0-1..2, R2-P1-1..8 & P2)
# ---------------------------------------------------------------------------


def test_r2_p0_1_subsumed_by_cycle_and_deferred_target_rejected(tmp_path):
    """R2-P0-1: circular subsumed_by (ENT_A <-> ENT_B) and subsumed_by targeting a deferred entity MUST be rejected."""
    base = copy_v2_general(tmp_path, "r2_p0_1")
    b = load(base / "output.yaml")

    # 1. Circular subsumed_by: ENT_X subsumed_by ENT_Y and ENT_Y subsumed_by ENT_X with 0 questions
    b_cyc = deepcopy(b)
    b_cyc["data"]["orientation"]["entities"].extend(
        [
            dict(id="ENT_X", name="架空主体X", kind="module", parent_entity_id=None, tier="minor", tier_reason="循環テストX"),
            dict(id="ENT_Y", name="架空主体Y", kind="module", parent_entity_id=None, tier="minor", tier_reason="循環テストY"),
        ]
    )
    b_cyc["data"]["scope_decisions"].extend(
        [
            dict(target_id="ENT_X", target_kind="entity", disposition="subsumed", subsumed_by="ENT_Y", reason="Yへ統合"),
            dict(target_id="ENT_Y", target_kind="entity", disposition="subsumed", subsumed_by="ENT_X", reason="Xへ統合"),
        ]
    )
    write(base / "output.yaml", b_cyc)
    res = subprocess.run(
        [sys.executable, str(SKILLS / R / "scripts/validate.py"), str(base / "input.yaml"), str(base / "output.yaml")],
        capture_output=True,
        text=True,
        cwd=SKILLS / R / "scripts",
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    assert res.returncode != 0 and ("CYCLE" in res.stderr + res.stdout or "SCOPE_DECISION" in res.stderr + res.stdout), res.stderr + res.stdout

    # 2. subsumed_by targeting a deferred entity (ENT_DEF is deferred) MUST be rejected
    b_def = deepcopy(b)
    b_def["data"]["orientation"]["entities"].append(
        dict(id="ENT_Z", name="架空主体Z", kind="module", parent_entity_id=None, tier="minor", tier_reason="保留先への統合テスト")
    )
    b_def["data"]["scope_decisions"].append(
        dict(target_id="ENT_Z", target_kind="entity", disposition="subsumed", subsumed_by="ENT_DEF", reason="保留エンティティへ統合")
    )
    write(base / "output.yaml", b_def)
    validate(R, base, error="SCOPE_DECISION")


def test_r2_p0_2_segment_cycle_and_empty_segment_rejected(tmp_path):
    """R2-P0-2: circular segment refs (SEG_A <-> SEG_B and mixed parent_entity_id+segment) and segment with no active non-segment descendant MUST be rejected."""
    base = copy_v2_general(tmp_path, "r2_p0_2")
    b = load(base / "output.yaml")

    # 1. Pure segment cycle: SEG_A.segment = SEG_B, SEG_B.segment = SEG_A
    b_cyc = deepcopy(b)
    b_cyc["data"]["orientation"]["entities"].extend(
        [
            dict(id="SEG_A", name="区分A", kind="segment", parent_entity_id=None, segment="SEG_B", tier="core", tier_reason="循環区分A"),
            dict(id="SEG_B", name="区分B", kind="segment", parent_entity_id=None, segment="SEG_A", tier="core", tier_reason="循環区分B"),
        ]
    )
    write(base / "output.yaml", b_cyc)
    validate(R, base, error="CYCLE")

    # 2. Mixed parent_entity_id + segment cycle: SEG_A.parent_entity_id = SEG_B, SEG_B.segment = SEG_A
    b_mix = deepcopy(b)
    b_mix["data"]["orientation"]["entities"].extend(
        [
            dict(id="SEG_A", name="区分A", kind="segment", parent_entity_id="SEG_B", tier="core", tier_reason="混在循環A"),
            dict(id="SEG_B", name="区分B", kind="segment", parent_entity_id=None, segment="SEG_A", tier="core", tier_reason="混在循環B"),
        ]
    )
    write(base / "output.yaml", b_mix)
    validate(R, base, error="CYCLE")

    # 3. Segment with only another segment child (0 active non-segment descendants) MUST fail ENTITY_COV
    b_nosegleaf = deepcopy(b)
    b_nosegleaf["data"]["orientation"]["entities"].extend(
        [
            dict(id="SEG_TOP", name="上位区分", kind="segment", parent_entity_id=None, tier="core", tier_reason="子に区分のみ"),
            dict(id="SEG_SUB", name="下位区分", kind="segment", parent_entity_id="SEG_TOP", tier="core", tier_reason="非区分の子なし"),
        ]
    )
    write(base / "output.yaml", b_nosegleaf)
    validate(R, base, error="ENTITY_COV")


def test_r2_p1_1_2_3_validate_design_ref_bare_self_and_active_sd_rejected(tmp_path):
    """R2-P1-1..3: ssot-craft/validate.py --check-files rejects bare design_ref, self-referential output.yaml, and disposition='active' hiding dropped entities/slots."""
    base = copy_v2_general(tmp_path, "r2_p1_123")
    a, b = load(base / "input.yaml"), load(base / "output.yaml")
    run(SKILLS / R / "scripts/web.py", base / "input.yaml", base / "output.yaml")
    # Baseline passes --check-files with real design_output.yaml
    validate(R, base, "--check-files")

    # R2-P1-1: bare nonexistent design_ref MUST fail under --check-files
    a1, b1 = deepcopy(a), deepcopy(b)
    a1["data"]["design_ref"] = b1["data"]["design_ref"] = "NONEXISTENT_BARE_ID"
    write(base / "input.yaml", a1)
    write(base / "output.yaml", b1)
    validate(R, base, "--check-files", error="DESIGN_REF")

    # R2-P1-2: self-referential design_ref: output.yaml MUST fail under --check-files
    a2, b2 = deepcopy(a), deepcopy(b)
    a2["data"]["design_ref"] = b2["data"]["design_ref"] = "output.yaml"
    write(base / "input.yaml", a2)
    write(base / "output.yaml", b2)
    validate(R, base, "--check-files", error="DESIGN_REF")

    # R2-P1-3: disposition='active' in scope_decisions MUST NOT hide a dropped design entity
    write(base / "input.yaml", a)
    b3 = deepcopy(b)
    # Remove ENT_DEF from orientation.entities and try to hide it with disposition='active'
    b3["data"]["orientation"]["entities"] = [
        e for e in b3["data"]["orientation"]["entities"] if e["id"] != "ENT_DEF"
    ]
    for sd in b3["data"]["scope_decisions"]:
        if sd["target_id"] == "ENT_DEF":
            sd["disposition"] = "active"
    write(base / "output.yaml", b3)
    res = subprocess.run(
        [sys.executable, str(SKILLS / R / "scripts/validate.py"), str(base / "input.yaml"), str(base / "output.yaml"), "--check-files"],
        capture_output=True,
        text=True,
        cwd=SKILLS / R / "scripts",
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    assert res.returncode != 0, "disposition='active' should not silence a dropped design entity"


def test_r2_p1_4_and_6_reconcile_design_lineage_and_design_state_enforced(tmp_path):
    """R2-P1-4 & R2-P1-6: reconcile.py --check-files enforces RunDesign -> RunExec lineage (phantom SD & dropped entity) AND rejects RunDesign state != 完了 on 完了 projects."""
    project = tmp_path / "proj_r2"
    design_dir = project / "design"
    exec_dir = project / "research"
    design_dir.mkdir(parents=True)
    exec_dir.mkdir(parents=True)

    # Use matched v2_general_case design & research pair
    design_out = load(FIXTURES / "v2_general_case/design_output.yaml")
    exec_in = load(FIXTURES / "v2_general_case/research_input.yaml")
    exec_out = load(FIXTURES / "v2_general_case/research_output.yaml")

    design_in = deepcopy(exec_in)
    design_in["id"] = design_out["input_id"]
    design_in["data"]["mode"] = "設計"
    design_in["data"]["web"] = False
    design_in["data"].pop("design_ref", None)
    design_in["data"].pop("materials", None)

    exec_in["data"]["design_ref"] = "../design/output.yaml"
    exec_out["data"]["design_ref"] = "../design/output.yaml"

    write(design_dir / "input.yaml", design_in)
    write(design_dir / "output.yaml", design_out)
    write(exec_dir / "input.yaml", exec_in)
    write(exec_dir / "output.yaml", exec_out)
    run(SKILLS / R / "scripts/web.py", exec_dir / "input.yaml", exec_dir / "output.yaml")

    write(
        project / "baseline.yaml",
        {
            "R01": dict(
                request="設計と実査の系譜を照合する。",
                owner="research",
                acceptance="design_run_id と lineage 照合",
                deliverable="台帳と閲覧版",
            )
        },
    )
    write(
        project / "requirements.yaml",
        {
            "R01": dict(
                request="設計と実査の系譜を照合する。",
                owner="research",
                acceptance="design_run_id と lineage 照合",
                deliverable="台帳と閲覧版",
                reason="設計と実査の連続性を担保する。",
                evidence="research/output.yaml",
                decision="維持",
                status="例で確認",
            )
        },
    )
    proj_in = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="project.input",
        id="IN_R2",
        data=dict(
            goal="設計から実査までの系譜を照合する。",
            scope="2025年上期と2026年上期",
            requested=["research"],
            review_order=["設計確認", "実査確認"],
            exclude=[],
            extra_research=False,
            agreements=["設計ランを承認した。"],
            materials=deepcopy(exec_in["data"]["materials"]),
            reader="開発チーム",
            author_note="設計と実査の系譜を担保する。",
            audiences=["開発チーム"],
            baseline="baseline.yaml",
        ),
    )
    proj_out = dict(
        schema_version="2.0",
        example=False,
        revision="r1",
        access="社内",
        kind="project.output",
        id="PJT_R2",
        input_id="IN_R2",
        input_revision="r1",
        state="完了",
        data=dict(
            runs=[
                dict(
                    id="RunDesign",
                    kind="research",
                    input_id=design_in["id"],
                    input_revision=design_in["revision"],
                    output_id=design_out["id"],
                    output_revision=design_out["revision"],
                    state="完了",
                    uses=[],
                    review="確認済",
                    deliverable="調査設計書",
                    receiver="依頼者",
                    access="社内",
                    acceptance="設計ツリー確認",
                    remaining=[],
                    directory="design",
                ),
                dict(
                    id="RunExec",
                    kind="research",
                    input_id=exec_in["id"],
                    input_revision=exec_in["revision"],
                    output_id=exec_out["id"],
                    output_revision=exec_out["revision"],
                    state="完了",
                    uses=[],
                    design_run_id="RunDesign",
                    review="確認済",
                    deliverable="台帳と閲覧版",
                    receiver="依頼者",
                    access="社内",
                    acceptance="対象と出典の照合",
                    remaining=exec_out["remaining"],
                    directory="research",
                ),
            ],
            deliveries=["RunExec"],
            next_actions=["未確認項目の追加計測を行う。"],
            decisions=["設計ランを起点に実査を完了した。"],
            requirements="requirements.yaml",
        ),
        files=[],
        checks=[dict(item="設計・実査系譜の照合", result="合格", detail="design_run_id と lineage を確認。")],
        remaining=["追加計測が未確認。"],
    )
    write(project / "input.yaml", proj_in)
    write(project / "output.yaml", proj_out)
    run(SKILLS / P / "scripts/reconcile.py", project, "--check-files")

    # R2-P1-6: RunDesign with state='確認待ち' + review='確認済' on state='完了' project MUST fail
    d_wait = deepcopy(design_out)
    d_wait["state"] = "確認待ち"
    d_wait["usable"] = "設計案"
    d_wait["resume_when"] = "確認後"
    d_wait["remaining"] = ["設計確認待ち"]
    p_wait = deepcopy(proj_out)
    p_wait["data"]["runs"][0]["state"] = "確認待ち"
    p_wait["data"]["runs"][0]["remaining"] = ["設計確認待ち"]
    write(design_dir / "output.yaml", d_wait)
    write(project / "output.yaml", p_wait)
    run(SKILLS / P / "scripts/reconcile.py", project, "--check-files", error="DESIGN_REF")

    # Restore valid RunDesign, then test R2-P1-4: phantom scope_decisions target_id caught by reconcile --check-files
    write(design_dir / "output.yaml", design_out)
    write(project / "output.yaml", proj_out)
    exec_phantom = deepcopy(exec_out)
    exec_phantom["data"]["scope_decisions"].append(
        dict(
            target_id="PHANTOM_RECONCILE_TARGET",
            target_kind="backbone_slot",
            disposition="deferred",
            reason="架空スロット。",
        )
    )
    write(exec_dir / "output.yaml", exec_phantom)
    run(SKILLS / P / "scripts/reconcile.py", project, "--check-files", error="SCOPE_DECISION")


def test_r2_p1_5_g6_fake_tree_changes_rejected(tmp_path):
    """R2-P1-5: G6 rejects evolved_from paired with a disconnected/fake tree_changes.target_id, AND check_evidence rejects dangling tree_changes.target_id."""
    contract = load_contract()
    gap = dict(
        question_id="Q_GAP_1",
        question="落とされた設問",
        purpose="確認目的",
        period="2026年",
        checked="未確認",
        request="追加資料",
    )
    questions = {
        "Q_UNRELATED": dict(
            id="Q_UNRELATED",
            question="全く別の確認済み設問",
            purpose="別目的",
            period="2026年",
            evolved_from=["Q_GAP_1"],
        )
    }
    # Disconnected fake tree_changes target_id MUST fail verify_gaps
    with pytest.raises(contract.Bad, match="GAP"):
        contract.verify_gaps(
            [gap],
            questions,
            tree_changes=[
                dict(
                    action="split_question",
                    target_id="TOTALLY_FAKE_Q_ID",
                    from_ids=["Q_GAP_1"],
                    reason="無関係なダミー変更記録",
                )
            ],
        )

    # Also test FK check on tree_changes.target_id in full validate.py
    base = copy_v2_general(tmp_path, "r2_p1_5")
    b = load(base / "output.yaml")
    b["data"]["tree_changes"].append(
        dict(action="refine_question", target_id="NONEXISTENT_TARGET_999", reason="架空変更")
    )
    write(base / "output.yaml", b)
    validate(R, base, error="FK")


def test_r2_p1_7_and_8_footer_strip_ref_container_toc_counts_and_viewer_nesting(tmp_path):
    """R2-P1-7 & R2-P1-8: footer-strip 参照 prevents 1-item continuation TOC & preserves thin-leaf suppression; Container TOC displays 'N項目・計M頁' and child 目次 badges; viewer nests suppressed leaves under their own leaf."""
    # Build a deck where:
    # - Container C_SEG has 1 leaf with 14 body pages + 1 cross-link (would previously spill onto a 1-item continuation TOC!)
    # - Container C_SEG also has a thin 1-page leaf WITH a cross-link (previously defeated thin-leaf suppression!)
    sources = [
        dict(id="S1", title="架空資料", revision="第1版", locator="p.1", access="社内", quote="実績は100百万円。")
    ]
    facts = [
        dict(
            id="F1",
            status="事実",
            subject="架空社",
            metric="売上高",
            period="2026年上期",
            definition="売上高",
            value="100百万円",
            number=100,
            unit="百万円",
            access="社内",
            source_ids=["S1"],
            verification="p.1照合。",
            notes=[],
        )
    ]
    branches = [
        dict(id="B_OV", tree="対象全体像", parent_id=None, label="全体像", slot_id="G0_SCOPE_MAP", stop_when="全体確定時点。"),
        dict(
            id="C_SEG",
            tree="構成要素・構造",
            parent_id=None,
            label="中核部門群",
            slot_id="G1_COMPONENTS",
            is_container=True,
            split_type="entity_instance",
            split_axis="傘下ユニット別分解",
            stop_when="全ユニット確認時点。",
        ),
        dict(id="L_BIG", tree="構成要素・構造", parent_id="C_SEG", entity_id="ENT_BIG", label="大型ユニット", stop_when="14論点確認時点。"),
        dict(id="L_THIN", tree="構成要素・構造", parent_id="C_SEG", entity_id="ENT_THIN", label="小型ユニット", stop_when="1論点確認時点。"),
        dict(id="B_DYN", tree="動態・論点・例外", parent_id=None, label="例外事項", slot_id="G2_MECHANISM_AND_LIMITS", stop_when="例外整理時点。"),
    ]
    entities = [
        dict(id="ENT_BIG", name="大型ユニット", kind="module", parent_entity_id=None, tier="core", tier_reason="主力14論点"),
        dict(id="ENT_THIN", name="小型ユニット", kind="module", parent_entity_id=None, tier="minor", tier_reason="周辺1論点"),
    ]
    questions = [
        dict(
            id="Q_OV",
            branch_id="B_OV",
            slot_id="G0_SCOPE_MAP",
            label="全体規模",
            question="全体売上はいくらか。",
            period="2026年上期",
            purpose="規模把握。",
            coverage="確認済",
            checked="p.1確認。",
            answer="売上高は100百万円である。",
            refs=["F1"],
            context=[],
            counter_refs=[],
            caveats=[],
        ),
        dict(
            id="Q_DYN",
            branch_id="B_DYN",
            slot_id="G2_MECHANISM_AND_LIMITS",
            label="例外確認",
            question="例外事項はあるか。",
            period="2026年上期",
            purpose="例外確認。",
            coverage="未確認",
            checked="未開示。",
            refs=[],
            context=[],
            counter_refs=[],
            caveats=[],
            request="例外明細",
        ),
    ]
    for i in range(1, 15):
        questions.append(
            dict(
                id=f"Q_BIG_{i}",
                branch_id="L_BIG",
                entity_id="ENT_BIG",
                label=f"大型論点{i}",
                question=f"大型ユニットの論点{i}の実績はどうか。",
                period="2026年上期",
                purpose="大型ユニット確認。",
                coverage="確認済" if i == 1 else "未確認",
                checked="p.1確認。" if i == 1 else "明細未受領。",
                refs=["F1"] if i == 1 else [],
                context=[],
                counter_refs=[],
                caveats=[],
                **(dict(answer="売上高は100百万円である。") if i == 1 else dict(request=f"明細{i}")),
            )
        )
    questions.append(
        dict(
            id="Q_THIN_1",
            branch_id="L_THIN",
            entity_id="ENT_THIN",
            label="小型概要",
            question="小型ユニットの概要はどうか。",
            period="2026年上期",
            purpose="小型ユニット確認。",
            coverage="未確認",
            checked="明細未受領。",
            refs=[],
            context=[],
            counter_refs=[],
            caveats=[],
            request="小型ユニット概要",
        )
    )
    evidence = dict(
        id="E_R2_TOC",
        revision="r1",
        as_of="2026-03-31",
        scope="TOC改頁とコンテナ件数検証",
        domain_pack="general",
        overlays=[],
        design_ref="D_R2_TOC",
        orientation=dict(summary="TOCテスト対象。", boundary="検証範囲のみ。", entities=entities),
        cross_links=[
            dict(from_id="L_BIG", to_id="Q_DYN", relation="causal_link", note="14項目＋参照1件でも1枚TOCに収める"),
            dict(from_id="L_THIN", to_id="Q_DYN", relation="see_also", note="薄葉への参照は二重TOC抑制を壊さない"),
        ],
        sources=sources,
        branches=branches,
        facts=facts,
        questions=questions,
        reading_order=[q["id"] for q in questions],
        highlights=["TOC検証。"],
    )

    base, inp, out = build_understanding_v2(tmp_path / "r2_toc", evidence)
    validate(U, base)
    pages = out["data"]["pages"]

    # R2-P1-7a: L_BIG (14 body items + 1 参照) MUST fit on 1 TOC slide (NO 1-item continuation TOC!)
    l_big_tocs = [p for p in pages if p["role"] == "目次" and p["branch_id"] == "L_BIG"]
    assert len(l_big_tocs) == 1, f"Expected 1 TOC slide for L_BIG (footer-strip 参照), got {len(l_big_tocs)}"

    # R2-P1-7b: L_THIN (1 body page + 1 参照 under Container C_SEG) MUST still suppress redundant leaf TOC!
    l_thin_tocs = [p for p in pages if p["role"] == "目次" and p["branch_id"] == "L_THIN"]
    assert len(l_thin_tocs) == 0, f"Expected suppressed leaf TOC for L_THIN, got {l_thin_tocs}"

    # Render + check R2-P1-8 Container TOC count wording ('項目・計...頁')
    run(SKILLS / U / "scripts/render.py", base / "input.yaml", base / "output.yaml")
    validate(U, base, "--check-files")
    c_seg_toc = next(p for p in pages if p["role"] == "目次" and p["branch_id"] == "C_SEG")
    with pymupdf.open(base / "understanding.pdf") as pdf:
        c_seg_text = pdf[c_seg_toc["page"] - 1].get_text()
        assert "項目・計" in c_seg_text and "目次" in c_seg_text, (
            f"Expected 'N項目・計M頁' and '目次' badge on Container TOC:\n{c_seg_text}"
        )

    # Viewer nesting check: suppressed leaf L_THIN has its body page nested under L_THIN node!
    viewer_html = base / "index.html"
    run(SKILLS / U / "scripts/viewer.py", base / "input.yaml", base / "output.yaml", "--out", viewer_html)
    m = re.search(r"const\s+data\s*=\s*(\{.*?\});\s*\n", viewer_html.read_text(), re.S)
    assert m
    payload = json.loads(m.group(1))
    by_id = {b["id"]: b for b in payload["branches_flat"]}
    thin_body_page = next(p["page"] for p in pages if p["branch_id"] == "L_THIN" and p["role"] != "目次")
    assert thin_body_page in by_id["L_THIN"]["items"]
    assert thin_body_page not in by_id["C_SEG"]["items"]


def test_r2_p2_edge_cases_branch_contradicts_sd_unassigned_short_prose_and_lint_fps(tmp_path):
    """Round 2 P2 edge cases: contradicts on all-確認済 branch, unassigned_reason on SD evidence_refs, short prose with 'は' in text.py, and pptx_lint FP fixes."""
    base = copy_v2_general(tmp_path, "r2_p2")
    b = load(base / "output.yaml")

    # 1. contradicts cross-link targeting an all-確認済 branch (B_OV) MUST fail CONFLICT
    b1 = deepcopy(b)
    b1["data"]["cross_links"].append(
        dict(from_id="B_DYN_ROOT", to_id="B_OV", relation="contradicts", note="確認済枝への矛盾リンク")
    )
    write(base / "output.yaml", b1)
    validate(R, base, error="CONFLICT")

    # 2. unassigned_reason on fact cited in scope_decisions.evidence_refs (only cited there) MUST fail ORPHAN_FACT
    b2 = deepcopy(b)
    # F_CTX_ONLY has unassigned_reason='context_only'; cite it in excluded.evidence_refs -> rejected!
    for sd in b2["data"]["scope_decisions"]:
        if sd["disposition"] == "excluded":
            sd["evidence_refs"] = ["F_CTX_ONLY"]
    write(base / "output.yaml", b2)
    validate(R, base, error="ORPHAN_FACT")

    # 3. storyline-craft/scripts/text.py short (<18 char) non-numeric prose containing 'は' uses '：' (no double 'は')
    sbase = shutil.copytree(SKILLS / S / "examples", tmp_path / "story_r2_p2")
    sa, sb = load(sbase / "input.yaml"), load(sbase / "output.yaml")
    sa["example"] = sb["example"] = False
    sa["data"]["evidence"]["facts"].append(
        dict(
            id="F_SHORT",
            status="事実",
            subject="つばめ通信",
            metric="契約方針",
            period="2025年上期",
            definition="解約条件の方針",
            value="解約は書面のみ",
            access="社内",
            source_ids=["S9"],
            verification="年報p.9を照合。",
            notes=[],
        )
    )
    sa["data"]["evidence"]["questions"][0]["refs"].append("F_SHORT")
    sb["data"]["claims"][0]["fact_ids"].append("F_SHORT")
    write(sbase / "input.yaml", sa)
    write(sbase / "output.yaml", sb)
    run(SKILLS / S / "scripts/text.py", sbase / "input.yaml", sbase / "output.yaml")
    smd = (sbase / "story.md").read_text()
    assert "：解約は書面のみ" in smd and "は解約は書面のみ" not in smd

    # 4. pptx_lint.py false-positive fixes: 資料p.5, inline proper names (UZ APPS / スカパーJSAT / NAGI), *社 subjects
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    s1.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(1.5)).text = (
        "同社は自社SaaS「UZ APPS」やスカパーJSAT協業、NAGI案件を展開（資料p.5）。\n"
        "A社が設備を納入し、B社が運用を受託した。"
    )
    p_path = tmp_path / "r2_fp.pptx"
    prs.save(p_path)
    rep = run_json(SKILLS / G / "scripts/pptx_lint.py", p_path, "--deck-type", "understanding", "--json")
    l1_13 = [i["message"] for i in rep["issues"] if i["rule"] == "L1-13"]
    assert not any("資料p.5" in m for m in l1_13), f"FP on 資料p.5: {l1_13}"
    assert not any("UZ" in m or "JSAT" in m or "NAGI" in m for m in l1_13), f"FP on proper nouns: {l1_13}"


def test_reconcile_explanation_cover_slide_honpen(tmp_path):
    """#67 regression: reconcile.py must handle explanation-deck stage=本編 with a role=表紙 Cover slide (no claim_ids)."""
    project = shutil.copytree(SKILLS / P / "examples", tmp_path / "proj_expl_cover")
    expl = project / "explanation"
    ea, eb = load(expl / "input.yaml"), load(expl / "output.yaml")

    # Add a Cover slide (role: 表紙, no claim_ids) before the existing claim slide
    cover = dict(
        page=1,
        role="表紙",
        title="国内SMS配信数の増加に関する説明資料",
        message="配信数の増加と売上への影響を切り分けて説明する。",
        bullets=["基準日: 2025-09-30", "対象: つばめ通信 国内SMS"],
        visual=dict(type="文章", reason="冒頭表紙。"),
        caveats=[],
        citations=[],
    )
    first = deepcopy(eb["data"]["pages"][0])
    first["page"] = 2
    eb["data"]["pages"] = [cover, first]
    ea["data"]["approved_pages"] = deepcopy(eb["data"]["pages"])
    ea["data"]["approved_titles"] = [p["title"] for p in eb["data"]["pages"]]
    write(expl / "input.yaml", ea)
    write(expl / "output.yaml", eb)

    # Validate explanation-deck standalone AND full project reconcile.py
    validate(E, expl)
    run(SKILLS / P / "scripts/reconcile.py", project)


# ---------------------------------------------------------------------------
# Cross-Industry Versatility Polish Tests (Retail/Deli & Manufacturing/EMS)
# ---------------------------------------------------------------------------


def test_versatility_compose_design_with_gaps_and_labor_lenses(tmp_path):
    """#72 obs 1 & #70 obs 2/3: compose_design.py handles input.data.gaps cleanly, deli/restaurant include labor lenses, and corporate covers private SMEs."""
    w = tmp_path / "design_with_gaps"
    w.mkdir()
    inp = load(FIXTURES / "sme_restaurant_mfg/research_input.yaml")
    inp["data"]["gaps"] = [
        dict(
            question_id="GAP_LABOR_SHIFT",
            question="直営店舗の正社員・パート別シフトと人時売上高はいくらか。",
            purpose="人件費率の変動要因を切り分ける。",
            period="2026年3月期",
            checked="試算表には店舗別シフト実績の記載なし。",
            request="店舗別シフト実績表と勤怠集計データ",
        )
    ]
    write(w / "input.yaml", inp)
    run(SKILLS / R / "scripts/compose_design.py", w / "input.yaml", w / "output.yaml")
    validate(R, w)
    out = load(w / "output.yaml")["data"]
    qids = {q["id"] for q in out["questions"]}
    assert "GAP_LABOR_SHIFT" in qids

    deli_text = (SKILLS / R / "assets/packs/overlays/bm/deli.yaml").read_text()
    rest_text = (SKILLS / R / "assets/packs/overlays/bm/restaurant.yaml").read_text()
    corp_text = (SKILLS / R / "assets/packs/corporate.yaml").read_text()
    assert any(k in deli_text for k in ("人時", "パート", "人件費", "シフト"))
    assert any(k in rest_text for k in ("FL", "パート", "人時", "人件費"))
    assert "決算書" in corp_text or "IM" in corp_text


def test_versatility_contract_display_triangle_negative_sign(tmp_path):
    """#70 obs 4a: contract.py DISPLAY normalizes ▲ alongside − and △ for negative numbers."""
    base = copy_v2_general(tmp_path, "tri_neg")
    b = load(base / "output.yaml")
    b["data"]["facts"].append(
        dict(
            id="F_NEG_TRI",
            status="事実",
            subject="取り込みゲートウェイ",
            metric="予算差異",
            period="2026年上期",
            definition="計画比の件数差異",
            value="▲15万件",
            number=-15,
            unit="万件",
            access="社内",
            source_ids=["S1"],
            verification="年報p.4の差異表を照合。",
            notes=[],
        )
    )
    b["data"]["questions"][0]["refs"].append("F_NEG_TRI")
    write(base / "output.yaml", b)
    validate(R, base)


def test_versatility_pptx_lint_source_citation_and_cover_tokens(tmp_path):
    """#70/#72: pptx_lint ignores source citations (売主IM26/3期p.25-27, IM p.6), circled digits, and Cover-introduced uppercase names while still flagging genuinely undefined acronyms."""
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    s1.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(1.5)).text = (
        "ACME（エーシーエムイー）事業理解資料\nODM受託製造と品質管理体制の確認"
    )
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    s2.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(1.5)).text = (
        "ACMEはODM案件を主力とする（売主IM26/3期p.25-27、IM p.6）。\n"
        "論点①②③のうちGW経由の取引条件が未確認。"
    )
    p_path = tmp_path / "versatility_lint.pptx"
    prs.save(p_path)
    rep = run_json(
        SKILLS / G / "scripts/pptx_lint.py", p_path, "--deck-type", "understanding", "--json"
    )
    l1_13 = [i["message"] for i in rep["issues"] if i["rule"] == "L1-13"]
    assert any("GW" in m for m in l1_13), f"Expected undefined acronym GW to be flagged: {l1_13}"
    assert not any("p.25" in m or "p.6" in m for m in l1_13), f"FP on source citation p.N: {l1_13}"
    assert not any("①" in m or "②" in m or "③" in m for m in l1_13), f"FP on circled digits: {l1_13}"
    assert not any("ACME" in m or "ODM" in m for m in l1_13), f"FP on Cover-defined tokens: {l1_13}"


# ---------------------------------------------------------------------------
# Round 3 Final P1 & P2 Adversarial Regression Tests (R3-P1-1..6 & P2)
# ---------------------------------------------------------------------------


def test_r3_p1_1_prose_num_re_after_arrow_colon_slash_and_yen(tmp_path):
    """R3-P1-1: fixed PROSE_NUM_RE catches hallucinated figures immediately after →, :, /, =, ~, ¥, etc."""
    base = shutil.copytree(SKILLS / U / "examples", tmp_path / "r3_p1_1")
    a, b = load(base / "input.yaml"), load(base / "output.yaml")
    a["example"] = b["example"] = False
    b["data"]["pages"][1]["bullets"].extend(
        [
            "配信数は100万通→999万通と推移した。",
            "参考値:888万通 / 前年比=77.7%",
        ]
    )
    a["data"]["approved_pages"] = deepcopy(b["data"]["pages"])
    write(base / "input.yaml", a)
    write(base / "output.yaml", b)
    run(SKILLS / U / "scripts/render.py", base / "input.yaml", base / "output.yaml")
    rep = run_json(
        SKILLS / U / "scripts/pptx_lint.py",
        base / "understanding.pptx",
        "--deck-type",
        "understanding",
        "--pdf",
        base / "understanding.pdf",
        "--input",
        base / "input.yaml",
        "--output",
        base / "output.yaml",
        "--json",
    )
    l1_15 = [i["message"] for i in rep["issues"] if i["rule"] == "L1-15"]
    assert any("999" in m for m in l1_15), f"Missed hallucinated 999 after →: {l1_15}"
    assert any("888" in m for m in l1_15), f"Missed hallucinated 888 after :: {l1_15}"
    assert any("77.7" in m for m in l1_15), f"Missed hallucinated 77.7 after =: {l1_15}"


def test_r3_p1_2_design_ref_non_output_empty_and_pack_mismatch_rejected(tmp_path):
    """R3-P1-2: ssot-craft/validate.py --check-files rejects design_ref pointing to input.yaml, empty {}, or mismatched-pack design."""
    base = copy_v2_general(tmp_path, "r3_p1_2")
    a, b = load(base / "input.yaml"), load(base / "output.yaml")
    run(SKILLS / R / "scripts/web.py", base / "input.yaml", base / "output.yaml")

    # 1. design_ref: input.yaml (kind != research.output) -> DESIGN_REF
    a1, b1 = deepcopy(a), deepcopy(b)
    a1["data"]["design_ref"] = b1["data"]["design_ref"] = "input.yaml"
    write(base / "input.yaml", a1)
    write(base / "output.yaml", b1)
    validate(R, base, "--check-files", error="DESIGN_REF")

    # 2. design_ref: empty {} -> DESIGN_REF
    write(base / "empty_design.yaml", {})
    a2, b2 = deepcopy(a), deepcopy(b)
    a2["data"]["design_ref"] = b2["data"]["design_ref"] = "empty_design.yaml"
    write(base / "input.yaml", a2)
    write(base / "output.yaml", b2)
    validate(R, base, "--check-files", error="DESIGN_REF")

    # 3. design_ref with empty questions/branches -> DESIGN_REF
    blank_out = deepcopy(load(base / "design_output.yaml"))
    blank_out["data"]["questions"] = []
    blank_out["data"]["branches"] = []
    write(base / "blank_design.yaml", blank_out)
    a3, b3 = deepcopy(a), deepcopy(b)
    a3["data"]["design_ref"] = b3["data"]["design_ref"] = "blank_design.yaml"
    write(base / "input.yaml", a3)
    write(base / "output.yaml", b3)
    validate(R, base, "--check-files", error="DESIGN_REF")

    # 4. design_ref with mismatched domain_pack (custom:blank vs general) -> DESIGN_REF
    other_pack = deepcopy(load(base / "design_output.yaml"))
    other_pack["data"]["domain_pack"] = "custom:blank"
    write(base / "other_pack_design.yaml", other_pack)
    a4, b4 = deepcopy(a), deepcopy(b)
    a4["data"]["design_ref"] = b4["data"]["design_ref"] = "other_pack_design.yaml"
    write(base / "input.yaml", a4)
    write(base / "output.yaml", b4)
    validate(R, base, "--check-files", error="DESIGN_REF")


def test_r3_p1_3_typed_lineage_accounting_enforced(tmp_path):
    """R3-P1-3: dropped entities/slots cannot be accounted for via split_question.from_ids, active+mark_out_of_scope, or wrong target_kind='gap'."""
    base = copy_v2_general(tmp_path, "r3_p1_3")
    a, b = load(base / "input.yaml"), load(base / "output.yaml")
    run(SKILLS / R / "scripts/web.py", base / "input.yaml", base / "output.yaml")

    # 1. Dropped entity ENT_DEF stuffed into split_question.from_ids -> rejected
    b1 = deepcopy(b)
    b1["data"]["orientation"]["entities"] = [
        e for e in b1["data"]["orientation"]["entities"] if e["id"] != "ENT_DEF"
    ]
    b1["data"]["scope_decisions"] = [
        sd for sd in b1["data"]["scope_decisions"] if sd["target_id"] != "ENT_DEF"
    ]
    b1["data"]["tree_changes"].append(
        dict(
            action="split_question",
            target_id="Q1",
            from_ids=["ENT_DEF"],
            reason="問い分解のfrom_idsへ不正混入",
        )
    )
    write(base / "output.yaml", b1)
    res1 = subprocess.run(
        [sys.executable, str(SKILLS / R / "scripts/validate.py"), str(base / "input.yaml"), str(base / "output.yaml"), "--check-files"],
        capture_output=True,
        text=True,
        cwd=SKILLS / R / "scripts",
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    assert res1.returncode != 0, "split_question.from_ids must not account for dropped entity"

    # 2. Dropped entity ENT_DEF with disposition='active' + mark_out_of_scope -> rejected
    b2 = deepcopy(b)
    b2["data"]["orientation"]["entities"] = [
        e for e in b2["data"]["orientation"]["entities"] if e["id"] != "ENT_DEF"
    ]
    for sd in b2["data"]["scope_decisions"]:
        if sd["target_id"] == "ENT_DEF":
            sd["disposition"] = "active"
    b2["data"]["tree_changes"].append(
        dict(action="mark_out_of_scope", target_id="ENT_DEF", reason="active宣言と併用して回避")
    )
    write(base / "output.yaml", b2)
    res2 = subprocess.run(
        [sys.executable, str(SKILLS / R / "scripts/validate.py"), str(base / "input.yaml"), str(base / "output.yaml"), "--check-files"],
        capture_output=True,
        text=True,
        cwd=SKILLS / R / "scripts",
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    assert res2.returncode != 0, "active + mark_out_of_scope must not bypass dropped entity check"

    # 3. Dropped entity ENT_DEF accounted via wrong target_kind='gap' -> rejected
    b3 = deepcopy(b)
    b3["data"]["orientation"]["entities"] = [
        e for e in b3["data"]["orientation"]["entities"] if e["id"] != "ENT_DEF"
    ]
    for sd in b3["data"]["scope_decisions"]:
        if sd["target_id"] == "ENT_DEF":
            sd["target_kind"] = "gap"
    write(base / "output.yaml", b3)
    res3 = subprocess.run(
        [sys.executable, str(SKILLS / R / "scripts/validate.py"), str(base / "input.yaml"), str(base / "output.yaml"), "--check-files"],
        capture_output=True,
        text=True,
        cwd=SKILLS / R / "scripts",
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    assert res3.returncode != 0, "target_kind='gap' must not account for dropped entity"


def test_r3_p1_4_reconcile_cover_rules_always_lineage_and_unknown_changed(tmp_path):
    """R3-P1-4: reconcile.py rejects Cover on p.2 or with claim_ids, enforces verify_design_lineage() without --check-files, and rejects unknown --changed run IDs."""
    # 1. Cover on p.2 or with claim_ids rejected by reconcile.py
    proj = shutil.copytree(SKILLS / P / "examples", tmp_path / "proj_cover_bad")
    expl = proj / "explanation"
    ea, eb = load(expl / "input.yaml"), load(expl / "output.yaml")

    # Unknown --changed run ID rejected
    run(SKILLS / P / "scripts/reconcile.py", proj, "--changed", "RunUnknown999", error="FK")

    # Cover placed on page 2 -> rejected by reconcile.py
    cover_p2 = dict(
        page=2,
        role="表紙",
        title="2頁目に置かれた不正表紙",
        message="表紙は1頁目のみ。",
        bullets=[],
        visual=dict(type="文章", reason="不正配置。"),
        caveats=[],
        citations=[],
    )
    eb_p2 = deepcopy(eb)
    eb_p2["data"]["pages"].append(cover_p2)
    ea_p2 = deepcopy(ea)
    ea_p2["data"]["approved_pages"] = deepcopy(eb_p2["data"]["pages"])
    ea_p2["data"]["approved_titles"] = [p["title"] for p in eb_p2["data"]["pages"]]
    write(expl / "input.yaml", ea_p2)
    write(expl / "output.yaml", eb_p2)
    res_p2 = subprocess.run(
        [sys.executable, str(SKILLS / P / "scripts/reconcile.py"), str(proj)],
        capture_output=True,
        text=True,
        cwd=SKILLS / P / "scripts",
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    assert res_p2.returncode != 0, "reconcile.py must reject role=表紙 on page 2"

    # Cover on page 1 WITH claim_ids -> rejected by reconcile.py
    cover_with_claim = dict(
        page=1,
        role="表紙",
        title="claim_ids付き不正表紙",
        message="表紙にclaim_idsは不可。",
        bullets=[],
        visual=dict(type="文章", reason="不正表紙。"),
        caveats=[],
        citations=[],
        claim_ids=["C1"],
    )
    eb_cl = deepcopy(eb)
    first_claim = deepcopy(eb["data"]["pages"][0])
    first_claim["page"] = 2
    eb_cl["data"]["pages"] = [cover_with_claim, first_claim]
    ea_cl = deepcopy(ea)
    ea_cl["data"]["approved_pages"] = deepcopy(eb_cl["data"]["pages"])
    ea_cl["data"]["approved_titles"] = [p["title"] for p in eb_cl["data"]["pages"]]
    write(expl / "input.yaml", ea_cl)
    write(expl / "output.yaml", eb_cl)
    res_cl = subprocess.run(
        [sys.executable, str(SKILLS / P / "scripts/reconcile.py"), str(proj)],
        capture_output=True,
        text=True,
        cwd=SKILLS / P / "scripts",
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    assert res_cl.returncode != 0, "reconcile.py must reject role=表紙 with claim_ids"

    # 2. reconcile.py WITHOUT --check-files MUST still enforce verify_design_lineage() (phantom SD rejected!)
    proj2 = tmp_path / "proj_always_lineage"
    design_dir = proj2 / "design"
    exec_dir = proj2 / "research"
    design_dir.mkdir(parents=True)
    exec_dir.mkdir(parents=True)
    design_out = load(FIXTURES / "v2_general_case/design_output.yaml")
    exec_in = load(FIXTURES / "v2_general_case/research_input.yaml")
    exec_out = load(FIXTURES / "v2_general_case/research_output.yaml")
    design_in = deepcopy(exec_in)
    design_in["id"] = design_out["input_id"]
    design_in["data"]["mode"] = "設計"
    design_in["data"]["web"] = False
    design_in["data"].pop("design_ref", None)
    design_in["data"].pop("materials", None)
    exec_in["data"]["design_ref"] = "../design/output.yaml"
    exec_out["data"]["design_ref"] = "../design/output.yaml"
    exec_out["data"]["scope_decisions"].append(
        dict(target_id="PHANTOM_WITHOUT_CHECK_FILES", target_kind="backbone_slot", disposition="deferred", reason="架空")
    )
    write(design_dir / "input.yaml", design_in)
    write(design_dir / "output.yaml", design_out)
    write(exec_dir / "input.yaml", exec_in)
    write(exec_dir / "output.yaml", exec_out)
    write(proj2 / "baseline.yaml", {"R01": dict(request="系譜確認", owner="research", acceptance="確認", deliverable="台帳")})
    write(
        proj2 / "requirements.yaml",
        {
            "R01": dict(
                request="系譜確認",
                owner="research",
                acceptance="確認",
                deliverable="台帳",
                reason="系譜確認",
                evidence="research/output.yaml",
                decision="維持",
                status="例で確認",
            )
        },
    )
    write(
        proj2 / "input.yaml",
        dict(
            schema_version="2.0",
            example=False,
            revision="r1",
            access="社内",
            kind="project.input",
            id="IN_AL",
            data=dict(
                goal="系譜確認",
                scope="2026年上期",
                requested=["research"],
                review_order=["確認"],
                exclude=[],
                extra_research=False,
                agreements=["合意"],
                materials=deepcopy(exec_in["data"]["materials"]),
                reader="開発チーム",
                author_note="確認",
                audiences=["開発チーム"],
                baseline="baseline.yaml",
            ),
        ),
    )
    write(
        proj2 / "output.yaml",
        dict(
            schema_version="2.0",
            example=False,
            revision="r1",
            access="社内",
            kind="project.output",
            id="PJT_AL",
            input_id="IN_AL",
            input_revision="r1",
            state="完了",
            data=dict(
                runs=[
                    dict(
                        id="RunDesign",
                        kind="research",
                        input_id=design_in["id"],
                        input_revision=design_in["revision"],
                        output_id=design_out["id"],
                        output_revision=design_out["revision"],
                        state="完了",
                        uses=[],
                        review="確認済",
                        deliverable="設計",
                        receiver="依頼者",
                        access="社内",
                        acceptance="設計確認",
                        remaining=[],
                        directory="design",
                    ),
                    dict(
                        id="RunExec",
                        kind="research",
                        input_id=exec_in["id"],
                        input_revision=exec_in["revision"],
                        output_id=exec_out["id"],
                        output_revision=exec_out["revision"],
                        state="完了",
                        uses=[],
                        design_run_id="RunDesign",
                        review="確認済",
                        deliverable="台帳",
                        receiver="依頼者",
                        access="社内",
                        acceptance="実査確認",
                        remaining=exec_out["remaining"],
                        directory="research",
                    ),
                ],
                deliveries=["RunExec"],
                next_actions=["次段階"],
                decisions=["決定"],
                requirements="requirements.yaml",
            ),
            files=[],
            checks=[dict(item="照合", result="合格", detail="確認")],
            remaining=[],
        ),
    )
    # No --check-files flag! Must STILL catch phantom scope_decisions target_id!
    run(SKILLS / P / "scripts/reconcile.py", proj2, error="SCOPE_DECISION")


def test_r3_p1_5_and_6_long_scope_toc_and_1col_footer_ref(tmp_path):
    """R3-P1-5, R3-P1-6 & P2-1: long >95-char scope truncates cleanly with 0 bbox overlap/clip on TOCs, AND 1-col Leaf TOC with 7 items + 1 参照 renders on 1 slide."""
    sources = [
        dict(
            id="S1",
            title="架空精密機器製造株式会社 2026年3月期 連結事業報告書および工場稼働率・取引先別検収詳細資料",
            revision="第2版（監査前速報）",
            locator="PDF p.124・別紙付表3",
            access="社内",
            quote="2026年上期の売上高は100百万円。",
        )
    ]
    facts = [
        dict(
            id="F1",
            status="事実",
            subject="架空社",
            metric="売上高",
            period="2026年上期",
            definition="売上高",
            value="100百万円",
            number=100,
            unit="百万円",
            access="社内",
            source_ids=["S1"],
            verification="p.124照合。",
            notes=[],
        )
    ]
    branches = [
        dict(id="B_OV", tree="対象全体像", parent_id=None, label="全体像", slot_id="G0_SCOPE_MAP", stop_when="全体確定時点。"),
        dict(id="B_LEAF7", tree="構成要素・構造", parent_id=None, entity_id="ENT1", label="中核製造ユニット", slot_id="G1_COMPONENTS", stop_when="7論点確認時点。"),
        dict(id="B_DYN", tree="動態・論点・例外", parent_id=None, label="例外事項", slot_id="G2_MECHANISM_AND_LIMITS", stop_when="例外整理時点。"),
    ]
    entities = [
        dict(id="ENT1", name="中核製造ユニット", kind="module", parent_entity_id=None, tier="core", tier_reason="主力製造ライン")
    ]
    questions = [
        dict(
            id="Q_OV",
            branch_id="B_OV",
            slot_id="G0_SCOPE_MAP",
            label="全体規模",
            question="全体売上はいくらか。",
            period="2026年上期",
            purpose="規模把握。",
            coverage="確認済",
            checked="確認済。",
            answer="売上高は100百万円である。",
            refs=["F1"],
            context=[],
            counter_refs=[],
            caveats=[],
        ),
        dict(
            id="Q_DYN",
            branch_id="B_DYN",
            slot_id="G2_MECHANISM_AND_LIMITS",
            label="例外論点",
            question="例外事項はあるか。",
            period="2026年上期",
            purpose="例外確認。",
            coverage="未確認",
            checked="未開示。",
            refs=[],
            context=[],
            counter_refs=[],
            caveats=[],
            request="例外明細",
        ),
    ]
    # 7 body items on B_LEAF7 (1-col TOC cap is 7!) + 1 cross-link -> MUST stay 1 TOC slide via compact footer strip!
    for i in range(1, 8):
        questions.append(
            dict(
                id=f"Q_L_{i}",
                branch_id="B_LEAF7",
                entity_id="ENT1",
                label=f"製造論点{i}",
                question=f"製造ラインの論点{i}の実績はどうか。",
                period="2026年上期",
                purpose="製造確認。",
                coverage="確認済" if i == 1 else "未確認",
                checked="p.124確認。" if i == 1 else "明細未受領。",
                refs=["F1"] if i == 1 else [],
                context=[],
                counter_refs=[],
                caveats=[],
                **(dict(answer="売上高は100百万円である。") if i == 1 else dict(request=f"製造明細{i}")),
            )
        )
    long_scope = (
        "架空精密機器製造グループ 2024年3月期〜2026年3月期 連結業績・受託製造工場稼働率・"
        "主要顧客別受注残高・海外子会社損益および運転資本・借入条件に関する包括的事実理解資料（全事業・全事象網羅版）"
    )
    assert len(long_scope) > 95
    evidence = dict(
        id="E_R3_LONG",
        revision="r1",
        as_of="2026-03-31",
        scope=long_scope,
        domain_pack="general",
        overlays=[],
        design_ref="D_R3_LONG",
        orientation=dict(summary="長大タイトル・1列TOC検証対象。", boundary="検証範囲のみ。", entities=entities),
        cross_links=[
            dict(from_id="B_LEAF7", to_id="Q_DYN", relation="causal_link", note="1列TOCの7項目＋参照1件を1枚に収める")
        ],
        sources=sources,
        branches=branches,
        facts=facts,
        questions=questions,
        reading_order=[q["id"] for q in questions],
        highlights=["長大scope検証。"],
    )

    base, inp, out = build_understanding_v2(tmp_path / "r3_long", evidence)
    validate(U, base)
    pages = out["data"]["pages"]

    # P2-1: 1-col Leaf TOC with 7 own items + 1 参照 MUST stay on 1 TOC slide!
    leaf7_tocs = [p for p in pages if p["role"] == "目次" and p["branch_id"] == "B_LEAF7"]
    assert len(leaf7_tocs) == 1, f"Expected 1 TOC slide for 7-item+1-ref 1-col leaf, got {len(leaf7_tocs)}"

    run(SKILLS / U / "scripts/render.py", base / "input.yaml", base / "output.yaml")
    validate(U, base, "--check-files")

    # R3-P1-5: Verify zero horizontal overlap & zero right-edge clip on rendered TOC PDF page
    with pymupdf.open(base / "understanding.pdf") as pdf:
        toc_pg = pdf[leaf7_tocs[0]["page"] - 1]
        pw = toc_pg.rect.width
        spans = [
            s
            for blk in toc_pg.get_text("dict")["blocks"]
            if blk.get("type") == 0
            for ln in blk["lines"]
            for s in ln["spans"]
            if s["text"].strip()
        ]
        # No span clips off the right edge of the slide
        assert all(s["bbox"][2] <= pw + 2.0 for s in spans), (
            f"Right-edge clip detected on TOC page: {[s for s in spans if s['bbox'][2] > pw + 2.0]}"
        )
        # Header title span does not overlap '案内' badge on the same top y-band
        top_spans = sorted([s for s in spans if s["bbox"][1] < 60], key=lambda s: s["bbox"][0])
        for a_sp, b_sp in zip(top_spans, top_spans[1:]):
            if abs(a_sp["bbox"][1] - b_sp["bbox"][1]) < 8:
                assert a_sp["bbox"][2] <= b_sp["bbox"][0] + 1.0, (
                    f"Header overlap on TOC: {a_sp['text']!r} ({a_sp['bbox']}) vs {b_sp['text']!r} ({b_sp['bbox']})"
                )

    lint = run_json(
        SKILLS / U / "scripts/pptx_lint.py",
        base / "understanding.pptx",
        "--deck-type",
        "understanding",
        "--pdf",
        base / "understanding.pdf",
        "--input",
        base / "input.yaml",
        "--output",
        base / "output.yaml",
        "--json",
    )
    assert lint["fail"] == 0, lint


def test_r3_p2_pending_prereq_cycle_dup_sd_superseded_story_and_segment_subsumed(tmp_path):
    """Round 3 P2 gate hardening: pending_prereq cycle & disposed target, duplicate contradictory scope_decisions, superseded fact in story, and subsuming entity into 0-Q segment."""
    base = copy_v2_general(tmp_path, "r3_p2")
    b = load(base / "output.yaml")

    # 1. pending_prereq 2-node cycle (Q4 <-> Q5) -> rejected
    b_cyc = deepcopy(b)
    b_cyc["data"]["scope_decisions"].extend(
        [
            dict(target_id="Q4", target_kind="question", disposition="pending_prereq", prerequisite_question_id="Q5", reason="Q5待ち"),
            dict(target_id="Q5", target_kind="question", disposition="pending_prereq", prerequisite_question_id="Q4", reason="Q4待ち"),
        ]
    )
    write(base / "output.yaml", b_cyc)
    res_cyc = subprocess.run(
        [sys.executable, str(SKILLS / R / "scripts/validate.py"), str(base / "input.yaml"), str(base / "output.yaml")],
        capture_output=True,
        text=True,
        cwd=SKILLS / R / "scripts",
        env=dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1"),
    )
    assert res_cyc.returncode != 0 and any(tok in res_cyc.stderr + res_cyc.stdout for tok in ("CYCLE", "SCOPE_DECISION"))

    # 2. Duplicate contradictory scope_decisions for same (target_id, target_kind) -> rejected
    b_dup = deepcopy(b)
    b_dup["data"]["scope_decisions"].append(
        dict(target_id="ENT_DEF", target_kind="entity", disposition="excluded", evidence_refs=["F1"], reason="矛盾する重複判断")
    )
    write(base / "output.yaml", b_dup)
    validate(R, base, error="SCOPE_DECISION")

    # 3. Subsuming a non-segment entity into a segment with 0 direct questions -> rejected
    b_segsub = deepcopy(b)
    b_segsub["data"]["orientation"]["entities"].extend(
        [
            dict(id="SEG_WRAP", name="ラッパー区分", kind="segment", parent_entity_id=None, tier="core", tier_reason="ENT_COREを包む区分"),
            dict(id="ENT_GHOST2", name="隠れエンティティ", kind="module", parent_entity_id=None, tier="minor", tier_reason="区分へ吸収を試みる"),
        ]
    )
    b_segsub["data"]["orientation"]["entities"][0]["parent_entity_id"] = "SEG_WRAP"
    b_segsub["data"]["scope_decisions"].append(
        dict(target_id="ENT_GHOST2", target_kind="entity", disposition="subsumed", subsumed_by="SEG_WRAP", reason="直接問い0の区分へ吸収")
    )
    write(base / "output.yaml", b_segsub)
    validate(R, base, error="SCOPE_DECISION")

    # 4. check_story rejects claims[*].fact_ids citing a superseded/retracted fact (F4_OLD)
    contract = load_contract()
    ev = load(FIXTURES / "v2_general_case/research_output.yaml")["data"]
    bad_story = dict(
        id="ST_SUP",
        audience="開発チーム",
        purpose="切替時間を説明する。",
        evidence_id=ev["id"],
        evidence_revision=ev["revision"],
        order=["C1"],
        claims=[
            dict(
                id="C1",
                decision="採用",
                basis="事実",
                text="訂正前の18秒を引用。",
                fact_ids=["F4_OLD"],
                caveats=[],
                approval="r1",
            )
        ],
        gaps=[],
    )
    with pytest.raises(contract.Bad):
        contract.check_story(bad_story, ev)
