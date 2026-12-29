#!/usr/bin/env python3
"""
Generalized Fact & Question Deck Renderer.

CLI contract:
    python3 render_fact_deck.py --input /path/register.json --out /path/stem

Outputs:
    <stem>.pptx  Editable PowerPoint deck (navigation trees, fact/question slides, PL 4-slide pack)
    <stem>.pdf   LibreOffice-rendered PDF with internal LINK_GOTO jumps, external LINK_URI links, and bookmarks
    <stem>.md    Full-deck Markdown transcript for fast text review
    <stem>.json  Page map array: [{"page": int, "branch": str, "ids": list[str], "title": str}, ...]
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import _fact_deck_evidence as ev_mod  # noqa: E402
import _fact_deck_pl as pl_mod  # noqa: E402
import _fact_deck_primitives as prim  # noqa: E402


# ---------------------------------------------------------------------------
# Navigation Tree Geometry & Semantic Mappings
# ---------------------------------------------------------------------------
COVERAGE_SYMBOL: dict[str, tuple[str, str]] = {
    "確認済": ("●", prim.BLUE),
    "一部確認": ("◐", prim.AMBER),
    "未確認": ("○", prim.RED),
    "未調査": ("◇", prim.TEXT_MUTED),
    "矛盾あり": ("▲", prim.RED),
}
VALID_COVERAGES = set(COVERAGE_SYMBOL.keys())
VALID_STATUSES = {"事実", "未検証", "疑問"}

# 3-column orthogonal tree coordinates (16:9 canvas, 13.333" x 7.5")
X_TRUNK = 0.55
X1 = 0.78
W1 = 2.02
X1_R = X1 + W1  # 2.80
X_BUS1 = 3.12
X2 = 3.42
W2 = 3.22
X2_R = X2 + W2  # 6.64
X_BUS2 = 7.00
X3 = 7.34
W3 = prim.SLIDE_W - prim.MARGIN_X - X3  # 5.443333

NAV_ITEMS_PER_PAGE = 14
NAV_MAX_VISIBLE_ROWS = 16


# ---------------------------------------------------------------------------
# Input Normalization & Validation
# ---------------------------------------------------------------------------
def _as_str(val: Any) -> str:
    if val is None:
        return ""
    if not isinstance(val, str):
        raise ValueError(f"Expected string field, got {type(val).__name__}: {val!r}")
    return val.strip()


def _as_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if not isinstance(val, list):
        raise ValueError(f"Expected list of strings for questions, got {type(val).__name__}")
    out: list[str] = []
    for elem in val:
        s = _as_str(elem)
        if s:
            out.append(s)
    return out


def get_item_label(item: dict[str, Any]) -> str:
    """Return canonical item label shared across navigation TOC, breadcrumb, bookmark, and page map."""
    lbl = item.get("label", "").strip()
    if lbl:
        return lbl
    txt = item.get("text", "").strip()
    if txt:
        return txt[:36] + ("…" if len(txt) > 36 else "")
    return item["id"]


def load_and_validate_register(input_path: Path) -> dict[str, Any]:
    raw = json.loads(input_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Input JSON root must be an object.")

    title = _as_str(raw.get("title")) or "事実整理資料"
    as_of = _as_str(raw.get("as_of"))
    notice = _as_str(raw.get("notice"))

    raw_sections = raw.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        raise ValueError("Input JSON must contain a non-empty 'sections' array.")

    sections: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for s_idx, sec in enumerate(raw_sections):
        if not isinstance(sec, dict):
            raise ValueError(f"sections[{s_idx}] must be an object.")
        s_code = _as_str(sec.get("code"))
        s_title = _as_str(sec.get("title"))
        if not s_code:
            raise ValueError(f"sections[{s_idx}].code must be a non-empty string.")

        raw_branches = sec.get("branches")
        if not isinstance(raw_branches, list) or not raw_branches:
            raise ValueError(f"Section {s_code} must contain a non-empty 'branches' array.")

        branches: list[dict[str, Any]] = []
        for b_idx, br in enumerate(raw_branches):
            if not isinstance(br, dict):
                raise ValueError(f"sections[{s_idx}].branches[{b_idx}] must be an object.")
            b_code = _as_str(br.get("code"))
            b_title = _as_str(br.get("title"))
            cov = _as_str(br.get("coverage"))
            if not b_code:
                raise ValueError(f"sections[{s_idx}].branches[{b_idx}].code must be non-empty.")
            if cov not in VALID_COVERAGES:
                raise ValueError(
                    f"Branch {b_code} has invalid coverage {cov!r}; expected one of {sorted(VALID_COVERAGES)}."
                )

            raw_items = br.get("items")
            if not isinstance(raw_items, list) or not raw_items:
                raise ValueError(f"Branch {b_code} must contain at least 1 item.")

            items: list[dict[str, Any]] = []
            for i_idx, it in enumerate(raw_items):
                if not isinstance(it, dict):
                    raise ValueError(f"Branch {b_code} items[{i_idx}] must be an object.")
                iid = _as_str(it.get("id"))
                if not iid:
                    raise ValueError(f"Branch {b_code} items[{i_idx}].id must be non-empty.")
                if iid in seen_ids:
                    raise ValueError(f"Duplicate item id detected: {iid!r}")
                seen_ids.add(iid)

                status = _as_str(it.get("status"))
                if status not in VALID_STATUSES:
                    raise ValueError(
                        f"Item {iid} has invalid status {status!r}; expected one of {sorted(VALID_STATUSES)}."
                    )

                if it.get("restricted"):
                    raise ValueError(f"Item {iid} is restricted.")
                required = ["label", "text"]
                if status == "疑問":
                    required.extend(["purpose", "checked", "request"])
                for field in required:
                    if not _as_str(it.get(field)).strip():
                        raise ValueError(f"Item {iid}.{field} must be non-empty.")

                visual = it.get("visual")
                if visual is None:
                    visual = {}
                if not isinstance(visual, dict):
                    raise ValueError(f"Item {iid}.visual must be an object.")

                norm_item = {
                    "id": iid,
                    "label": _as_str(it.get("label")),
                    "status": status,
                    "text": _as_str(it.get("text")),
                    "source": _as_str(it.get("source")),
                    "locator": _as_str(it.get("locator")),
                    "url": _as_str(it.get("url")),
                    "as_of": _as_str(it.get("as_of")),
                    "note": _as_str(it.get("note")),
                    "purpose": _as_str(it.get("purpose")),
                    "checked": _as_str(it.get("checked")),
                    "request": _as_str(it.get("request")),
                    "questions": _as_str_list(it.get("questions")),
                    "number": ev_mod.parse_optional_number(it.get("number"), iid),
                    "unit": _as_str(it.get("unit")),
                    "calculation": _as_str(it.get("calculation")),
                    "visual": visual,
                }
                # Page IDs identify layout items. One item may have many input records.
                origin = {k: it[k] for k in ("record_ids", "question_id") if k in it}
                records = origin.get("record_ids", [])
                if (not isinstance(records, list) or not all(isinstance(k, str) and k.strip() for k in records)
                        or len(set(records)) != len(records)):
                    raise ValueError(f"{iid}: 参照する記録IDが不正")
                if "question_id" in origin and (status != "疑問" or not isinstance(origin["question_id"], str)
                                                or not origin["question_id"].strip()):
                    raise ValueError(f"{iid}: 問いIDが不正")
                evidence = it.get("evidence", [])
                if not isinstance(evidence, list) or any(not isinstance(e, dict) or e.get("restricted") for e in evidence):
                    raise ValueError(f"{iid}: 集約元の記録を確認")
                if len(records) > 1 and [e.get("id") for e in evidence] != records:
                    raise ValueError(f"{iid}: 集約元の記録と出典が不一致")
                norm_item["origin"] = origin
                norm_item["evidence"] = evidence
                norm_item["display_label"] = get_item_label(norm_item)

                vtype = str(visual.get("type") or "").strip().lower()
                if vtype in ("timeline","flow","pl","bar","line") and status!="事実":
                    raise ValueError(f"{iid}: 数値や経緯の比較には確認済みの事実が必要")
                if vtype=="pl" and visual.get("rounding_allowance") and not norm_item["note"]:
                    raise ValueError(f"{iid}: 端数差の注記が必要")
                if vtype in ("timeline", "flow"):
                    ev_mod._validate_steps_visual(norm_item, vtype)
                elif vtype and vtype not in ("pl", "bar", "line", "excerpt"):
                    raise ValueError(f"Unsupported visual type {vtype!r} on item {iid}")

                items.append(norm_item)

            cnt_fact = sum(1 for x in items if x["status"] == "事実")
            cnt_unv = sum(1 for x in items if x["status"] == "未検証")
            cnt_q = sum(1 for x in items if x["status"] == "疑問")
            branches.append(
                {
                    "code": b_code,
                    "title": b_title,
                    "coverage": cov,
                    "items": items,
                    "related": _as_str_list(br.get("related")),
                    "count_fact": cnt_fact,
                    "count_unverified": cnt_unv,
                    "count_question": cnt_q,
                }
            )
        sections.append({"code": s_code, "title": s_title, "branches": branches})

    return {"title": title, "as_of": as_of, "notice": notice, "sections": sections}


# ---------------------------------------------------------------------------
# Navigation Slide Helpers (3-Column Orthogonal Tree + Pagination)
# ---------------------------------------------------------------------------
def _compute_vertical_slots(n_rows: int) -> tuple[list[float], float, float, float, float]:
    """Return (y_centers, h_act, h_inact, act_pt, inact_pt) strictly inside y=[1.68..6.68]."""
    if n_rows <= 1:
        return [3.60], 0.44, 0.36, 10.6, 9.8
    if n_rows <= 5:
        y0, pitch, h_act, h_inact, act_pt, inact_pt = 2.22, 0.76, 0.42, 0.36, 10.5, 9.9
    elif n_rows == 6:
        y0, pitch, h_act, h_inact, act_pt, inact_pt = 2.08, 0.68, 0.42, 0.36, 10.5, 9.9
    elif n_rows == 7:
        y0, pitch, h_act, h_inact, act_pt, inact_pt = 2.00, 0.64, 0.40, 0.35, 10.4, 9.8
    elif n_rows == 8:
        y0, pitch, h_act, h_inact, act_pt, inact_pt = 1.94, 0.60, 0.40, 0.35, 10.3, 9.8
    elif n_rows == 9:
        y0, pitch, h_act, h_inact, act_pt, inact_pt = 1.90, 0.54, 0.38, 0.34, 10.2, 9.6
    elif n_rows <= 12:
        pitch = min(0.46, 4.68 / max(n_rows - 1, 1))
        y0, h_act, h_inact, act_pt, inact_pt = 1.84, 0.36, 0.32, 9.8, 9.3
    else:
        pitch = min(0.39, 4.72 / max(n_rows - 1, 1))
        y0 = 1.78
        h_act = min(0.34, pitch * 0.88)
        h_inact = min(0.30, pitch * 0.80)
        act_pt, inact_pt = 9.2, 8.7
    return [y0 + i * pitch for i in range(n_rows)], h_act, h_inact, act_pt, inact_pt


def _window_around_active(
    items: list[dict[str, Any]],
    active_idx: int,
    max_visible: int = NAV_MAX_VISIBLE_ROWS,
) -> tuple[list[dict[str, Any]], int, int, int]:
    """Slice list around active_idx when total exceeds max_visible; returns (visible, vis_active, above, below)."""
    total = len(items)
    if total <= max_visible:
        return items, active_idx, 0, 0
    half = max_visible // 2
    start = max(0, min(active_idx - half, total - max_visible))
    end = start + max_visible
    return items[start:end], active_idx - start, start, total - end


def _add_nav_jump_page_box(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    target_page: int,
    font_pt: float,
    color_hex: str,
    align,
    all_slides: list[Any],
    pdf_goto_records: list[dict[str, Any]],
    margin_lr: float = 0.0,
) -> None:
    tb = prim.add_textbox(
        slide,
        x,
        y,
        w,
        h,
        [{"runs": [(f"p.{target_page}", font_pt, True, color_hex)], "align": align}],
        margin_lr=margin_lr,
        word_wrap=False,
    )
    tb.name = "toc-jump"
    if all_slides and 1 <= target_page <= len(all_slides):
        prim.attach_slide_jump(tb, slide, all_slides[target_page - 1])
    pdf_goto_records.append({"target_page": target_page, "rect_in": (x, y, w, h)})


def _item_card_style(status: str) -> tuple[str, str, float, str, str, str]:
    """Return (fill, border, border_pt, tag_text, tag_color, page_color) by item status."""
    if status == "目次":
        return prim.BLUE_TINT, prim.BLUE, 1.0, "目次", prim.BLUE, prim.BLUE
    if status == "事実":
        return prim.BLUE_TINT, prim.BLUE_BORDER_SOFT, 0.75, "事実", prim.BLUE, prim.BLUE
    if status == "疑問":
        return prim.AMBER_TINT, prim.AMBER, 1.0, "疑問", prim.AMBER, prim.AMBER
    return prim.AMBER_TINT, prim.AMBER_BORDER_SOFT, 0.80, "未検証", prim.AMBER, prim.AMBER


def _footer_ref_cap(n_own: int) -> int:
    """Capacity of compact 2-column footer-strip cross-references on a TOC slide."""
    return 6 if 1 <= n_own <= 4 else 4


def _draw_compact_entry(
    slide,
    it: dict[str, Any],
    pg: int,
    xl: float,
    wl: float,
    xp: float,
    wp: float,
    ry: float,
    rh: float,
    mlr: float,
    base_pt: float,
    jump_pt: float,
    all_slides: list[Any],
    pdf_goto_records: list[dict[str, Any]],
) -> None:
    st = it["status"]
    if st == "目次":
        mark, mark_col, pg_col = "▶ ", prim.BLUE, prim.BLUE
    elif st == "疑問":
        mark, mark_col, pg_col = "□ ", prim.AMBER, prim.AMBER
    else:
        mark = "■ "
        mark_col = prim.BLUE if st == "事実" else prim.AMBER
        pg_col = prim.BLUE if st == "事実" else prim.AMBER

    raw_lbl = it["display_label"]
    avail_w = wl - mlr - 0.18
    fit_sz = prim.fit_pt(raw_lbl, avail_w, base_pt, bold=(st == "目次"), min_pt=7.2)
    if prim.measure_text_in(raw_lbl, fit_sz, bold=(st == "目次")) <= avail_w:
        prim.add_textbox(
            slide, xl, ry, wl, rh,
            [{"runs": [(mark, 7.6, True, mark_col), (raw_lbl, fit_sz, st == "目次", prim.NAVY if st == "目次" else prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT}],
            margin_lr=mlr, word_wrap=False,
        )
    else:
        w_pt, w_ls = ev_mod.fit_font_to_box(
            mark + raw_lbl,
            wl,
            rh - 0.02,
            max_pt=min(base_pt, 8.2),
            min_pt=6.6,
            hard_min_pt=5.8,
            bold=(st == "目次"),
            line_spacing=1.08,
            margin_lr=mlr,
            pad_tb=0.02,
        )
        prim.add_textbox(
            slide, xl, ry, wl, rh,
            [{"runs": [(mark, min(w_pt, 7.4), True, mark_col), (raw_lbl, w_pt, st == "目次", prim.NAVY if st == "目次" else prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT, "line_spacing": w_ls}],
            margin_lr=mlr, word_wrap=True,
        )
    _add_nav_jump_page_box(
        slide, xp, ry, wp, rh, pg, jump_pt, pg_col, PP_ALIGN.RIGHT, all_slides, pdf_goto_records, margin_lr=0.08
    )


def _draw_ref_footer_strip(
    slide,
    y_ref: float,
    ref_items: list[tuple[dict[str, Any], int]],
    ref_row_h: float,
    all_slides: list[Any],
    pdf_goto_records: list[dict[str, Any]],
) -> float:
    ref_rows = (len(ref_items) + 1) // 2
    ref_strip_h = 0.12 + ref_rows * ref_row_h
    prim.add_node_box(
        slide, X3, y_ref, W3, ref_strip_h,
        fill_hex="#F4F7FB", line_hex=prim.BORDER_LIGHT, line_pt=0.65,
        rounded=True, corner_adj=0.08, paragraphs=None,
    )
    w_c1_lbl, w_c1_pg, gap_mid, w_c2_lbl = 2.04, 0.64, 0.08, 2.02
    w_c2_pg = W3 - w_c1_lbl - w_c1_pg - gap_mid - w_c2_lbl
    x_c1_lbl = X3
    x_c1_pg = x_c1_lbl + w_c1_lbl
    x_c2_lbl = x_c1_pg + w_c1_pg + gap_mid
    x_c2_pg = x_c2_lbl + w_c2_lbl
    for r_i, (it, pg) in enumerate(ref_items):
        if len(ref_items) == 1:
            ry = y_ref + 0.06
            _draw_compact_entry(slide, it, pg, X3, W3 - 0.72, X3 + W3 - 0.72, 0.72, ry, ref_row_h, 0.14, 8.2, 8.8, all_slides, pdf_goto_records)
        else:
            rr = r_i // 2
            cc = r_i % 2
            ry = y_ref + 0.06 + rr * ref_row_h
            if cc == 0:
                xl, wl, xp, wp, mlr = x_c1_lbl, w_c1_lbl, x_c1_pg, w_c1_pg, 0.14
            else:
                xl, wl, xp, wp, mlr = x_c2_lbl, w_c2_lbl, x_c2_pg, w_c2_pg, 0.08
            _draw_compact_entry(slide, it, pg, xl, wl, xp, wp, ry, ref_row_h, mlr, 8.0, 8.6, all_slides, pdf_goto_records)
    return ref_strip_h


def _render_nav_right_1col(
    slide,
    branch: dict[str, Any],
    chunk_item_pages: list[tuple[dict[str, Any], int]],
    y_active_b: float,
    chunk_idx: int,
    chunk_total: int,
    all_slides: list[Any],
    pdf_goto_records: list[dict[str, Any]],
) -> list[float]:
    own_items = [(it, pg) for it, pg in chunk_item_pages if not it.get("cross_reference")]
    ref_items = [(it, pg) for it, pg in chunk_item_pages if it.get("cross_reference")]
    use_ref_strip = bool(own_items and ref_items)
    card_items = own_items if use_ref_strip else chunk_item_pages
    n = len(card_items)
    w_tag = 0.84
    w_pg = 0.78
    w_lbl = W3 - w_tag - w_pg

    y_ph = 1.66
    own_count = len(own_items)
    ref_count = len(ref_items)
    if branch.get("is_container") and branch.get("span_start") and branch.get("span_end"):
        span_pages = branch["span_end"] - branch["span_start"] + 1
        hdr_lbl = f"収録項目　{own_count}項目・計{span_pages}頁" + (f"＋参照{ref_count}件" if ref_count else "")
    elif use_ref_strip:
        hdr_lbl = f"収録項目　{own_count}頁＋参照{ref_count}件"
    else:
        hdr_lbl = "収録項目"
    prim.add_textbox(slide, X3, y_ph, w_tag, 0.22, [{"runs": [("区分", 8.6, False, prim.TEXT_FAINT)], "align": PP_ALIGN.LEFT}], margin_lr=0.14)
    prim.add_textbox(slide, X3 + w_tag, y_ph, w_lbl, 0.22, [{"runs": [(hdr_lbl, prim.fit_pt(hdr_lbl, w_lbl - 0.12, 8.6, False, 7.6), False, prim.TEXT_FAINT)], "align": PP_ALIGN.LEFT}], margin_lr=0.06, word_wrap=False)
    prim.add_textbox(slide, X3 + w_tag + w_lbl, y_ph, w_pg, 0.22, [{"runs": [("頁", 8.6, False, prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}], margin_lr=0.14)
    prim.add_line(slide, X3, 1.92, X3 + W3, 1.92, color_hex=prim.BORDER_LIGHT, width_pt=0.65, cap="flat")

    ref_row_h = 0.28
    ref_strip_h = (0.12 + ((len(ref_items) + 1) // 2) * ref_row_h) if use_ref_strip else 0.0
    avail_bottom = (6.36 - ref_strip_h - 0.14) if use_ref_strip else 6.36

    if n <= 4:
        h_leaf, pitch, lbl_pt, pg_pt = 0.50, 0.66, 10.4, 10.8
    elif n == 5:
        h_leaf, pitch, lbl_pt, pg_pt = 0.46, 0.60, 10.0, 10.6
    elif n == 6:
        h_leaf, pitch, lbl_pt, pg_pt = 0.44, 0.55, 9.8, 10.4
    else:
        h_leaf, pitch, lbl_pt, pg_pt = 0.42, 0.51, 9.6, 10.2

    # Expand cards gently if any item label wraps onto multiple lines so text never clips.
    needs_wrap = any(
        prim.measure_text_in(it["display_label"], 8.2, bold=(it["status"] in ("事実", "目次"))) > (w_lbl - 0.14)
        for it, _ in card_items
    )
    if needs_wrap:
        max_pitch = (avail_bottom - 2.04) / max(n, 1)
        pitch = min(max(pitch, 0.58), max_pitch)
        h_leaf = min(max(h_leaf, pitch - 0.08), 0.72)

    # Ensure cards strictly stay above avail_bottom when a footer-strip 参照 box is present.
    if n > 0:
        max_span_pitch = (avail_bottom - 2.02) / max(n, 1)
        if pitch > max_span_pitch:
            pitch = max(0.36, max_span_pitch)
            h_leaf = min(h_leaf, max(0.32, pitch - 0.06))

    y_def = 2.24 if (n <= 5 and not needs_wrap and not use_ref_strip) else (2.02 + h_leaf / 2.0)
    max_y0 = avail_bottom - h_leaf / 2.0 - (n - 1) * pitch
    if (2.02 + h_leaf / 2.0) <= y_active_b <= max_y0:
        y0 = y_active_b
    else:
        y0 = min(y_def, max_y0) if max_y0 >= (2.02 + h_leaf / 2.0) else (2.02 + h_leaf / 2.0)
    y3_centers = [y0 + i * pitch for i in range(n)]

    for idx, (it, pg) in enumerate(card_items):
        cy = y3_centers[idx]
        fill_c, line_c, line_pt, tag_txt, tag_col, pg_col = _item_card_style(it["status"])
        is_fact = it["status"] in ("事実", "目次")

        prim.add_node_box(
            slide, X3, cy - h_leaf / 2.0, W3, h_leaf,
            fill_hex=fill_c, line_hex=line_c, line_pt=line_pt,
            rounded=True, corner_adj=0.07, paragraphs=None,
        )
        prim.add_textbox(
            slide, X3, cy - h_leaf / 2.0, w_tag, h_leaf,
            [{"runs": [(tag_txt, prim.fit_pt(tag_txt, w_tag - 0.14, 8.6, True, 7.4), True, tag_col)], "align": PP_ALIGN.LEFT}],
            margin_lr=0.12, word_wrap=False,
        )
        raw_lbl = it["display_label"]
        fit_sz = prim.fit_pt(raw_lbl, w_lbl - 0.14, lbl_pt, bold=is_fact, min_pt=8.2)
        if prim.measure_text_in(raw_lbl, fit_sz, bold=is_fact) <= (w_lbl - 0.14):
            prim.add_textbox(
                slide, X3 + w_tag, cy - h_leaf / 2.0, w_lbl, h_leaf,
                [{"runs": [(raw_lbl, fit_sz, is_fact, prim.NAVY)], "align": PP_ALIGN.LEFT}],
                margin_lr=0.06, word_wrap=False,
            )
        else:
            w_pt, w_ls = ev_mod.fit_font_to_box(
                raw_lbl,
                w_lbl,
                h_leaf - 0.04,
                max_pt=min(lbl_pt, 9.2),
                min_pt=7.2,
                hard_min_pt=6.2,
                bold=is_fact,
                line_spacing=1.12,
                margin_lr=0.06,
                pad_tb=0.04,
            )
            prim.add_textbox(
                slide, X3 + w_tag, cy - h_leaf / 2.0, w_lbl, h_leaf,
                [{"runs": [(raw_lbl, w_pt, is_fact, prim.NAVY)], "align": PP_ALIGN.LEFT, "line_spacing": w_ls}],
                margin_lr=0.06, word_wrap=True,
            )
        _add_nav_jump_page_box(
            slide, X3 + w_tag + w_lbl, cy - h_leaf / 2.0, w_pg, h_leaf,
            pg, pg_pt, pg_col, PP_ALIGN.RIGHT, all_slides, pdf_goto_records, margin_lr=0.12,
        )

    y_after = y3_centers[-1] + h_leaf / 2.0
    if use_ref_strip:
        y_ref = y_after + 0.14
        _draw_ref_footer_strip(slide, y_ref, ref_items, ref_row_h, all_slides, pdf_goto_records)
        y_after = y_ref + ref_strip_h

    cap = _build_nav_caption(branch, chunk_item_pages, chunk_idx, chunk_total)
    cap_y = min(y_after + (0.10 if use_ref_strip else 0.22), 6.46)
    prim.add_textbox(
        slide, X3, cap_y, W3, 0.28,
        [{"runs": [(cap, prim.fit_pt(cap, W3, 8.6, False, 7.6), False, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )
    return y3_centers


def _render_nav_right_2col(
    slide,
    branch: dict[str, Any],
    chunk_item_pages: list[tuple[dict[str, Any], int]],
    chunk_idx: int,
    chunk_total: int,
    all_slides: list[Any],
    pdf_goto_records: list[dict[str, Any]],
) -> list[float]:
    """Compact 2-column card layout for 8..14 own items + optional footer-strip cross-references."""
    own_items = [(it, pg) for it, pg in chunk_item_pages if not it.get("cross_reference")]
    ref_items = [(it, pg) for it, pg in chunk_item_pages if it.get("cross_reference")]
    use_ref_strip = bool(own_items and ref_items)
    grid_items = own_items if use_ref_strip else chunk_item_pages

    n_grid = len(grid_items)
    n_rows = (n_grid + 1) // 2
    hdr_h = 0.28
    pad_tb = 0.08 if use_ref_strip else 0.10
    ref_rows = (len(ref_items) + 1) // 2 if use_ref_strip else 0
    ref_row_h = 0.28
    ref_strip_h = (0.12 + ref_rows * ref_row_h) if use_ref_strip else 0.0
    avail_card_h = 6.36 - 1.70 - (ref_strip_h + 0.10 if use_ref_strip else 0.0) - 0.38
    row_h = min(0.54 if not use_ref_strip else 0.48, (avail_card_h - hdr_h - 2 * pad_tb) / max(n_rows, 1))
    item_pt = 9.0 if n_rows <= 6 else 8.4
    pg_pt = 9.6 if n_rows <= 6 else 9.0

    has_fact = any(it["status"] in ("事実", "目次") for it, _ in grid_items)
    y_top = 1.70
    card_h = pad_tb + hdr_h + n_rows * row_h + pad_tb
    y3_centers = [y_top + card_h / 2.0]

    fill_c = prim.BLUE_TINT if has_fact else prim.AMBER_TINT
    line_c = prim.BLUE_BORDER_SOFT if has_fact else prim.AMBER_BORDER_SOFT
    hdr_col = prim.BLUE if has_fact else prim.AMBER

    prim.add_node_box(
        slide, X3, y_top, W3, card_h,
        fill_hex=fill_c, line_hex=line_c, line_pt=0.75,
        rounded=True, corner_adj=0.04, paragraphs=None,
    )

    page_suffix = f"（{chunk_idx}/{chunk_total}）" if chunk_total > 1 else ""
    n_own = len(own_items)
    n_ref = len(ref_items)
    if branch.get("is_container") and branch.get("span_start") and branch.get("span_end"):
        span_pages = branch["span_end"] - branch["span_start"] + 1
        count_lbl = f"{n_own}項目・計{span_pages}頁" + (f"＋参照{n_ref}件" if n_ref > 0 else "")
    elif n_ref > 0 and n_own > 0:
        count_lbl = f"{n_own}頁＋参照{n_ref}件"
    elif n_ref > 0:
        count_lbl = f"参照{n_ref}件"
    else:
        count_lbl = f"{n_own}頁"
    blk_title = f"収録項目一覧{page_suffix}　{count_lbl}"
    y_hdr = y_top + pad_tb
    prim.add_textbox(
        slide, X3, y_hdr, 3.80, hdr_h,
        [{"runs": [(blk_title, prim.fit_pt(blk_title, 3.55, 9.2, True, 7.6), True, hdr_col)], "align": PP_ALIGN.LEFT}],
        margin_lr=0.14, word_wrap=False,
    )
    range_s = _nav_range(chunk_item_pages, branch)
    prim.add_textbox(
        slide, X3 + 3.70, y_hdr, W3 - 3.70, hdr_h,
        [{"runs": [(range_s, 8.8, True, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
        margin_lr=0.14, word_wrap=False,
    )

    w_c1_lbl, w_c1_pg, gap_mid, w_c2_lbl = 2.04, 0.64, 0.08, 2.02
    w_c2_pg = W3 - w_c1_lbl - w_c1_pg - gap_mid - w_c2_lbl
    x_c1_lbl = X3
    x_c1_pg = x_c1_lbl + w_c1_lbl
    x_c2_lbl = x_c1_pg + w_c1_pg + gap_mid
    x_c2_pg = x_c2_lbl + w_c2_lbl

    def _draw_2col_entry(it, pg, xl, wl, xp, wp, ry, rh, mlr, base_pt, jump_pt):
        st = it["status"]
        if st == "目次":
            mark = "▶ "
            mark_col = prim.BLUE
            pg_col = prim.BLUE
        elif st == "疑問":
            mark = "□ "
            mark_col = prim.AMBER
            pg_col = prim.AMBER
        else:
            mark = "■ "
            mark_col = prim.BLUE if st == "事実" else prim.AMBER
            pg_col = prim.BLUE if st == "事実" else prim.AMBER

        raw_lbl = it["display_label"]
        avail_w = wl - mlr - 0.18
        fit_sz = prim.fit_pt(raw_lbl, avail_w, base_pt, bold=(st == "目次"), min_pt=7.2)
        if prim.measure_text_in(raw_lbl, fit_sz, bold=(st == "目次")) <= avail_w:
            prim.add_textbox(
                slide, xl, ry, wl, rh,
                [{"runs": [(mark, 7.6, True, mark_col), (raw_lbl, fit_sz, st == "目次", prim.NAVY if st == "目次" else prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT}],
                margin_lr=mlr, word_wrap=False,
            )
        else:
            w_pt, w_ls = ev_mod.fit_font_to_box(
                mark + raw_lbl,
                wl,
                rh - 0.02,
                max_pt=min(base_pt, 8.2),
                min_pt=6.6,
                hard_min_pt=5.8,
                bold=(st == "目次"),
                line_spacing=1.08,
                margin_lr=mlr,
                pad_tb=0.02,
            )
            prim.add_textbox(
                slide, xl, ry, wl, rh,
                [{"runs": [(mark, min(w_pt, 7.4), True, mark_col), (raw_lbl, w_pt, st == "目次", prim.NAVY if st == "目次" else prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT, "line_spacing": w_ls}],
                margin_lr=mlr, word_wrap=True,
            )
        _add_nav_jump_page_box(
            slide, xp, ry, wp, rh, pg, jump_pt, pg_col, PP_ALIGN.RIGHT, all_slides, pdf_goto_records, margin_lr=0.08
        )

    y_rows_start = y_hdr + hdr_h
    for idx, (it, pg) in enumerate(grid_items):
        r_idx = idx // 2
        c_idx = idx % 2
        ry = y_rows_start + r_idx * row_h
        if c_idx == 0:
            xl, wl, xp, wp, mlr = x_c1_lbl, w_c1_lbl, x_c1_pg, w_c1_pg, 0.14
        else:
            xl, wl, xp, wp, mlr = x_c2_lbl, w_c2_lbl, x_c2_pg, w_c2_pg, 0.08
        _draw_2col_entry(it, pg, xl, wl, xp, wp, ry, row_h, mlr, item_pt, pg_pt)

    y_after = y_top + card_h
    if use_ref_strip:
        y_ref = y_after + 0.08
        prim.add_node_box(
            slide, X3, y_ref, W3, ref_strip_h,
            fill_hex="#F4F7FB", line_hex=prim.BORDER_LIGHT, line_pt=0.65,
            rounded=True, corner_adj=0.08, paragraphs=None,
        )
        for r_i, (it, pg) in enumerate(ref_items):
            if len(ref_items) == 1:
                ry = y_ref + 0.06
                _draw_2col_entry(it, pg, X3, W3 - 0.72, X3 + W3 - 0.72, 0.72, ry, ref_row_h, 0.14, 8.2, 8.8)
            else:
                rr = r_i // 2
                cc = r_i % 2
                ry = y_ref + 0.06 + rr * ref_row_h
                if cc == 0:
                    xl, wl, xp, wp, mlr = x_c1_lbl, w_c1_lbl, x_c1_pg, w_c1_pg, 0.14
                else:
                    xl, wl, xp, wp, mlr = x_c2_lbl, w_c2_lbl, x_c2_pg, w_c2_pg, 0.08
                _draw_2col_entry(it, pg, xl, wl, xp, wp, ry, ref_row_h, mlr, 8.0, 8.6)
        y_after = y_ref + ref_strip_h

    cap = _build_nav_caption(branch, chunk_item_pages, chunk_idx, chunk_total)
    prim.add_textbox(
        slide, X3, min(y_after + 0.10, 6.48), W3, 0.26,
        [{"runs": [(cap, prim.fit_pt(cap, W3, 8.6, False, 7.6), False, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )
    return y3_centers


def _nav_range(entries, br=None):
    own = [(item, pg) for item, pg in entries if not item.get("cross_reference")]
    if not own:
        if br and br.get("span_start") and br.get("span_end"):
            lo, hi = br["span_start"], br["span_end"]
            return f"p.{lo}" if lo == hi else f"p.{lo}〜{hi}"
        return "関連ページ"
    lo = min(pg for _, pg in own)
    hi = max(item.get("span_end") or pg for item, pg in own)
    if br and br.get("is_container") and br.get("span_end") and hi < br["span_end"]:
        child_ids = br.get("child_ids", [])
        if not child_ids or len(own) >= len(child_ids):
            hi = br["span_end"]
    return f"p.{lo}" if lo == hi else f"p.{lo}〜{hi}"


def _focus_branches(
    branches: list[dict[str, Any]],
    active_br: dict[str, Any],
    max_unfolded: int = 12,
) -> list[tuple[dict[str, Any], int]]:
    """Return [(branch, collapsed_leaf_count), ...].

    When a top-level section exceeds max_unfolded branches and contains hierarchy,
    collapse inactive L2 sibling containers into 1 compact summary row and expand
    only the active L2 container's ancestor path so parents never scroll off-screen.
    """
    has_hierarchy = any(b.get("depth", 0) > 0 for b in branches)
    if len(branches) <= max_unfolded or not has_hierarchy:
        return [(b, 0) for b in branches]

    by_id = {b.get("id", b["code"]): b for b in branches}
    children_of: dict[str, list[str]] = collections.defaultdict(list)
    for b in branches:
        pid = b.get("parent_id")
        if pid is not None and pid in by_id:
            children_of[pid].append(b.get("id", b["code"]))

    def leaf_desc_count(bid: str) -> int:
        kids = children_of.get(bid, [])
        if not kids:
            return 1
        return sum(leaf_desc_count(k) for k in kids)

    active_id = active_br.get("id", active_br["code"])
    anc_ids: set[str] = set()
    cur = active_id
    active_root = active_id
    while cur is not None and cur in by_id:
        anc_ids.add(cur)
        active_root = cur
        cur = by_id[cur].get("parent_id")

    focused: list[tuple[dict[str, Any], int]] = []
    for b in branches:
        bid = b.get("id", b["code"])
        depth = b.get("depth", 0)
        if depth == 0:
            if bid == active_root:
                focused.append((b, 0))
            else:
                focused.append((b, leaf_desc_count(bid) if children_of.get(bid) else 0))
        elif b.get("parent_id") in anc_ids:
            focused.append((b, 0))
    return focused


def _build_nav_caption(
    branch: dict[str, Any],
    chunk_item_pages: list[tuple[dict[str, Any], int]],
    chunk_idx: int,
    chunk_total: int,
) -> str:
    if any(item.get("cross_reference") for item, _ in chunk_item_pages):
        return "「参照」は別の分類にある本文へのリンクです。収録件数には含めません。"
    parts: list[str] = []
    c_f = branch["count_fact"]
    c_u = branch["count_unverified"]
    c_q = branch["count_question"]
    if c_f:
        parts.append(f"事実{c_f}頁")
    if c_u:
        parts.append(f"未検証{c_u}頁")
    if c_q:
        parts.append(f"疑問{c_q}頁")
    summary = "・".join(parts) or (f"子分類{len(chunk_item_pages)}件" if branch.get("is_container") else "")
    if chunk_total > 1:
        return f"この分類の収録内容　{summary}（案内 {chunk_idx}/{chunk_total}）"
    return f"この分類の収録内容　{summary}"


def build_navigation_slide(
    slide,
    doc_meta: dict[str, Any],
    sections: list[dict[str, Any]],
    sec: dict[str, Any],
    br: dict[str, Any],
    chunk_item_pages: list[tuple[dict[str, Any], int]],
    chunk_idx: int,
    chunk_total: int,
    nav_idx: int,
    nav_total: int,
    page_num: int,
    total_pages: int,
    total_branches: int,
    all_slides: list[Any],
) -> list[dict[str, Any]]:
    bg = slide.background
    bg.fill.solid()
    bg.fill.fore_color.rgb = prim.rgb(prim.WHITE)

    s_code, s_title = sec["code"], sec["title"]
    b_code, b_title = br["code"], br["title"]
    cov = br["coverage"]
    cov_sym, cov_col = COVERAGE_SYMBOL[cov]

    range_lbl = _nav_range(chunk_item_pages, br)
    split_tag = f"（{chunk_idx}/{chunk_total}）" if chunk_total > 1 else ""

    # 1. Header Row 1 (width-truncated to prevent collision with right-aligned 案内 XX/YY)
    hdr_suffix = "　分類と現在地"
    hdr_title_max_w = max(1.0, 8.06 - prim.measure_text_in(hdr_suffix, 9.2, bold=False))
    hdr_title = prim.truncate_to_width(doc_meta["title"], hdr_title_max_w, 9.2, bold=True)
    prim.add_textbox(
        slide, prim.MARGIN_X, 0.16, 8.20, 0.22,
        [{"runs": [
            (hdr_title, 9.2, True, prim.TEXT_MUTED),
            (hdr_suffix, 9.2, False, prim.TEXT_FAINT),
        ], "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )
    prim.add_textbox(
        slide, 8.80, 0.16, prim.SLIDE_W - prim.MARGIN_X - 8.80, 0.22,
        [{"runs": [(f"案内 {nav_idx:02d}/{nav_total:02d}", 8.8, True, prim.NAVY)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )

    # 2. Header Row 2 (Full Ancestor Breadcrumb + Coverage Pill)
    crumb_w = prim.CONTENT_W - 1.50
    sec_by_id = {b.get("id", b["code"]): b for b in sec["branches"]}
    anc_chain: list[dict[str, Any]] = []
    cur_anc = br.get("id", b_code)
    while cur_anc is not None and cur_anc in sec_by_id:
        anc_chain.append(sec_by_id[cur_anc])
        cur_anc = sec_by_id[cur_anc].get("parent_id")
    anc_chain.reverse()
    if not anc_chain:
        anc_chain = [br]

    def _build_crumb_parts(chain: list[dict[str, Any]], leaf_title: str) -> list[tuple[str, str]]:
        parts: list[tuple[str, str]] = [(f"{s_code} {s_title}", prim.BLUE)]
        for anc in chain[:-1]:
            parts.append((f"{anc['code']} {anc['title']}", prim.BLUE))
        parts.append((f"{b_code} {leaf_title}{split_tag}", prim.BLUE))
        parts.append((range_lbl, prim.NAVY))
        return parts

    crumb_parts = _build_crumb_parts(anc_chain, b_title)
    crumb_full = "  →  ".join(lbl for lbl, _ in crumb_parts)
    if len(anc_chain) >= 3 and prim.measure_text_in(crumb_full, 11.2, bold=True) > crumb_w:
        crumb_parts = [
            (f"{s_code} {s_title}", prim.BLUE),
            ("…", prim.TEXT_FAINT),
            (f"{anc_chain[-2]['code']} {anc_chain[-2]['title']}", prim.BLUE),
            (f"{b_code} {b_title}{split_tag}", prim.BLUE),
            (range_lbl, prim.NAVY),
        ]
        crumb_full = "  →  ".join(lbl for lbl, _ in crumb_parts)

    title_pt = prim.fit_pt(crumb_full, crumb_w, 16.8, bold=True, min_pt=10.2)
    if prim.measure_text_in(crumb_full, title_pt, bold=True) > crumb_w:
        other_w = prim.measure_text_in(
            "  →  ".join(lbl for lbl, _ in crumb_parts[:-2] + [crumb_parts[-1]]) + f"  →  {b_code} {split_tag}",
            title_pt,
            bold=True,
        )
        disp_leaf = prim.truncate_to_width(b_title, max(1.2, crumb_w - other_w), title_pt, bold=True)
        crumb_parts[-2] = (f"{b_code} {disp_leaf}{split_tag}", prim.BLUE)

    arrow_pt = round(title_pt * 0.80, 1)
    hdr_runs: list[tuple[str, float, bool, str]] = []
    for p_idx, (lbl, col) in enumerate(crumb_parts):
        if p_idx > 0:
            hdr_runs.append(("  →  ", arrow_pt, False, prim.TEXT_FAINT))
        hdr_runs.append((lbl, title_pt, True, col))

    prim.add_textbox(
        slide, prim.MARGIN_X, 0.42, crumb_w, 0.46,
        [{"runs": hdr_runs, "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )
    prim.add_node_box(
        slide, prim.SLIDE_W - prim.MARGIN_X - 1.38, 0.48, 1.38, 0.34,
        fill_hex=cov_col, line_hex=None, rounded=True, corner_adj=0.18, margin_lr=0.04,
        paragraphs=[{"runs": [(f"{cov_sym} {cov}", 9.4, True, prim.WHITE)], "align": PP_ALIGN.CENTER}],
    )
    prim.add_line(slide, prim.MARGIN_X, 0.96, prim.SLIDE_W - prim.MARGIN_X, 0.96, color_hex=prim.BORDER, width_pt=0.85, cap="flat")

    # 3. Coverage & Status Legend Strip
    has_conflict = any(
        b.get("coverage") == "矛盾あり"
        for s in sections
        for b in s.get("branches", [])
    )
    has_toc_child = any(it.get("status") == "目次" for it, _ in chunk_item_pages)
    l_pt = 7.8 if (has_conflict and has_toc_child) else 8.2
    legend_runs: list[tuple[str, float, bool, str]] = [
        ("枝の確認状況：", l_pt, True, prim.TEXT_MUTED),
        ("● ", l_pt + 0.4, True, prim.BLUE), ("確認済　", l_pt, False, prim.TEXT_MAIN),
        ("◐ ", l_pt + 0.4, True, prim.AMBER), ("一部確認　", l_pt, False, prim.TEXT_MAIN),
        ("○ ", l_pt + 0.4, True, prim.RED), ("未確認", l_pt, False, prim.TEXT_MAIN),
        ("　◇ 未調査", l_pt, True, prim.TEXT_MUTED),
    ]
    if has_conflict:
        legend_runs.extend([("　▲ ", l_pt + 0.4, True, prim.RED), ("矛盾あり", l_pt, False, prim.TEXT_MAIN)])
    legend_runs.append(("　　収録区分：", l_pt, True, prim.TEXT_MUTED))
    if has_toc_child:
        legend_runs.extend([("▶ ", l_pt, True, prim.BLUE), ("目次　", l_pt, False, prim.TEXT_MAIN)])
    legend_runs.extend([
        ("■ ", l_pt, True, prim.BLUE), ("事実　", l_pt, False, prim.TEXT_MAIN),
        ("■ ", l_pt, True, prim.AMBER), ("未検証　", l_pt, False, prim.TEXT_MAIN),
        ("□ ", l_pt, True, prim.AMBER), ("疑問（未検証）", l_pt, False, prim.TEXT_MAIN),
    ])
    prim.add_textbox(
        slide, prim.MARGIN_X, 1.00, prim.CONTENT_W, 0.22,
        [{"runs": legend_runs, "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )

    # 4. Tier Headers (count leaf branches to avoid double-counting containers + leaves)
    y_th, h_th, y_th_rule = 1.30, 0.24, 1.56
    leaf_total = sum(
        len([b for b in s["branches"] if not b.get("is_container")]) or len(s["branches"])
        for s in sections
    )
    prim.add_textbox(slide, X1, y_th, 0.65, h_th, [{"runs": [("分野", 9.2, True, prim.NAVY)], "align": PP_ALIGN.LEFT}], word_wrap=False)
    prim.add_textbox(
        slide, X1 + 0.65, y_th, W1 - 0.65, h_th,
        [{"runs": [(f"全{len(sections)}分野・{leaf_total}枝", 8.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )
    prim.add_line(slide, X1, y_th_rule, X1_R, y_th_rule, color_hex=prim.BORDER_LIGHT, width_pt=0.75, cap="flat")

    branches = sec["branches"]
    sec_leaf_count = len([b for b in branches if not b.get("is_container")]) or len(branches)
    sec_hdr_lbl = prim.truncate_to_width(f"{s_title}の分類", W2 - 0.86, 9.2, bold=True)
    prim.add_textbox(slide, X2, y_th, W2 - 0.82, h_th, [{"runs": [(sec_hdr_lbl, 9.2, True, prim.NAVY)], "align": PP_ALIGN.LEFT}], word_wrap=False)
    prim.add_textbox(slide, X2 + W2 - 0.82, y_th, 0.82, h_th, [{"runs": [(f"{sec_leaf_count}枝", 8.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}], margin_lr=0.08, word_wrap=False)
    prim.add_line(slide, X2, y_th_rule, X2_R, y_th_rule, color_hex=prim.BORDER_LIGHT, width_pt=0.75, cap="flat")

    c_f, c_u, c_q = br["count_fact"], br["count_unverified"], br["count_question"]
    prim.add_textbox(slide, X3, y_th, 2.04, h_th, [{"runs": [(f"{b_code} 収録項目{split_tag}", 9.2, True, prim.NAVY)], "align": PP_ALIGN.LEFT}], word_wrap=False)
    cnt_runs: list[tuple[str, float, bool, str]] = [
        (f"事実 {c_f}", 8.6, True, prim.BLUE if c_f > 0 else prim.TEXT_FAINT),
        ("  ", 8.0, False, prim.TEXT_FAINT),
    ]
    if c_u > 0 and c_q > 0:
        cnt_runs.extend([
            (f"未検証 {c_u}", 8.6, True, prim.AMBER),
            ("  ", 8.0, False, prim.TEXT_FAINT),
            (f"疑問 {c_q}", 8.6, True, prim.AMBER),
        ])
    elif c_q > 0:
        cnt_runs.append((f"未検証(疑問) {c_q}", 8.6, True, prim.AMBER))
    elif c_u > 0:
        cnt_runs.append((f"未検証 {c_u}", 8.6, True, prim.AMBER))
    else:
        cnt_runs.append(("未検証 0", 8.6, False, prim.TEXT_FAINT))
    cnt_runs.extend([("　", 8.0, False, prim.TEXT_FAINT), (range_lbl, 8.8, True, prim.NAVY)])
    prim.add_textbox(
        slide, X3 + 2.04, y_th, W3 - 2.04, h_th,
        [{"runs": cnt_runs, "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )
    prim.add_line(
        slide, X3, y_th_rule, X3 + W3, y_th_rule,
        color_hex=prim.BLUE if (c_f > 0 or br.get("is_container")) else prim.AMBER,
        width_pt=1.2, cap="flat",
    )

    # 5. Tier 1 & Tier 2 Focus-Expanded Accordion + Windowing + Vertical Positions
    active_s_idx_full = next(i for i, a in enumerate(sections) if a["code"] == s_code)
    vis_sections, active_s_idx, s_above, s_below = _window_around_active(sections, active_s_idx_full)
    y1_centers, h1_act, h1_inact, l1_act_pt, l1_inact_pt = _compute_vertical_slots(len(vis_sections))
    y_active_f = y1_centers[active_s_idx]

    focused_pairs = _focus_branches(branches, br)
    focused_branches = [b for b, _ in focused_pairs]
    collapsed_counts = {b["code"]: cnt for b, cnt in focused_pairs}
    active_b_idx_full = next(i for i, b in enumerate(focused_branches) if b["code"] == b_code)
    vis_branches, active_b_idx, b_above, b_below = _window_around_active(focused_branches, active_b_idx_full)
    y2_centers, h2_act, h2_inact, l2_act_pt, l2_inact_pt = _compute_vertical_slots(len(vis_branches))
    y_active_b = y2_centers[active_b_idx]

    # 6. Orthogonal Tree Connectors (Muted first, Active Blue on top)
    if len(y1_centers) > 1:
        prim.add_line(slide, X_TRUNK, y1_centers[0], X_TRUNK, y1_centers[-1], color_hex=prim.LINE_MUTED, width_pt=0.9)
    for idx, cy in enumerate(y1_centers):
        prim.add_line(slide, X_TRUNK, cy, X1 if idx == active_s_idx else (X1 - 0.04), cy, color_hex=prim.LINE_MUTED, width_pt=0.9)

    if len(y2_centers) > 1:
        prim.add_line(slide, X_BUS1, y2_centers[0], X_BUS1, y2_centers[-1], color_hex=prim.LINE_MUTED, width_pt=0.9)
    for idx, cy in enumerate(y2_centers):
        if idx != active_b_idx:
            prim.add_line(slide, X_BUS1, cy, X2 - 0.04, cy, color_hex=prim.LINE_MUTED, width_pt=0.9)

    prim.add_line(slide, X1_R, y_active_f, X_BUS1, y_active_f, color_hex=prim.BLUE, width_pt=2.25)
    if abs(y_active_b - y_active_f) > 0.001:
        prim.add_line(slide, X_BUS1, y_active_b, X_BUS1, y_active_f, color_hex=prim.BLUE, width_pt=2.25)
    prim.add_line(slide, X_BUS1, y_active_b, X2, y_active_b, color_hex=prim.BLUE, width_pt=2.25)

    # 7. Level 1 Nodes (Sections — aggregate status strictly over leaf branches)
    for idx, a in enumerate(vis_sections):
        cy = y1_centers[idx]
        acode, atitle = a["code"], a["title"]
        leaf_bs = [b for b in a["branches"] if not b.get("is_container")]
        cov_source = leaf_bs or a["branches"]
        cov_cnt = collections.Counter(b["coverage"] for b in cov_source)
        counts = [(sym + str(cov_cnt[key]), color) for key, (sym, color)
                  in COVERAGE_SYMBOL.items() if cov_cnt[key]]
        summary = " ".join(label for label, _ in counts)
        size = prim.fit_pt(summary, 0.64, 7.4, bold=True, min_pt=6.0)
        if prim.measure_text_in(summary, size, bold=True) > 0.64:
            # The selected branch still shows its exact status in the middle column.
            counts = [(str(len(cov_source)) + "分類", prim.TEXT_MUTED)]
            summary = counts[0][0]

        if idx == active_s_idx:
            prim.add_node_box(
                slide, X1, cy - h1_act / 2.0, W1, h1_act,
                fill_hex=prim.BLUE, line_hex=None, rounded=True, corner_adj=0.07, paragraphs=None,
            )
            t_pt = prim.fit_pt(f"{acode} {atitle}", W1 - 0.80, l1_act_pt, bold=True, min_pt=8.2)
            disp_t = prim.truncate_to_width(atitle, W1 - 0.80 - prim.measure_text_in(f"{acode} ", max(t_pt - 0.6, 8.0), bold=True), t_pt, bold=True)
            prim.add_textbox(
                slide, X1, cy - h1_act / 2.0, W1 - 0.72, h1_act,
                [{"runs": [(f"{acode} ", max(t_pt - 0.6, 8.0), True, prim.BLUE_CODE_ON_DARK), (disp_t, t_pt, True, prim.WHITE)], "align": PP_ALIGN.LEFT}],
                margin_lr=0.10, word_wrap=False,
            )
            prim.add_textbox(
                slide, X1 + W1 - 0.76, cy - h1_act / 2.0, 0.76, h1_act,
                [{"runs": [(summary, size, True, prim.BLUE_CODE_ON_DARK)], "align": PP_ALIGN.RIGHT}],
                margin_lr=0.08, word_wrap=False,
            )
        else:
            t_pt = prim.fit_pt(f"{acode} {atitle}", W1 - 0.82, l1_inact_pt, bold=False, min_pt=7.8)
            disp_t = prim.truncate_to_width(atitle, W1 - 0.82 - prim.measure_text_in(f"{acode} ", max(t_pt - 0.4, 7.6)), t_pt)
            prim.add_textbox(
                slide, X1, cy - h1_inact / 2.0, W1 - 0.72, h1_inact,
                [{"runs": [(f"{acode} ", max(t_pt - 0.4, 7.6), False, prim.TEXT_FAINT), (disp_t, t_pt, False, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT}],
                margin_lr=0.10, word_wrap=False,
            )
            s_runs: list[tuple[str, float, bool, str]] = []
            for label, color in counts:
                if s_runs:
                    s_runs.append((" ", size, False, prim.TEXT_FAINT))
                s_runs.append((label, size, True, color))
            prim.add_textbox(
                slide, X1 + W1 - 0.76, cy - h1_inact / 2.0, 0.76, h1_inact,
                [{"runs": s_runs, "align": PP_ALIGN.RIGHT}],
                margin_lr=0.06, word_wrap=False,
            )

    if s_above > 0:
        prim.add_textbox(slide, X1, 1.56, W1, 0.16, [{"runs": [(f"↑ 他{s_above}分野", 7.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.CENTER}], word_wrap=False)
    if s_below > 0:
        prim.add_textbox(slide, X1, 6.64, W1, 0.16, [{"runs": [(f"↓ 他{s_below}分野", 7.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.CENTER}], word_wrap=False)

    # 8. Level 2 Nodes (Branches in Current Section — Focus-Expanded Accordion)
    inact_pts = []
    for idx, b in enumerate(vis_branches):
        if idx == active_b_idx:
            continue
        bcode, btitle, bcov = b["code"], b["title"], b["coverage"]
        bsym, _ = COVERAGE_SYMBOL[bcov]
        depth = b.get("depth", 0)
        indent = ("  " * depth + "└ ") if depth > 0 else ""
        is_cont = bool(b.get("is_container"))
        coll_cnt = collapsed_counts.get(bcode, 0)
        code_prefix = f"{indent}{bcode} "
        disp_suffix = f"（{coll_cnt}枝）" if coll_cnt > 0 else ""
        inact_pts.append(
            prim.fit_pt(f"{bsym} {code_prefix}{btitle}{disp_suffix}", W2 - 0.20, l2_inact_pt, bold=is_cont, min_pt=8.0)
        )
    shared_l2_inact_pt = min(inact_pts) if inact_pts else l2_inact_pt
    for idx, b in enumerate(vis_branches):
        cy = y2_centers[idx]
        bcode, btitle, bcov = b["code"], b["title"], b["coverage"]
        bsym, bcol = COVERAGE_SYMBOL[bcov]
        depth = b.get("depth", 0)
        indent = ("  " * depth + "└ ") if depth > 0 else ""
        is_cont = bool(b.get("is_container"))
        coll_cnt = collapsed_counts.get(bcode, 0)
        code_prefix = f"{indent}{bcode} "
        if idx == active_b_idx:
            prim.add_node_box(
                slide, X2, cy - h2_act / 2.0, W2, h2_act,
                fill_hex=prim.BLUE, line_hex=None, rounded=True, corner_adj=0.07, paragraphs=None,
            )
            t_pt = prim.fit_pt(f"{code_prefix}{btitle}", W2 - 0.64, l2_act_pt, bold=True, min_pt=8.0)
            avail_t = max(0.4, W2 - 0.64 - prim.measure_text_in(code_prefix, max(t_pt - 0.4, 7.6), bold=True))
            disp_t = prim.truncate_to_width(btitle, avail_t, t_pt, bold=True)
            prim.add_textbox(
                slide, X2, cy - h2_act / 2.0, W2 - 0.56, h2_act,
                [{"runs": [(code_prefix, max(t_pt - 0.4, 7.6), True, prim.BLUE_CODE_ON_DARK), (disp_t, t_pt, True, prim.WHITE)], "align": PP_ALIGN.LEFT}],
                margin_lr=0.07, word_wrap=False,
            )
            cov_short = "一部" if bcov == "一部確認" else "矛盾" if bcov == "矛盾あり" else bcov
            prim.add_textbox(
                slide, X2 + W2 - 0.60, cy - h2_act / 2.0, 0.60, h2_act,
                [{"runs": [(f"{bsym}{cov_short}", 7.4, True, prim.BLUE_CODE_ON_DARK)], "align": PP_ALIGN.RIGHT}],
                margin_lr=0.05, word_wrap=False,
            )
        else:
            disp_suffix = f"（{coll_cnt}枝）" if coll_cnt > 0 else ""
            t_pt = shared_l2_inact_pt
            prefix_w = prim.measure_text_in(f"{bsym} {code_prefix}", max(t_pt - 0.4, 7.4))
            suffix_w = prim.measure_text_in(disp_suffix, max(t_pt - 0.6, 7.2)) if disp_suffix else 0.0
            disp_t = prim.truncate_to_width(btitle, max(0.4, W2 - 0.22 - prefix_w - suffix_w), t_pt, bold=is_cont)
            title_col = prim.NAVY if is_cont else (prim.TEXT_MAIN if bcov in ("未確認", "矛盾あり") else prim.TEXT_MUTED)
            inact_runs: list[tuple[str, float, bool, str]] = [
                (f"{bsym} ", max(t_pt - 0.3, 7.4), True, bcol),
                (code_prefix, max(t_pt - 0.5, 7.4), False, prim.TEXT_FAINT),
                (disp_t, t_pt, is_cont, title_col),
            ]
            if disp_suffix:
                inact_runs.append((disp_suffix, max(t_pt - 0.6, 7.2), False, prim.TEXT_FAINT))
            prim.add_textbox(
                slide, X2, cy - h2_inact / 2.0, W2, h2_inact,
                [{"runs": inact_runs, "align": PP_ALIGN.LEFT}],
                margin_lr=0.08, word_wrap=False,
            )

    if b_above > 0:
        prim.add_textbox(slide, X2, 1.56, W2, 0.16, [{"runs": [(f"↑ 他{b_above}枝", 7.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.CENTER}], word_wrap=False)
    if b_below > 0:
        prim.add_textbox(slide, X2, 6.64, W2, 0.16, [{"runs": [(f"↓ 他{b_below}枝", 7.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.CENTER}], word_wrap=False)

    # 9. Level 3 Content (Recorded Items + Internal Slide Jumps & PDF LINK_GOTO)
    pdf_goto_records: list[dict[str, Any]] = []
    if len(chunk_item_pages) <= 7:
        y3_centers = _render_nav_right_1col(
            slide, br, chunk_item_pages, y_active_b, chunk_idx, chunk_total, all_slides, pdf_goto_records
        )
    else:
        y3_centers = _render_nav_right_2col(
            slide, br, chunk_item_pages, chunk_idx, chunk_total, all_slides, pdf_goto_records
        )

    # 10. Orthogonal Bus Level 2 -> Level 3
    y_bus_min = min(y_active_b, min(y3_centers))
    y_bus_max = max(y_active_b, max(y3_centers))
    aligned_idx = next((i for i, cy in enumerate(y3_centers) if abs(cy - y_active_b) < 0.002), None)
    bus_col = prim.BLUE if (c_f > 0 or br.get("is_container")) else prim.AMBER

    if aligned_idx is not None:
        prim.add_line(slide, X2_R, y_active_b, X3, y_active_b, color_hex=bus_col, width_pt=2.0)
    else:
        prim.add_line(slide, X2_R, y_active_b, X_BUS2, y_active_b, color_hex=bus_col, width_pt=2.0)
    if y_bus_max - y_bus_min > 0.001:
        prim.add_line(slide, X_BUS2, y_bus_min, X_BUS2, y_bus_max, color_hex=bus_col, width_pt=2.0)
    for idx, cy in enumerate(y3_centers):
        if idx != aligned_idx:
            prim.add_line(slide, X_BUS2, cy, X3, cy, color_hex=bus_col, width_pt=2.0)

    # 11. Footer (width-truncated to prevent collision with right-aligned 案内 & page number)
    prim.add_line(slide, prim.MARGIN_X, 6.84, prim.SLIDE_W - prim.MARGIN_X, 6.84, color_hex=prim.BORDER_LIGHT, width_pt=0.65, cap="flat")
    footer_left_raw = f"{doc_meta['notice']}　{doc_meta['title']}" if doc_meta["notice"] else doc_meta["title"]
    footer_left = prim.truncate_to_width(footer_left_raw, 7.45, 8.2, bold=False)
    prim.add_textbox(
        slide, prim.MARGIN_X, 6.92, 7.60, 0.28,
        [{"runs": [(footer_left, 8.2, False, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )
    prim.add_textbox(
        slide, 8.35, 6.92, 2.80, 0.28,
        [{"runs": [(f"案内 {nav_idx:02d}/{nav_total:02d}（{b_code}）", 8.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )
    prim.add_textbox(
        slide, prim.SLIDE_W - prim.MARGIN_X - 1.50, 6.92, 1.50, 0.28,
        [{"runs": [(f"{page_num} / {total_pages}", 9.0, True, prim.NAVY)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )
    return pdf_goto_records


# ---------------------------------------------------------------------------
# Content Slide Chrome (Breadcrumb + Top-Right 事実/未検証 Only + Ref Bar + Footer)
# ---------------------------------------------------------------------------
def add_content_chrome(
    slide,
    doc_meta: dict[str, Any],
    sec: dict[str, Any],
    br: dict[str, Any],
    item: dict[str, Any],
    item_idx: int,
    branch_item_total: int,
    page_num: int,
    total_pages: int,
    pdf_uri_records: list[dict[str, Any]],
) -> float:
    bg = slide.background
    bg.fill.solid()
    bg.fill.fore_color.rgb = prim.rgb(prim.WHITE)

    status = item["status"]
    is_fact = (status == "事実")
    is_q = (status == "疑問")

    # 1. Header Row 1: Top-left Breadcrumb matching TOC + Top-right 事実/未検証 pill ONLY
    badge_w = 1.04
    badge_x = prim.SLIDE_W - prim.MARGIN_X - badge_w
    crumb_w = badge_x - prim.X_LEFT - 0.20

    part_sec = f"{br['code']} {sec['title']}"
    part_br = f"{br['title']}（{item_idx}/{branch_item_total}）"
    part_lbl = item["display_label"]
    crumb_full = f"{part_sec} › {part_br}› {part_lbl}"
    crumb_pt = prim.fit_pt(crumb_full, crumb_w, 9.6, bold=True, min_pt=8.0)

    if prim.measure_text_in(crumb_full, crumb_pt, bold=True) <= crumb_w - 0.04:
        crumb_h = 0.28
        prim.add_textbox(
            slide, prim.X_LEFT, 0.14, crumb_w, crumb_h,
            [{"runs": [
                (part_sec, crumb_pt, True, prim.NAVY),
                (" › ", crumb_pt, False, prim.TEXT_FAINT),
                (part_br, crumb_pt, True, prim.NAVY),
                ("› ", crumb_pt, False, prim.TEXT_FAINT),
                (part_lbl, crumb_pt, True, prim.BLUE if is_fact else prim.AMBER),
            ], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=False,
        )
    else:
        # Wrap long breadcrumb cleanly inside the top header band (y <= 0.45") without truncating item.label.
        c_pt, c_ls = ev_mod.fit_font_to_box(
            crumb_full, crumb_w, 0.34, max_pt=8.2, min_pt=6.8, hard_min_pt=5.8, bold=True, line_spacing=1.06, pad_tb=0.02
        )
        crumb_h = 0.36
        prim.add_textbox(
            slide, prim.X_LEFT, 0.08, crumb_w, crumb_h,
            [{"runs": [
                (part_sec, c_pt, True, prim.NAVY),
                (" › ", c_pt, False, prim.TEXT_FAINT),
                (part_br, c_pt, True, prim.NAVY),
                ("› ", c_pt, False, prim.TEXT_FAINT),
                (part_lbl, c_pt, True, prim.BLUE if is_fact else prim.AMBER),
            ], "align": PP_ALIGN.LEFT, "line_spacing": c_ls}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=True,
        )

    row1_bottom = 0.45

    badge_fill = prim.BLUE if is_fact else prim.AMBER_BADGE
    badge_text = "事実" if is_fact else "未検証"
    prim.add_node_box(
        slide, badge_x, 0.13, badge_w, 0.30,
        fill_hex=badge_fill, line_hex=None, rounded=True, corner_adj=0.18, margin_lr=0.04,
        paragraphs=[{"runs": [(badge_text, 10.5, True, prim.WHITE)], "align": PP_ALIGN.CENTER}],
    )

    body_owns_hl = ev_mod.body_owns_headline(item)
    body_has_ev = ev_mod.body_renders_evidence(item)
    mode = ev_mod.classify_body_mode(item)

    # 2. Main Headline & Compact Contextual Strip (Zero Duplication of Body/Footer Content)
    if body_owns_hl:
        # Statement slide: item.text is the body hero; no redundant headline or repeated metadata row.
        rule_y = row1_bottom + 0.06
    else:
        headline = item["text"] or item["display_label"]
        hl_y = 0.47
        max_w_pt = prim.CONTENT_W * 72.0 - 8.0
        if prim.measure_text_pt(headline, 14.5, bold=True) <= max_w_pt:
            hl_pt, hl_ls, hl_h = 14.5, 1.14, 0.38
        elif ev_mod.estimate_lines_safe(headline, prim.CONTENT_W, 13.0, bold=True) <= 2:
            hl_pt, hl_ls, hl_h = 13.0, 1.15, 0.54
        else:
            hl_pt, hl_ls = ev_mod.fit_font_to_box(
                headline, prim.CONTENT_W, 0.88, max_pt=12.0, min_pt=9.0, hard_min_pt=6.8, bold=True, line_spacing=1.12, pad_tb=0.06
            )
            hl_h = min(max(ev_mod.calc_text_height(headline, prim.CONTENT_W, hl_pt, bold=True, line_spacing=hl_ls, pad_tb=0.06), 0.56), 0.90)

        prim.add_textbox(
            slide, prim.X_LEFT, hl_y, prim.CONTENT_W, hl_h,
            [{"runs": [(headline, hl_pt, True, prim.NAVY)], "align": PP_ALIGN.LEFT, "line_spacing": hl_ls}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
        )
        cur_y = hl_y + hl_h + 0.03

        if is_q:
            meta_parts: list[tuple[str, bool, str]] = [
                ("区分：", True, prim.AMBER),
                ("未解決の疑問", False, prim.TEXT_MAIN),
                ("　確認状況：", True, prim.NAVY),
                (br["coverage"], False, prim.TEXT_MAIN),
            ]
            if item["as_of"]:
                meta_parts.extend([("　対象時点：", True, prim.NAVY), (item["as_of"], False, prim.TEXT_MAIN)])
            m_full = "".join(t for t, _, _ in meta_parts)
            m_pt = prim.fit_pt(m_full, prim.CONTENT_W, 8.6, bold=True, min_pt=7.4)
            prim.add_textbox(
                slide, prim.X_LEFT, cur_y, prim.CONTENT_W, 0.24,
                [{"runs": [(t, m_pt, b, c) for (t, b, c) in meta_parts], "align": PP_ALIGN.LEFT}],
                vertical_anchor=MSO_ANCHOR.MIDDLE,
                word_wrap=False,
            )
            cur_y += 0.26
        elif not body_has_ev:
            # Full-width visual (PL / timeline / flow / full-width bar or line):
            # Show as_of and note here ONCE; source/locator/URL live ONCE in the bottom reference bar.
            if item["as_of"]:
                prim.add_textbox(
                    slide, prim.X_LEFT, cur_y, prim.CONTENT_W, 0.22,
                    [{"runs": [("対象時点：", 8.6, True, prim.NAVY), (item["as_of"], 8.6, False, prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT}],
                    vertical_anchor=MSO_ANCHOR.MIDDLE,
                    word_wrap=False,
                )
                cur_y += 0.24
            note_txt = item["note"]
            if note_txt and note_txt != item["locator"]:
                n_full = f"注記：{note_txt}"
                n_pt, n_ls = ev_mod.fit_font_to_box(
                    n_full, prim.CONTENT_W, 0.62, max_pt=8.4, min_pt=7.4, hard_min_pt=6.6, line_spacing=1.10, pad_tb=0.04
                )
                n_h = min(max(ev_mod.calc_text_height(n_full, prim.CONTENT_W, n_pt, line_spacing=n_ls, pad_tb=0.04), 0.22), 0.66)
                prim.add_textbox(
                    slide, prim.X_LEFT, cur_y, prim.CONTENT_W, n_h,
                    [{"runs": [("注記：", n_pt, True, prim.AMBER), (note_txt, n_pt, False, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT, "line_spacing": n_ls}],
                    vertical_anchor=MSO_ANCHOR.MIDDLE,
                )
                cur_y += n_h + 0.04
        elif mode == "excerpt" and not ev_mod.excerpt_uses_side_panel(item) and item["as_of"]:
            prim.add_textbox(
                slide, prim.X_LEFT, cur_y, prim.CONTENT_W, 0.22,
                [{"runs": [("対象時点：", 8.6, True, prim.NAVY), (item["as_of"], 8.6, False, prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT}],
                vertical_anchor=MSO_ANCHOR.MIDDLE,
                word_wrap=False,
            )
            cur_y += 0.24

        rule_y = cur_y + 0.02

    prim.add_hline(slide, prim.X_LEFT, rule_y, prim.CONTENT_W, color_hex=prim.BORDER, thickness_pt=0.9)
    body_top = rule_y + 0.12

    # 4. Bottom Reference Bar (Clickable Source URL + Top-level as_of, Zero Repetition)
    prim.add_hline(slide, prim.X_LEFT, 6.46, prim.CONTENT_W, color_hex=prim.BORDER, thickness_pt=0.75)
    url = item["url"]
    ref_w = prim.CONTENT_W - 2.05

    if url.startswith(("http://", "https://")):
        if body_has_ev:
            prefix = "原典リンク："
        else:
            src_str = item["source"]
            loc_str = item["locator"]
            if src_str and loc_str:
                prefix = f"出典：{src_str}　{loc_str}　"
            elif src_str:
                prefix = f"出典：{src_str}　"
            elif loc_str:
                prefix = f"出典：{loc_str}　"
            else:
                prefix = "原典リンク："

        if prim.measure_text_in(prefix + url, 8.0) <= ref_w - 0.08:
            url_disp = url
            r_pt = 8.0
            wrap_ref = False
        else:
            url_disp = prim.format_short_url_label(url, max_len=48)
            r_pt = prim.fit_pt(prefix + url_disp, ref_w, 8.0, bold=False, min_pt=6.8)
            wrap_ref = prim.measure_text_in(prefix + url_disp, r_pt) > ref_w - 0.04

        ref_y = 6.48 if wrap_ref else 6.50
        ref_h = 0.32 if wrap_ref else 0.28
        prim.add_linked_textbox(
            slide, prim.X_LEFT, ref_y, ref_w, ref_h,
            [
                (prefix, r_pt, False, prim.TEXT_MUTED, None),
                (url_disp, r_pt, True, prim.BLUE, url),
            ],
            word_wrap=wrap_ref,
        )
        if wrap_ref:
            pdf_uri_records.append({"url": url, "rect_in": (prim.X_LEFT, ref_y, ref_w, ref_h)})
        else:
            pre_w = min(prim.measure_text_in(prefix, r_pt), ref_w - 0.80)
            url_w = min(prim.measure_text_in(url_disp, r_pt, bold=True) + 0.12, ref_w - pre_w)
            pdf_uri_records.append({"url": url, "rect_in": (prim.X_LEFT + pre_w, ref_y, max(url_w, 0.80), ref_h)})
    elif not is_q and not body_has_ev:
        src_line = "　".join(p for p in (item["source"], item["locator"]) if p) or "未記録"
        r_pt = prim.fit_pt("出典：" + src_line, ref_w, 8.2, bold=False, min_pt=6.8)
        wrap_ref = prim.measure_text_in("出典：" + src_line, r_pt) > ref_w - 0.04
        prim.add_linked_textbox(
            slide, prim.X_LEFT, 6.48 if wrap_ref else 6.50, ref_w, 0.32 if wrap_ref else 0.28,
            [("出典：", r_pt, True, prim.TEXT_MUTED, None), (src_line, r_pt, False, prim.TEXT_MUTED, None)],
            word_wrap=wrap_ref,
        )

    if doc_meta["as_of"]:
        prim.add_textbox(
            slide, prim.SLIDE_W - prim.MARGIN_X - 2.00, 6.50, 2.00, 0.28,
            [{"runs": [(f"基準日：{doc_meta['as_of']}", 8.2, False, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=False,
        )

    # 5. Footer (width-truncated to prevent collision with right-aligned item ID & page number)
    prim.add_hline(slide, prim.X_LEFT, 6.82, prim.CONTENT_W, color_hex=prim.BORDER_LIGHT, thickness_pt=0.6)
    footer_left_raw = f"{doc_meta['notice']}　{doc_meta['title']}" if doc_meta["notice"] else doc_meta["title"]
    footer_left = prim.truncate_to_width(footer_left_raw, 7.45, 8.4, bold=True)
    prim.add_textbox(
        slide, prim.X_LEFT, 6.90, 7.60, 0.30,
        [{"runs": [(footer_left, 8.4, True, prim.NAVY)], "align": PP_ALIGN.LEFT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        word_wrap=False,
    )
    prim.add_textbox(
        slide, 8.35, 6.90, 2.80, 0.30,
        [{"runs": [(item["id"], 8.4, False, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        word_wrap=False,
    )
    prim.add_textbox(
        slide, prim.SLIDE_W - prim.MARGIN_X - 1.50, 6.90, 1.50, 0.30,
        [{"runs": [(f"{page_num} / {total_pages}", 9.0, True, prim.NAVY)], "align": PP_ALIGN.RIGHT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        word_wrap=False,
    )
    return body_top


# ---------------------------------------------------------------------------
# Content Slide Body Dispatch (Delegates Editorial Layouts to _fact_deck_evidence)
# ---------------------------------------------------------------------------
def render_question_body(
    slide,
    br: dict[str, Any],
    item: dict[str, Any],
    body_top: float,
) -> list[str]:
    return ev_mod.render_question_body(slide, br, item, body_top)


def render_fact_body(
    slide,
    item: dict[str, Any],
    body_top: float,
    pdf_uri_records: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    body_h = ev_mod.BODY_BOTTOM - body_top
    visual = item.get("visual") or {}
    vtype = str(visual.get("type") or "").strip().lower()

    if not vtype:
        if item.get("number") is not None:
            return ev_mod.render_numeric_body(slide, item, body_top)
        return ev_mod.render_statement_body(slide, item, body_top)

    if vtype == "pl":
        return pl_mod.render_pl_visual(slide, visual, body_top)

    if vtype == "timeline":
        return ev_mod.render_timeline_body(slide, item, body_top)

    if vtype == "flow":
        return ev_mod.render_flow_body(slide, item, body_top)

    if vtype in ("bar", "line"):
        labels = [str(x) for x in visual.get("labels", [])]
        values = [float(x) for x in visual.get("values", [])]
        unit = str(visual.get("unit") or "")
        chart_title = str(visual.get("title") or item["display_label"])
        if vtype=="bar" and "total" in visual:
            return pl_mod.render_composition(slide,visual,body_top,body_h,chart_title)
        if ev_mod.chart_uses_side_panel(item):
            left_w = 8.05
            right_x = prim.X_LEFT + left_w + 0.36
            right_w = prim.SLIDE_W - prim.MARGIN_X - right_x
            if vtype == "bar":
                md_lines = pl_mod.render_bar_chart(slide, prim.X_LEFT, body_top, left_w, body_h, chart_title, labels, values, unit)
            else:
                md_lines = pl_mod.render_line_chart(slide, prim.X_LEFT, body_top, left_w, body_h, chart_title, labels, values, unit)
            ev_mod.render_context_side_panel(slide, right_x, body_top, right_w, body_h, item)
        else:
            if vtype == "bar":
                md_lines = pl_mod.render_bar_chart(slide, prim.X_LEFT, body_top, prim.CONTENT_W, body_h, chart_title, labels, values, unit)
            else:
                md_lines = pl_mod.render_line_chart(slide, prim.X_LEFT, body_top, prim.CONTENT_W, body_h, chart_title, labels, values, unit)
        return vtype, md_lines

    if vtype == "excerpt":
        return ev_mod.render_excerpt_body(slide, item, body_top, pdf_uri_records)

    raise ValueError(f"Unsupported visual type {vtype!r} on item {item['id']}")


# ---------------------------------------------------------------------------
# Deck Planning & Full Build Pipeline
# ---------------------------------------------------------------------------
def _plan_slides(
    sections: list[dict[str, Any]],
    *,
    start_page: int = 1,
) -> tuple[list[dict[str, Any]], int, int]:
    """
    Pre-plan exact physical page numbers for all navigation (with pagination) and content slides,
    including Container Branch child links (direct body links for suppressed-TOC leaves, TOC links
    otherwise), recursive span_start/span_end ranges, and optional cross-branch `related` references.
    Returns (branch_plans, total_nav_slides, total_pages).
    """
    all_br_by_id: dict[str, dict[str, Any]] = {
        br.get("id", br["code"]): br for sec in sections for br in sec["branches"]
    }

    # Pass 1: assign exact physical page numbers for every branch's nav and own items.
    by_key: dict[str, tuple[int, str, dict[str, Any]]] = {}
    first_nav_by_branch: dict[str, int] = {}
    nav_pages_by_branch: dict[str, list[int]] = {}
    item_pages_by_branch: dict[str, list[tuple[dict[str, Any], int]]] = {}
    branch_by_id: dict[str, dict[str, Any]] = {}
    branch_meta: list[tuple[dict[str, Any], dict[str, Any], list[int], list[tuple[dict[str, Any], int]]]] = []
    cur_page = start_page
    total_nav = 0

    for sec in sections:
        for br in sec["branches"]:
            items = br["items"]
            related = br.get("related", [])
            child_ids = br.get("child_ids", [])
            if len(set(related)) != len(related):
                raise ValueError("関連参照の重複")
            bid = br.get("id", br["code"])
            branch_by_id[bid] = br

            if br.get("suppress_toc") and items and not related:
                nav_pages: list[int] = []
            else:
                is_container = (not items) and bool(child_ids)
                if is_container:
                    n_own_entries = sum(
                        len(all_br_by_id[cid]["items"])
                        if cid in all_br_by_id and all_br_by_id[cid].get("suppress_toc") and all_br_by_id[cid]["items"] and not all_br_by_id[cid].get("related")
                        else 1
                        for cid in child_ids
                    )
                else:
                    n_own_entries = len(items)
                # Up to 6 cross-reference links fit in the footer strip when the last own chunk has <=4 entries, else 4.
                if n_own_entries > 0:
                    n_own_chunks = max(1, (n_own_entries + NAV_ITEMS_PER_PAGE - 1) // NAV_ITEMS_PER_PAGE)
                    n_own_last = n_own_entries - (n_own_chunks - 1) * NAV_ITEMS_PER_PAGE
                    ref_cap = _footer_ref_cap(n_own_last)
                    extra_refs = max(0, len(related) - ref_cap)
                    n_ref_chunks = (extra_refs + NAV_ITEMS_PER_PAGE - 1) // NAV_ITEMS_PER_PAGE
                    n_chunks = n_own_chunks + n_ref_chunks
                else:
                    n_chunks = max(1, (len(related) + NAV_ITEMS_PER_PAGE - 1) // NAV_ITEMS_PER_PAGE)
                nav_pages = [cur_page + c for c in range(n_chunks)]
                cur_page += n_chunks
                total_nav += n_chunks

            item_pages: list[tuple[dict[str, Any], int]] = []
            for it in items:
                by_key[it["id"]] = (cur_page, br["code"], it)
                item_pages.append((it, cur_page))
                cur_page += 1

            nav_pages_by_branch[bid] = nav_pages
            item_pages_by_branch[bid] = item_pages
            if nav_pages:
                first_nav_by_branch[bid] = nav_pages[0]
            elif item_pages:
                first_nav_by_branch[bid] = item_pages[0][1]
            branch_meta.append((sec, br, nav_pages, item_pages))

    # Compute recursive span_start / span_end (descendant leaf pages) for every branch.
    span_cache: dict[str, tuple[int | None, int | None]] = {}

    def compute_span(bid: str) -> tuple[int | None, int | None]:
        if bid in span_cache:
            return span_cache[bid]
        br = branch_by_id[bid]
        own_items = [pg for _, pg in item_pages_by_branch.get(bid, [])]
        kids = br.get("child_ids", [])
        if kids and not own_items:
            desc_pages: list[int] = []
            for cid in kids:
                desc_pages.extend(nav_pages_by_branch.get(cid, []))
                lo, hi = compute_span(cid)
                if lo is not None:
                    desc_pages.append(lo)
                if hi is not None:
                    desc_pages.append(hi)
            res = (min(desc_pages), max(desc_pages)) if desc_pages else (None, None)
        elif own_items:
            res = (min(own_items), max(own_items))
        else:
            navs = nav_pages_by_branch.get(bid, [])
            res = (min(navs), max(navs)) if navs else (None, None)
        span_cache[bid] = res
        return res

    for bid, br in branch_by_id.items():
        lo, hi = compute_span(bid)
        br["span_start"] = lo
        br["span_end"] = hi

    # Pass 2: assemble navigation chunks (own items or child links + optional cross-branch related references).
    plans: list[dict[str, Any]] = []
    for sec, br, nav_pages, item_pages in branch_meta:
        if not nav_pages:
            plans.append({"sec": sec, "br": br, "nav_chunks": [], "item_pages": item_pages})
            continue
        if not item_pages and br.get("child_ids"):
            nav_entries: list[tuple[dict[str, Any], int]] = []
            for cid in br["child_ids"]:
                if cid not in first_nav_by_branch:
                    raise ValueError(f"Branch {br['code']} has invalid child branch reference: {cid!r}")
                cbr = branch_by_id[cid]
                if not nav_pages_by_branch.get(cid) and item_pages_by_branch.get(cid):
                    for cit, cpg in item_pages_by_branch[cid]:
                        nav_entries.append(({**cit, "span_end": cpg}, cpg))
                else:
                    child_entry = {
                        "id": cid,
                        "status": "目次",
                        "display_label": f"{cbr['code']} {cbr['title']}",
                        "page_data": {"title": cbr["title"], "role": "目次"},
                        "span_end": cbr.get("span_end") or first_nav_by_branch[cid],
                    }
                    nav_entries.append((child_entry, first_nav_by_branch[cid]))
        else:
            nav_entries = list(item_pages)

        rel_entries: list[tuple[dict[str, Any], int]] = []
        for rel_id in br.get("related", []):
            if rel_id not in by_key or by_key[rel_id][1] == br["code"]:
                raise ValueError(f"Branch {br['code']} has invalid related item reference: {rel_id!r}")
            ref_page, owner_code, ref_it = by_key[rel_id]
            rel_entry = {**ref_it, "cross_reference": True, "display_label": f"参照 {owner_code}　{ref_it['display_label']}"}
            rel_entries.append((rel_entry, ref_page))

        chunked_entries: list[tuple[int, list[tuple[dict[str, Any], int]]]] = []
        if nav_entries:
            own_chunks = [
                nav_entries[i : i + NAV_ITEMS_PER_PAGE]
                for i in range(0, len(nav_entries), NAV_ITEMS_PER_PAGE)
            ]
            # Attach up to _footer_ref_cap(len(last_own)) cross-references to the last own chunk's footer strip
            if rel_entries:
                ref_cap = _footer_ref_cap(len(own_chunks[-1]))
                own_chunks[-1] = own_chunks[-1] + rel_entries[:ref_cap]
                overflow_refs = rel_entries[ref_cap:]
                for i in range(0, len(overflow_refs), NAV_ITEMS_PER_PAGE):
                    own_chunks.append(overflow_refs[i : i + NAV_ITEMS_PER_PAGE])
            for nav_p, ch in zip(nav_pages, own_chunks):
                chunked_entries.append((nav_p, ch))
        else:
            for c_idx, nav_p in enumerate(nav_pages):
                start = c_idx * NAV_ITEMS_PER_PAGE
                chunked_entries.append((nav_p, rel_entries[start : start + NAV_ITEMS_PER_PAGE]))

        plans.append(
            {
                "sec": sec,
                "br": br,
                "nav_chunks": chunked_entries,
                "item_pages": item_pages,
            }
        )

    return plans, total_nav, cur_page - 1


def build_fact_deck(
    input_path: Path,
    out_stem: Path,
    *,
    font_dir: Path | None = None,
    skip_pdf: bool = False,
) -> dict[str, Any]:
    data = load_and_validate_register(input_path)
    sections = data["sections"]
    doc_meta = {"title": data["title"], "as_of": data["as_of"], "notice": data["notice"]}

    branch_plans, total_nav, total_pages = _plan_slides(sections)
    total_branches = len(branch_plans)
    total_items = total_pages - total_nav

    out_stem = out_stem.resolve()
    out_stem.parent.mkdir(parents=True, exist_ok=True)
    out_pptx = out_stem.with_suffix(".pptx")
    out_pdf = out_stem.with_suffix(".pdf")
    out_md = out_stem.with_suffix(".md")
    out_json = out_stem.with_suffix(".json")

    # Pre-create all slides upfront so navigation slides can bind native PowerPoint slide jumps
    prs = Presentation()
    prs.slide_width = Inches(prim.SLIDE_W)
    prs.slide_height = Inches(prim.SLIDE_H)
    blank_layout = prs.slide_layouts[6]
    all_slides = [prs.slides.add_slide(blank_layout) for _ in range(total_pages)]

    goto_by_page: dict[int, list[dict[str, Any]]] = {}
    uri_by_page: dict[int, list[dict[str, Any]]] = {}
    page_map: list[dict[str, Any]] = []
    toc: list[list[Any]] = []
    visual_counts: collections.Counter[str] = collections.Counter()

    md_parts: list[str] = [f"# {doc_meta['title']}（全{total_pages}頁）", ""]
    meta_bits: list[str] = []
    if doc_meta["notice"]:
        meta_bits.append(f"管理表示：{doc_meta['notice']}")
    if doc_meta["as_of"]:
        meta_bits.append(f"基準日：{doc_meta['as_of']}")
    meta_bits.append(f"構成：案内{total_nav}頁＋本文{total_items}頁＝計{total_pages}頁")
    md_parts.append("> " + "。".join(meta_bits) + "。")
    md_parts.append("")

    seen_sec_codes: set[str] = set()
    nav_counter = 0

    for plan in branch_plans:
        sec = plan["sec"]
        br = plan["br"]
        nav_chunks = plan["nav_chunks"]
        item_pages = plan["item_pages"]
        n_chunks = len(nav_chunks)

        first_nav_page = nav_chunks[0][0]
        if sec["code"] not in seen_sec_codes:
            seen_sec_codes.add(sec["code"])
            toc.append([1, f"{sec['code']}　{sec['title']}", first_nav_page])
        toc.append([2, f"{br['code']}　{br['title']}　{br['coverage']}", first_nav_page])

        # 1. Render Navigation Slide(s) for this branch
        for c_idx, (nav_page, chunk_ip) in enumerate(nav_chunks, start=1):
            nav_counter += 1
            nav_slide = all_slides[nav_page - 1]
            gotos = build_navigation_slide(
                nav_slide,
                doc_meta,
                sections,
                sec,
                br,
                chunk_ip,
                c_idx,
                n_chunks,
                nav_counter,
                total_nav,
                nav_page,
                total_pages,
                total_branches,
                all_slides,
            )
            goto_by_page[nav_page] = gotos

            nav_title = f"{br['code']} {br['title']}" + (f"（{c_idx}/{n_chunks}）" if n_chunks > 1 else "")
            page_map.append({"page": nav_page, "branch": br["code"], "ids": [], "title": nav_title})

            range_s = _nav_range(chunk_ip)
            md_parts.extend(
                [
                    f"## p.{nav_page} | 案内 {nav_counter:02d}/{total_nav:02d} | {br['code']} {sec['title']} › {br['title']}"
                    + (f"（{c_idx}/{n_chunks}）" if n_chunks > 1 else ""),
                    f"- 確認状況: {br['coverage']}（事実 {br['count_fact']} / 未検証 {br['count_unverified']} / 疑問 {br['count_question']}）",
                    f"- 収録範囲: {range_s}",
                    "- 収録項目:",
                ]
            )
            for it, pg in chunk_ip:
                md_parts.append(f"  - p.{pg}｜{it['id']}｜{it['status']}｜{it['display_label']}")
            md_parts.append("")

        # 2. Render Content Slides (1 item = 1 slide)
        branch_item_total = len(item_pages)
        for item_idx, (it, item_pg) in enumerate(item_pages, start=1):
            c_slide = all_slides[item_pg - 1]
            page_uris: list[dict[str, Any]] = []
            body_top = add_content_chrome(
                c_slide,
                doc_meta,
                sec,
                br,
                it,
                item_idx,
                branch_item_total,
                item_pg,
                total_pages,
                page_uris,
            )

            if it["status"] == "疑問":
                vtag = "question"
                body_md = render_question_body(c_slide, br, it, body_top)
            else:
                vtag, body_md = render_fact_body(c_slide, it, body_top, page_uris)

            if page_uris:
                uri_by_page[item_pg] = page_uris
            visual_counts[vtag] += 1

            page_map.append(
                {
                    "page": item_pg,
                    "branch": br["code"],
                    "ids": [it["id"]],
                    **it["origin"],
                    "title": it["display_label"],
                }
            )
            toc.append([3, it["display_label"], item_pg])

            badge_lbl = "事実" if it["status"] == "事実" else "未検証"
            md_parts.extend(
                [
                    f"## p.{item_pg} | {it['id']} | {it['status']} | {it['display_label']}",
                    f"- 分類: {br['code']} {sec['title']} › {br['title']}（{item_idx}/{branch_item_total}）› {it['display_label']}",
                    f"- 右上表示: {badge_lbl}",
                    f"- 本文: {it['text']}",
                ]
            )
            if it["as_of"]:
                md_parts.append(f"- 対象時点: {it['as_of']}")
            if it["note"]:
                md_parts.append(f"- 注記: {it['note']}")
            if it["status"] != "疑問":
                if it["source"]:
                    md_parts.append(f"- 出典: {it['source']}")
                if it["locator"]:
                    md_parts.append(f"- 根拠・該当箇所: {it['locator']}")
                if it["url"]:
                    md_parts.append(f"- URL: {it['url']}")
            for e in it["evidence"]:
                md_parts.append("- 集約元　" + "　".join(str(e[f]) for f in
                    ("id", "label", "source", "locator", "as_of", "note", "detail", "source_url") if e.get(f)))
            md_parts.extend(body_md)
            md_parts.append("")

    # Save PPTX, patch theme fonts, write MD & page-map JSON
    prs.save(str(out_pptx))
    prim.patch_theme_fonts(out_pptx)
    out_md.write_text("\n".join(md_parts), encoding="utf-8")
    out_json.write_text(json.dumps(page_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    n_goto, n_uri, n_toc = 0, 0, 0
    if not skip_pdf:
        prim.convert_to_pdf(out_pptx, out_pdf, font_dir=font_dir)
        n_goto, n_uri, n_toc = prim.postprocess_pdf(out_pdf, goto_by_page, uri_by_page, toc)

    total_pptx_jumps = sum(len(v) for v in goto_by_page.values())
    print(
        f"[OK] {out_stem.name}: {total_nav} nav + {total_items} items = {total_pages} pages | "
        f"PPTX jumps={total_pptx_jumps} | PDF goto={n_goto}, uri={n_uri}, bookmarks={n_toc}"
    )
    print(f"     outputs: {out_pptx.name}, {out_pdf.name}, {out_md.name}, {out_json.name}")
    print(f"     visuals: {dict(visual_counts.most_common())}")
    return {
        "out_pptx": str(out_pptx),
        "out_pdf": str(out_pdf),
        "out_md": str(out_md),
        "out_json": str(out_json),
        "total_pages": total_pages,
        "nav_pages": total_nav,
        "item_pages": total_items,
        "pptx_jumps": total_pptx_jumps,
        "pdf_goto": n_goto,
        "pdf_uri": n_uri,
        "pdf_bookmarks": n_toc,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Render a generalized fact & question verification deck (.pptx, .pdf, .md, .json) from register JSON."
    )
    ap.add_argument("--input", required=True, type=Path, help="Path to input register JSON file")
    ap.add_argument("--out", required=True, type=Path, help="Output file stem (without extension)")
    ap.add_argument("--font-dir", type=Path, default=None, help="Optional directory containing static Noto Sans JP TTF/OTF fonts")
    ap.add_argument("--skip-pdf", action="store_true", help="Skip LibreOffice PDF export and PyMuPDF postprocessing")
    args = ap.parse_args()

    build_fact_deck(args.input, args.out, font_dir=args.font_dir, skip_pdf=args.skip_pdf)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
