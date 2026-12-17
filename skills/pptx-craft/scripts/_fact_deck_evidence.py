"""Generalized editorial body renderers for fact, numeric, timeline, flow, excerpt, and question slides."""
from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from PIL import Image
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches

import _fact_deck_primitives as prim


BODY_BOTTOM = 6.36


# ---------------------------------------------------------------------------
# Numeric Parsing & Formatting
# ---------------------------------------------------------------------------
def parse_optional_number(raw: Any, item_id: str) -> Decimal | None:
    """Parse optional item.number into Decimal; reject booleans and non-finite values."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError(f"Item {item_id}.number must be numeric, not boolean.")
    if isinstance(raw, (int, Decimal)):
        d = Decimal(raw)
    elif isinstance(raw, float):
        if not math.isfinite(raw):
            raise ValueError(f"Item {item_id}.number must be a finite number.")
        d = Decimal(str(raw))
    elif isinstance(raw, str):
        cleaned = raw.strip().replace(",", "")
        if not cleaned:
            return None
        try:
            d = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Item {item_id}.number is not a valid number: {raw!r}") from exc
    else:
        raise ValueError(f"Item {item_id}.number must be numeric, got {type(raw).__name__}.")
    if not d.is_finite():
        raise ValueError(f"Item {item_id}.number must be finite.")
    return d


def format_hero_number(val: Decimal) -> str:
    """Format Decimal with thousands commas and minus sign without float noise."""
    if val == 0:
        return "0"
    sign = "−" if val < 0 else ""
    mag = abs(val)
    if mag == mag.to_integral_value():
        return f"{sign}{int(mag):,}"
    norm = format(mag.normalize(), "f")
    if "." in norm:
        int_part, frac_part = norm.split(".", 1)
        frac_part = frac_part.rstrip("0")
        if frac_part:
            return f"{sign}{int(int_part):,}.{frac_part}"
        return f"{sign}{int(int_part):,}"
    return f"{sign}{int(norm):,}"


# ---------------------------------------------------------------------------
# Conservative Line Measurement & Auto-Fit (Never Silently Truncate)
# ---------------------------------------------------------------------------
def estimate_lines_safe(
    text: str,
    width_in: float,
    size_pt: float,
    *,
    bold: bool = False,
    margin_lr: float = 0.0,
) -> int:
    """Estimate wrapped lines conservatively for LibreOffice CJK kinsoku & font advances."""
    if not text:
        return 0
    inner_w = max(width_in - 2.0 * margin_lr, 0.35)
    # 9% safety cushion prevents LibreOffice line-wrap overflow relative to PIL advances.
    safe_w = max(inner_w * 0.91, 0.30)
    return max(1, prim.estimate_wrapped_lines(text, safe_w, size_pt, bold=bold))


def calc_text_height(
    text: str,
    width_in: float,
    size_pt: float,
    *,
    bold: bool = False,
    line_spacing: float = 1.24,
    margin_lr: float = 0.0,
    pad_tb: float = 0.10,
) -> float:
    lines = estimate_lines_safe(text, width_in, size_pt, bold=bold, margin_lr=margin_lr)
    return lines * (size_pt * line_spacing / 72.0) + pad_tb


def fit_font_to_box(
    text: str,
    width_in: float,
    avail_h_in: float,
    *,
    max_pt: float,
    min_pt: float = 8.4,
    hard_min_pt: float = 6.6,
    bold: bool = False,
    line_spacing: float = 1.24,
    margin_lr: float = 0.0,
    pad_tb: float = 0.10,
) -> tuple[float, float]:
    """
    Find largest font size <= max_pt whose conservatively wrapped height fits avail_h_in.
    Returns (chosen_pt, effective_line_spacing). Steps below min_pt to hard_min_pt for
    extreme long text instead of ever silently truncating characters.
    """
    if not text or avail_h_in <= 0.12:
        return min_pt, line_spacing

    sz = max_pt
    while sz >= min_pt - 1e-6:
        if calc_text_height(
            text, width_in, sz, bold=bold, line_spacing=line_spacing, margin_lr=margin_lr, pad_tb=pad_tb
        ) <= avail_h_in:
            return round(sz, 1), line_spacing
        sz = round(sz - 0.3, 1)

    # Extreme long text fallback: tighten line spacing slightly and step down to hard_min_pt.
    tight_ls = min(line_spacing, 1.14)
    sz = min_pt
    while sz >= hard_min_pt - 1e-6:
        if calc_text_height(
            text, width_in, sz, bold=bold, line_spacing=tight_ls, margin_lr=margin_lr, pad_tb=pad_tb * 0.7
        ) <= avail_h_in:
            return round(sz, 1), tight_ls
        sz = round(sz - 0.2, 1)
    return hard_min_pt, 1.08


# ---------------------------------------------------------------------------
# Mode & Chrome Coordination Helpers (Zero Duplication Guarantee)
# ---------------------------------------------------------------------------
def classify_body_mode(item: dict[str, Any]) -> str:
    if item["status"] == "疑問":
        return "question"
    visual = item.get("visual") or {}
    vtype = str(visual.get("type") or "").strip().lower()
    if vtype:
        return vtype
    if item.get("number") is not None:
        return "numeric"
    return "statement"


def body_owns_headline(item: dict[str, Any]) -> bool:
    """Statement slides render item.text as the main body hero instead of duplicating it in Row 2."""
    return classify_body_mode(item) == "statement"


def chart_uses_side_panel(item: dict[str, Any]) -> bool:
    """Show side panel beside bar/line only when unverified or carrying substantive note/formula."""
    return item["status"] != "事実" or bool(item.get("note")) or bool(item.get("calculation"))


def excerpt_uses_side_panel(item: dict[str, Any]) -> bool:
    """Use split panel for portrait/square excerpts or when unverified/note needs dedicated space."""
    if item["status"] != "事実" or bool(item.get("note")) or bool(item.get("calculation")):
        return True
    visual = item.get("visual") or {}
    raw_path = str(visual.get("path") or "").strip()
    if not raw_path:
        return False
    img_path = Path(raw_path).expanduser()
    if not img_path.is_file():
        return False
    try:
        with Image.open(img_path) as im:
            iw, ih = im.size
        if iw > 0 and ih > 0:
            return (iw / ih) < 1.38
    except OSError:
        return False
    return False


def body_renders_evidence(item: dict[str, Any]) -> bool:
    """True when the slide body itself displays source/locator/note so chrome omits duplicates."""
    mode = classify_body_mode(item)
    if mode in ("statement", "numeric", "question", "excerpt"):
        return True
    if mode in ("bar", "line"):
        # A composition chart has a total caption, but no panel for the components.
        return item.get("visual", {}).get("total") is None and chart_uses_side_panel(item)
    return False


def _note_duplicates_calculation(note: str, calculation: str) -> bool:
    if not note or not calculation:
        return False
    n_norm = "".join(note.split()).replace("算式", "").replace("：", "").replace(":", "")
    c_norm = "".join(calculation.split()).replace("算式", "").replace("：", "").replace(":", "")
    return bool(n_norm) and n_norm == c_norm


# ---------------------------------------------------------------------------
# Shared Evidence & Unverified Distinction Blocks (No Empty Metadata Tables)
# ---------------------------------------------------------------------------
def _evidence_section_title(status: str) -> tuple[str, str]:
    if status == "事実":
        return "裏付け資料", prim.BLUE
    return "情報源", prim.AMBER


def _format_evidence_lines(
    item: dict[str, Any],
    *,
    include_as_of: bool = True,
    include_unverified_row: bool = False,
) -> list[tuple[str, str, str]]:
    """
    Build non-empty structured provenance items: list of (label, value, color_hex).
    Distinguishes confirmed supporting documents from unverified claims.
    """
    is_fact = item["status"] == "事実"
    rows: list[tuple[str, str, str]] = []
    if item.get("source"):
        rows.append(("出典" if is_fact else "言及元・資料", item["source"], prim.NAVY))
    if item.get("locator"):
        rows.append(("該当箇所", item["locator"], prim.TEXT_MAIN))
    if include_as_of and item.get("as_of"):
        rows.append(("対象時点", item["as_of"], prim.TEXT_MAIN))

    if not is_fact and include_unverified_row:
        rows.append(("確認状態", "未検証・一次資料による裏付け未確認", prim.AMBER))
    elif not rows:
        rows.append(("裏付け情報" if is_fact else "言及元・資料", "未記録", prim.TEXT_MUTED))
    return rows


def _render_evidence_paragraphs(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    item: dict[str, Any],
    *,
    include_as_of: bool = True,
    include_note: bool = False,
    include_calculation: bool = False,
    max_pt: float = 10.6,
    margin_lr: float = 0.0,
) -> None:
    """Render structured non-empty provenance lines cleanly without table chrome or blank dashes."""
    rows = _format_evidence_lines(item, include_as_of=include_as_of)
    calc_txt = item.get("calculation", "") if include_calculation else ""
    note_txt = item.get("note", "") if include_note else ""
    if calc_txt:
        rows.append(("算出式", calc_txt, prim.NAVY))
    if note_txt:
        rows.append(("留意点", note_txt, prim.TEXT_MAIN))

    joined = "\n".join(f"{k}：{v}" for k, v, _ in rows)
    pt, ls = fit_font_to_box(
        joined,
        w,
        max(h - 0.04, 0.30),
        max_pt=max_pt,
        min_pt=8.2,
        line_spacing=1.24,
        margin_lr=margin_lr,
        pad_tb=0.06 + max(len(rows) - 1, 0) * 0.05,
    )
    space_after = 6 if pt >= 9.6 else 3
    paras: list[dict[str, Any]] = []
    for k, v, col in rows:
        is_warn = col == prim.AMBER
        paras.append(
            {
                "runs": [
                    (f"{k}：", pt, True, prim.AMBER if is_warn else prim.NAVY),
                    (v, pt, is_warn or k == "出典", col),
                ],
                "align": PP_ALIGN.LEFT,
                "space_after": space_after,
                "line_spacing": ls,
            }
        )
    prim.add_textbox(
        slide,
        x,
        y,
        w,
        max(h, 0.30),
        paras,
        vertical_anchor=MSO_ANCHOR.TOP,
        margin_lr=margin_lr,
    )


# ---------------------------------------------------------------------------
# 1. Statement Fact / Unverified Body (Replaces Metadata-Table Fallback)
# ---------------------------------------------------------------------------
def render_statement_body(
    slide,
    item: dict[str, Any],
    body_top: float,
) -> tuple[str, list[str]]:
    """
    Hero layout for text-centered facts and unverified claims (no visual, no number).
    Foregrounds the fact statement itself and pairs it with clean supporting evidence.
    """
    is_fact = item["status"] == "事実"
    avail_h = BODY_BOTTOM - body_top
    text = item["text"]
    note_txt = item.get("note", "")
    calc_txt = item.get("calculation", "")
    has_extra = bool(note_txt or calc_txt)

    # Estimate how much vertical space the lower provenance strip needs.
    ev_rows = _format_evidence_lines(item, include_as_of=False, include_unverified_row=False)
    ev_preview = "\n".join(f"{k}：{v}" for k, v, _ in ev_rows)
    col_gap = 0.40
    if has_extra:
        left_ev_w = prim.CONTENT_W * 0.54
        right_ev_w = prim.CONTENT_W - left_ev_w - col_gap
        ev_need = calc_text_height(ev_preview, left_ev_w, 10.2, line_spacing=1.24, pad_tb=0.14) + 0.06 * len(ev_rows)
        extra_str = "\n".join(p for p in (calc_txt, note_txt) if p)
        ex_need = calc_text_height(extra_str, right_ev_w, 10.2, line_spacing=1.24, pad_tb=0.14)
        lower_need = max(ev_need, ex_need, 0.88) + 0.40
    else:
        ev_need = calc_text_height(ev_preview, prim.CONTENT_W, 10.4, line_spacing=1.24, pad_tb=0.14) + 0.05 * len(ev_rows)
        lower_need = max(ev_need, 0.82) + 0.40

    # Size the hero card tautly to its text so short statements never float inside giant empty boxes.
    n_chars = len(text)
    if n_chars <= 50:
        max_hero_pt = 22.0
        hero_bold = True
    elif n_chars <= 130:
        max_hero_pt = 17.0
        hero_bold = True
    elif n_chars <= 260:
        max_hero_pt = 13.8
        hero_bold = False
    else:
        max_hero_pt = 12.0
        hero_bold = False

    inner_pad_lr = 0.28
    inner_pad_tb = 0.22
    unv_banner_h = 0.44 if not is_fact else 0.0
    gap_y = 0.36

    if n_chars >= 260:
        min_lower = min(lower_need, max(1.15, avail_h * 0.28))
    elif n_chars >= 120:
        min_lower = min(lower_need, max(1.25, avail_h * 0.34))
    else:
        min_lower = min(max(lower_need, 1.20), avail_h * 0.42)

    max_card_h = max(avail_h - min_lower - gap_y - 0.36, 1.40)
    desired_ls = 1.34 if max_hero_pt >= 14.0 else 1.26
    est_txt_h = calc_text_height(
        text, prim.CONTENT_W, max_hero_pt, bold=hero_bold, line_spacing=desired_ls, margin_lr=inner_pad_lr, pad_tb=0.10
    )
    taut_card_h = est_txt_h + 2.0 * inner_pad_tb + unv_banner_h + 0.44
    card_h = min(max(taut_card_h, 1.65 if is_fact else 1.95), max_card_h)

    # Upper Hero Section
    hero_hdr = item["label"]
    hero_accent = prim.BLUE if is_fact else prim.AMBER
    right_meta = (
        f"対象時点：{item['as_of']}"
        if item.get("as_of")
        else ("" if is_fact else "一次資料の裏付け未確認")
    )
    prim.add_section_header(slide, prim.X_LEFT, body_top, prim.CONTENT_W, hero_hdr, right_meta=right_meta, rule_color=hero_accent)

    card_y = body_top + 0.36

    inner_pad_lr = 0.0
    inner_pad_tb = 0.12
    banner_h = 0.0
    txt_top = card_y + inner_pad_tb
    txt_avail_h = max(card_h - 2.0 * inner_pad_tb - banner_h, 0.70)

    hero_pt, hero_ls = fit_font_to_box(
        text,
        prim.CONTENT_W,
        txt_avail_h,
        max_pt=max_hero_pt,
        min_pt=9.2,
        hard_min_pt=6.8,
        bold=hero_bold,
        line_spacing=desired_ls,
        margin_lr=inner_pad_lr,
        pad_tb=0.06,
    )
    anchor = MSO_ANCHOR.MIDDLE if estimate_lines_safe(text, prim.CONTENT_W, hero_pt, bold=hero_bold, margin_lr=inner_pad_lr) <= 5 else MSO_ANCHOR.TOP
    prim.add_textbox(
        slide,
        prim.X_LEFT,
        txt_top,
        prim.CONTENT_W,
        txt_avail_h,
        [
            {
                "runs": [(text, hero_pt, hero_bold, prim.NAVY if is_fact else prim.TEXT_MAIN)],
                "align": PP_ALIGN.LEFT,
                "line_spacing": hero_ls,
            }
        ],
        vertical_anchor=anchor,
        margin_lr=inner_pad_lr,
    )

    # Lower Supporting Evidence & Optional Note / Calculation Area
    low_y = card_y + card_h + gap_y
    low_avail_h = max(BODY_BOTTOM - low_y, 0.90)
    ev_title, ev_col = _evidence_section_title(item["status"])

    if has_extra:
        left_w = prim.CONTENT_W * 0.54
        right_x = prim.X_LEFT + left_w + col_gap
        right_w = prim.CONTENT_W - left_w - col_gap

        prim.add_section_header(slide, prim.X_LEFT, low_y, left_w, ev_title, rule_color=ev_col)
        _render_evidence_paragraphs(
            slide,
            prim.X_LEFT,
            low_y + 0.36,
            left_w,
            low_avail_h - 0.36,
            item,
            include_as_of=False,
            max_pt=10.4,
        )

        extra_hdr = "算出式・補足" if (calc_txt and note_txt) else ("算出式" if calc_txt else "補足" if is_fact else "未確認の点")
        prim.add_section_header(slide, right_x, low_y, right_w, extra_hdr, rule_color=prim.NAVY if is_fact else prim.AMBER)
        extra_paras: list[dict[str, Any]] = []
        extra_joined = "\n".join(p for p in (calc_txt, note_txt) if p)
        ex_pt, ex_ls = fit_font_to_box(
            extra_joined,
            right_w,
            low_avail_h - 0.38,
            max_pt=10.4,
            min_pt=8.2,
            line_spacing=1.24,
            pad_tb=0.08,
        )
        if calc_txt:
            extra_paras.append(
                {
                    "runs": [("算式：", ex_pt, True, prim.BLUE if is_fact else prim.AMBER), (calc_txt, ex_pt, True, prim.NAVY)],
                    "align": PP_ALIGN.LEFT,
                    "space_after": 6 if note_txt else 0,
                    "line_spacing": ex_ls,
                }
            )
        if note_txt:
            extra_paras.append(
                {
                    "runs": [(note_txt, ex_pt, False, prim.TEXT_MAIN)],
                    "align": PP_ALIGN.LEFT,
                    "line_spacing": ex_ls,
                }
            )
        prim.add_textbox(
            slide,
            right_x,
            low_y + 0.36,
            right_w,
            low_avail_h - 0.36,
            extra_paras,
            vertical_anchor=MSO_ANCHOR.TOP,
        )
    else:
        prim.add_section_header(slide, prim.X_LEFT, low_y, prim.CONTENT_W, ev_title, rule_color=ev_col)
        _render_evidence_paragraphs(
            slide,
            prim.X_LEFT,
            low_y + 0.36,
            prim.CONTENT_W,
            low_avail_h - 0.36,
            item,
            include_as_of=False,
            max_pt=10.6,
        )

    return "statement", []


# ---------------------------------------------------------------------------
# 2. Numeric Hero Body (item.number + item.unit + optional item.calculation)
# ---------------------------------------------------------------------------
def render_numeric_body(
    slide,
    item: dict[str, Any],
    body_top: float,
) -> tuple[str, list[str]]:
    """
    Number-led editorial slide when visual is omitted and item.number is provided.
    Displays the formatted numeral and unit prominently, paired with calculation formula
    (when present) and structured supporting evidence.
    """
    is_fact = item["status"] == "事実"
    accent = prim.BLUE if is_fact else prim.AMBER
    avail_h = BODY_BOTTOM - body_top

    num_dec: Decimal = item["number"]
    num_str = format_hero_number(num_dec)
    unit_str = item.get("unit", "")
    calc_str = item.get("calculation", "")
    note_str = item.get("note", "")

    col_gap = 0.44
    left_w = 6.50
    right_x = prim.X_LEFT + left_w + col_gap
    right_w = prim.CONTENT_W - left_w - col_gap

    # Left Column: Hero Numeral Stage (taut height so the numeral never floats inside an oversized box)
    left_hdr = "確認済み数値" if is_fact else "未検証数値"
    left_meta = f"対象時点：{item['as_of']}" if item.get("as_of") else ("" if is_fact else "一次資料の裏付け未確認")
    prim.add_section_header(slide, prim.X_LEFT, body_top, left_w, left_hdr, right_meta=left_meta, rule_color=accent)

    pad_x = 0.28
    max_stage_h = max(avail_h - 0.36, 2.00)

    # Pre-measure calculation strip height to size the hero stage cleanly.
    calc_box_h = 0.0
    if calc_str:
        calc_inner_w = left_w - 2.0 * pad_x - 0.28
        calc_pt, calc_ls = fit_font_to_box(
            calc_str,
            calc_inner_w,
            min(max_stage_h * 0.45, 1.55),
            max_pt=12.6,
            min_pt=8.8,
            bold=True,
            line_spacing=1.22,
            pad_tb=0.10,
        )
        needed_ch = calc_text_height(calc_str, calc_inner_w, calc_pt, bold=True, line_spacing=calc_ls, pad_tb=0.14)
        calc_box_h = min(max(needed_ch + 0.34, 0.78), max_stage_h * 0.48)
    else:
        calc_pt, calc_ls = 12.0, 1.20

    unv_h = 0.46 if not is_fact else 0.0
    taut_stage_h = unv_h + 1.55 + (calc_box_h + 0.34 if calc_str else 0.24)
    stage_h = min(max(taut_stage_h, 1.85), max_stage_h)
    stage_y = body_top + 0.36

    stage_fill = prim.BLUE_TINT_SOFT if is_fact else prim.AMBER_TINT
    stage_line = prim.BLUE_BORDER_SOFT if is_fact else prim.AMBER_BORDER_SOFT
    prim.add_rect(
        slide,
        prim.X_LEFT,
        stage_y,
        left_w,
        stage_h,
        fill_hex=stage_fill,
        line_hex=stage_line,
        line_pt=0.85 if is_fact else 1.05,
        rounded=True,
        corner_adj=0.05,
    )

    # Unverified caution strip inside hero stage (only for unverified claims; avoids label repetition)
    eyebrow_bottom = stage_y + 0.14
    if not is_fact:
        eyebrow_y = stage_y + 0.14
        eyebrow_h = 0.28
        prim.add_textbox(
            slide,
            prim.X_LEFT,
            eyebrow_y,
            left_w,
            eyebrow_h,
            [
                {
                    "runs": [
                        ("未検証　", 9.6, True, prim.AMBER),
                        ("一次資料による裏付けが取れていない数値。", 9.4, False, prim.AMBER),
                    ],
                    "align": PP_ALIGN.LEFT,
                }
            ],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=pad_x,
            word_wrap=False,
        )
        prim.add_hline(
            slide,
            prim.X_LEFT + pad_x,
            eyebrow_y + eyebrow_h + 0.06,
            left_w - 2.0 * pad_x,
            color_hex=prim.AMBER_BORDER_SOFT,
            thickness_pt=0.65,
        )
        eyebrow_bottom = eyebrow_y + eyebrow_h + 0.12

    # Big Numeral + Unit centered in remaining hero region
    num_region_top = eyebrow_bottom + 0.04
    num_region_bot = stage_y + stage_h - (calc_box_h + 0.22 if calc_str else 0.16)
    num_region_h = max(num_region_bot - num_region_top, 1.05)

    # Fit number + unit cleanly on a single line across left_w - 2*pad_x
    max_num_w = left_w - 2.0 * pad_x
    num_pt = 60.0
    unit_pt = 23.0
    while num_pt > 24.0:
        unit_pt = round(max(13.0, num_pt * 0.38), 1)
        total_w = prim.measure_text_in(num_str, num_pt, bold=True)
        if unit_str:
            total_w += prim.measure_text_in(" " + unit_str, unit_pt, bold=True)
        if total_w <= max_num_w - 0.12:
            break
        num_pt = round(num_pt - 2.0, 1)

    num_runs: list[tuple[str, float, bool, str]] = [(num_str, num_pt, True, accent)]
    if unit_str:
        num_runs.append((" " + unit_str, unit_pt, True, prim.NAVY if is_fact else prim.AMBER))

    prim.add_textbox(
        slide,
        prim.X_LEFT,
        num_region_top,
        left_w,
        num_region_h,
        [{"runs": num_runs, "align": PP_ALIGN.LEFT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        margin_lr=pad_x,
        word_wrap=False,
    )

    # Render Calculation Formula Strip if provided
    if calc_str:
        calc_y = stage_y + stage_h - calc_box_h - 0.18
        prim.add_rect(
            slide,
            prim.X_LEFT + pad_x,
            calc_y,
            left_w - 2.0 * pad_x,
            calc_box_h,
            fill_hex=prim.WHITE,
            line_hex=prim.BLUE_BORDER if is_fact else prim.AMBER_BORDER_SOFT,
            line_pt=0.75,
            rounded=True,
            corner_adj=0.06,
        )
        prim.add_textbox(
            slide,
            prim.X_LEFT + pad_x,
            calc_y + 0.08,
            left_w - 2.0 * pad_x,
            0.22,
            [{"runs": [("算出式", 8.8, True, accent)], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.16,
            word_wrap=False,
        )
        prim.add_textbox(
            slide,
            prim.X_LEFT + pad_x,
            calc_y + 0.30,
            left_w - 2.0 * pad_x,
            max(calc_box_h - 0.36, 0.34),
            [{"runs": [(calc_str, calc_pt, True, prim.NAVY)], "align": PP_ALIGN.LEFT, "line_spacing": calc_ls}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.16,
        )

    # Right Column: Supporting Evidence / Unverified Source
    ev_title, ev_col = _evidence_section_title(item["status"])
    prim.add_section_header(slide, right_x, body_top, right_w, ev_title, rule_color=ev_col)
    ev_item = dict(item)
    ev_item["note"] = note_str
    _render_evidence_paragraphs(
        slide,
        right_x,
        body_top + 0.38,
        right_w,
        max(avail_h - 0.40, 1.40),
        ev_item,
        include_as_of=False,
        include_note=bool(note_str),
        include_calculation=False,
        max_pt=10.6,
    )

    md_lines = [f"- 主要数値: {num_str}{unit_str}"]
    if calc_str:
        md_lines.append(f"- 算出式: {calc_str}")
    return "numeric", md_lines


# ---------------------------------------------------------------------------
# 3. Timeline Visual (visual.type = 'timeline', Confirmed Facts Only)
# ---------------------------------------------------------------------------
def _validate_steps_visual(item: dict[str, Any], vtype: str) -> tuple[list[dict[str, Any]], str, str]:
    if item["status"] != "事実":
        raise ValueError(
            f"Item {item['id']}: visual.type={vtype!r} is only allowed for confirmed facts (status='事実'), "
            f"got status={item['status']!r}."
        )
    visual = item.get("visual") or {}
    raw_steps = visual.get("steps")
    if not isinstance(raw_steps, list) or not (2 <= len(raw_steps) <= 5):
        raise ValueError(
            f"Item {item['id']}: visual.type={vtype!r} requires visual.steps with 2 to 5 entries."
        )
    steps: list[dict[str, Any]] = []
    for idx, st in enumerate(raw_steps):
        if not isinstance(st, dict):
            raise ValueError(f"Item {item['id']}: visual.steps[{idx}] must be an object.")
        lbl = str(st.get("label") or "").strip()
        txt = str(st.get("text") or "").strip()
        if not lbl or not txt:
            raise ValueError(f"Item {item['id']}: visual.steps[{idx}] requires non-empty 'label' and 'text'.")
        steps.append({"label": lbl, "text": txt, "highlight": bool(st.get("highlight", False))})

    direction = str(visual.get("direction") or "auto").strip().lower()
    if direction not in ("auto", "horizontal", "vertical"):
        raise ValueError(
            f"Item {item['id']}: visual.direction must be 'auto', 'horizontal', or 'vertical', got {direction!r}."
        )
    title = str(visual.get("title") or "").strip()
    return steps, direction, title


def render_timeline_body(
    slide,
    item: dict[str, Any],
    body_top: float,
    bottom_y: float = BODY_BOTTOM,
) -> tuple[str, list[str]]:
    """
    Render confirmed-fact chronological timeline from visual.steps (2..5 items).
    Auto-selects horizontal (left-to-right) or vertical (top-to-bottom) to preserve readability.
    """
    steps, direction, custom_title = _validate_steps_visual(item, "timeline")
    n = len(steps)
    avail_h = bottom_y - body_top

    has_distinct_title = bool(custom_title and custom_title != item["text"] and custom_title != item["label"])
    if has_distinct_title:
        prim.add_section_header(slide, prim.X_LEFT, body_top, prim.CONTENT_W, custom_title, right_meta="", rule_color=prim.NAVY)
        area_top = body_top + 0.36
    else:
        prim.add_hline(slide, prim.X_LEFT, body_top, prim.CONTENT_W, color_hex=prim.NAVY, thickness_pt=1.0)
        area_top = body_top + 0.14
    area_h = max(bottom_y - area_top, 1.80)

    max_txt_len = max(len(s["text"]) for s in steps)
    max_lbl_len = max(len(s["label"]) for s in steps)
    if direction == "horizontal":
        use_horizontal = True
    elif direction == "vertical":
        use_horizontal = False
    else:
        use_horizontal = (n <= 4 and max_txt_len <= 64 and max_lbl_len <= 16)

    if use_horizontal:
        _render_timeline_horizontal(slide, steps, area_top, area_h)
    else:
        _render_timeline_vertical(slide, steps, area_top, area_h)

    md_lines = [f"- 時系列（{n}時点）:"]
    for st in steps:
        md_lines.append(f"  - {st['label']}: {st['text']}")
    return "timeline", md_lines


def _render_timeline_horizontal(slide, steps: list[dict[str, Any]], area_top: float, area_h: float) -> None:
    n = len(steps)
    gap = 0.24 if n <= 4 else 0.16
    col_w = (prim.CONTENT_W - gap * (n - 1)) / n

    # Size cards tautly to the tallest step text and center the timeline vertically in the body area.
    lbl_h = 0.42
    max_txt_pt = 11.4 if n <= 3 else 10.6
    max_needed_h = 1.05
    for st in steps:
        est = calc_text_height(st["text"], col_w, max_txt_pt, line_spacing=1.26, margin_lr=0.18, pad_tb=0.34)
        if est > max_needed_h:
            max_needed_h = est

    max_card_h = max(area_h - lbl_h - 0.56, 1.40)
    card_h = min(max(max_needed_h + 0.30, 1.55), max_card_h)
    group_h = lbl_h + 0.48 + card_h
    group_top = area_top + min(max((area_h - group_h) * 0.16, 0.08), 0.30)

    rail_y = group_top + lbl_h + 0.22
    card_top = rail_y + 0.26

    centers_x = [prim.X_LEFT + i * (col_w + gap) + col_w / 2.0 for i in range(n)]

    # Main horizontal spine rail connecting first node to last node
    prim.add_line(slide, centers_x[0], rail_y, centers_x[-1], rail_y, color_hex=prim.BLUE_BORDER, width_pt=2.2)

    for idx, st in enumerate(steps):
        cx = centers_x[idx]
        col_x = prim.X_LEFT + idx * (col_w + gap)
        is_hi = st["highlight"] or (idx == n - 1 and not any(x["highlight"] for x in steps))

        # Period / date label above the rail
        l_pt, l_ls = fit_font_to_box(
            st["label"], col_w, lbl_h, max_pt=16.0, min_pt=8.8, bold=True, line_spacing=1.12, pad_tb=0.04
        )
        prim.add_textbox(
            slide,
            col_x,
            group_top,
            col_w,
            lbl_h,
            [{"runs": [(st["label"], l_pt, True, prim.BLUE if is_hi else prim.NAVY)], "align": PP_ALIGN.CENTER, "line_spacing": l_ls}],
            vertical_anchor=MSO_ANCHOR.BOTTOM,
        )

        # Vertical stem from rail to event card
        prim.add_line(slide, cx, rail_y, cx, card_top, color_hex=prim.BLUE if is_hi else prim.BORDER, width_pt=1.2)
        # Milestone dot on rail
        prim.add_oval_marker(slide, cx, rail_y, radius_in=0.085 if is_hi else 0.072, fill_hex=prim.BLUE if is_hi else prim.SLATE_MED)

        t_pt, t_ls = fit_font_to_box(
            st["text"],
            col_w,
            card_h - 0.24,
            max_pt=14.0 if n <= 3 else 10.6,
            min_pt=8.4,
            hard_min_pt=6.8,
            line_spacing=1.26,
            margin_lr=0.16,
            pad_tb=0.08,
        )
        prim.add_textbox(
            slide,
            col_x,
            card_top + 0.12,
            col_w,
            card_h - 0.24,
            [{"runs": [(st["text"], t_pt, False, prim.TEXT_MAIN)], "align": PP_ALIGN.CENTER, "line_spacing": t_ls}],
            vertical_anchor=MSO_ANCHOR.TOP,
            margin_lr=0.16,
        )


def _render_timeline_vertical(slide, steps: list[dict[str, Any]], area_top: float, area_h: float) -> None:
    n = len(steps)
    lbl_w = 2.35
    spine_x = prim.X_LEFT + lbl_w + 0.34
    txt_x = spine_x + 0.36
    txt_w = prim.X_LEFT + prim.CONTENT_W - txt_x

    # Weight vertical row height by estimated lines so long steps get proportionally more space.
    weights = [max(1.5, float(estimate_lines_safe(s["text"], txt_w, 11.2))) for s in steps]
    total_w = sum(weights)
    row_gap = 0.12
    usable_h = max(area_h - row_gap * (n - 1), 1.60)
    row_hs = [max(usable_h * (w / total_w), 0.56) for w in weights]
    scale = usable_h / sum(row_hs)
    row_hs = [h * scale for h in row_hs]

    row_tops: list[float] = []
    cur_y = area_top
    for rh in row_hs:
        row_tops.append(cur_y)
        cur_y += rh + row_gap

    dot_ys = [rt + rh / 2.0 for rt, rh in zip(row_tops, row_hs)]
    if n > 1:
        prim.add_line(slide, spine_x, dot_ys[0], spine_x, dot_ys[-1], color_hex=prim.BLUE_BORDER, width_pt=2.0)

    has_explicit_hi = any(s["highlight"] for s in steps)
    for idx, (st, rt, rh, dy) in enumerate(zip(steps, row_tops, row_hs, dot_ys)):
        is_hi = st["highlight"] or (not has_explicit_hi and idx == n - 1)

        # Date / period label on left
        l_pt, l_ls = fit_font_to_box(
            st["label"], lbl_w, rh - 0.06, max_pt=12.0, min_pt=8.8, bold=True, line_spacing=1.14, pad_tb=0.04
        )
        prim.add_textbox(
            slide,
            prim.X_LEFT,
            rt,
            lbl_w,
            rh,
            [{"runs": [(st["label"], l_pt, True, prim.BLUE if is_hi else prim.NAVY)], "align": PP_ALIGN.RIGHT, "line_spacing": l_ls}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
        )

        # Milestone marker on vertical spine
        prim.add_oval_marker(slide, spine_x, dy, radius_in=0.082 if is_hi else 0.068, fill_hex=prim.BLUE if is_hi else prim.SLATE_MED)

        # Event text on right (subtle highlight background on highlighted milestone)
        if is_hi:
            prim.add_rect(
                slide,
                txt_x,
                rt + 0.02,
                txt_w,
                rh - 0.04,
                fill_hex=prim.BLUE_TINT_SOFT,
                line_hex=prim.BLUE_BORDER_SOFT,
                line_pt=0.75,
                rounded=True,
                corner_adj=0.06,
            )
        inner_lr = 0.16 if is_hi else 0.04
        t_pt, t_ls = fit_font_to_box(
            st["text"],
            txt_w,
            rh - 0.12,
            max_pt=11.8 if n <= 4 else 11.0,
            min_pt=8.4,
            hard_min_pt=6.8,
            line_spacing=1.24,
            margin_lr=inner_lr,
            pad_tb=0.06,
        )
        prim.add_textbox(
            slide,
            txt_x,
            rt + 0.04,
            txt_w,
            rh - 0.08,
            [{"runs": [(st["text"], t_pt, is_hi and len(st["text"]) <= 80, prim.NAVY if is_hi else prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT, "line_spacing": t_ls}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=inner_lr,
        )

        if idx < n - 1:
            sep_y = rt + rh + row_gap / 2.0
            prim.add_hline(slide, txt_x, sep_y, txt_w, color_hex=prim.BORDER_LIGHT, thickness_pt=0.6)


# ---------------------------------------------------------------------------
# 4. Process Flow Visual (visual.type = 'flow', Confirmed Facts Only)
# ---------------------------------------------------------------------------
def _add_flow_arrow(slide, shape_type, x: float, y: float, w: float, h: float, color_hex: str = prim.BLUE) -> None:
    sh = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    sh.fill.solid()
    sh.fill.fore_color.rgb = prim.rgb(color_hex)
    sh.line.fill.background()
    sh.shadow.inherit = False


def render_flow_body(
    slide,
    item: dict[str, Any],
    body_top: float,
    bottom_y: float = BODY_BOTTOM,
) -> tuple[str, list[str]]:
    """
    Render confirmed-fact step-by-step process flow from visual.steps (2..5 items).
    Auto-selects horizontal (left-to-right) or vertical (top-to-bottom).
    """
    steps, direction, custom_title = _validate_steps_visual(item, "flow")
    n = len(steps)

    has_distinct_title = bool(custom_title and custom_title != item["text"] and custom_title != item["label"])
    if has_distinct_title:
        prim.add_section_header(slide, prim.X_LEFT, body_top, prim.CONTENT_W, custom_title, right_meta="", rule_color=prim.NAVY)
        area_top = body_top + 0.36
    else:
        prim.add_hline(slide, prim.X_LEFT, body_top, prim.CONTENT_W, color_hex=prim.NAVY, thickness_pt=1.0)
        area_top = body_top + 0.14
    area_h = max(bottom_y - area_top, 1.80)

    max_txt_len = max(len(s["text"]) for s in steps)
    max_lbl_len = max(len(s["label"]) for s in steps)
    if direction == "horizontal":
        use_horizontal = True
    elif direction == "vertical":
        use_horizontal = False
    else:
        use_horizontal = (n <= 4 and max_txt_len <= 80 and max_lbl_len <= 18)

    if use_horizontal:
        _render_flow_horizontal(slide, steps, area_top, area_h)
    else:
        _render_flow_vertical(slide, steps, area_top, area_h)

    md_lines = [f"- 工程フロー（{n}工程）:"]
    for idx, st in enumerate(steps, start=1):
        md_lines.append(f"  - {idx:02d} {st['label']}: {st['text']}")
    return "flow", md_lines


def _render_flow_horizontal(slide, steps: list[dict[str, Any]], area_top: float, area_h: float) -> None:
    n = len(steps)
    arrow_slot = 0.44 if n <= 4 else 0.32
    card_w = (prim.CONTENT_W - arrow_slot * (n - 1)) / n

    # Size card height tautly to content while leaving balanced editorial breathing room.
    max_needed = 1.45
    for st in steps:
        est = 0.80 + calc_text_height(st["text"], card_w, 11.2, line_spacing=1.26, margin_lr=0.18, pad_tb=0.26)
        if est > max_needed:
            max_needed = est
    card_h = min(max(max_needed + 0.34, 2.25), area_h - 0.10)
    card_y = area_top + 0.10

    for idx, st in enumerate(steps):
        cx = prim.X_LEFT + idx * (card_w + arrow_slot)


        # Step index & bold label at top of card
        lbl_str = st["label"]
        hdr_h = 0.54
        l_pt, l_ls = fit_font_to_box(
            f"{idx + 1:02d}　{lbl_str}",
            card_w,
            hdr_h,
            max_pt=15.0 if n <= 3 else 10.8,
            min_pt=8.4,
            bold=True,
            line_spacing=1.14,
            margin_lr=0.16,
            pad_tb=0.04,
        )
        prim.add_textbox(
            slide,
            cx,
            card_y + 0.12,
            card_w,
            hdr_h,
            [
                {
                    "runs": [
                        (f"{idx + 1:02d} ", max(l_pt - 0.8, 8.2), True, prim.BLUE),
                        (lbl_str, l_pt, True, prim.NAVY),
                    ],
                    "align": PP_ALIGN.LEFT,
                    "line_spacing": l_ls,
                }
            ],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.16,
        )

        # Thin hairline divider inside card (connector, avoids L1-10 floating bar)
        div_y = card_y + 0.12 + hdr_h + 0.06
        prim.add_hline(slide, cx + 0.16, div_y, card_w - 0.32, color_hex=prim.BLUE_BORDER_SOFT, thickness_pt=0.75)

        body_y = div_y + 0.12
        body_h = max(card_y + card_h - body_y - 0.14, 0.70)
        t_pt, t_ls = fit_font_to_box(
            st["text"],
            card_w,
            body_h,
            max_pt=13.0 if n <= 3 else 10.6,
            min_pt=8.4,
            hard_min_pt=6.8,
            line_spacing=1.26,
            margin_lr=0.16,
            pad_tb=0.06,
        )
        prim.add_textbox(
            slide,
            cx,
            body_y,
            card_w,
            body_h,
            [{"runs": [(st["text"], t_pt, False, prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT, "line_spacing": t_ls}],
            vertical_anchor=MSO_ANCHOR.TOP,
            margin_lr=0.16,
        )

        # Arrow to next step
        if idx < n - 1:
            aw = min(0.24, arrow_slot * 0.56)
            ah = 0.22
            ax = cx + card_w + (arrow_slot - aw) / 2.0
            ay = card_y + 0.39 - ah / 2.0
            _add_flow_arrow(slide, MSO_SHAPE.RIGHT_ARROW, ax, ay, aw, ah, color_hex=prim.BLUE)


def _render_flow_vertical(slide, steps: list[dict[str, Any]], area_top: float, area_h: float) -> None:
    n = len(steps)
    arrow_gap = 0.28
    lbl_col_w = 2.85
    txt_x = prim.X_LEFT + lbl_col_w + 0.22
    txt_w = prim.X_LEFT + prim.CONTENT_W - txt_x - 0.16

    weights = [max(1.3, float(estimate_lines_safe(s["text"], txt_w, 11.0))) for s in steps]
    usable_h = max(area_h - arrow_gap * (n - 1) - 0.08, 1.80)
    raw_hs = [max(usable_h * (w / sum(weights)), 0.58) for w in weights]
    scale = usable_h / sum(raw_hs)
    row_hs = [h * scale for h in raw_hs]

    cur_y = area_top
    for idx, (st, rh) in enumerate(zip(steps, row_hs)):
        is_hi = st["highlight"]
        prim.add_rect(
            slide,
            prim.X_LEFT,
            cur_y,
            prim.CONTENT_W,
            rh,
            fill_hex=prim.BLUE_TINT if is_hi else prim.BLUE_TINT_SOFT,
            line_hex=prim.BLUE if is_hi else prim.BLUE_BORDER_SOFT,
            line_pt=1.2 if is_hi else 0.80,
            rounded=True,
            corner_adj=0.08,
        )

        # Left label zone inside strip
        l_pt, l_ls = fit_font_to_box(
            f"{idx + 1:02d} {st['label']}",
            lbl_col_w,
            rh - 0.10,
            max_pt=11.4,
            min_pt=8.4,
            bold=True,
            line_spacing=1.14,
            margin_lr=0.18,
            pad_tb=0.04,
        )
        prim.add_textbox(
            slide,
            prim.X_LEFT,
            cur_y + 0.04,
            lbl_col_w,
            rh - 0.08,
            [
                {
                    "runs": [
                        (f"{idx + 1:02d}　", max(l_pt - 0.6, 8.2), True, prim.BLUE),
                        (st["label"], l_pt, True, prim.NAVY),
                    ],
                    "align": PP_ALIGN.LEFT,
                    "line_spacing": l_ls,
                }
            ],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.18,
        )

        # Subtle vertical separator inside strip
        prim.add_line(
            slide,
            prim.X_LEFT + lbl_col_w + 0.04,
            cur_y + 0.12,
            prim.X_LEFT + lbl_col_w + 0.04,
            cur_y + rh - 0.12,
            color_hex=prim.BLUE_BORDER_SOFT,
            width_pt=0.75,
        )

        # Right description zone
        t_pt, t_ls = fit_font_to_box(
            st["text"],
            txt_w,
            rh - 0.10,
            max_pt=11.0,
            min_pt=8.2,
            hard_min_pt=6.6,
            line_spacing=1.22,
            margin_lr=0.08,
            pad_tb=0.04,
        )
        prim.add_textbox(
            slide,
            txt_x,
            cur_y + 0.04,
            txt_w,
            rh - 0.08,
            [{"runs": [(st["text"], t_pt, False, prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT, "line_spacing": t_ls}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.08,
        )

        if idx < n - 1:
            aw, ah = 0.24, 0.16
            ax = prim.X_LEFT + prim.CONTENT_W / 2.0 - aw / 2.0
            ay = cur_y + rh + (arrow_gap - ah) / 2.0
            _add_flow_arrow(slide, MSO_SHAPE.DOWN_ARROW, ax, ay, aw, ah, color_hex=prim.BLUE)
        cur_y += rh + arrow_gap


# ---------------------------------------------------------------------------
# 5. Question Slide Body (Removes Empty 補足問い Area & Rearranges Cleanly)
# ---------------------------------------------------------------------------
def render_question_body(
    slide,
    br: dict[str, Any],
    item: dict[str, Any],
    body_top: float,
) -> list[str]:
    """
    Render open-question slide.
    - When questions is empty: omits 補足問い completely and lays out 確認の目的 (full-width top)
      above 調査状況 (left) and 必要資料 (right).
    - When questions is non-empty: adds full-width 補足問い tier at bottom cleanly.
    """
    avail_h = BODY_BOTTOM - body_top
    purpose_txt = item["purpose"]
    checked_txt = item["checked"]
    request_txt = item["request"]
    questions = item["questions"]
    note_txt = item.get("note", "")

    cov_line = ""
    checked_full = f"{checked_txt}\n{note_txt}\n{cov_line}" if note_txt else f"{checked_txt}\n{cov_line}"

    col_gap = 0.40
    col_w = (prim.CONTENT_W - col_gap) / 2.0
    right_x = prim.X_LEFT + col_w + col_gap

    # Compute content-driven heights
    purpose_need = max(calc_text_height(purpose_txt, prim.CONTENT_W, 11.8, line_spacing=1.26, margin_lr=0.22, pad_tb=0.28), 0.78) + 0.38
    checked_need = max(calc_text_height(checked_full, col_w, 10.8, line_spacing=1.24, pad_tb=0.16), 0.90) + 0.38
    request_need = max(calc_text_height(request_txt, col_w, 11.4, bold=True, line_spacing=1.24, margin_lr=0.20, pad_tb=0.26), 0.90) + 0.38
    mid_need = max(checked_need, request_need)

    if not questions:
        # 2-Tier Clean Layout (NO 補足問い area!)
        tier_gap = 0.30
        usable_h = avail_h - tier_gap
        purpose_h = min(max(purpose_need, 1.24), usable_h * 0.44)
        mid_h = usable_h - purpose_h
        if mid_need > mid_h and purpose_h > 1.05:
            shift = min(purpose_h - 1.05, mid_need - mid_h)
            purpose_h -= shift
            mid_h += shift

        _draw_purpose_band(slide, body_top, purpose_h, purpose_txt)
        _draw_checked_and_request_row(
            slide,
            body_top + purpose_h + tier_gap,
            mid_h,
            col_w,
            right_x,
            checked_txt,
            note_txt,
            cov_line,
            request_txt,
        )
    else:
        # 3-Tier Clean Layout: 確認の目的 -> 調査状況 | 必要資料 -> 補足問い
        tier_gap = 0.24
        usable_h = avail_h - 2.0 * tier_gap
        joined_q = "\n".join(f"{i}. {q}" for i, q in enumerate(questions, start=1))
        q_need = max(
            calc_text_height(joined_q, prim.CONTENT_W, 10.4, line_spacing=1.20, margin_lr=0.20, pad_tb=0.22)
            + max(len(questions) - 1, 0) * 0.04,
            0.82,
        ) + 0.36

        weights = [max(purpose_need, 1.02), max(mid_need, 1.28), max(q_need, 1.12)]
        total_w = sum(weights)
        if total_w <= usable_h:
            # Distribute extra room gently without awkward voids
            extra = usable_h - total_w
            purpose_h = weights[0] + extra * 0.22
            mid_h = weights[1] + extra * 0.46
            q_h = weights[2] + extra * 0.32
        else:
            scale = usable_h / total_w
            purpose_h = max(weights[0] * scale, 0.88)
            mid_h = max(weights[1] * scale, 1.05)
            q_h = max(usable_h - purpose_h - mid_h, 0.90)

        _draw_purpose_band(slide, body_top, purpose_h, purpose_txt)
        mid_y = body_top + purpose_h + tier_gap
        _draw_checked_and_request_row(
            slide, mid_y, mid_h, col_w, right_x, checked_txt, note_txt, cov_line, request_txt
        )
        q_y = mid_y + mid_h + tier_gap
        _draw_supplementary_questions_band(slide, q_y, q_h, questions)

    md_lines = [
        f"- 確認の目的: {purpose_txt}",
        f"- 調査状況: {checked_txt}",
        f"- 必要資料: {request_txt}",
    ]
    if questions:
        md_lines.append("- 補足問い:")
        for q in questions:
            md_lines.append(f"  - {q}")
    return md_lines


def _draw_purpose_band(slide, y: float, total_h: float, purpose_txt: str) -> None:
    prim.add_section_header(slide, prim.X_LEFT, y, prim.CONTENT_W, "確認の目的", rule_color=prim.NAVY)
    box_y = y + 0.34
    box_h = max(total_h - 0.34, 0.56)
    prim.add_rect(
        slide,
        prim.X_LEFT,
        box_y,
        prim.CONTENT_W,
        box_h,
        fill_hex=prim.HEADER_BG,
        line_hex=prim.BORDER_LIGHT,
        line_pt=0.75,
        rounded=True,
        corner_adj=0.06,
    )
    p_pt, p_ls = fit_font_to_box(
        purpose_txt,
        prim.CONTENT_W,
        box_h - 0.16,
        max_pt=12.4,
        min_pt=8.4,
        hard_min_pt=6.8,
        line_spacing=1.26,
        margin_lr=0.22,
        pad_tb=0.06,
    )
    prim.add_textbox(
        slide,
        prim.X_LEFT,
        box_y + 0.08,
        prim.CONTENT_W,
        box_h - 0.16,
        [{"runs": [(purpose_txt, p_pt, False, prim.NAVY)], "align": PP_ALIGN.LEFT, "line_spacing": p_ls}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        margin_lr=0.22,
    )


def _draw_checked_and_request_row(
    slide,
    y: float,
    total_h: float,
    col_w: float,
    right_x: float,
    checked_txt: str,
    note_txt: str,
    cov_line: str,
    request_txt: str,
) -> None:
    # Left: 調査状況
    prim.add_section_header(slide, prim.X_LEFT, y, col_w, "調査状況", rule_color=prim.NAVY)
    content_y = y + 0.36
    content_h = max(total_h - 0.36, 0.72)

    combined = f"{checked_txt}\n{note_txt}\n{cov_line}" if note_txt else f"{checked_txt}\n{cov_line}"
    c_pt, c_ls = fit_font_to_box(
        combined,
        col_w,
        content_h - 0.06,
        max_pt=11.2,
        min_pt=8.2,
        hard_min_pt=6.8,
        line_spacing=1.24,
        pad_tb=0.14,
    )
    checked_paras: list[dict[str, Any]] = [
        {"runs": [(checked_txt, c_pt, False, prim.TEXT_MAIN)], "align": PP_ALIGN.LEFT, "space_after": 6, "line_spacing": c_ls}
    ]
    if note_txt:
        checked_paras.append(
            {
                "runs": [("補足：", max(c_pt - 1.0, 7.6), True, prim.TEXT_MUTED), (note_txt, max(c_pt - 1.0, 7.6), False, prim.TEXT_MUTED)],
                "align": PP_ALIGN.LEFT,
                "space_after": 6,
                "line_spacing": 1.18,
            }
        )
    prim.add_textbox(
        slide,
        prim.X_LEFT,
        content_y,
        col_w,
        content_h,
        checked_paras,
        vertical_anchor=MSO_ANCHOR.TOP,
    )

    # Right: 必要資料
    prim.add_section_header(slide, right_x, y, col_w, "必要資料", rule_color=prim.AMBER)
    req_pt, req_ls = fit_font_to_box(
        request_txt,
        col_w,
        content_h - 0.22,
        max_pt=11.8,
        min_pt=8.4,
        hard_min_pt=6.8,
        bold=True,
        line_spacing=1.26,
        margin_lr=0.20,
        pad_tb=0.08,
    )
    req_needed_h = calc_text_height(request_txt, col_w, req_pt, bold=True, line_spacing=req_ls, margin_lr=0.20, pad_tb=0.34)
    # Keep card taut when short so it never looks like a vast empty beige void.
    box_h = min(content_h, max(req_needed_h, min(content_h, 1.35)))
    prim.add_rect(
        slide,
        right_x,
        content_y,
        col_w,
        box_h,
        fill_hex=prim.AMBER_TINT,
        line_hex=prim.AMBER_BORDER_SOFT,
        line_pt=0.90,
        rounded=True,
        corner_adj=0.06,
    )
    prim.add_textbox(
        slide,
        right_x,
        content_y + 0.10,
        col_w,
        max(box_h - 0.20, 0.40),
        [{"runs": [(request_txt, req_pt, True, prim.NAVY)], "align": PP_ALIGN.LEFT, "line_spacing": req_ls}],
        vertical_anchor=MSO_ANCHOR.MIDDLE if box_h <= 1.65 else MSO_ANCHOR.TOP,
        margin_lr=0.20,
    )


def _draw_supplementary_questions_band(slide, y: float, total_h: float, questions: list[str]) -> None:
    prim.add_section_header(
        slide,
        prim.X_LEFT,
        y,
        prim.CONTENT_W,
        "補足問い",
        right_meta=f"{len(questions)}件",
        rule_color=prim.AMBER,
    )
    box_y = y + 0.34
    box_h = max(total_h - 0.34, 0.56)
    prim.add_rect(
        slide,
        prim.X_LEFT,
        box_y,
        prim.CONTENT_W,
        box_h,
        fill_hex=prim.AMBER_TINT,
        line_hex=prim.AMBER_BORDER_SOFT,
        line_pt=0.85,
        rounded=True,
        corner_adj=0.05,
    )
    joined_q = "\n".join(f"{idx}. {q}" for idx, q in enumerate(questions, start=1))
    q_pt, q_ls = fit_font_to_box(
        joined_q,
        prim.CONTENT_W,
        box_h - 0.16,
        max_pt=10.6,
        min_pt=8.2,
        hard_min_pt=6.6,
        line_spacing=1.20,
        margin_lr=0.20,
        pad_tb=0.06 + max(len(questions) - 1, 0) * 0.04,
    )
    sp_after = 4 if len(questions) <= 4 and q_pt >= 9.0 else 2
    q_paras = [
        {
            "runs": [(f"{idx}. ", q_pt, True, prim.AMBER), (qtxt, q_pt, False, prim.TEXT_MAIN)],
            "align": PP_ALIGN.LEFT,
            "space_after": sp_after if idx < len(questions) else 0,
            "line_spacing": q_ls,
        }
        for idx, qtxt in enumerate(questions, start=1)
    ]
    prim.add_textbox(
        slide,
        prim.X_LEFT,
        box_y + 0.08,
        prim.CONTENT_W,
        box_h - 0.16,
        q_paras,
        vertical_anchor=MSO_ANCHOR.TOP,
        margin_lr=0.20,
    )


# ---------------------------------------------------------------------------
# 6. Purposeful Side Panel (Only When Needed for Bar / Line / Excerpt)
# ---------------------------------------------------------------------------
def render_context_side_panel(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    item: dict[str, Any],
) -> None:
    """
    Structured evidence & caveat side panel alongside bar, line, or portrait excerpt visuals.
    Never dumps empty rows; clearly separates unverified claims from confirmed supporting documents.
    """
    is_fact = item["status"] == "事実"
    title, accent = _evidence_section_title(item["status"])
    prim.add_section_header(slide, x, y, w, title, rule_color=accent)

    cur_y = y + 0.36
    rem_h = max(h - 0.36, 1.00)

    if not is_fact:
        warn_h = 0.56
        prim.add_rect(
            slide,
            x,
            cur_y,
            w,
            warn_h,
            fill_hex=prim.AMBER_TINT,
            line_hex=prim.AMBER_BORDER_SOFT,
            line_pt=0.85,
            rounded=True,
            corner_adj=0.10,
        )
        prim.add_textbox(
            slide,
            x,
            cur_y + 0.06,
            w,
            warn_h - 0.12,
            [
                {
                    "runs": [
                        ("未検証：", 9.0, True, prim.AMBER),
                        ("一次資料による裏付け未確認。", 9.0, False, prim.AMBER),
                    ],
                    "align": PP_ALIGN.LEFT,
                    "line_spacing": 1.16,
                }
            ],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.14,
        )
        cur_y += warn_h + 0.18
        rem_h = max(y + h - cur_y, 0.70)

    # Render non-empty provenance + note/calculation cleanly (avoid duplicating unverified line already in callout)
    rows: list[tuple[str, str, str]] = []
    if item.get("source"):
        rows.append(("出典" if is_fact else "言及元・資料", item["source"], prim.NAVY))
    if item.get("locator"):
        rows.append(("該当箇所", item["locator"], prim.TEXT_MAIN))
    if item.get("as_of"):
        rows.append(("対象時点", item["as_of"], prim.TEXT_MAIN))
    calc_txt = item.get("calculation", "")
    note_txt = item.get("note", "")
    if calc_txt:
        rows.append(("算出式", calc_txt, prim.NAVY))
    if note_txt:
        rows.append(("留意点", note_txt, prim.TEXT_MAIN))
    if not rows:
        rows.append(("出典情報", "未記録", prim.TEXT_MUTED))

    joined = "\n".join(f"{k}：{v}" for k, v, _ in rows)
    pt, ls = fit_font_to_box(
        joined,
        w,
        rem_h,
        max_pt=10.0,
        min_pt=8.0,
        hard_min_pt=6.8,
        line_spacing=1.22,
        pad_tb=0.06 + max(len(rows) - 1, 0) * 0.05,
    )
    paras = [
        {
            "runs": [(f"{k}：", pt, True, prim.NAVY), (v, pt, k == "出典", col)],
            "align": PP_ALIGN.LEFT,
            "space_after": 6 if pt >= 9.0 else 3,
            "line_spacing": ls,
        }
        for k, v, col in rows
    ]
    prim.add_textbox(slide, x, cur_y, w, rem_h, paras, vertical_anchor=MSO_ANCHOR.TOP)


def render_excerpt_body(
    slide,
    item: dict[str, Any],
    body_top: float,
    pdf_uri_records: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    """
    Render primary-source excerpt image responsively:
    - Landscape excerpt (w/h >= 1.38) on confirmed fact without note: full width for maximum legibility.
    - Portrait/square excerpt or unverified/noted item: left image + structured right context panel.
    """
    visual = item.get("visual") or {}
    raw_path = str(visual.get("path") or "").strip()
    if not raw_path:
        raise ValueError(f"Item {item['id']} excerpt visual requires non-empty 'path'.")
    img_path = Path(raw_path).expanduser()
    if not img_path.is_file():
        raise FileNotFoundError(f"Excerpt image not found for {item['id']}: {img_path}")
    with Image.open(img_path) as im:
        img_w_px, img_h_px = im.size
    if img_w_px <= 0 or img_h_px <= 0:
        raise ValueError(f"Invalid excerpt image dimensions for {item['id']}: {img_path}")

    body_h = BODY_BOTTOM - body_top
    use_side = excerpt_uses_side_panel(item)

    if use_side:
        left_w = 7.65
        right_x = prim.X_LEFT + left_w + 0.36
        right_w = prim.SLIDE_W - prim.MARGIN_X - right_x
        _draw_excerpt_image_frame(
            slide, prim.X_LEFT, body_top, left_w, body_h, img_path, img_w_px, img_h_px, item, include_source_in_hdr=False
        )
        render_context_side_panel(slide, right_x, body_top, right_w, body_h, item)
    else:
        _draw_excerpt_image_frame(
            slide, prim.X_LEFT, body_top, prim.CONTENT_W, body_h, img_path, img_w_px, img_h_px, item, include_source_in_hdr=True
        )

    return "excerpt", [f"- 原資料抜粋画像: {img_path}"]


def _draw_excerpt_image_frame(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    img_path: Path,
    img_w_px: int,
    img_h_px: int,
    item: dict[str, Any],
    *,
    include_source_in_hdr: bool,
    src_pt: tuple[float, float] | None = None,
) -> None:
    is_fact = item["status"] == "事実"
    accent = prim.BLUE if is_fact else prim.AMBER
    if include_source_in_hdr and item["source"]:
        if w <= 6.8:
            # Keep narrow split-column excerpt headers crisp without ellipsis truncation (full title is in the footer)
            hdr_title = "原資料抜粋"
            meta = item["locator"].split("（", 1)[0].strip() if item["locator"] else ""
        else:
            hdr_title = f"原資料抜粋：{item['source']}"
            meta = item["locator"]
    else:
        hdr_title = "原資料抜粋"
        meta = ""
    prim.add_section_header(slide, x, y, w, hdr_title, right_meta=meta, rule_color=accent)

    img_top = y + 0.36
    img_avail_h = max(h - 0.38, 1.40)

    scale = min(w / img_w_px, img_avail_h / img_h_px)
    if src_pt is not None and src_pt[0] > 0 and src_pt[1] > 0:
        # Cap effective magnification at 2.2x of 72dpi source rect to avoid blurry giant glyphs
        max_w_in = (src_pt[0] / 72.0) * 2.2
        max_h_in = (src_pt[1] / 72.0) * 2.2
        scale = min(scale, max_w_in / img_w_px, max_h_in / img_h_px)
    draw_w = img_w_px * scale
    draw_h = img_h_px * scale
    dx = x + (w - draw_w) / 2.0 if draw_w < w * 0.96 else x
    dy = img_top + min(0.32, max(0.0, (img_avail_h - draw_h) / 2.0))

    prim.add_rect(slide, dx, dy, draw_w, draw_h, fill_hex=None, line_hex=prim.BORDER, line_pt=0.75)
    slide.shapes.add_picture(str(img_path), Inches(dx), Inches(dy), Inches(draw_w), Inches(draw_h))
