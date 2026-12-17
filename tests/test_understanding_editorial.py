"""Regression and adversarial tests for understanding-deck editorial visual system (v2.5)."""
from __future__ import annotations

import copy
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
import pytest
import yaml
from pptx import Presentation

ROOT = Path(__file__).resolve().parent.parent
UDECK = ROOT / "skills/understanding-deck"
SCRIPTS = UDECK / "scripts"


def _run(script: Path, *args: str | Path, expect_error: str | None = None) -> str:
    proc = subprocess.run(
        [sys.executable, str(script), *(str(a) for a in args)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if expect_error is None:
        assert proc.returncode == 0, f"{script.name} failed:\n{out}"
    else:
        assert proc.returncode != 0, f"{script.name} unexpectedly passed:\n{out}"
        assert expect_error in out, f"Expected {expect_error!r} in output:\n{out}"
    return out


def _synthetic_evidence() -> dict:
    """Domain-neutral synthetic v2.0 evidence fixture (logistics hub operations)."""
    return {
        "id": "E_SYNTH_HUB",
        "revision": "r1",
        "as_of": "2026-06-01",
        "scope": "架空物流拠点の配送処理能力と運用基準（合成テスト）",
        "domain_pack": "general",
        "analysis": "一般",
        "orientation": {
            "summary": "合成物流拠点モデルの構成要素と処理基準を検証する。",
            "boundary": "2026年6月1日時点の合成データ。",
            "entities": [
                {"id": "ENT_A", "name": "拠点A", "kind": "module", "tier": "minor", "tier_reason": "合成テスト拠点"},
            ],
        },
        "sources": [
            {
                "id": "S1",
                "title": "合成運用規程",
                "revision": "第1版",
                "locator": "第1条",
                "access": "公開",
                "quote": "基準処理量は1時間あたり40件とする。",
            }
        ],
        "branches": [
            {
                "id": "B1",
                "tree": "全体像",
                "parent_id": None,
                "label": "拠点構成と処理実績",
                "stop_when": "主要構成と処理量を確認できた時点。",
                "is_container": True,
                "split_type": "aspect_parallel",
                "split_axis": "拠点別の機能と実績",
                "slot_id": "G0_SCOPE_MAP",
                "entity_id": "ENT_A",
            },
            {
                "id": "B2",
                "tree": "全体像",
                "parent_id": "B1",
                "label": "処理実績と構成比",
                "stop_when": "構成比と水準を確認できた時点。",
                "slot_id": "G1_COMPONENTS",
                "entity_id": "ENT_A",
            },
            {
                "id": "B3",
                "tree": "全体像",
                "parent_id": "B1",
                "label": "例外運用と未確認論点",
                "stop_when": "未確認点を特定できた時点。",
                "slot_id": "G2_MECHANISM_AND_LIMITS",
                "entity_id": "ENT_A",
            },
        ],
        "facts": [
            {
                "id": "F1",
                "status": "事実",
                "subject": "北エリア拠点",
                "metric": "処理件数",
                "period": "2026年5月",
                "definition": "月間処理件数",
                "value": "60件",
                "number": 60,
                "unit": "件",
                "access": "公開",
                "source_ids": ["S1"],
                "verification": "合成規程照合済",
                "notes": [],
            },
            {
                "id": "F2",
                "status": "事実",
                "subject": "南エリア拠点",
                "metric": "処理件数",
                "period": "2026年5月",
                "definition": "月間処理件数",
                "value": "40件",
                "number": 40,
                "unit": "件",
                "access": "公開",
                "source_ids": ["S1"],
                "verification": "合成規程照合済",
                "notes": [],
            },
            {
                "id": "F3",
                "status": "未検証",
                "subject": "繁忙期増員基準",
                "metric": "臨時配置上限",
                "period": "2026年5月",
                "definition": "臨時要員の上限規定",
                "value": "未確認",
                "access": "公開",
                "source_ids": [],
                "missing": "運用細則の原典",
                "notes": [],
            },
        ],
        "questions": [
            {
                "id": "Q1",
                "branch_id": "B2",
                "label": "エリア別処理件数と構成",
                "question": "各エリアの処理件数と構成比はいくらか。",
                "period": "2026年5月",
                "purpose": "処理負荷の偏りを確認する。",
                "coverage": "確認済",
                "checked": "合成運用規程を確認済。",
                "answer": "北エリアが60件（60%）、南エリアが40件（40%）である。",
                "refs": ["F1", "F2"],
                "context": [],
                "counter_refs": [],
                "caveats": [],
                "entity_id": "ENT_A",
            },
            {
                "id": "Q2",
                "branch_id": "B3",
                "label": "繁忙期増員基準の未確認点",
                "question": "繁忙期の臨時要員配置上限は定められているか。",
                "period": "2026年5月",
                "purpose": "増員計画の制約を把握する。",
                "coverage": "未確認",
                "checked": "合成運用規程には上限記載がない。",
                "request": "所管部門から繁忙期運用細則を取得する。",
                "refs": [],
                "context": ["F3"],
                "counter_refs": [],
                "caveats": [],
                "entity_id": "ENT_A",
            },
        ],
        "cross_links": [
            {"from_id": "Q1", "to_id": "Q2", "relation": "see_also", "note": "繁忙期負荷は増員上限に連動する。"}
        ],
        "highlights": ["北エリアが60件（60%）を占め、繁忙期上限は未確認である。"],
        "reading_order": ["Q1", "Q2"],
    }


def _build_pair(tmp: Path) -> tuple[Path, Path, Path]:
    ev = _synthetic_evidence()
    inp = {
        "schema_version": "2.0",
        "example": False,
        "revision": "r1",
        "access": "社内",
        "kind": "understanding.input",
        "id": "IN_SYNTH_U",
        "data": {
            "reader": "運用担当者",
            "scope": "全件",
            "stage": "構成案",
            "evidence": ev,
        },
    }
    draft = {
        "schema_version": "2.0",
        "example": False,
        "revision": "r1",
        "access": "社内",
        "kind": "understanding.output",
        "id": "U_SYNTH",
        "input_id": "IN_SYNTH_U",
        "input_revision": "r1",
        "state": "完了",
        "files": [
            {"format": "pptx", "path": "understanding.pptx"},
            {"format": "pdf", "path": "understanding.pdf"},
            {"format": "md", "path": "understanding.md"},
        ],
        "checks": [{"item": "合成テスト検証", "result": "合格", "detail": "全レイアウト確認"}],
        "remaining": [],
        "data": {
            "pages": [
                {
                    "role": "表紙",
                    "title": "合成物流拠点 運用理解資料",
                    "subtitle": "機関品質レイアウト検証用ベンチマーク",
                    "as_of": "2026-06-01",
                    "message": "処理量構成と未確認基準を一貫した構造で整理する。",
                    "bullets": ["対象：北・南エリア（月間合計100件）", "基準日：2026年6月1日"],
                    "visual": {"type": "文章", "reason": "表紙として範囲と要旨を示す。"},
                    "caveats": ["本資料は自動回帰テスト用の合成データである。"],
                },
                {
                    "role": "事実",
                    "badge": "事実",
                    "branch_id": "B2",
                    "title": "エリア別処理件数と基準比較",
                    "message": "北エリアが60件と全体の60%を占め、南エリアの40件を大きく上回る。",
                    "emphasis": [
                        {"text": "北エリアが60件", "tone": "accent"},
                        {"text": "南エリアの40件", "tone": "risk"},
                    ],
                    "bullets": ["合計100件のうち北エリアが過半を担う。"],
                    "visual": {
                        "type": "棒",
                        "layout": "split",
                        "title": "エリア別月間処理件数（件）",
                        "reason": "棒グラフと明細表の左右分割で負荷の偏りを示す。",
                        "series": ["F1", "F2"],
                        "short_labels": ["北エリア", "南エリア"],
                        "bar_tones": ["accent", "muted"],
                        "reference_line": {"value": 50, "label": "平均基準 50件", "tone": "risk"},
                        "table": {
                            "title": "エリア別処理内訳",
                            "tag": "確認済事実",
                            "headers": ["拠点", "件数", "構成比"],
                            "col_widths": [2.2, 1.3, 1.3],
                            "aligns": ["l", "r", "r"],
                            "rows": [
                                {"cells": ["北エリア", {"text": "60件", "tone": "accent", "bold": True}, "60.0%"]},
                                {"cells": ["南エリア", "40件", "40.0%"]},
                                {"cells": ["合計", {"text": "100件", "bold": True}, "100.0%"], "highlight": True},
                            ],
                        },
                        "callout": {
                            "title": "実務上の留意点",
                            "tone": "accent",
                            "items": ["北エリアの負荷集中を踏まえ、繁忙期配置計画を先行確認する。"],
                        },
                    },
                    "caveats": [],
                    "question_ids": ["Q1"],
                    "fact_ids": ["F1", "F2"],
                },
                {
                    "role": "疑問",
                    "badge": "未検証",
                    "branch_id": "B3",
                    "title": "繁忙期増員基準の未確認点",
                    "message": "所管部門の運用細則が未受領であり、臨時要員の配置上限を確認できない。",
                    "emphasis": [{"text": "配置上限を確認できない", "tone": "risk"}],
                    "bullets": ["運用細則の原典確認が必要。"],
                    "visual": {
                        "type": "文章",
                        "reason": "確認済み範囲と未確認アクションを2列パネルとKPI帯で整理する。",
                        "kpi_strip": [
                            {"label": "確認状況", "value": "未確認", "sub": "原典未受領", "tone": "risk"},
                            {"label": "取得対象", "value": "繁忙期運用細則", "sub": "所管部門へ照会", "tone": "accent"},
                        ],
                        "panels": [
                            {
                                "title": "確認できた範囲",
                                "tone": "accent",
                                "items": ["合成運用規程の基準処理量（40件）を確認済み。"],
                            },
                            {
                                "title": "未確認点と確認アクション",
                                "tone": "risk",
                                "items": ["運用担当者が所管部門から繁忙期運用細則を取得し上限を確定する。"],
                            },
                        ],
                        "callout": {
                            "title": "確認完了までの暫定運用",
                            "tone": "accent",
                            "items": ["細則受領までは既存シフト範囲内で運用し、臨時増員は所管部門へ事前確認する。"],
                        },
                    },
                    "caveats": [],
                    "question_ids": ["Q2"],
                    "fact_ids": ["F3"],
                },
            ],
            "gaps": [
                {
                    "question_id": "Q2",
                    "question": "繁忙期の臨時要員配置上限は定められているか。",
                    "period": "2026年5月",
                    "purpose": "増員計画の制約を把握する。",
                    "checked": "合成運用規程には上限記載がない。",
                    "request": "所管部門から繁忙期運用細則を取得する。",
                }
            ],
        },
    }
    inp_p = tmp / "input.yaml"
    draft_p = tmp / "draft.yaml"
    out_p = tmp / "output.yaml"
    inp_p.write_text(yaml.safe_dump(inp, allow_unicode=True, sort_keys=False), encoding="utf-8")
    draft_p.write_text(yaml.safe_dump(draft, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return inp_p, draft_p, out_p


def test_editorial_full_pipeline_and_toc_compression():
    """Positive test: dark cover, split chart+table+callout, kpi_strip+panels, leaf TOC suppression, 0 FAIL lint."""
    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)

        out = yaml.safe_load(out_p.read_text(encoding="utf-8"))
        # Both B2 and B3 have 1 item under container B1 -> redundant leaf TOCs suppressed -> only 1 TOC (B1)!
        toc_pages = [p for p in out["data"]["pages"] if p["role"] == "目次"]
        assert len(toc_pages) == 1 and toc_pages[0]["branch_id"] == "B1"

        inp = yaml.safe_load(inp_p.read_text(encoding="utf-8"))
        inp["data"]["stage"] = "本編"
        inp["data"]["approved_pages"] = out["data"]["pages"]
        inp_p.write_text(yaml.safe_dump(inp, allow_unicode=True, sort_keys=False), encoding="utf-8")

        _run(SCRIPTS / "render.py", inp_p, out_p)
        _run(SCRIPTS / "validate.py", inp_p, out_p, "--check-files")

        lint_out = _run(
            SCRIPTS / "pptx_lint.py",
            tmp / "understanding.pptx",
            "--deck-type",
            "understanding",
            "--pdf",
            tmp / "understanding.pdf",
            "--input",
            inp_p,
            "--output",
            out_p,
        )
        assert "0 FAIL" in lint_out

        # Verify Booktabs table present & Markdown contains table/KPI/panel exports
        prs = Presentation(tmp / "understanding.pptx")
        assert any(sh.has_table for sh in prs.slides[2].shapes)
        with pymupdf.open(tmp / "understanding.pdf") as doc:
            assert len(doc) == len(prs.slides) == 4
        md_txt = (tmp / "understanding.md").read_text(encoding="utf-8")
        assert "| 拠点 | 件数 | 構成比 |" in md_txt
        assert "実務上の留意点" in md_txt


def test_negative_invalid_emphasis_rejected():
    """Adversarial negative test: emphasis text absent from message must fail closed."""
    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        out = yaml.safe_load(out_p.read_text(encoding="utf-8"))
        out["data"]["pages"][2]["emphasis"] = [{"text": "存在しない語句", "tone": "accent"}]
        out_p.write_text(yaml.safe_dump(out, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="EMPHASIS")


def test_negative_mismatched_table_columns_and_short_labels_rejected():
    """Adversarial negative tests: wrong table column count & mismatched short_labels must fail closed."""
    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        base_out = yaml.safe_load(out_p.read_text(encoding="utf-8"))

        # 1) Wrong table row cell count
        bad1 = copy.deepcopy(base_out)
        bad1["data"]["pages"][2]["visual"]["table"]["rows"][0]["cells"].pop()
        out_p.write_text(yaml.safe_dump(bad1, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="TABLE")

        # 2) Mismatched short_labels length
        bad2 = copy.deepcopy(base_out)
        bad2["data"]["pages"][2]["visual"]["short_labels"] = ["北エリアのみ"]
        out_p.write_text(yaml.safe_dump(bad2, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="SERIES")


def test_negative_l1_18_rejects_vertical_table_borders():
    """Adversarial negative test: L1-18 must FAIL on a table with solid vertical borders."""
    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        tbl_sp = slide.shapes.add_table(2, 2, 1000000, 1000000, 4000000, 1200000)
        from lxml import etree
        from pptx.oxml.ns import qn

        cell = tbl_sp.table.cell(0, 0)
        tcPr = cell._tc.get_or_add_tcPr()
        lnL = etree.SubElement(tcPr, qn("a:lnL"))
        sf = etree.SubElement(lnL, qn("a:solidFill"))
        sc = etree.SubElement(sf, qn("a:srgbClr"))
        sc.set("val", "000000")
        p = tmp / "bad_table.pptx"
        prs.save(p)
        _run(SCRIPTS / "pptx_lint.py", p, "--deck-type", "understanding", expect_error="L1-18")


def test_negative_visual_block_untraced_number_rejected():
    """R1-P0-1: Fabricated numbers inside table/kpi_strip/panels/callout must FAIL both validate and lint."""
    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        base_out = yaml.safe_load(out_p.read_text(encoding="utf-8"))

        # 1) Fabricated figure in table cell (9999件 vs 60件/40件 facts)
        bad_tbl = copy.deepcopy(base_out)
        bad_tbl["data"]["pages"][2]["visual"]["table"]["rows"][0]["cells"][1] = {"text": "9999件", "tone": "accent", "bold": True}
        out_p.write_text(yaml.safe_dump(bad_tbl, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        # 2) Fabricated figure in kpi_strip
        bad_kpi = copy.deepcopy(base_out)
        bad_kpi["data"]["pages"][3]["visual"]["kpi_strip"][0]["value"] = "8888件"
        bad_kpi["data"]["pages"][3]["fact_ids"] = ["F1"]
        bad_kpi["data"]["pages"][3]["question_ids"] = ["Q1", "Q2"]
        out_p.write_text(yaml.safe_dump(bad_kpi, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        # 3) Fabricated figure in callout
        bad_co = copy.deepcopy(base_out)
        bad_co["data"]["pages"][2]["visual"]["callout"]["items"] = ["参考値として7777件を確認した。"]
        out_p.write_text(yaml.safe_dump(bad_co, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")


def test_negative_empty_table_cell_and_reference_line_range_rejected():
    """R1-P1-4 & R1-P1-5: Empty/whitespace table cells and out-of-range reference_line must fail closed."""
    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        base_out = yaml.safe_load(out_p.read_text(encoding="utf-8"))

        for bad_cell in ("", "   ", {"text": ""}):
            bad = copy.deepcopy(base_out)
            bad["data"]["pages"][2]["visual"]["table"]["rows"][1]["cells"][1] = bad_cell
            out_p.write_text(yaml.safe_dump(bad, allow_unicode=True, sort_keys=False), encoding="utf-8")
            _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="error")

        for bad_ref in (100000, -500):
            bad = copy.deepcopy(base_out)
            bad["data"]["pages"][2]["visual"]["reference_line"]["value"] = bad_ref
            out_p.write_text(yaml.safe_dump(bad, allow_unicode=True, sort_keys=False), encoding="utf-8")
            _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="NUMBER")


def test_markdown_table_escaping_and_broken_md_rejected():
    """R1-P1-3: Multiline/pipe table cells escape cleanly in understanding.md, and broken MD tables fail --check-files."""
    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        draft = yaml.safe_load(draft_p.read_text(encoding="utf-8"))
        draft["data"]["pages"][1]["visual"]["table"]["rows"][0]["cells"][0] = "北エリア\n（第1 | 第2棟）"
        draft_p.write_text(yaml.safe_dump(draft, allow_unicode=True, sort_keys=False), encoding="utf-8")

        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        out = yaml.safe_load(out_p.read_text(encoding="utf-8"))
        inp = yaml.safe_load(inp_p.read_text(encoding="utf-8"))
        inp["data"]["stage"] = "本編"
        inp["data"]["approved_pages"] = out["data"]["pages"]
        inp_p.write_text(yaml.safe_dump(inp, allow_unicode=True, sort_keys=False), encoding="utf-8")

        _run(SCRIPTS / "render.py", inp_p, out_p)
        _run(SCRIPTS / "validate.py", inp_p, out_p, "--check-files")

        md_txt = (tmp / "understanding.md").read_text(encoding="utf-8")
        assert r"北エリア<br>（第1 \| 第2棟）" in md_txt

        # Corrupt understanding.md with an unescaped raw pipe breaking column count -> MUST FAIL
        (tmp / "understanding.md").write_text(md_txt.replace(r"\|", "|"), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, "--check-files", expect_error="MARKDOWN")


def test_negative_l1_18_theme_gradfill_and_vcenter_rejected():
    """R1-P1-6: L1-18 must FAIL on default tableStyleId, gradFill vertical borders, and missing anchor='ctr'."""
    from lxml import etree
    from pptx.enum.text import MSO_ANCHOR
    from pptx.oxml.ns import qn

    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        # 1) Default python-pptx add_table (has tableStyleId + no explicit noFill + no anchor='ctr')
        prs1 = Presentation()
        s1 = prs1.slides.add_slide(prs1.slide_layouts[6])
        s1.shapes.add_table(2, 2, 1000000, 1000000, 4000000, 1200000)
        p1 = tmp / "default_tbl.pptx"
        prs1.save(p1)
        out1 = _run(SCRIPTS / "pptx_lint.py", p1, "--deck-type", "understanding", expect_error="L1-18")
        assert "tableStyleId" in out1 and "FAIL" in out1

        # 2) Strip tableStyleId & center, but inject gradFill vertical border -> MUST FAIL L1-18
        prs2 = Presentation()
        s2 = prs2.slides.add_slide(prs2.slide_layouts[6])
        t2 = s2.shapes.add_table(2, 2, 1000000, 1000000, 4000000, 1200000).table
        sid = t2._tbl.tblPr.find(qn("a:tableStyleId"))
        if sid is not None:
            t2._tbl.tblPr.remove(sid)
        for row in t2.rows:
            for cell in row.cells:
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                tcPr = cell._tc.get_or_add_tcPr()
                for side in ("a:lnL", "a:lnR"):
                    ln = etree.SubElement(tcPr, qn(side))
                    etree.SubElement(ln, qn("a:noFill"))
        # Replace (0,0) lnL with gradFill
        tc0 = t2.cell(0, 0)._tc.find(qn("a:tcPr"))
        tc0.remove(tc0.find(qn("a:lnL")))
        ln_grad = etree.SubElement(tc0, qn("a:lnL"))
        etree.SubElement(ln_grad, qn("a:gradFill"))
        p2 = tmp / "grad_tbl.pptx"
        prs2.save(p2)
        _run(SCRIPTS / "pptx_lint.py", p2, "--deck-type", "understanding", expect_error="L1-18")


def test_negative_l1_19_double_rule_and_whitespace_moat_rejected():
    """R1-P1-1 & R1-P1-2: L1-19 must FAIL on parallel horizontal rules <0.20in apart and mid-canvas blank moat."""
    from pptx.util import Inches

    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        # 1) Double horizontal rules 0.10in apart
        prs1 = Presentation()
        prs1.slide_width = Inches(13.333)
        prs1.slide_height = Inches(7.5)
        s1 = prs1.slides.add_slide(prs1.slide_layouts[6])
        s1.shapes.add_shape(1, Inches(0.55), Inches(1.20), Inches(12.22), Inches(0.015))
        s1.shapes.add_shape(1, Inches(0.55), Inches(1.30), Inches(12.22), Inches(0.015))
        p1 = tmp / "double_rule.pptx"
        prs1.save(p1)
        _run(SCRIPTS / "pptx_lint.py", p1, "--deck-type", "understanding", expect_error="L1-19")

        # 2) Mid-canvas blank moat > 1.35in on a rendered body slide (with footer rule)
        prs2 = Presentation()
        prs2.slide_width = Inches(13.333)
        prs2.slide_height = Inches(7.5)
        prs2.slides.add_slide(prs2.slide_layouts[6])
        s2 = prs2.slides.add_slide(prs2.slide_layouts[6])
        s2.shapes.add_shape(1, Inches(0.55), Inches(6.89), Inches(12.22), Inches(0.01))
        s2.shapes.add_textbox(Inches(0.55), Inches(1.40), Inches(12.0), Inches(0.80)).text = "上段ブロック"
        s2.shapes.add_textbox(Inches(0.55), Inches(4.90), Inches(12.0), Inches(1.10)).text = "下端固定ブロック"
        p2 = tmp / "moat.pptx"
        prs2.save(p2)
        _run(SCRIPTS / "pptx_lint.py", p2, "--deck-type", "understanding", expect_error="L1-19")


def test_negative_overlapping_and_cover_emphasis_rejected():
    """R1-P2-2: Overlapping emphasis spans and emphasis on Cover/TOC must fail closed."""
    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        base_out = yaml.safe_load(out_p.read_text(encoding="utf-8"))

        # 1) Nested/overlapping emphasis
        bad1 = copy.deepcopy(base_out)
        bad1["data"]["pages"][2]["emphasis"] = [
            {"text": "北エリアが60件", "tone": "accent"},
            {"text": "60件", "tone": "risk"},
        ]
        out_p.write_text(yaml.safe_dump(bad1, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="EMPHASIS")

        # 2) Emphasis on Cover slide
        bad2 = copy.deepcopy(base_out)
        bad2["data"]["pages"][0]["emphasis"] = [{"text": "処理量構成", "tone": "accent"}]
        out_p.write_text(yaml.safe_dump(bad2, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="EMPHASIS")


def test_paginate_cross_link_lift_cap_on_minor_leaf():
    """R1-P1-7: Minor leaf with >4 external cross-links must NOT overflow parent container TOC."""
    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        inp = yaml.safe_load(inp_p.read_text(encoding="utf-8"))
        draft = yaml.safe_load(draft_p.read_text(encoding="utf-8"))
        ev = inp["data"]["evidence"]

        # Add 6 sibling branches under a second container so B2 (minor leaf) can link to 6 external targets
        ev["branches"].append({
            "id": "B_EXT",
            "tree": "参考",
            "parent_id": None,
            "label": "外部参考領域",
            "stop_when": "確認済",
            "is_container": True,
            "split_type": "aspect_parallel",
            "split_axis": "参考項目",
            "slot_id": "G1_COMPONENTS",
            "entity_id": "ENT_A",
        })
        for i in range(1, 7):
            bid = f"B_E{i}"
            qid = f"QE{i}"
            ev["branches"].append({
                "id": bid,
                "tree": "参考",
                "parent_id": "B_EXT",
                "label": f"参考項目{i}",
                "stop_when": "確認済",
                "slot_id": "G1_COMPONENTS",
                "entity_id": "ENT_A",
            })
            ev["questions"].append({
                "id": qid,
                "branch_id": bid,
                "label": f"参考論点{i}",
                "question": f"参考論点{i}の内容は何か。",
                "period": "2026年5月",
                "purpose": "比較確認",
                "coverage": "確認済",
                "checked": "確認済",
                "answer": "確認済。",
                "refs": ["F1"],
                "context": [],
                "counter_refs": [],
                "caveats": [],
                "entity_id": "ENT_A",
            })
            ev["cross_links"].append({"from_id": "Q1", "to_id": qid, "relation": "see_also", "note": f"参照{i}"})
            ev["reading_order"].append(qid)
            draft["data"]["pages"].append({
                "role": "事実",
                "badge": "事実",
                "branch_id": bid,
                "title": f"参考項目{i}",
                "message": f"参考項目{i}は60件の処理基準を満たす。",
                "bullets": ["基準適合を確認済。"],
                "visual": {"type": "文章", "reason": "要点確認。"},
                "caveats": [],
                "question_ids": [qid],
                "fact_ids": ["F1"],
            })

        inp_p.write_text(yaml.safe_dump(inp, allow_unicode=True, sort_keys=False), encoding="utf-8")
        draft_p.write_text(yaml.safe_dump(draft, allow_unicode=True, sort_keys=False), encoding="utf-8")

        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        out = yaml.safe_load(out_p.read_text(encoding="utf-8"))
        # B2 has 6 external cross-links -> MUST retain its own leaf TOC (not overflow parent B1!)
        toc_bids = [p["branch_id"] for p in out["data"]["pages"] if p["role"] == "目次"]
        assert "B2" in toc_bids and toc_bids.count("B1") == 1
        inp["data"]["stage"] = "本編"
        inp["data"]["approved_pages"] = out["data"]["pages"]
        inp_p.write_text(yaml.safe_dump(inp, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "render.py", inp_p, out_p)
        _run(SCRIPTS / "validate.py", inp_p, out_p, "--check-files")


def test_r2_adversarial_unit_range_headline_hollow_and_edge_gates():
    """R2-P1-1/2/3 & R2-P2-1/2/3/4: expanded unit & range head tracing, headline tracing, hollow panel L1-19, overlaid vline L1-18, ZWSP cell, and \\\\| MD pipe."""
    from lxml import etree
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR
    from pptx.oxml.ns import qn
    from pptx.util import Inches

    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        base_out = yaml.safe_load(out_p.read_text(encoding="utf-8"))

        # 1) R2-P1-1: Fabricated 円 unit & unitless range head ('9999〜20時間') must FAIL L1-15
        bad_yen = copy.deepcopy(base_out)
        bad_yen["data"]["pages"][2]["visual"]["table"]["rows"][0]["cells"][1] = "1枚9999円"
        out_p.write_text(yaml.safe_dump(bad_yen, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        bad_rng = copy.deepcopy(base_out)
        bad_rng["data"]["pages"][2]["visual"]["callout"]["items"] = ["作業目安は9999〜20時間とする。"]
        out_p.write_text(yaml.safe_dump(bad_rng, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        # 2) R2-P1-2: Fabricated number in headline message ('全国99,999施設') must FAIL L1-15
        bad_msg = copy.deepcopy(base_out)
        bad_msg["data"]["pages"][2]["message"] = "全国99,999施設のうち北エリアが60件、南エリアの40件を占める。"
        out_p.write_text(yaml.safe_dump(bad_msg, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        # 3) R2-P2-3: Zero-width space (U+200B) table cell & tight reference_line=150 on [40,60] rejected
        bad_zwsp = copy.deepcopy(base_out)
        bad_zwsp["data"]["pages"][2]["visual"]["table"]["rows"][1]["cells"][1] = "\u200b"
        out_p.write_text(yaml.safe_dump(bad_zwsp, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="TABLE")

        bad_ref = copy.deepcopy(base_out)
        bad_ref["data"]["pages"][2]["visual"]["reference_line"]["value"] = 120
        out_p.write_text(yaml.safe_dump(bad_ref, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="NUMBER")

        # 4) R2-P1-3: Empty full-height textbox MUST NOT hide blank moat/bottom wasteland in L1-19, and hollow panel MUST FAIL
        prs_hollow = Presentation()
        prs_hollow.slide_width = Inches(13.333)
        prs_hollow.slide_height = Inches(7.5)
        prs_hollow.slides.add_slide(prs_hollow.slide_layouts[6])
        sh = prs_hollow.slides.add_slide(prs_hollow.slide_layouts[6])
        sh.shapes.add_shape(1, Inches(0.55), Inches(6.89), Inches(12.22), Inches(0.01))
        bg = sh.shapes.add_shape(1, Inches(0.55), Inches(1.40), Inches(5.8), Inches(4.50))
        bg.fill.solid()
        bg.fill.fore_color.rgb = RGBColor(0xF8, 0xF9, 0xFA)
        sh.shapes.add_textbox(Inches(0.70), Inches(1.55), Inches(5.4), Inches(0.40)).text = "短い1行だけ"
        sh.shapes.add_textbox(Inches(0.55), Inches(1.40), Inches(12.0), Inches(4.80)).text = "   "  # empty decoy
        p_hol = tmp / "hollow.pptx"
        prs_hollow.save(p_hol)
        _run(SCRIPTS / "pptx_lint.py", p_hol, "--deck-type", "understanding", expect_error="L1-19")

        # 5) R2-P2-2: Overlaid vertical connector across Booktabs table & dual noFill+solidFill lnR must FAIL L1-18
        prs_ov = Presentation()
        prs_ov.slide_width = Inches(13.333)
        prs_ov.slide_height = Inches(7.5)
        s_ov = prs_ov.slides.add_slide(prs_ov.slide_layouts[6])
        t_ov = s_ov.shapes.add_table(2, 2, Inches(1.0), Inches(2.0), Inches(6.0), Inches(1.6)).table
        sid = t_ov._tbl.tblPr.find(qn("a:tableStyleId"))
        if sid is not None:
            t_ov._tbl.tblPr.remove(sid)
        for row in t_ov.rows:
            for cell in row.cells:
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                tcPr = cell._tc.get_or_add_tcPr()
                for side in ("a:lnL", "a:lnR"):
                    ln = etree.SubElement(tcPr, qn(side))
                    etree.SubElement(ln, qn("a:noFill"))
        # Overlay a vertical line right across the middle of the table
        s_ov.shapes.add_shape(1, Inches(4.0), Inches(2.0), Inches(0.015), Inches(1.6))
        p_ov = tmp / "overlaid_vline.pptx"
        prs_ov.save(p_ov)
        _run(SCRIPTS / "pptx_lint.py", p_ov, "--deck-type", "understanding", expect_error="L1-18")


def test_r3_inverted_extractor_cover_non_editorial_bullets_and_invisible_l119():
    """R3-P1-1/2 & R3-P2-1: Inverted unit/range extractor, cover + non-editorial bullet + zero-fact tracing, and invisible L1-19 decoys."""
    from pptx.dml.color import RGBColor
    from pptx.util import Inches

    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        base_out = yaml.safe_load(out_p.read_text(encoding="utf-8"))

        # 1) R3-P1-1 & R4-P1-1/2 & R4-P2-1/2/3: Every unlisted unit, word-prefix, <10 open unit, prefix currency, and compound scale MUST FAIL L1-15
        for probe in (
            "9999店",
            "9999万人",
            "9999万店舗",
            "9999 件",
            "9999-20時間",
            "9999から20時間",
            "9999社",
            "9999か所",
            "9999分",
            "9999ポイント",
            "処方箋9999万",
            "9999バレル",
            "達成9999件",
            "申請書作成9999件",
            "薬剤師育成9999人",
            "構成9999店舗",
            "KPI9999件",
            "全国62,000局",
            "9999個",
            "9999部",
            "5バレル",
            "¥9,999の費用",
            "$9999の費用",
            "1万9999件",
        ):
            bad = copy.deepcopy(base_out)
            bad["data"]["pages"][2]["visual"]["table"]["rows"][0]["cells"][1] = probe
            out_p.write_text(yaml.safe_dump(bad, allow_unicode=True, sort_keys=False), encoding="utf-8")
            _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        # 1b) R4-P2-2: Fabricated number in TOC message MUST FAIL L1-15
        bad_toc = copy.deepcopy(base_out)
        bad_toc["data"]["pages"][1]["message"] = "全国9999件の確認状況は「確認済」です。"
        out_p.write_text(yaml.safe_dump(bad_toc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        # 2) R3-P1-2: Cover message fabricated number MUST FAIL L1-15
        bad_cov = copy.deepcopy(base_out)
        bad_cov["data"]["pages"][0]["message"] = "全国99,999施設を対象に整理する。"
        out_p.write_text(yaml.safe_dump(bad_cov, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        # 3) R3-P1-2: Non-editorial page bullet fabricated number MUST FAIL L1-15 on v2.0 deck
        bad_bul = copy.deepcopy(base_out)
        bad_bul["data"]["pages"][2]["visual"] = {"type": "文章", "reason": "本文のみ"}
        bad_bul["data"]["pages"][2]["bullets"] = ["合計9999件の結節点が起点。"]
        out_p.write_text(yaml.safe_dump(bad_bul, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        # 4) R3-P2-1: Invisible decoys (ZWSP textbox, no-fill/no-line rect, white text, fake '案内 1/2') MUST NOT hide L1-19 FAIL
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        prs.slides.add_slide(prs.slide_layouts[6])
        s = prs.slides.add_slide(prs.slide_layouts[6])
        s.shapes.add_shape(1, Inches(0.55), Inches(6.89), Inches(12.22), Inches(0.01))
        # Genuine top and bottom separated by 2.4in moat, plus fake '案内 1/2' text
        s.shapes.add_textbox(Inches(0.55), Inches(1.40), Inches(12.0), Inches(0.60)).text = "案内 1/2 の手順説明"
        s.shapes.add_textbox(Inches(0.55), Inches(4.80), Inches(12.0), Inches(0.80)).text = "下端ブロック"
        # Decoy 1: ZWSP-only textbox spanning the moat
        s.shapes.add_textbox(Inches(0.55), Inches(2.00), Inches(12.0), Inches(2.80)).text = "\u200b\u200b"
        # Decoy 2: White-on-white text spanning the moat
        tb_w = s.shapes.add_textbox(Inches(0.55), Inches(2.00), Inches(12.0), Inches(2.80))
        r_w = tb_w.text_frame.paragraphs[0].add_run()
        r_w.text = "見えない白文字\n" * 6
        r_w.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        # Decoy 3: No-fill, no-line transparent rectangle spanning the moat
        rect_inv = s.shapes.add_shape(1, Inches(0.55), Inches(2.00), Inches(12.0), Inches(2.80))
        rect_inv.fill.background()
        rect_inv.line.fill.background()
        p_inv = tmp / "invisible_decoys.pptx"
        prs.save(p_inv)
        _run(SCRIPTS / "pptx_lint.py", p_inv, "--deck-type", "understanding", expect_error="L1-19")


def test_r5_truncation_duplicate_body_counters_kanji_and_decoy_gates():
    """R5-P1-1, R5-P1-2, R5-P2-1, R5-P2-3: Truncation/duplicate body, full open-world counters + kanji numerals, trailing void, and bg2/alpha/defRPr/1pt decoys."""
    from lxml import etree
    from pptx.dml.color import RGBColor
    from pptx.enum.dml import MSO_THEME_COLOR
    from pptx.util import Inches, Pt

    with TemporaryDirectory(dir="/tmp") as td:
        tmp = Path(td)
        inp_p, draft_p, out_p = _build_pair(tmp)
        _run(SCRIPTS / "paginate.py", inp_p, draft_p, out_p)
        base_out = yaml.safe_load(out_p.read_text(encoding="utf-8"))

        # 1) R5-P1-1: Truncated headline/bullet ('…' or mid-number '11…') and headline-duplicate body MUST FAIL L1-20
        bad_trunc = copy.deepcopy(base_out)
        bad_trunc["data"]["pages"][2]["message"] = "北エリアの処理比率は前期比で11…"
        bad_trunc["data"]["pages"][2].pop("emphasis", None)
        out_p.write_text(yaml.safe_dump(bad_trunc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-20")

        bad_dup = copy.deepcopy(base_out)
        bad_dup["data"]["pages"][2]["visual"] = {"type": "文章", "reason": "本文のみ"}
        bad_dup["data"]["pages"][2]["bullets"] = [bad_dup["data"]["pages"][2]["message"], "別の補足項目を併記する。"]
        out_p.write_text(yaml.safe_dump(bad_dup, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-20")

        # 1b) R6-P1-1 & R7-P1-1: Laundered mid-word/mid-number/unclosed-paren '。' cuts ('→FY。', 'FY2。', '（三菱UFJ。', 'およびQue。', request-prefix cut) MUST FAIL L1-20
        for bad_cut in (
            "FY26見込316百万円→FY。",
            "修正申告書確定後のFY2。",
            "地主（三菱UFJ。",
            "外部委託先およびQue。",
            "北エリアの処理件数は60件で、全体の。",
        ):
            bad_launder = copy.deepcopy(base_out)
            bad_launder["data"]["pages"][2]["message"] = bad_cut
            bad_launder["data"]["pages"][2].pop("emphasis", None)
            out_p.write_text(yaml.safe_dump(bad_launder, allow_unicode=True, sort_keys=False), encoding="utf-8")
            _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-20")

        # 1c) R7-P1-1 & R8-P1-1/2: Paraphrased mid-word cut against questions[].request, truncated '（未確認事項）' title, and 疑問 question mismatch MUST FAIL L1-20
        inp_req = yaml.safe_load(inp_p.read_text(encoding="utf-8"))
        inp_req["data"]["evidence"]["questions"][-1]["request"] = "FY27資金不足9〜14億円を補うスポンサー・融資枠の確約書。"
        inp_req["data"]["evidence"]["questions"][-1]["label"] = "債権放棄と広島国税局重加算税"
        inp_req_p = tmp / "input_req.yaml"
        inp_req_p.write_text(yaml.safe_dump(inp_req, allow_unicode=True, sort_keys=False), encoding="utf-8")
        bad_req = copy.deepcopy(base_out)
        if bad_req["data"].get("gaps"):
            bad_req["data"]["gaps"][-1]["request"] = "FY27資金不足9〜14億円を補うスポンサー・融資枠の確約書。"
        # Paraphrased prefix ('9〜14億円' omitted) still catches mid-word tail 'を補うスポンサ。'
        bad_req["data"]["pages"][2]["caveats"] = ["必要資料：FY27資金不足を補うスポンサ。"]
        out_p.write_text(yaml.safe_dump(bad_req, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_req_p, out_p, expect_error="L1-20")

        # R8-P1-1: Truncated title ending in '（未確認事項）' ('債権放棄と広島（未確認事項）') MUST FAIL L1-20
        bad_ttl = copy.deepcopy(base_out)
        if bad_ttl["data"].get("gaps"):
            bad_ttl["data"]["gaps"][-1]["request"] = "FY27資金不足9〜14億円を補うスポンサー・融資枠の確約書。"
        bad_ttl["data"]["pages"][-1]["title"] = "債権放棄と広島（未確認事項）"
        out_p.write_text(yaml.safe_dump(bad_ttl, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_req_p, out_p, expect_error="L1-20")

        # R8-P1-2 & R9-P1-1: 疑問 slide message swapped to an in-deck neighbour sharing generic tokens ('億円','影響','57') OR short swapped message MUST FAIL L1-20, while self-match passes
        inp_swap = copy.deepcopy(inp_req)
        inp_swap["data"]["evidence"]["questions"][0]["label"] = "工場用地売却・30年定期借地権と耐震建替債務"
        inp_swap["data"]["evidence"]["questions"][0]["question"] = (
            "工場用地の定期借地返還条件・資産除去債務6.9億円と耐震不適合建屋の建替必要額（57億円超）は資金繰りへいくら影響するか。"
        )
        inp_swap["data"]["evidence"]["questions"][-1]["question"] = (
            "関連会社貸付の債権放棄および第57期税務調査の重加算税（24.7億円）は損益・資金繰りへいくら影響するか。"
        )
        inp_swap_p = tmp / "input_swap.yaml"
        inp_swap_p.write_text(yaml.safe_dump(inp_swap, allow_unicode=True, sort_keys=False), encoding="utf-8")

        # (a) Self-match passes L1-20
        ok_swap = copy.deepcopy(base_out)
        if ok_swap["data"].get("gaps"):
            ok_swap["data"]["gaps"][-1]["request"] = "FY27資金不足9〜14億円を補うスポンサー・融資枠の確約書。"
        ok_swap["data"]["pages"][-1]["message"] = inp_swap["data"]["evidence"]["questions"][-1]["question"]
        out_p.write_text(yaml.safe_dump(ok_swap, allow_unicode=True, sort_keys=False), encoding="utf-8")
        # Direct L1-20 check on self-match -> 0 FAIL
        import sys as _sys
        if str(SCRIPTS) not in _sys.path:
            _sys.path.insert(0, str(SCRIPTS))
        import pptx_lint as _pl
        assert [i for i in _pl.editorial_text_integrity_issues(ok_swap["data"]["pages"], evidence=inp_swap["data"]["evidence"]) if i.severity == "FAIL"] == []

        # (b) In-deck neighbour swap (sharing '億円','影響','57','資金繰り') MUST FAIL L1-20 via CLI
        bad_swap = copy.deepcopy(ok_swap)
        bad_swap["data"]["pages"][-1]["message"] = inp_swap["data"]["evidence"]["questions"][0]["question"]
        out_p.write_text(yaml.safe_dump(bad_swap, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_swap_p, out_p, expect_error="L1-20")

        # (c) Short swapped message (<3 tokens) MUST also FAIL L1-20 via CLI
        bad_short_swap = copy.deepcopy(ok_swap)
        bad_short_swap["data"]["pages"][-1]["message"] = "耐震建替額は？"
        out_p.write_text(yaml.safe_dump(bad_short_swap, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _run(SCRIPTS / "validate.py", inp_swap_p, out_p, expect_error="L1-20")

        # (d) R9-P2-1 & R9-P2-2: Decimal/comma boundary cuts MUST FAIL L1-20, while mid-sentence '…' MUST NOT false-positive as mid-number
        ev_num = {"facts": [{"id": "F1", "value": "資産除去債務687.4百万円、FY25末現預金2,232.8百万円を計上。"}], "questions": []}
        for bad_num_cut in ("資産除去債務687。", "FY25末現預金2,232.。", "現預金は2,23。"):
            iss_n = _pl.editorial_text_integrity_issues(
                [{"page": 3, "role": "事実", "title": "確認", "message": bad_num_cut}], evidence=ev_num
            )
            assert any(i.rule == "L1-20" and i.severity == "FAIL" for i in iss_n), f"Expected L1-20 FAIL for {bad_num_cut!r}"
        iss_mid = _pl.editorial_text_integrity_issues(
            [{"page": 3, "role": "事実", "title": "確認", "message": "FY26下期の…流出で現預金は低下。"}], evidence=ev_num
        )
        assert not any("数値の途中" in i.message for i in iss_mid), f"Unexpected mid-number false positive: {iss_mid}"

        # 2) R5-P1-2 & R6-P2-4: All Round 5/6 counter/SI/full-width/kanji/Daiji probes MUST FAIL L1-15
        for probe in (
            "全62,000局",
            "9999tの廃棄",
            "9999ｔ",
            "9999L",
            "9999ha",
            "9999例の症例",
            "9999種類の製品",
            "全国9999窓口",
            "9999大学と連携",
            "9999系統の路線",
            "9999行の台帳",
            "9999年間の実績",
            "9999k件",
            "ＫＰＩ９９９９件",
            "九千九百件",
            "壱万件",
        ):
            bad = copy.deepcopy(base_out)
            bad["data"]["pages"][2]["visual"]["table"]["rows"][0]["cells"][1] = probe
            out_p.write_text(yaml.safe_dump(bad, allow_unicode=True, sort_keys=False), encoding="utf-8")
            _run(SCRIPTS / "validate.py", inp_p, out_p, expect_error="L1-15")

        # 3) R5-P2-3: bg2 theme, alpha=0, paragraph defRPr white, #E8E8E8, and 1pt dots MUST NOT hide L1-19 FAIL
        ns_a = "http://schemas.openxmlformats.org/drawingml/2006/main"

        def _make_moat():
            prs = Presentation()
            prs.slide_width = Inches(13.333)
            prs.slide_height = Inches(7.5)
            prs.slides.add_slide(prs.slide_layouts[6])
            s = prs.slides.add_slide(prs.slide_layouts[6])
            s.shapes.add_shape(1, Inches(0.55), Inches(6.89), Inches(12.22), Inches(0.01))
            s.shapes.add_textbox(Inches(0.55), Inches(1.40), Inches(12.0), Inches(0.60)).text = "上段ブロック"
            s.shapes.add_textbox(Inches(0.55), Inches(4.80), Inches(12.0), Inches(0.80)).text = "下端ブロック"
            return prs, s

        # bg2 theme + #DDDDDD near-white
        prs_bg2, s = _make_moat()
        r = s.shapes.add_textbox(Inches(0.55), Inches(2.00), Inches(12.0), Inches(2.80)).text_frame.paragraphs[0].add_run()
        r.text = "見えない行\n" * 16
        r.font.color.theme_color = MSO_THEME_COLOR.BACKGROUND_2
        p_bg2 = tmp / "bg2.pptx"
        prs_bg2.save(p_bg2)
        _run(SCRIPTS / "pptx_lint.py", p_bg2, "--deck-type", "understanding", expect_error="L1-19")

        prs_ddd, s = _make_moat()
        r = s.shapes.add_textbox(Inches(0.55), Inches(2.00), Inches(12.0), Inches(2.80)).text_frame.paragraphs[0].add_run()
        r.text = "薄い灰色行\n" * 16
        r.font.color.rgb = RGBColor(0xDD, 0xDD, 0xDD)
        p_ddd = tmp / "ddd.pptx"
        prs_ddd.save(p_ddd)
        _run(SCRIPTS / "pptx_lint.py", p_ddd, "--deck-type", "understanding", expect_error="L1-19")

        # alpha=0 black
        prs_alp, s = _make_moat()
        r = s.shapes.add_textbox(Inches(0.55), Inches(2.00), Inches(12.0), Inches(2.80)).text_frame.paragraphs[0].add_run()
        r.text = "透明行\n" * 16
        r.font.color.rgb = RGBColor(0x00, 0x00, 0x00)
        sf = r._r.find(f"{{{ns_a}}}rPr/{{{ns_a}}}solidFill/{{{ns_a}}}srgbClr")
        etree.SubElement(sf, f"{{{ns_a}}}alpha").set("val", "0")
        p_alp = tmp / "alpha0.pptx"
        prs_alp.save(p_alp)
        _run(SCRIPTS / "pptx_lint.py", p_alp, "--deck-type", "understanding", expect_error="L1-19")

        # paragraph defRPr white + 1pt dots
        prs_1pt, s = _make_moat()
        para = s.shapes.add_textbox(Inches(0.55), Inches(2.00), Inches(12.0), Inches(2.80)).text_frame.paragraphs[0]
        para.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        para.add_run().text = "段落継承白\n" * 16
        r2 = s.shapes.add_textbox(Inches(0.55), Inches(2.00), Inches(12.0), Inches(2.80)).text_frame.paragraphs[0].add_run()
        r2.text = ".\n" * 180
        r2.font.color.rgb = RGBColor(0x22, 0x22, 0x22)
        r2.font.size = Pt(1)
        p_1pt = tmp / "pwhite_1pt.pptx"
        prs_1pt.save(p_1pt)
        _run(SCRIPTS / "pptx_lint.py", p_1pt, "--deck-type", "understanding", expect_error="L1-19")

        # 4) R5-P2-1: Trailing bottom void > 2.65in on prose-only body slide MUST FAIL L1-19
        prs_void = Presentation()
        prs_void.slide_width = Inches(13.333)
        prs_void.slide_height = Inches(7.5)
        prs_void.slides.add_slide(prs_void.slide_layouts[6])
        sv = prs_void.slides.add_slide(prs_void.slide_layouts[6])
        sv.shapes.add_shape(1, Inches(0.55), Inches(6.89), Inches(12.22), Inches(0.01))
        sv.shapes.add_textbox(Inches(0.55), Inches(1.40), Inches(12.0), Inches(0.60)).text = "1行だけの本文"
        p_void = tmp / "trailing_void.pptx"
        prs_void.save(p_void)
        _run(SCRIPTS / "pptx_lint.py", p_void, "--deck-type", "understanding", expect_error="L1-19")
