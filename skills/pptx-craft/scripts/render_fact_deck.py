#!/usr/bin/env python3
"""
Generalized Fact & Question Deck Renderer for pptx-craft.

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

from PIL import Image
from pptx import Presentation
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import _fact_deck_pl as pl_mod  # noqa: E402
import _fact_deck_primitives as prim  # noqa: E402


# ---------------------------------------------------------------------------
# Navigation Tree Geometry & Semantic Mappings
# ---------------------------------------------------------------------------
COVERAGE_SYMBOL: dict[str, tuple[str, str]] = {
    "確認済": ("●", prim.BLUE),
    "一部確認": ("◐", prim.AMBER),
    "未確認": ("○", prim.RED),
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
                    "visual": visual,
                }
                norm_item["display_label"] = get_item_label(norm_item)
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
    if all_slides and 1 <= target_page <= len(all_slides):
        prim.attach_slide_jump(tb, slide, all_slides[target_page - 1])
    pdf_goto_records.append({"target_page": target_page, "rect_in": (x, y, w, h)})


def _item_card_style(status: str) -> tuple[str, str, float, str, str, str]:
    """Return (fill, border, border_pt, tag_text, tag_color, page_color) by item status."""
    if status == "事実":
        return prim.BLUE_TINT, prim.BLUE_BORDER_SOFT, 0.75, "事実", prim.BLUE, prim.BLUE
    if status == "疑問":
        return prim.AMBER_TINT, prim.AMBER, 1.0, "疑問", prim.AMBER, prim.AMBER
    return prim.AMBER_TINT, prim.AMBER_BORDER_SOFT, 0.80, "未検証", prim.AMBER, prim.AMBER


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
    n = len(chunk_item_pages)
    w_tag = 0.84
    w_pg = 0.78
    w_lbl = W3 - w_tag - w_pg

    y_ph = 1.66
    prim.add_textbox(slide, X3, y_ph, w_tag, 0.22, [{"runs": [("区分", 8.6, False, prim.TEXT_FAINT)], "align": PP_ALIGN.LEFT}], margin_lr=0.14)
    prim.add_textbox(slide, X3 + w_tag, y_ph, w_lbl, 0.22, [{"runs": [("収録項目", 8.6, False, prim.TEXT_FAINT)], "align": PP_ALIGN.LEFT}], margin_lr=0.06)
    prim.add_textbox(slide, X3 + w_tag + w_lbl, y_ph, w_pg, 0.22, [{"runs": [("頁", 8.6, False, prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}], margin_lr=0.14)
    prim.add_line(slide, X3, 1.92, X3 + W3, 1.92, color_hex=prim.BORDER_LIGHT, width_pt=0.65, cap="flat")

    if n <= 4:
        h_leaf, pitch, lbl_pt, pg_pt = 0.48, 0.64, 10.4, 10.8
    elif n == 5:
        h_leaf, pitch, lbl_pt, pg_pt = 0.44, 0.58, 10.0, 10.6
    elif n == 6:
        h_leaf, pitch, lbl_pt, pg_pt = 0.42, 0.54, 9.8, 10.4
    else:
        h_leaf, pitch, lbl_pt, pg_pt = 0.40, 0.50, 9.6, 10.2

    y_def = 2.26 if n <= 5 else 2.18
    if 2.18 <= y_active_b <= (6.00 - (n - 1) * pitch):
        y0 = y_active_b
    else:
        y0 = y_def
    y3_centers = [y0 + i * pitch for i in range(n)]

    for idx, (it, pg) in enumerate(chunk_item_pages):
        cy = y3_centers[idx]
        fill_c, line_c, line_pt, tag_txt, tag_col, pg_col = _item_card_style(it["status"])
        is_fact = it["status"] == "事実"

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
        fit_sz = prim.fit_pt(raw_lbl, w_lbl - 0.12, lbl_pt, bold=is_fact, min_pt=8.2)
        disp_lbl = prim.truncate_to_width(raw_lbl, w_lbl - 0.12, fit_sz, bold=is_fact)
        prim.add_textbox(
            slide, X3 + w_tag, cy - h_leaf / 2.0, w_lbl, h_leaf,
            [{"runs": [(disp_lbl, fit_sz, is_fact, prim.NAVY)], "align": PP_ALIGN.LEFT}],
            margin_lr=0.06, word_wrap=False,
        )
        _add_nav_jump_page_box(
            slide, X3 + w_tag + w_lbl, cy - h_leaf / 2.0, w_pg, h_leaf,
            pg, pg_pt, pg_col, PP_ALIGN.RIGHT, all_slides, pdf_goto_records, margin_lr=0.12,
        )

    cap = _build_nav_caption(branch, chunk_item_pages, chunk_idx, chunk_total)
    cap_y = min(y3_centers[-1] + h_leaf / 2.0 + 0.22, 6.46)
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
    """Compact 2-column card layout for 8..14 items per navigation slide."""
    n = len(chunk_item_pages)
    n_rows = (n + 1) // 2
    row_h = 0.42 if n_rows <= 5 else (0.39 if n_rows == 6 else 0.36)
    hdr_h = 0.28
    pad_tb = 0.10
    item_pt = 9.0 if n_rows <= 6 else 8.6
    pg_pt = 9.6 if n_rows <= 6 else 9.2

    has_fact = any(it["status"] == "事実" for it, _ in chunk_item_pages)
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
    blk_title = f"収録項目一覧{page_suffix}　{n}頁"
    y_hdr = y_top + pad_tb
    prim.add_textbox(
        slide, X3, y_hdr, 3.60, hdr_h,
        [{"runs": [(blk_title, 9.2, True, hdr_col)], "align": PP_ALIGN.LEFT}],
        margin_lr=0.14, word_wrap=False,
    )
    p_first, p_last = chunk_item_pages[0][1], chunk_item_pages[-1][1]
    range_s = f"p.{p_first}" if p_first == p_last else f"p.{p_first}〜{p_last}"
    prim.add_textbox(
        slide, X3 + 3.60, y_hdr, W3 - 3.60, hdr_h,
        [{"runs": [(range_s, 8.8, True, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
        margin_lr=0.14, word_wrap=False,
    )

    w_c1_lbl, w_c1_pg, gap_mid, w_c2_lbl = 2.04, 0.64, 0.08, 2.02
    w_c2_pg = W3 - w_c1_lbl - w_c1_pg - gap_mid - w_c2_lbl
    x_c1_lbl = X3
    x_c1_pg = x_c1_lbl + w_c1_lbl
    x_c2_lbl = x_c1_pg + w_c1_pg + gap_mid
    x_c2_pg = x_c2_lbl + w_c2_lbl

    y_rows_start = y_hdr + hdr_h
    for idx, (it, pg) in enumerate(chunk_item_pages):
        r_idx = idx // 2
        c_idx = idx % 2
        ry = y_rows_start + r_idx * row_h
        if c_idx == 0:
            xl, wl, xp, wp, mlr = x_c1_lbl, w_c1_lbl, x_c1_pg, w_c1_pg, 0.14
        else:
            xl, wl, xp, wp, mlr = x_c2_lbl, w_c2_lbl, x_c2_pg, w_c2_pg, 0.08

        st = it["status"]
        mark = "■ " if st != "疑問" else "□ "
        mark_col = prim.BLUE if st == "事実" else prim.AMBER
        pg_col = prim.BLUE if st == "事実" else prim.AMBER

        raw_lbl = it["display_label"]
        avail_w = wl - mlr - 0.18
        fit_sz = prim.fit_pt(raw_lbl, avail_w, item_pt, bold=False, min_pt=7.6)
        disp_lbl = prim.truncate_to_width(raw_lbl, avail_w, fit_sz, bold=False)

        prim.add_textbox(
            slide, xl, ry, wl, row_h,
            [{"runs": [(mark, 7.6, True, mark_col), (disp_lbl, fit_sz, False, prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT}],
            margin_lr=mlr, word_wrap=False,
        )
        _add_nav_jump_page_box(
            slide, xp, ry, wp, row_h, pg, pg_pt, pg_col, PP_ALIGN.RIGHT, all_slides, pdf_goto_records, margin_lr=0.08
        )

    cap = _build_nav_caption(branch, chunk_item_pages, chunk_idx, chunk_total)
    prim.add_textbox(
        slide, X3, min(y_top + card_h + 0.16, 6.46), W3, 0.26,
        [{"runs": [(cap, prim.fit_pt(cap, W3, 8.6, False, 7.6), False, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )
    return y3_centers


def _build_nav_caption(
    branch: dict[str, Any],
    chunk_item_pages: list[tuple[dict[str, Any], int]],
    chunk_idx: int,
    chunk_total: int,
) -> str:
    first_p, last_p = chunk_item_pages[0][1], chunk_item_pages[-1][1]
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
    summary = "・".join(parts)
    if chunk_total > 1:
        return f"本頁はp.{first_p}〜{last_p}を案内（分割{chunk_idx}/{chunk_total}）。本枝全体：{summary}（{branch['coverage']}）"
    return f"次頁p.{first_p}から{summary}を収録（{branch['coverage']}）"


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

    start_p, end_p = chunk_item_pages[0][1], chunk_item_pages[-1][1]
    range_lbl = f"p.{start_p}" if start_p == end_p else f"p.{start_p}〜{end_p}"
    split_tag = f"（{chunk_idx}/{chunk_total}）" if chunk_total > 1 else ""

    # 1. Header Row 1
    prim.add_textbox(
        slide, prim.MARGIN_X, 0.16, 8.20, 0.22,
        [{"runs": [
            (doc_meta["title"], 9.2, True, prim.TEXT_MUTED),
            ("　分類と現在地", 9.2, False, prim.TEXT_FAINT),
        ], "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )
    prim.add_textbox(
        slide, 8.80, 0.16, prim.SLIDE_W - prim.MARGIN_X - 8.80, 0.22,
        [{"runs": [(f"案内 {nav_idx:02d}/{nav_total:02d}", 8.8, True, prim.NAVY)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )

    # 2. Header Row 2 (Breadcrumb + Coverage Pill)
    crumb_w = prim.CONTENT_W - 1.50
    crumb_full = f"{s_code} {s_title}  →  {b_code} {b_title}{split_tag}  →  {range_lbl}"
    title_pt = prim.fit_pt(crumb_full, crumb_w, 16.8, bold=True, min_pt=11.6)
    arrow_pt = round(title_pt * 0.80, 1)
    prim.add_textbox(
        slide, prim.MARGIN_X, 0.42, crumb_w, 0.46,
        [{"runs": [
            (f"{s_code} {s_title}", title_pt, True, prim.BLUE),
            ("  →  ", arrow_pt, False, prim.TEXT_FAINT),
            (f"{b_code} {b_title}{split_tag}", title_pt, True, prim.BLUE),
            ("  →  ", arrow_pt, False, prim.TEXT_FAINT),
            (range_lbl, title_pt, True, prim.NAVY),
        ], "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )
    prim.add_node_box(
        slide, prim.SLIDE_W - prim.MARGIN_X - 1.38, 0.48, 1.38, 0.34,
        fill_hex=cov_col, line_hex=None, rounded=True, corner_adj=0.18, margin_lr=0.04,
        paragraphs=[{"runs": [(f"{cov_sym} {cov}", 9.4, True, prim.WHITE)], "align": PP_ALIGN.CENTER}],
    )
    prim.add_line(slide, prim.MARGIN_X, 0.96, prim.SLIDE_W - prim.MARGIN_X, 0.96, color_hex=prim.BORDER, width_pt=0.85, cap="flat")

    # 3. Coverage & Status Legend Strip
    prim.add_textbox(
        slide, prim.MARGIN_X, 1.00, prim.CONTENT_W, 0.22,
        [{"runs": [
            ("枝の確認状況：", 8.2, True, prim.TEXT_MUTED),
            ("● ", 8.6, True, prim.BLUE), ("確認済　", 8.2, False, prim.TEXT_MAIN),
            ("◐ ", 8.6, True, prim.AMBER), ("一部確認　", 8.2, False, prim.TEXT_MAIN),
            ("○ ", 8.6, True, prim.RED), ("未確認", 8.2, False, prim.TEXT_MAIN),
            ("　　収録区分：", 8.2, True, prim.TEXT_MUTED),
            ("■ ", 8.2, True, prim.BLUE), ("事実　", 8.2, False, prim.TEXT_MAIN),
            ("■ ", 8.2, True, prim.AMBER), ("未検証　", 8.2, False, prim.TEXT_MAIN),
            ("□ ", 8.2, True, prim.AMBER), ("疑問（追加確認事項）", 8.2, False, prim.TEXT_MAIN),
        ], "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )

    # 4. Tier Headers
    y_th, h_th, y_th_rule = 1.30, 0.24, 1.56
    prim.add_textbox(slide, X1, y_th, 0.65, h_th, [{"runs": [("分野", 9.2, True, prim.NAVY)], "align": PP_ALIGN.LEFT}], word_wrap=False)
    prim.add_textbox(
        slide, X1 + 0.65, y_th, W1 - 0.65, h_th,
        [{"runs": [(f"全{len(sections)}分野・{total_branches}枝", 8.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )
    prim.add_line(slide, X1, y_th_rule, X1_R, y_th_rule, color_hex=prim.BORDER_LIGHT, width_pt=0.75, cap="flat")

    branches = sec["branches"]
    sec_hdr_lbl = prim.truncate_to_width(f"{s_title}の分類", W2 - 0.86, 9.2, bold=True)
    prim.add_textbox(slide, X2, y_th, W2 - 0.82, h_th, [{"runs": [(sec_hdr_lbl, 9.2, True, prim.NAVY)], "align": PP_ALIGN.LEFT}], word_wrap=False)
    prim.add_textbox(slide, X2 + W2 - 0.82, y_th, 0.82, h_th, [{"runs": [(f"{len(branches)}枝", 8.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}], margin_lr=0.08, word_wrap=False)
    prim.add_line(slide, X2, y_th_rule, X2_R, y_th_rule, color_hex=prim.BORDER_LIGHT, width_pt=0.75, cap="flat")

    c_f, c_u, c_q = br["count_fact"], br["count_unverified"], br["count_question"]
    prim.add_textbox(slide, X3, y_th, 2.04, h_th, [{"runs": [(f"{b_code} 収録項目{split_tag}", 9.2, True, prim.NAVY)], "align": PP_ALIGN.LEFT}], word_wrap=False)
    prim.add_textbox(
        slide, X3 + 2.04, y_th, W3 - 2.04, h_th,
        [{"runs": [
            (f"事実 {c_f}", 8.6, True, prim.BLUE if c_f > 0 else prim.TEXT_FAINT),
            ("  ", 8.0, False, prim.TEXT_FAINT),
            (f"未検証 {c_u}", 8.6, c_u > 0, prim.AMBER if c_u > 0 else prim.TEXT_FAINT),
            ("  ", 8.0, False, prim.TEXT_FAINT),
            (f"疑問 {c_q}", 8.6, c_q > 0, prim.AMBER if c_q > 0 else prim.TEXT_FAINT),
            ("　", 8.0, False, prim.TEXT_FAINT),
            (range_lbl, 8.8, True, prim.NAVY),
        ], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )
    prim.add_line(
        slide, X3, y_th_rule, X3 + W3, y_th_rule,
        color_hex=prim.BLUE if c_f > 0 else prim.AMBER,
        width_pt=1.2, cap="flat",
    )

    # 5. Tier 1 & Tier 2 Windowing + Vertical Positions
    active_s_idx_full = next(i for i, a in enumerate(sections) if a["code"] == s_code)
    vis_sections, active_s_idx, s_above, s_below = _window_around_active(sections, active_s_idx_full)
    y1_centers, h1_act, h1_inact, l1_act_pt, l1_inact_pt = _compute_vertical_slots(len(vis_sections))
    y_active_f = y1_centers[active_s_idx]

    active_b_idx_full = next(i for i, b in enumerate(branches) if b["code"] == b_code)
    vis_branches, active_b_idx, b_above, b_below = _window_around_active(branches, active_b_idx_full)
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

    # 7. Level 1 Nodes (Sections)
    for idx, a in enumerate(vis_sections):
        cy = y1_centers[idx]
        acode, atitle = a["code"], a["title"]
        cov_cnt = collections.Counter(b["coverage"] for b in a["branches"])
        n_full, n_part, n_none = cov_cnt["確認済"], cov_cnt["一部確認"], cov_cnt["未確認"]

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
            sum_parts = []
            if n_full:
                sum_parts.append(f"●{n_full}")
            if n_part:
                sum_parts.append(f"◐{n_part}")
            if n_none:
                sum_parts.append(f"○{n_none}")
            prim.add_textbox(
                slide, X1 + W1 - 0.76, cy - h1_act / 2.0, 0.76, h1_act,
                [{"runs": [(" ".join(sum_parts), 7.4, True, prim.BLUE_CODE_ON_DARK)], "align": PP_ALIGN.RIGHT}],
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
            if n_full:
                s_runs.append((f"●{n_full}", 7.4, True, prim.BLUE))
            if n_part:
                if s_runs:
                    s_runs.append((" ", 7.0, False, prim.TEXT_FAINT))
                s_runs.append((f"◐{n_part}", 7.4, False, prim.AMBER))
            if n_none:
                if s_runs:
                    s_runs.append((" ", 7.0, False, prim.TEXT_FAINT))
                s_runs.append((f"○{n_none}", 7.4, True, prim.RED))
            prim.add_textbox(
                slide, X1 + W1 - 0.76, cy - h1_inact / 2.0, 0.76, h1_inact,
                [{"runs": s_runs, "align": PP_ALIGN.RIGHT}],
                margin_lr=0.06, word_wrap=False,
            )

    if s_above > 0:
        prim.add_textbox(slide, X1, 1.56, W1, 0.16, [{"runs": [(f"↑ 他{s_above}分野", 7.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.CENTER}], word_wrap=False)
    if s_below > 0:
        prim.add_textbox(slide, X1, 6.64, W1, 0.16, [{"runs": [(f"↓ 他{s_below}分野", 7.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.CENTER}], word_wrap=False)

    # 8. Level 2 Nodes (Branches in Current Section)
    for idx, b in enumerate(vis_branches):
        cy = y2_centers[idx]
        bcode, btitle, bcov = b["code"], b["title"], b["coverage"]
        bsym, bcol = COVERAGE_SYMBOL[bcov]
        if idx == active_b_idx:
            prim.add_node_box(
                slide, X2, cy - h2_act / 2.0, W2, h2_act,
                fill_hex=prim.BLUE, line_hex=None, rounded=True, corner_adj=0.07, paragraphs=None,
            )
            t_pt = prim.fit_pt(f"{bcode} {btitle}", W2 - 0.92, l2_act_pt, bold=True, min_pt=7.8)
            disp_t = prim.truncate_to_width(btitle, W2 - 0.92 - prim.measure_text_in(f"{bcode} ", max(t_pt - 0.6, 7.6), bold=True), t_pt, bold=True)
            prim.add_textbox(
                slide, X2, cy - h2_act / 2.0, W2 - 0.80, h2_act,
                [{"runs": [(f"{bcode} ", max(t_pt - 0.6, 7.6), True, prim.BLUE_CODE_ON_DARK), (disp_t, t_pt, True, prim.WHITE)], "align": PP_ALIGN.LEFT}],
                margin_lr=0.10, word_wrap=False,
            )
            cov_short = "一部" if bcov == "一部確認" else bcov
            prim.add_textbox(
                slide, X2 + W2 - 0.82, cy - h2_act / 2.0, 0.82, h2_act,
                [{"runs": [(f"{bsym}{cov_short}", 7.4, True, prim.BLUE_CODE_ON_DARK)], "align": PP_ALIGN.RIGHT}],
                margin_lr=0.08, word_wrap=False,
            )
        else:
            t_pt = prim.fit_pt(f"{bsym} {bcode} {btitle}", W2 - 0.20, l2_inact_pt, bold=False, min_pt=7.6)
            prefix_w = prim.measure_text_in(f"{bsym} {bcode} ", max(t_pt - 0.4, 7.4))
            disp_t = prim.truncate_to_width(btitle, W2 - 0.22 - prefix_w, t_pt)
            prim.add_textbox(
                slide, X2, cy - h2_inact / 2.0, W2, h2_inact,
                [{"runs": [
                    (f"{bsym} ", max(t_pt - 0.3, 7.4), True, bcol),
                    (f"{bcode} ", max(t_pt - 0.5, 7.4), False, prim.TEXT_FAINT),
                    (disp_t, t_pt, False, prim.TEXT_MAIN if bcov == "未確認" else prim.TEXT_MUTED),
                ], "align": PP_ALIGN.LEFT}],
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
    bus_col = prim.BLUE if c_f > 0 else prim.AMBER

    if aligned_idx is not None:
        prim.add_line(slide, X2_R, y_active_b, X3, y_active_b, color_hex=bus_col, width_pt=2.0)
    else:
        prim.add_line(slide, X2_R, y_active_b, X_BUS2, y_active_b, color_hex=bus_col, width_pt=2.0)
    if y_bus_max - y_bus_min > 0.001:
        prim.add_line(slide, X_BUS2, y_bus_min, X_BUS2, y_bus_max, color_hex=bus_col, width_pt=2.0)
    for idx, cy in enumerate(y3_centers):
        if idx != aligned_idx:
            prim.add_line(slide, X_BUS2, cy, X3, cy, color_hex=bus_col, width_pt=2.0)

    # 11. Footer
    prim.add_line(slide, prim.MARGIN_X, 6.84, prim.SLIDE_W - prim.MARGIN_X, 6.84, color_hex=prim.BORDER_LIGHT, width_pt=0.65, cap="flat")
    footer_left = f"{doc_meta['notice']}　{doc_meta['title']}" if doc_meta["notice"] else doc_meta["title"]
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
    crumb_pt = prim.fit_pt(crumb_full, crumb_w, 9.6, bold=True, min_pt=7.8)

    prefix_w = prim.measure_text_in(f"{part_sec} › {part_br}› ", crumb_pt, bold=True)
    rem_w = max(crumb_w - prefix_w, 1.20)
    disp_lbl = prim.truncate_to_width(part_lbl, rem_w, crumb_pt, bold=True)

    prim.add_textbox(
        slide, prim.X_LEFT, 0.14, crumb_w, 0.28,
        [{"runs": [
            (part_sec, crumb_pt, True, prim.NAVY),
            (" › ", crumb_pt, False, prim.TEXT_FAINT),
            (part_br, crumb_pt, True, prim.NAVY),
            ("› ", crumb_pt, False, prim.TEXT_FAINT),
            (disp_lbl, crumb_pt, True, prim.BLUE if is_fact else prim.AMBER),
        ], "align": PP_ALIGN.LEFT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        word_wrap=False,
    )

    badge_fill = prim.BLUE if is_fact else prim.AMBER_BADGE
    badge_text = "事実" if is_fact else "未検証"
    prim.add_node_box(
        slide, badge_x, 0.13, badge_w, 0.30,
        fill_hex=badge_fill, line_hex=None, rounded=True, corner_adj=0.18, margin_lr=0.04,
        paragraphs=[{"runs": [(badge_text, 10.5, True, prim.WHITE)], "align": PP_ALIGN.CENTER}],
    )

    # 2. Main Headline
    headline = item["text"] or item["display_label"]
    max_w_pt = prim.CONTENT_W * 72.0 - 8.0
    if prim.measure_text_pt(headline, 14.5, bold=True) <= max_w_pt:
        hl_pt = 14.5
    else:
        hl_pt = 12.8
        while hl_pt > 10.4 and prim.estimate_wrapped_lines(headline, prim.CONTENT_W, hl_pt, bold=True) > 2:
            hl_pt = round(hl_pt - 0.2, 1)
    prim.add_textbox(
        slide, prim.X_LEFT, 0.46, prim.CONTENT_W, 0.54,
        [{"runs": [(headline, hl_pt, True, prim.NAVY)], "align": PP_ALIGN.LEFT, "line_spacing": 1.14}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
    )

    # 3. Metadata Row + Optional Note Row
    if is_q:
        meta_parts: list[tuple[str, bool, str]] = [
            ("区分：", True, prim.AMBER),
            ("疑問（追加確認・資料確認事項）", False, prim.TEXT_MAIN),
            ("　対象分類：", True, prim.NAVY),
            (f"{br['code']} {br['title']}（{br['coverage']}）", False, prim.TEXT_MAIN),
        ]
        if item["as_of"]:
            meta_parts.extend([("　対象時点：", True, prim.NAVY), (item["as_of"], False, prim.TEXT_MAIN)])
        m_full = "".join(t for t, _, _ in meta_parts)
        m_pt = prim.fit_pt(m_full, prim.CONTENT_W, 8.6, bold=True, min_pt=7.2)
        prim.add_textbox(
            slide, prim.X_LEFT, 1.00, prim.CONTENT_W, 0.24,
            [{"runs": [(t, m_pt, b, c) for (t, b, c) in meta_parts], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=False,
        )
        rule_y = 1.28
    else:
        meta_parts = []
        if item["as_of"]:
            meta_parts.extend([("対象時点：", True, prim.NAVY), (item["as_of"], False, prim.TEXT_MAIN)])
        src_str = item["source"]
        loc_str = item["locator"]
        if src_str or loc_str:
            if meta_parts:
                meta_parts.append(("　", False, prim.TEXT_MAIN))
            src_disp = f"{src_str}（{loc_str}）" if (src_str and loc_str) else (src_str or loc_str)
            meta_parts.extend([("出典：", True, prim.NAVY), (src_disp, False, prim.TEXT_MAIN)])
        if not meta_parts:
            meta_parts = [("出典：", True, prim.NAVY), ("未記入", False, prim.TEXT_MUTED)]
        m_full = "".join(t for t, _, _ in meta_parts)
        m_pt = prim.fit_pt(m_full, prim.CONTENT_W, 8.6, bold=True, min_pt=7.2)
        prim.add_textbox(
            slide, prim.X_LEFT, 1.00, prim.CONTENT_W, 0.24,
            [{"runs": [(t, m_pt, b, c) for (t, b, c) in meta_parts], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=False,
        )
        rule_y = 1.28

    note_txt = item["note"]
    if note_txt:
        n_lines = prim.estimate_wrapped_lines(f"注記：{note_txt}", prim.CONTENT_W, 8.4, bold=False)
        if n_lines <= 1:
            prim.add_textbox(
                slide, prim.X_LEFT, 1.24, prim.CONTENT_W, 0.22,
                [{"runs": [("注記：", 8.4, True, prim.AMBER), (note_txt, 8.4, False, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT}],
                vertical_anchor=MSO_ANCHOR.MIDDLE,
            )
            rule_y = 1.49
        else:
            n_pt = 8.0 if prim.estimate_wrapped_lines(f"注記：{note_txt}", prim.CONTENT_W, 8.0, bold=False) <= 2 else 7.4
            prim.add_textbox(
                slide, prim.X_LEFT, 1.24, prim.CONTENT_W, 0.34,
                [{"runs": [("注記：", n_pt, True, prim.AMBER), (note_txt, n_pt, False, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT, "line_spacing": 1.08}],
                vertical_anchor=MSO_ANCHOR.MIDDLE,
            )
            rule_y = 1.60

    prim.add_hline(slide, prim.X_LEFT, rule_y, prim.CONTENT_W, color_hex=prim.BORDER, thickness_pt=0.9)
    body_top = rule_y + 0.11

    # 4. Bottom Reference Bar (with Clickable Source URL + Top-level as_of)
    prim.add_hline(slide, prim.X_LEFT, 6.46, prim.CONTENT_W, color_hex=prim.BORDER, thickness_pt=0.75)
    url = item["url"]
    ref_w = prim.CONTENT_W - 2.05

    if url.startswith(("http://", "https://")):
        src_str = item["source"]
        loc_str = item["locator"]
        if src_str and loc_str:
            prefix = f"出典：{src_str}（{loc_str}）　"
        elif src_str:
            prefix = f"出典：{src_str}　"
        else:
            prefix = "参照リンク："
        if prim.measure_text_in(prefix + url, 8.0) <= ref_w - 0.10:
            url_disp = url
            r_pt = 8.0
        else:
            url_disp = prim.format_short_url_label(url, max_len=44)
            r_pt = prim.fit_pt(prefix + url_disp, ref_w, 8.0, bold=False, min_pt=6.8)
        if prim.measure_text_in(prefix + url_disp, r_pt) > ref_w:
            prefix = prim.truncate_to_width(prefix, ref_w * 0.58, r_pt) + " "
        prim.add_linked_textbox(
            slide, prim.X_LEFT, 6.50, ref_w, 0.28,
            [
                (prefix, r_pt, False, prim.TEXT_MUTED, None),
                (url_disp, r_pt, True, prim.BLUE, url),
            ],
            word_wrap=False,
        )
        pre_w = min(prim.measure_text_in(prefix, r_pt), ref_w - 0.80)
        url_w = min(prim.measure_text_in(url_disp, r_pt, bold=True) + 0.12, ref_w - pre_w)
        pdf_uri_records.append({"url": url, "rect_in": (prim.X_LEFT + pre_w, 6.50, max(url_w, 0.80), 0.28)})
    elif is_q:
        prim.add_linked_textbox(
            slide, prim.X_LEFT, 6.50, ref_w, 0.28,
            [("参照区分：", 8.2, True, prim.TEXT_MUTED, None), ("追加確認・一次資料照合待ち", 8.2, False, prim.TEXT_MUTED, None)],
            word_wrap=False,
        )
    else:
        src_line = "｜".join(p for p in (item["source"], item["locator"]) if p) or "未記入"
        r_pt = prim.fit_pt("出典：" + src_line, ref_w, 8.2, bold=False, min_pt=6.8)
        prim.add_linked_textbox(
            slide, prim.X_LEFT, 6.50, ref_w, 0.28,
            [("出典：", r_pt, True, prim.TEXT_MUTED, None), (src_line, r_pt, False, prim.TEXT_MUTED, None)],
            word_wrap=False,
        )

    if doc_meta["as_of"]:
        prim.add_textbox(
            slide, prim.SLIDE_W - prim.MARGIN_X - 2.00, 6.50, 2.00, 0.28,
            [{"runs": [(f"基準日：{doc_meta['as_of']}", 8.2, False, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=False,
        )

    # 5. Footer
    prim.add_hline(slide, prim.X_LEFT, 6.82, prim.CONTENT_W, color_hex=prim.BORDER_LIGHT, thickness_pt=0.6)
    footer_left = f"{doc_meta['notice']}　{doc_meta['title']}" if doc_meta["notice"] else doc_meta["title"]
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
# Question Slide Body (確認の目的 / 調査済み / 必要資料 / 補足問い)
# ---------------------------------------------------------------------------
def _fit_block_pt(text: str, width_in: float, avail_h_in: float, max_pt: float = 10.6, min_pt: float = 8.4) -> float:
    sz = max_pt
    while sz > min_pt:
        lines = prim.estimate_wrapped_lines(text, width_in, sz, bold=False)
        est_h = lines * (sz * 1.24 / 72.0) + 0.10
        if est_h <= avail_h_in:
            return sz
        sz = round(sz - 0.3, 1)
    return min_pt


def render_question_body(
    slide,
    br: dict[str, Any],
    item: dict[str, Any],
    body_top: float,
) -> list[str]:
    body_bot = 6.36
    avail_h = body_bot - body_top
    col_gap = 0.36
    col_w = (prim.CONTENT_W - col_gap) / 2.0
    right_x = prim.X_LEFT + col_w + col_gap

    purpose_txt = item["purpose"] or "未記入"
    checked_txt = item["checked"] or "未記入"
    request_txt = item["request"] or "未記入"
    questions = item["questions"]

    # Dynamic vertical split between top row (確認の目的 / 調査済み) and bottom row (必要資料 / 補足問い)
    row_gap = 0.24
    top_weight = 0.44 if len(questions) >= 3 else 0.47
    top_h = round((avail_h - row_gap) * top_weight, 3)
    bot_y = body_top + top_h + row_gap
    bot_h = body_bot - bot_y

    # Top-left: 確認の目的
    prim.add_section_header(slide, prim.X_LEFT, body_top, col_w, "確認の目的", rule_color=prim.NAVY)
    p_pt = _fit_block_pt(purpose_txt, col_w, top_h - 0.40, max_pt=10.6, min_pt=8.4)
    prim.add_textbox(
        slide, prim.X_LEFT, body_top + 0.36, col_w, top_h - 0.38,
        [{"runs": [(purpose_txt, p_pt, False, prim.TEXT_MAIN if item["purpose"] else prim.TEXT_FAINT)], "align": PP_ALIGN.LEFT, "line_spacing": 1.24}],
        vertical_anchor=MSO_ANCHOR.TOP,
    )

    # Top-right: 調査済み
    prim.add_section_header(slide, right_x, body_top, col_w, "調査済み", rule_color=prim.NAVY)
    cov_line = f"本枝の収録状況：事実 {br['count_fact']}件・未検証 {br['count_unverified']}件・疑問 {br['count_question']}件（{br['coverage']}）"
    c_pt = _fit_block_pt(checked_txt + "\n" + cov_line, col_w, top_h - 0.40, max_pt=10.4, min_pt=8.2)
    prim.add_textbox(
        slide, right_x, body_top + 0.36, col_w, top_h - 0.38,
        [
            {"runs": [(checked_txt, c_pt, False, prim.TEXT_MAIN if item["checked"] else prim.TEXT_FAINT)], "align": PP_ALIGN.LEFT, "space_after": 8, "line_spacing": 1.22},
            {"runs": [(cov_line, 8.8, False, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT, "line_spacing": 1.16},
        ],
        vertical_anchor=MSO_ANCHOR.TOP,
    )

    # Bottom-left: 必要資料
    prim.add_section_header(slide, prim.X_LEFT, bot_y, col_w, "必要資料", rule_color=prim.AMBER)
    box_y = bot_y + 0.36
    box_h = max(bot_h - 0.36, 1.20)
    prim.add_node_box(
        slide, prim.X_LEFT, box_y, col_w, box_h,
        fill_hex=prim.AMBER_TINT, line_hex=prim.AMBER_BORDER_SOFT, line_pt=0.85,
        rounded=True, corner_adj=0.05, paragraphs=None,
    )
    r_pt = _fit_block_pt(request_txt, col_w - 0.28, box_h - 0.16, max_pt=10.6, min_pt=8.4)
    prim.add_textbox(
        slide, prim.X_LEFT, box_y + 0.08, col_w, box_h - 0.16,
        [{"runs": [(request_txt, r_pt, bool(item["request"]), prim.NAVY if item["request"] else prim.TEXT_FAINT)], "align": PP_ALIGN.LEFT, "line_spacing": 1.24}],
        vertical_anchor=MSO_ANCHOR.TOP,
        margin_lr=0.14,
    )

    # Bottom-right: 補足問い
    q_meta = f"{len(questions)}件" if questions else ""
    prim.add_section_header(slide, right_x, bot_y, col_w, "補足問い", right_meta=q_meta, rule_color=prim.AMBER)
    prim.add_node_box(
        slide, right_x, box_y, col_w, box_h,
        fill_hex=prim.AMBER_TINT, line_hex=prim.AMBER_BORDER_SOFT, line_pt=0.85,
        rounded=True, corner_adj=0.05, paragraphs=None,
    )
    if questions:
        joined_q = "\n".join(f"{i}. {q}" for i, q in enumerate(questions, start=1))
        q_pt = _fit_block_pt(joined_q, col_w - 0.28, box_h - 0.16, max_pt=10.2, min_pt=8.2)
        q_paras = [
            {
                "runs": [(f"{idx}. ", q_pt, True, prim.AMBER), (qtxt, q_pt, False, prim.TEXT_MAIN)],
                "align": PP_ALIGN.LEFT,
                "space_after": 5 if len(questions) <= 4 else 3,
                "line_spacing": 1.18,
            }
            for idx, qtxt in enumerate(questions, start=1)
        ]
    else:
        q_paras = [{"runs": [("補足問いなし", 9.6, False, prim.TEXT_FAINT)], "align": PP_ALIGN.LEFT}]
    prim.add_textbox(
        slide, right_x, box_y + 0.08, col_w, box_h - 0.16,
        q_paras,
        vertical_anchor=MSO_ANCHOR.TOP,
        margin_lr=0.14,
    )

    md_lines = [
        f"- 確認の目的: {purpose_txt}",
        f"- 調査済み: {checked_txt}",
        f"- 必要資料: {request_txt}",
        "- 補足問い:",
    ]
    if questions:
        for q in questions:
            md_lines.append(f"  - {q}")
    else:
        md_lines.append("  - なし")
    return md_lines


# ---------------------------------------------------------------------------
# Fact / Unverified Slide Bodies (Evidence Table / Bar / Line / Excerpt / PL)
# ---------------------------------------------------------------------------
def _add_evidence_side_panel(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    item: dict[str, Any],
    pdf_uri_records: list[dict[str, Any]],
) -> None:
    """Right-hand structured evidence panel paired with bar, line, or excerpt visuals."""
    accent = prim.BLUE if item["status"] == "事実" else prim.AMBER
    prim.add_section_header(slide, x, y, w, "出典・根拠", rule_color=accent)

    rows: list[tuple[str, str, str | None]] = [
        ("確認区分", item["status"], None),
        ("対象時点", item["as_of"] or "—", None),
        ("出典", item["source"] or "—", None),
        ("該当箇所", item["locator"] or "—", None),
    ]
    if item["note"]:
        rows.append(("注記", item["note"], None))
    if item["url"]:
        rows.append(("参照URL", prim.format_short_url_label(item["url"], max_len=36), item["url"]))

    paras: list[dict[str, Any]] = []
    pt = 9.0 if len(rows) <= 5 else 8.4
    for k, v, u in rows:
        if u and u.startswith(("http://", "https://")):
            paras.append(
                {
                    "runs": [(f"{k}：", pt, True, prim.NAVY, None), (v, pt, True, prim.BLUE, u)],
                    "align": PP_ALIGN.LEFT,
                    "space_after": 7,
                    "line_spacing": 1.18,
                }
            )
        else:
            paras.append(
                {
                    "runs": [(f"{k}：", pt, True, prim.NAVY, None), (v, pt, False, prim.TEXT_MAIN, None)],
                    "align": PP_ALIGN.LEFT,
                    "space_after": 7,
                    "line_spacing": 1.18,
                }
            )

    prim.add_textbox(
        slide,
        x,
        y + 0.38,
        w,
        max(h - 0.40, 1.20),
        paras,
        vertical_anchor=MSO_ANCHOR.TOP,
    )


def _render_evidence_only_body(
    slide,
    item: dict[str, Any],
    body_top: float,
    pdf_uri_records: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    """Clean editable native table of source & evidence attributes when visual is empty."""
    accent = prim.BLUE if item["status"] == "事実" else prim.AMBER
    prim.add_section_header(slide, prim.X_LEFT, body_top, prim.CONTENT_W, "出典・根拠の詳細", rule_color=accent)

    entries: list[tuple[str, str, str | None]] = [
        ("確認区分", item["status"], None),
        ("対象時点", item["as_of"] or "—", None),
        ("出典", item["source"] or "—", None),
        ("根拠・該当箇所", item["locator"] or "—", None),
    ]
    if item["url"]:
        entries.append(("参照リンク", item["url"], item["url"]))
    if item["note"]:
        entries.append(("注記・補足", item["note"], None))

    y_tbl = body_top + 0.40
    col_ws = [2.40, prim.CONTENT_W - 2.40]
    row_hs: list[float] = []
    for _k, v, _u in entries:
        n_lines = max(1, prim.estimate_wrapped_lines(v, col_ws[1] - 0.30, 10.4, bold=False))
        row_hs.append(min(1.10, max(0.50, 0.24 + n_lines * 0.26)))

    avail_h = 6.32 - y_tbl
    total_h = sum(row_hs)
    if total_h > avail_h:
        scale = avail_h / total_h
        row_hs = [round(rh * scale, 4) for rh in row_hs]
        total_h = sum(row_hs)

    tbl_shape = slide.shapes.add_table(
        len(entries),
        2,
        Inches(prim.X_LEFT),
        Inches(y_tbl),
        Inches(prim.CONTENT_W),
        Inches(total_h),
    )
    tbl = tbl_shape.table
    tbl.columns[0].width = Inches(col_ws[0])
    tbl.columns[1].width = Inches(col_ws[1])
    tblPr = tbl._tbl.tblPr
    tblPr.set("firstRow", "0")
    tblPr.set("bandRow", "0")

    y_cur = y_tbl
    for ri, ((k, v, u), rh) in enumerate(zip(entries, row_hs)):
        tbl.rows[ri].height = Inches(rh)
        top_b = prim.NAVY if ri == 0 else None
        top_pt = 1.2 if ri == 0 else 0.0
        bot_b = prim.NAVY if ri == len(entries) - 1 else prim.BORDER_LIGHT
        bot_pt = 1.2 if ri == len(entries) - 1 else 0.6

        c0 = tbl.cell(ri, 0)
        c0.vertical_anchor = MSO_ANCHOR.MIDDLE
        c0.fill.solid()
        c0.fill.fore_color.rgb = prim.rgb(prim.HEADER_BG)
        prim.set_cell_borders(c0, top_hex=top_b, bottom_hex=bot_b, top_pt=top_pt, bottom_pt=bot_pt)
        prim.populate_text_frame(
            c0.text_frame,
            [{"runs": [(k, 10.2, True, prim.NAVY)], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.14,
            margin_tb=0.04,
            word_wrap=False,
        )

        c1 = tbl.cell(ri, 1)
        c1.vertical_anchor = MSO_ANCHOR.MIDDLE
        c1.fill.solid()
        c1.fill.fore_color.rgb = prim.rgb(prim.WHITE)
        prim.set_cell_borders(c1, top_hex=top_b, bottom_hex=bot_b, top_pt=top_pt, bottom_pt=bot_pt)
        is_link = bool(u and u.startswith(("http://", "https://")))
        v_disp = prim.format_short_url_label(v, max_len=76) if is_link else v
        v_col = prim.BLUE if is_link else prim.TEXT_MAIN
        v_run = (v_disp, 10.2, is_link, v_col, u if is_link else None)
        prim.populate_text_frame(
            c1.text_frame,
            [{"runs": [v_run], "align": PP_ALIGN.LEFT, "line_spacing": 1.18}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.14,
            margin_tb=0.04,
            word_wrap=True,
        )
        if is_link:
            pdf_uri_records.append({"url": u, "rect_in": (prim.X_LEFT + col_ws[0], y_cur, col_ws[1], rh)})
        y_cur += rh

    return "evidence_table", []


def _render_excerpt_panel(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    img_path: Path,
    item: dict[str, Any],
    pdf_uri_records: list[dict[str, Any]],
) -> list[str]:
    if not img_path.is_file():
        raise FileNotFoundError(f"Excerpt image not found for {item['id']}: {img_path}")
    with Image.open(img_path) as im:
        img_w_px, img_h_px = im.size
    if img_w_px <= 0 or img_h_px <= 0:
        raise ValueError(f"Invalid excerpt image dimensions for {item['id']}: {img_path}")

    hdr_title = f"原資料抜粋：{item['source']}" if item["source"] else "原資料抜粋"
    prim.add_section_header(slide, x, y, w, hdr_title, right_meta=item["locator"], rule_color=prim.BLUE)

    has_url = item["url"].startswith(("http://", "https://"))
    img_top = y + 0.36
    img_avail_h = max(h - (0.64 if has_url else 0.40), 1.40)

    scale = min(w / img_w_px, img_avail_h / img_h_px)
    draw_w = img_w_px * scale
    draw_h = img_h_px * scale
    dx = x
    dy = img_top + (img_avail_h - draw_h) / 2.0

    # Subtle framing border behind excerpt image
    prim.add_rect(slide, dx, dy, draw_w, draw_h, fill_hex=None, line_hex=prim.BORDER, line_pt=0.75)
    slide.shapes.add_picture(str(img_path), Inches(dx), Inches(dy), Inches(draw_w), Inches(draw_h))

    if has_url:
        url_disp = prim.format_short_url_label(item["url"], max_len=64)
        u_pt = prim.fit_pt(f"原典URL：{url_disp}", w, 7.8, bold=False, min_pt=6.8)
        prim.add_linked_textbox(
            slide, x, y + h - 0.24, w, 0.24,
            [("原典URL：", u_pt, False, prim.TEXT_MUTED, None), (url_disp, u_pt, True, prim.BLUE, item["url"])],
            word_wrap=False,
        )
        pdf_uri_records.append({"url": item["url"], "rect_in": (x, y + h - 0.24, w, 0.24)})

    return [f"- 原資料抜粋画像: {img_path}"]


def render_fact_body(
    slide,
    item: dict[str, Any],
    body_top: float,
    pdf_uri_records: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    body_bot = 6.36
    body_h = body_bot - body_top
    visual = item.get("visual") or {}
    vtype = str(visual.get("type") or "").strip().lower()

    if not vtype:
        return _render_evidence_only_body(slide, item, body_top, pdf_uri_records)

    if vtype == "pl":
        return pl_mod.render_pl_visual(slide, visual, body_top)

    if vtype in ("bar", "line"):
        labels = [str(x) for x in visual.get("labels", [])]
        values = [float(x) for x in visual.get("values", [])]
        unit = str(visual.get("unit") or "")
        chart_title = str(visual.get("title") or item["display_label"])
        left_w = 7.85
        right_x = prim.X_LEFT + left_w + 0.30
        right_w = prim.SLIDE_W - prim.MARGIN_X - right_x

        if vtype == "bar":
            md_lines = pl_mod.render_bar_chart(slide, prim.X_LEFT, body_top, left_w, body_h, chart_title, labels, values, unit)
        else:
            md_lines = pl_mod.render_line_chart(slide, prim.X_LEFT, body_top, left_w, body_h, chart_title, labels, values, unit)
        _add_evidence_side_panel(slide, right_x, body_top, right_w, body_h, item, pdf_uri_records)
        return vtype, md_lines

    if vtype == "excerpt":
        raw_path = str(visual.get("path") or "").strip()
        if not raw_path:
            raise ValueError(f"Item {item['id']} excerpt visual requires non-empty 'path'.")
        img_path = Path(raw_path).expanduser()
        left_w = 7.75
        right_x = prim.X_LEFT + left_w + 0.30
        right_w = prim.SLIDE_W - prim.MARGIN_X - right_x
        md_lines = _render_excerpt_panel(slide, prim.X_LEFT, body_top, left_w, body_h, img_path, item, pdf_uri_records)
        _add_evidence_side_panel(slide, right_x, body_top, right_w, body_h, item, pdf_uri_records)
        return "excerpt", md_lines

    raise ValueError(f"Unsupported visual type {vtype!r} on item {item['id']}")


# ---------------------------------------------------------------------------
# Deck Planning & Full Build Pipeline
# ---------------------------------------------------------------------------
def _plan_slides(sections: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, int]:
    """
    Pre-plan exact physical page numbers for all navigation (with pagination) and content slides.
    Returns (branch_plans, total_nav_slides, total_pages).
    """
    plans: list[dict[str, Any]] = []
    cur_page = 1
    total_nav = 0

    for sec in sections:
        for br in sec["branches"]:
            items = br["items"]
            chunks = [items[i : i + NAV_ITEMS_PER_PAGE] for i in range(0, len(items), NAV_ITEMS_PER_PAGE)]
            n_chunks = len(chunks)

            nav_pages = [cur_page + c for c in range(n_chunks)]
            cur_page += n_chunks
            total_nav += n_chunks

            item_pages: list[tuple[dict[str, Any], int]] = []
            for it in items:
                item_pages.append((it, cur_page))
                cur_page += 1

            chunked_item_pages: list[tuple[int, list[tuple[dict[str, Any], int]]]] = []
            offset = 0
            for c_idx, chunk in enumerate(chunks):
                chunked_item_pages.append((nav_pages[c_idx], item_pages[offset : offset + len(chunk)]))
                offset += len(chunk)

            plans.append(
                {
                    "sec": sec,
                    "br": br,
                    "nav_chunks": chunked_item_pages,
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

            p_start, p_end = chunk_ip[0][1], chunk_ip[-1][1]
            range_s = f"p.{p_start}" if p_start == p_end else f"p.{p_start}〜{p_end}"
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
