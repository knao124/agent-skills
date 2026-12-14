"""Generalized 4-slide PL renderers and native editable bar/line chart renderers."""
from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches

import _fact_deck_primitives as prim


# ---------------------------------------------------------------------------
# Numeric & Decimal Formatting Helpers
# ---------------------------------------------------------------------------
PL_KEYS = ("rev", "cogs", "gp", "sga", "op")
PL_LABELS = {
    "rev": "売上高",
    "cogs": "売上原価",
    "gp": "売上総利益",
    "sga": "販売費及び一般管理費",
    "op": "営業利益",
}
PL_RATIO_LABELS = {
    "cogs": "売上原価率",
    "gp": "粗利率",
    "sga": "販管費率",
    "op": "営業利益率",
}

LABEL_GAP = 0.08


def r1(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def to_dec(val: Any) -> Decimal:
    return Decimal(str(val))


def fmt_actual_num(val: Decimal) -> str:
    """Format actual PL amount to 1 decimal place; negative actuals use △."""
    d = r1(val)
    if d < 0:
        return f"△{abs(d):,.1f}"
    if d == 0:
        return "0.0"
    return f"{d:,.1f}"


def fmt_actual_pct(ratio_dec: Decimal | None) -> str:
    if ratio_dec is None:
        return "—"
    d = r1(ratio_dec)
    if d < 0:
        return f"△{abs(d):.1f}%"
    if d == 0:
        return "0.0%"
    return f"{d:.1f}%"


def fmt_signed_pct(pct_dec: Decimal | None) -> str:
    if pct_dec is None:
        return "—"
    d = r1(pct_dec)
    if d > 0:
        return f"+{d:.1f}%"
    if d < 0:
        return f"−{abs(d):.1f}%"
    return "0.0%"


def fmt_variance_num(diff: Decimal) -> str:
    """Format monetary variance with explicit + or − sign; zero carries no sign."""
    d = r1(diff)
    if d > 0:
        return f"+{d:,.1f}"
    if d < 0:
        return f"−{abs(d):,.1f}"
    return "0.0"


def fmt_variance_pt(pt_dec: Decimal | None, with_unit: bool = False) -> str:
    if pt_dec is None:
        return "—"
    d = r1(pt_dec)
    unit = "pt" if with_unit else ""
    if d > 0:
        return f"+{d:.1f}{unit}"
    if d < 0:
        return f"−{abs(d):.1f}{unit}"
    return f"0.0{unit}"


def fmt_tick(tick: float) -> str:
    if abs(tick) < 1e-9:
        return "0"
    sign = "+" if tick > 0 else "−"
    mag = abs(tick)
    if abs(mag - round(mag)) < 1e-9:
        return f"{sign}{int(round(mag)):,}"
    return f"{sign}{mag:,.1f}"


def fmt_generic_val(v: float) -> str:
    """Format arbitrary numeric value cleanly for generic bar/line charts."""
    if abs(v) < 1e-9:
        return "0"
    sign = "−" if v < 0 else ""
    mag = abs(v)
    if abs(mag - round(mag)) < 1e-6:
        return f"{sign}{int(round(mag)):,}"
    if abs(mag - round(mag, 1)) < 1e-6:
        return f"{sign}{mag:,.1f}"
    s = f"{mag:,.2f}".rstrip("0").rstrip(".")
    return f"{sign}{s}"


# ---------------------------------------------------------------------------
# Signed Horizontal Axis Layout Solver (Shared Scale for PL Slides 2 & 3)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SignedAxisLayout:
    zone_left: float
    zone_right: float
    plot_left: float
    plot_right: float
    x_zero: float
    neg_axis_max: float
    pos_axis_max: float
    px_per_unit: float
    ticks: tuple[float, ...]
    neg_lbl_w: float
    pos_lbl_w: float
    zero_label_side: str
    mode: str


def _estimate_signed_label_w(text: str, font_pt: float) -> float:
    char_w = font_pt * 0.66 / 72.0
    return max(0.46, len(text) * char_w + 0.12)


def _candidate_steps(is_ratio: bool, raw_span: float) -> list[float]:
    if is_ratio:
        return [0.5, 1.0, 2.0, 2.5, 3.0, 4.0, 5.0, 10.0, 20.0, 25.0, 50.0, 100.0]
    exp_min = max(-2, int(math.floor(math.log10(max(raw_span, 1e-3)))) - 2)
    exp_max = exp_min + 4
    steps: list[float] = []
    for exp in range(exp_min, exp_max + 1):
        scale = 10.0**exp
        for mult in (1.0, 2.0, 2.5, 3.0, 4.0, 5.0):
            s = mult * scale
            if s > 0.0:
                steps.append(s)
    return sorted(set(steps))


def _snap_side_max(side_max: float, step: float) -> float:
    if side_max <= 0.0:
        return 0.0
    if side_max < 0.35 * step:
        return side_max
    return math.ceil(side_max / step - 1e-9) * step


def compute_signed_axis_layout(
    values: list[float],
    labels: list[str],
    zone_left: float,
    zone_right: float,
    font_pt: float,
    gap: float = LABEL_GAP,
    is_ratio: bool = False,
) -> SignedAxisLayout:
    """Compute unified zero baseline, shared scale, label gutters, and non-overlapping ticks."""
    max_neg = max((-v for v in values if v < 0.0), default=0.0)
    max_pos = max((v for v in values if v > 0.0), default=0.0)
    has_neg = max_neg > 0.0
    has_pos = max_pos > 0.0

    if has_neg and has_pos:
        mode = "mixed"
        zero_label_side = "right"
    elif has_pos:
        mode = "all_pos"
        zero_label_side = "right"
    elif has_neg:
        mode = "all_neg"
        zero_label_side = "left"
    else:
        mode = "all_zero"
        zero_label_side = "right"

    neg_lbls = [lbl for v, lbl in zip(values, labels) if v < 0.0 or (v == 0.0 and zero_label_side == "left")]
    pos_lbls = [lbl for v, lbl in zip(values, labels) if v > 0.0 or (v == 0.0 and zero_label_side == "right")]

    neg_lbl_w = max((_estimate_signed_label_w(lbl, font_pt) for lbl in neg_lbls), default=0.0)
    pos_lbl_w = max((_estimate_signed_label_w(lbl, font_pt) for lbl in pos_lbls), default=0.0)

    edge_tick_pad = 0.16
    pad_left = (gap + neg_lbl_w) if neg_lbl_w > 0.0 else edge_tick_pad
    pad_right = (gap + pos_lbl_w) if pos_lbl_w > 0.0 else edge_tick_pad

    # Guard against extreme label widths compressing plot area
    zone_w = zone_right - zone_left
    max_total_pad = zone_w - 0.55
    if pad_left + pad_right > max_total_pad and (pad_left + pad_right) > 0:
        scale_p = max_total_pad / (pad_left + pad_right)
        pad_left *= scale_p
        pad_right *= scale_p
        neg_lbl_w = max(0.32, pad_left - gap) if neg_lbl_w > 0 else 0.0
        pos_lbl_w = max(0.32, pad_right - gap) if pos_lbl_w > 0 else 0.0

    if mode == "all_zero":
        x_zero = (zone_left + zone_right) / 2.0
        return SignedAxisLayout(
            zone_left=zone_left,
            zone_right=zone_right,
            plot_left=x_zero,
            plot_right=x_zero,
            x_zero=x_zero,
            neg_axis_max=0.0,
            pos_axis_max=0.0,
            px_per_unit=0.0,
            ticks=(0.0,),
            neg_lbl_w=neg_lbl_w,
            pos_lbl_w=pos_lbl_w,
            zero_label_side=zero_label_side,
            mode=mode,
        )

    plot_left = zone_left + pad_left
    plot_right = zone_right - pad_right
    plot_w = plot_right - plot_left
    raw_span = max_neg + max_pos
    min_tick_spacing = 0.56

    best_score: tuple[int, float] | None = None
    best_choice: tuple[float, float, float, tuple[float, ...]] | None = None

    for step in _candidate_steps(is_ratio, raw_span):
        neg_max = _snap_side_max(max_neg, step)
        pos_max = _snap_side_max(max_pos, step)
        span = neg_max + pos_max
        if span <= 0.0:
            continue
        px = plot_w / span
        if step * px < min_tick_spacing:
            continue

        k_min = -int(math.floor(neg_max / step + 1e-9)) if neg_max >= step - 1e-9 else 0
        k_max = int(math.floor(pos_max / step + 1e-9)) if pos_max >= step - 1e-9 else 0
        ticks = tuple(round(k * step, 6) for k in range(k_min, k_max + 1))
        n_nonzero = len(ticks) - 1
        if n_nonzero < 1 or n_nonzero > 5:
            continue

        headroom = span / raw_span
        non_int_pen = 1 if any(abs(t - round(t)) > 1e-6 for t in ticks) else 0
        count_pen = 0 if 2 <= n_nonzero <= 3 else (1 if n_nonzero == 4 else 2)
        score = (non_int_pen * 3 + count_pen, headroom)
        if best_score is None or score < best_score:
            best_score = score
            best_choice = (neg_max, pos_max, px, ticks)

    if best_choice is None:
        neg_max, pos_max = max_neg, max_pos
        px = plot_w / raw_span
        ticks = (0.0,)
    else:
        neg_max, pos_max, px, ticks = best_choice

    x_zero = plot_left + neg_max * px
    return SignedAxisLayout(
        zone_left=zone_left,
        zone_right=zone_right,
        plot_left=plot_left,
        plot_right=plot_right,
        x_zero=x_zero,
        neg_axis_max=neg_max,
        pos_axis_max=pos_max,
        px_per_unit=px,
        ticks=ticks,
        neg_lbl_w=neg_lbl_w,
        pos_lbl_w=pos_lbl_w,
        zero_label_side=zero_label_side,
        mode=mode,
    )


def _bar_style_for_row(style: str) -> tuple[str, str | None, str, bool]:
    if style in ("op", "ratio_op"):
        return prim.BLUE, None, prim.BLUE, True
    if style == "cost":
        return prim.BAR_NEG_FILL, prim.BAR_NEG_BORDER, prim.TEXT_MAIN, False
    if style == "ratio_cost":
        return prim.BAR_NEG_FILL, prim.BAR_NEG_BORDER, prim.TEXT_MUTED, False
    return prim.SLATE_DARK, None, prim.NAVY, True


def _draw_signed_bar_and_label(
    slide,
    axis: SignedAxisLayout,
    val: float,
    is_exact_zero: bool,
    lbl_text: str,
    y_row: float,
    row_h: float,
    bar_h: float,
    font_pt: float,
    style: str,
    gap: float = LABEL_GAP,
) -> None:
    bfill, bline, lcol, lbold = _bar_style_for_row(style)
    by = y_row + (row_h - bar_h) / 2.0

    if is_exact_zero or abs(val) < 1e-12 or axis.px_per_unit <= 0.0:
        lbl_col = prim.TEXT_MUTED if style not in ("op", "ratio_op") else prim.BLUE
        if axis.zero_label_side == "left":
            lw = max(axis.neg_lbl_w, 0.44)
            lx = max(axis.zone_left, axis.x_zero - gap - lw)
            align = PP_ALIGN.RIGHT
        else:
            lw = max(axis.pos_lbl_w, 0.44)
            lx = min(axis.zone_right - lw, axis.x_zero + gap)
            align = PP_ALIGN.LEFT
        prim.add_textbox(
            slide,
            lx,
            y_row,
            lw,
            row_h,
            [{"runs": [(lbl_text, font_pt, lbold if style in ("op", "ratio_op") else False, lbl_col)], "align": align}],
            word_wrap=False,
        )
        return

    bw = abs(val) * axis.px_per_unit
    if val > 0.0:
        bx = axis.x_zero
        prim.add_rect(slide, bx, by, bw, bar_h, fill_hex=bfill, line_hex=bline, line_pt=0.85)
        lw = max(axis.pos_lbl_w, 0.44)
        lx = min(axis.zone_right - lw, bx + bw + gap)
        align = PP_ALIGN.LEFT
    else:
        bx = axis.x_zero - bw
        prim.add_rect(slide, bx, by, bw, bar_h, fill_hex=bfill, line_hex=bline, line_pt=0.85)
        lw = max(axis.neg_lbl_w, 0.44)
        lx = max(axis.zone_left, bx - gap - lw)
        align = PP_ALIGN.RIGHT

    prim.add_textbox(
        slide,
        lx,
        y_row,
        lw,
        row_h,
        [{"runs": [(lbl_text, font_pt, lbold, lcol)], "align": align}],
        word_wrap=False,
    )


def _draw_axis_grid_and_ticks(
    slide,
    axis: SignedAxisLayout,
    y_body_top: float,
    y_body_bot: float,
    zero_color: str,
    zero_pt: float,
) -> None:
    for tick in axis.ticks:
        if abs(tick) < 1e-9:
            continue
        tx = axis.x_zero + tick * axis.px_per_unit
        prim.add_connector(slide, tx, y_body_top, tx, y_body_bot, color_hex=prim.GRID_LINE, width_pt=0.65)

    prim.add_connector(slide, axis.x_zero, y_body_top, axis.x_zero, y_body_bot, color_hex=zero_color, width_pt=zero_pt)

    for tick in axis.ticks:
        is_zero = abs(tick) < 1e-9
        tx = axis.x_zero + tick * axis.px_per_unit
        tlbl = fmt_tick(tick)
        tw = 0.32 if is_zero else max(0.56, len(tlbl) * 0.08 + 0.14)
        lx = max(axis.zone_left, min(tx - tw / 2.0, axis.zone_right - tw))
        prim.add_textbox(
            slide,
            lx,
            y_body_bot + 0.05,
            tw,
            0.22,
            [{"runs": [(tlbl, 8.6, is_zero, prim.NAVY if is_zero else prim.TEXT_FAINT)], "align": PP_ALIGN.CENTER}],
            word_wrap=False,
        )


# ---------------------------------------------------------------------------
# PL 3-Period Metrics Bundle (Shared Across Pages 1..4)
# ---------------------------------------------------------------------------
def compute_pl_bundle(years: list[str], rows: list[list[float | int]], unit: str) -> dict[str, Any]:
    if len(years) != 3:
        raise ValueError(f"PL visual requires exactly 3 years, got {len(years)}")
    if len(rows) != 3 or any(len(r) != 5 for r in rows):
        raise ValueError("PL visual requires rows as 3 periods x 5 values [売上高, 売上原価, 粗利, 販管費, 営業利益]")

    decs = [[to_dec(v) for v in period_row] for period_row in rows]

    # 3-period actuals and revenue ratios
    m3: dict[str, dict[str, Any]] = {}
    for k_idx, key in enumerate(PL_KEYS):
        vals = [decs[p][k_idx] for p in range(3)]
        ratios: list[Decimal | None] = []
        for p in range(3):
            rev_p = decs[p][0]
            ratios.append((vals[p] * Decimal(100) / rev_p) if rev_p != 0 else None)
        m3[key] = {
            "vals": vals,
            "svals": [fmt_actual_num(v) for v in vals],
            "ratios": ratios,
            "sratios": [fmt_actual_pct(r) for r in ratios],
        }

    def _pair(p_prev: int, p_curr: int) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        rev_prev, rev_curr = decs[p_prev][0], decs[p_curr][0]
        for k_idx, key in enumerate(PL_KEYS):
            vp = decs[p_prev][k_idx]
            vc = decs[p_curr][k_idx]
            dv = vc - vp
            rp = (vp * Decimal(100) / rev_prev) if rev_prev != 0 else None
            rc = (vc * Decimal(100) / rev_curr) if rev_curr != 0 else None
            pt_diff = (rc - rp) if (rp is not None and rc is not None) else None
            out[key] = {
                "prev": vp,
                "curr": vc,
                "diff": dv,
                "is_zero_diff": (dv == 0),
                "s_prev": fmt_actual_num(vp),
                "s_curr": fmt_actual_num(vc),
                "s_diff": fmt_variance_num(dv),
                "ratio_prev": rp,
                "ratio_curr": rc,
                "s_ratio_prev": fmt_actual_pct(rp),
                "s_ratio_curr": fmt_actual_pct(rc),
                "pt_dec": pt_diff,
                "is_zero_pt": (pt_diff is None or pt_diff == 0),
                "s_pt_bar": fmt_variance_pt(pt_diff, with_unit=False),
                "s_pt_unit": fmt_variance_pt(pt_diff, with_unit=True),
            }
        return out

    pl_01 = _pair(0, 1)
    pl_12 = _pair(1, 2)

    # Revenue YoY growth rates for Slide 4 Panel 1
    rev_yoy_1 = (
        (decs[1][0] - decs[0][0]) * Decimal(100) / decs[0][0]
        if decs[0][0] != 0
        else None
    )
    rev_yoy_2 = (
        (decs[2][0] - decs[1][0]) * Decimal(100) / decs[1][0]
        if decs[1][0] != 0
        else None
    )

    # Shared signed variance axes across Slide 2 (0->1) and Slide 3 (1->2)
    amt_vals_all = [float(pl_01[k]["diff"]) for k in PL_KEYS] + [float(pl_12[k]["diff"]) for k in PL_KEYS]
    amt_lbls_all = [pl_01[k]["s_diff"] for k in PL_KEYS] + [pl_12[k]["s_diff"] for k in PL_KEYS]

    pt_keys = ("cogs", "gp", "sga", "op")
    pt_vals_all = (
        [float(pl_01[k]["pt_dec"] or Decimal("0")) for k in pt_keys]
        + [float(pl_12[k]["pt_dec"] or Decimal("0")) for k in pt_keys]
    )
    pt_lbls_all = [pl_01[k]["s_pt_bar"] for k in pt_keys] + [pl_12[k]["s_pt_bar"] for k in pt_keys]

    shared_amt_axis = compute_signed_axis_layout(
        amt_vals_all,
        amt_lbls_all,
        zone_left=5.72,
        zone_right=9.56,
        font_pt=10.4,
        gap=LABEL_GAP,
        is_ratio=False,
    )
    shared_pt_axis = compute_signed_axis_layout(
        pt_vals_all,
        pt_lbls_all,
        zone_left=9.76,
        zone_right=prim.SLIDE_W - prim.MARGIN_X,
        font_pt=9.6,
        gap=LABEL_GAP,
        is_ratio=True,
    )

    return {
        "years": list(years),
        "unit": unit or "百万円",
        "m3": m3,
        "pl_01": pl_01,
        "pl_12": pl_12,
        "rev_yoy_1": rev_yoy_1,
        "rev_yoy_2": rev_yoy_2,
        "s_rev_yoy_1": fmt_signed_pct(rev_yoy_1),
        "s_rev_yoy_2": fmt_signed_pct(rev_yoy_2),
        "shared_amt_axis": shared_amt_axis,
        "shared_pt_axis": shared_pt_axis,
    }


# ---------------------------------------------------------------------------
# PL Page 1: 3-Period Actuals Table with Revenue Ratios
# ---------------------------------------------------------------------------
def render_pl_page1(slide, bundle: dict[str, Any], body_top: float) -> list[str]:
    m = bundle["m3"]
    years = bundle["years"]
    unit = bundle["unit"]

    y_cap = body_top + 0.01
    prim.add_textbox(
        slide,
        prim.MARGIN_X,
        y_cap,
        prim.CONTENT_W,
        0.22,
        [{"runs": [(f"金額は{unit}　比率は対売上高%", 8.8, False, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )

    col_widths = [3.833333, 2.80, 2.80, 2.80]
    base_row_heights = [0.46, 0.46, 0.42, 0.36, 0.45, 0.36, 0.42, 0.36, 0.50, 0.40]
    y_tbl = y_cap + 0.26
    avail_h = 6.38 - y_tbl
    scale_h = min(1.0, avail_h / sum(base_row_heights))
    row_heights = [round(h * scale_h, 4) for h in base_row_heights]

    tbl_shape = slide.shapes.add_table(
        len(row_heights),
        len(col_widths),
        Inches(prim.MARGIN_X),
        Inches(y_tbl),
        Inches(sum(col_widths)),
        Inches(sum(row_heights)),
    )
    tbl = tbl_shape.table
    for ci, cw in enumerate(col_widths):
        tbl.columns[ci].width = Inches(cw)
    for ri, rh in enumerate(row_heights):
        tbl.rows[ri].height = Inches(rh)

    tblPr = tbl._tbl.tblPr
    tblPr.set("firstRow", "0")
    tblPr.set("bandRow", "0")

    headers = ["項目", years[0], years[1], years[2]]
    hdr_pt = min(prim.fit_pt(y, 2.48, 10.6, bold=True, min_pt=9.5) for y in years)
    rows_spec = [
        (headers, prim.HEADER_BG, prim.NAVY, 1.5, prim.NAVY, 1.0, hdr_pt, {0, 1, 2, 3}, prim.NAVY),
        (["売上高", *m["rev"]["svals"]], prim.WHITE, None, 0.0, prim.BORDER_LIGHT, 0.6, 12.2, {0, 3}, prim.NAVY),
        (["売上原価", *m["cogs"]["svals"]], prim.WHITE, None, 0.0, None, 0.0, 11.6, set(), prim.TEXT_MAIN),
        (["　　売上原価率", *m["cogs"]["sratios"]], prim.WHITE, None, 0.0, prim.BORDER, 0.75, 10.4, set(), prim.TEXT_MUTED),
        (["売上総利益", *m["gp"]["svals"]], prim.WHITE, None, 0.0, None, 0.0, 12.2, {0, 3}, prim.NAVY),
        (["　　粗利率", *m["gp"]["sratios"]], prim.WHITE, None, 0.0, prim.BORDER, 0.75, 10.4, set(), prim.TEXT_MUTED),
        (["販売費及び一般管理費", *m["sga"]["svals"]], prim.WHITE, None, 0.0, None, 0.0, 11.6, set(), prim.TEXT_MAIN),
        (["　　販管費率", *m["sga"]["sratios"]], prim.WHITE, None, 0.0, prim.BLUE_BORDER, 1.0, 10.4, set(), prim.TEXT_MUTED),
        (["営業利益", *m["op"]["svals"]], prim.BLUE_TINT, prim.BLUE_BORDER, 1.0, None, 0.0, 12.6, {0, 1, 2, 3}, prim.BLUE),
        (["　　営業利益率", *m["op"]["sratios"]], prim.BLUE_TINT_SOFT, None, 0.0, prim.NAVY, 1.5, 10.6, {0, 3}, prim.NAVY),
    ]

    for ri, (vals, rfill, tb, tpt, bb, bpt, fsz, bold_cols, col_def) in enumerate(rows_spec):
        for ci, txt in enumerate(vals):
            cell = tbl.cell(ri, ci)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            cell.fill.fore_color.rgb = prim.rgb(rfill)
            prim.set_cell_borders(cell, top_hex=tb, bottom_hex=bb, top_pt=tpt, bottom_pt=bpt)
            align = PP_ALIGN.LEFT if ci == 0 else PP_ALIGN.RIGHT
            is_bold = ci in bold_cols
            col = prim.BLUE if (ri == 9 and ci == 3) else col_def
            prim.populate_text_frame(
                cell.text_frame,
                [{"runs": [(txt, fsz, is_bold, col)], "align": align}],
                vertical_anchor=MSO_ANCHOR.MIDDLE,
                margin_lr=0.16,
                margin_tb=0.02,
                word_wrap=False,
            )

    md_lines = [
        f"- 3期PL実績表（単位：{unit}、比率は対売上高%）:",
        "",
        f"| 項目 | {years[0]} | {years[1]} | {years[2]} |",
        "|---|---:|---:|---:|",
        f"| 売上高 | {m['rev']['svals'][0]} | {m['rev']['svals'][1]} | {m['rev']['svals'][2]} |",
        f"| 売上原価 | {m['cogs']['svals'][0]} | {m['cogs']['svals'][1]} | {m['cogs']['svals'][2]} |",
        f"| 　売上原価率 | {m['cogs']['sratios'][0]} | {m['cogs']['sratios'][1]} | {m['cogs']['sratios'][2]} |",
        f"| 売上総利益 | {m['gp']['svals'][0]} | {m['gp']['svals'][1]} | {m['gp']['svals'][2]} |",
        f"| 　粗利率 | {m['gp']['sratios'][0]} | {m['gp']['sratios'][1]} | {m['gp']['sratios'][2]} |",
        f"| 販売費及び一般管理費 | {m['sga']['svals'][0]} | {m['sga']['svals'][1]} | {m['sga']['svals'][2]} |",
        f"| 　販管費率 | {m['sga']['sratios'][0]} | {m['sga']['sratios'][1]} | {m['sga']['sratios'][2]} |",
        f"| 営業利益 | {m['op']['svals'][0]} | {m['op']['svals'][1]} | {m['op']['svals'][2]} |",
        f"| 　営業利益率 | {m['op']['sratios'][0]} | {m['op']['sratios'][1]} | {m['op']['sratios'][2]} |",
    ]
    return md_lines


# ---------------------------------------------------------------------------
# PL Page 2 & 3: 2-Period Table + Shared-Scale Signed Variance Bars
# ---------------------------------------------------------------------------
def _split_period_header(label: str) -> tuple[str, str | None]:
    parts = label.strip().split()
    if len(parts) >= 2 and len(label) > 9:
        return parts[0], " ".join(parts[1:])
    return label.strip(), None


def render_pl_signed_2period(
    slide,
    bundle: dict[str, Any],
    *,
    pair_key: str,
    prev_idx: int,
    curr_idx: int,
    body_top: float,
) -> list[str]:
    pl = bundle[pair_key]
    years = bundle["years"]
    unit = bundle["unit"]
    amt_axis: SignedAxisLayout = bundle["shared_amt_axis"]
    pt_axis: SignedAxisLayout = bundle["shared_pt_axis"]

    x_name, w_name = prim.MARGIN_X, 2.38
    x_prev, w_prev = 2.98, 1.24
    x_curr, w_curr = 4.28, 1.24

    y_leg = body_top + 0.01
    lx = prim.MARGIN_X
    lx = prim.add_legend_swatch(slide, lx, y_leg, "売上・粗利", prim.SLATE_DARK, label_w=0.92)
    lx = prim.add_legend_swatch(
        slide,
        lx + 0.12,
        y_leg,
        "原価・販管費",
        prim.BAR_NEG_FILL,
        line_hex=prim.BAR_NEG_BORDER,
        label_w=1.06,
    )
    prim.add_legend_swatch(slide, lx + 0.12, y_leg, "営業利益", prim.BLUE, label_w=0.82)

    prim.add_textbox(
        slide,
        4.45,
        y_leg,
        prim.SLIDE_W - prim.MARGIN_X - 4.45,
        0.22,
        [{"runs": [("棒は当期−前期で左が減少−・右が増加＋、0は棒なし　2期間比較で共通尺度", 8.3, False, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )

    y_hdr = y_leg + 0.28
    h_hdr = 0.48
    prim.add_rect(slide, prim.MARGIN_X, y_hdr, prim.CONTENT_W, h_hdr, fill_hex=prim.HEADER_BG)
    prim.add_connector(slide, prim.MARGIN_X, y_hdr, prim.SLIDE_W - prim.MARGIN_X, y_hdr, color_hex=prim.NAVY, width_pt=1.5)
    prim.add_connector(slide, prim.MARGIN_X, y_hdr + h_hdr, prim.SLIDE_W - prim.MARGIN_X, y_hdr + h_hdr, color_hex=prim.NAVY, width_pt=1.0)

    prim.add_textbox(
        slide,
        x_name,
        y_hdr,
        w_name,
        h_hdr,
        [{"runs": [("項目", 9.8, True, prim.NAVY)], "align": PP_ALIGN.LEFT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        margin_lr=0.08,
        word_wrap=False,
    )

    prev_hdr = _split_period_header(years[prev_idx])
    curr_hdr = _split_period_header(years[curr_idx])
    for hx, hw, (l1, l2) in ((x_prev, w_prev, prev_hdr), (x_curr, w_curr, curr_hdr)):
        p1_pt = prim.fit_pt(l1, hw - 0.08, 9.6, bold=True, min_pt=7.8)
        paras: list[dict[str, Any]] = [
            {"runs": [(l1, p1_pt, True, prim.NAVY)], "align": PP_ALIGN.RIGHT, "line_spacing": 1.04}
        ]
        if l2:
            p2_pt = prim.fit_pt(l2, hw - 0.08, 8.0, bold=True, min_pt=7.0)
            paras.append({"runs": [(l2, p2_pt, True, prim.NAVY)], "align": PP_ALIGN.RIGHT, "line_spacing": 1.04})
        prim.add_textbox(
            slide,
            hx,
            y_hdr,
            hw,
            h_hdr,
            paras,
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.04,
            word_wrap=False,
        )

    for hx, hw, l1, l2 in (
        (amt_axis.zone_left, amt_axis.zone_right - amt_axis.zone_left, "前期差", f"単位：{unit}"),
        (pt_axis.zone_left, pt_axis.zone_right - pt_axis.zone_left, "対売上比率差", "単位：pt"),
    ):
        prim.add_textbox(
            slide,
            hx,
            y_hdr,
            hw,
            h_hdr,
            [
                {"runs": [(l1, 9.6, True, prim.NAVY)], "align": PP_ALIGN.CENTER, "line_spacing": 1.04},
                {"runs": [(l2, 8.0, False, prim.TEXT_MUTED)], "align": PP_ALIGN.CENTER, "line_spacing": 1.04},
            ],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            margin_lr=0.0,
            word_wrap=False,
        )

    avail_for_rows = 6.12 - (y_hdr + h_hdr)
    scale_h = min(1.0, avail_for_rows / 3.58)

    def rh_s(base_h: float) -> float:
        return round(base_h * scale_h, 4)

    rows = [
        ("amt", "売上高", pl["rev"]["s_prev"], pl["rev"]["s_curr"], float(pl["rev"]["diff"]), pl["rev"]["is_zero_diff"], pl["rev"]["s_diff"], None, False, "", rh_s(0.43), prim.WHITE, prim.BORDER_LIGHT, 0.55, "major"),
        ("amt", "売上原価", pl["cogs"]["s_prev"], pl["cogs"]["s_curr"], float(pl["cogs"]["diff"]), pl["cogs"]["is_zero_diff"], pl["cogs"]["s_diff"], None, False, "", rh_s(0.40), prim.WHITE, None, 0.0, "cost"),
        ("pt", "　　売上原価率", pl["cogs"]["s_ratio_prev"], pl["cogs"]["s_ratio_curr"], None, False, "", float(pl["cogs"]["pt_dec"] or Decimal("0")), pl["cogs"]["is_zero_pt"], pl["cogs"]["s_pt_bar"], rh_s(0.35), prim.WHITE, prim.BORDER, 0.75, "ratio_cost"),
        ("amt", "売上総利益", pl["gp"]["s_prev"], pl["gp"]["s_curr"], float(pl["gp"]["diff"]), pl["gp"]["is_zero_diff"], pl["gp"]["s_diff"], None, False, "", rh_s(0.42), prim.WHITE, None, 0.0, "major"),
        ("pt", "　　粗利率", pl["gp"]["s_ratio_prev"], pl["gp"]["s_ratio_curr"], None, False, "", float(pl["gp"]["pt_dec"] or Decimal("0")), pl["gp"]["is_zero_pt"], pl["gp"]["s_pt_bar"], rh_s(0.35), prim.WHITE, prim.BORDER, 0.75, "ratio_pos"),
        ("amt", "販売費及び一般管理費", pl["sga"]["s_prev"], pl["sga"]["s_curr"], float(pl["sga"]["diff"]), pl["sga"]["is_zero_diff"], pl["sga"]["s_diff"], None, False, "", rh_s(0.40), prim.WHITE, None, 0.0, "cost"),
        ("pt", "　　販管費率", pl["sga"]["s_ratio_prev"], pl["sga"]["s_ratio_curr"], None, False, "", float(pl["sga"]["pt_dec"] or Decimal("0")), pl["sga"]["is_zero_pt"], pl["sga"]["s_pt_bar"], rh_s(0.35), prim.WHITE, prim.BLUE_BORDER, 1.0, "ratio_cost"),
        ("amt", "営業利益", pl["op"]["s_prev"], pl["op"]["s_curr"], float(pl["op"]["diff"]), pl["op"]["is_zero_diff"], pl["op"]["s_diff"], None, False, "", rh_s(0.46), prim.BLUE_TINT, None, 0.0, "op"),
        ("pt", "　　営業利益率", pl["op"]["s_ratio_prev"], pl["op"]["s_ratio_curr"], None, False, "", float(pl["op"]["pt_dec"] or Decimal("0")), pl["op"]["is_zero_pt"], pl["op"]["s_pt_bar"], rh_s(0.38), prim.BLUE_TINT_SOFT, prim.NAVY, 1.5, "ratio_op"),
    ]

    y_body_top = y_hdr + h_hdr
    y_body_bot = y_body_top + sum(r[10] for r in rows)

    y_cur = y_body_top
    for r in rows:
        rh, rfill = r[10], r[11]
        if rfill != prim.WHITE:
            prim.add_rect(slide, prim.MARGIN_X, y_cur, prim.CONTENT_W, rh, fill_hex=rfill)
        y_cur += rh

    _draw_axis_grid_and_ticks(slide, amt_axis, y_body_top, y_body_bot, zero_color=prim.NAVY, zero_pt=1.15)
    _draw_axis_grid_and_ticks(slide, pt_axis, y_body_top, y_body_bot, zero_color=prim.SLATE_MED, zero_pt=1.05)

    y_cur = y_body_top
    for (
        kind, lbl, s_prev, s_curr,
        amt_v, amt_zero, amt_s,
        pt_v, pt_zero, pt_s,
        rh, _rfill, bot_b, bot_pt, style,
    ) in rows:
        is_op = style == "op"
        is_major = style == "major"
        is_ratio = kind == "pt"
        is_ratio_op = style == "ratio_op"

        fsz = 11.4 if is_op else (10.8 if is_major else (9.6 if is_ratio else 10.4))
        col_txt = (
            prim.BLUE if is_op
            else (prim.NAVY if (is_major or is_ratio_op) else (prim.TEXT_MUTED if is_ratio else prim.TEXT_MAIN))
        )
        bold_name = is_op or is_major or is_ratio_op
        bold_curr = is_op or is_major or is_ratio_op

        prim.add_textbox(
            slide, x_name, y_cur, w_name, rh,
            [{"runs": [(lbl, fsz, bold_name, col_txt)], "align": PP_ALIGN.LEFT}],
            margin_lr=0.08, word_wrap=False,
        )
        prim.add_textbox(
            slide, x_prev, y_cur, w_prev, rh,
            [{"runs": [(s_prev, fsz, is_op, col_txt)], "align": PP_ALIGN.RIGHT}],
            margin_lr=0.04, word_wrap=False,
        )
        prim.add_textbox(
            slide, x_curr, y_cur, w_curr, rh,
            [{"runs": [(s_curr, fsz, bold_curr, prim.BLUE if (is_op or is_ratio_op) else col_txt)], "align": PP_ALIGN.RIGHT}],
            margin_lr=0.04, word_wrap=False,
        )

        if amt_v is not None:
            _draw_signed_bar_and_label(
                slide, axis=amt_axis, val=amt_v, is_exact_zero=amt_zero, lbl_text=amt_s,
                y_row=y_cur, row_h=rh, bar_h=0.22 if is_op else 0.19,
                font_pt=10.6 if is_op else 10.0, style=style, gap=LABEL_GAP,
            )

        if pt_v is not None:
            _draw_signed_bar_and_label(
                slide, axis=pt_axis, val=pt_v, is_exact_zero=pt_zero, lbl_text=pt_s,
                y_row=y_cur, row_h=rh, bar_h=0.15, font_pt=9.5,
                style=style, gap=LABEL_GAP,
            )

        if bot_b is not None:
            prim.add_connector(
                slide, prim.MARGIN_X, y_cur + rh, prim.SLIDE_W - prim.MARGIN_X, y_cur + rh,
                color_hex=bot_b, width_pt=bot_pt,
            )
        y_cur += rh

    amt_ticks = "・".join(fmt_tick(t) for t in amt_axis.ticks)
    pt_ticks = "・".join(fmt_tick(t) for t in pt_axis.ticks)
    y_prev_lbl, y_curr_lbl = years[prev_idx], years[curr_idx]
    md_lines = [
        f"- 2期PL差異表（{y_prev_lbl} → {y_curr_lbl}、金額目盛：{amt_ticks}{unit}、比率差目盛：{pt_ticks}pt）:",
        "",
        f"| 項目 | {y_prev_lbl}（{unit}） | {y_curr_lbl}（{unit}） | 前期差（{unit}） | 対売上比率 {y_prev_lbl} | 対売上比率 {y_curr_lbl} | 比率差 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key in PL_KEYS:
        d = pl[key]
        pt_disp = "—" if key == "rev" else d["s_pt_unit"]
        md_lines.append(
            f"| {PL_LABELS[key]} | {d['s_prev']} | {d['s_curr']} | {d['s_diff']} | "
            f"{d['s_ratio_prev']} | {d['s_ratio_curr']} | {pt_disp} |"
        )
    return md_lines


# ---------------------------------------------------------------------------
# PL Page 4: 4-Panel Actuals Bars + Aligned Upper Ratio Polylines
# ---------------------------------------------------------------------------
def render_pl_page4(slide, bundle: dict[str, Any], body_top: float) -> list[str]:
    m = bundle["m3"]
    years = bundle["years"]
    unit = bundle["unit"]

    y_leg = body_top + 0.01
    lx = prim.MARGIN_X
    prior_lbl = f"{years[0]}・{years[1]}実額"
    latest_lbl = f"{years[2]}実額"
    op_lbl = f"営業利益（{years[2]}）"
    w_prior = min(1.85, max(1.15, prim.measure_text_in(prior_lbl, 8.6) + 0.14))
    w_latest = min(1.55, max(0.95, prim.measure_text_in(latest_lbl, 8.6) + 0.14))
    w_op = min(1.75, max(1.10, prim.measure_text_in(op_lbl, 8.6) + 0.14))

    lx = prim.add_legend_swatch(slide, lx, y_leg, prior_lbl, prim.SLATE_MED, label_w=w_prior)
    lx = prim.add_legend_swatch(slide, lx + 0.10, y_leg, latest_lbl, prim.NAVY, label_w=w_latest)
    lx = prim.add_legend_swatch(slide, lx + 0.10, y_leg, op_lbl, prim.BLUE, label_w=w_op)

    line_y_mid = y_leg + 0.11
    prim.add_connector(slide, lx + 0.10, line_y_mid, lx + 0.40, line_y_mid, color_hex=prim.BLUE, width_pt=2.0)
    prim.add_oval_marker(slide, lx + 0.25, line_y_mid, radius_in=0.042, fill_hex=prim.BLUE)
    prim.add_textbox(
        slide,
        lx + 0.46,
        y_leg - 0.01,
        1.75,
        0.24,
        [{"runs": [("上段折れ線：比率（%）", 8.5, True, prim.BLUE)], "align": PP_ALIGN.LEFT}],
        word_wrap=False,
    )
    prim.add_textbox(
        slide,
        8.95,
        y_leg - 0.01,
        prim.SLIDE_W - prim.MARGIN_X - 8.95,
        0.24,
        [{"runs": [(f"縦棒は各面ゼロ起点・単位{unit}　各面独立目盛", 8.2, False, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )

    y_grid_top = y_leg + 0.30
    y_grid_bot = 6.38
    row_gap = 0.16
    col_gap = 0.44
    panel_w = (prim.CONTENT_W - col_gap) / 2.0
    panel_h = (y_grid_bot - y_grid_top - row_gap) / 2.0

    y_line_band_h = 0.36
    # Common slope scale across GP margin, SG&A ratio, and OP margin
    margin_spans: list[float] = []
    for k in ("gp", "sga", "op"):
        rvals = [float(r) for r in m[k]["ratios"] if r is not None]
        if len(rvals) >= 2:
            margin_spans.append(max(rvals) - min(rvals))
    max_margin_span = max(margin_spans, default=1.0)
    margin_in_per_pt = min(0.060, (y_line_band_h * 0.85) / max(max_margin_span, 1.0))

    panels = [
        {
            "row": 0, "col": 0, "is_op": False, "is_yoy": True,
            "title": "売上高", "line_name": "前年比",
            "bars": [(years[i], float(m["rev"]["vals"][i]), m["rev"]["svals"][i]) for i in range(3)],
            "line_pts": [
                None,
                (float(bundle["rev_yoy_1"]), bundle["s_rev_yoy_1"]) if bundle["rev_yoy_1"] is not None else None,
                (float(bundle["rev_yoy_2"]), bundle["s_rev_yoy_2"]) if bundle["rev_yoy_2"] is not None else None,
            ],
        },
        {
            "row": 0, "col": 1, "is_op": False, "is_yoy": False,
            "title": "売上総利益", "line_name": "粗利率",
            "bars": [(years[i], float(m["gp"]["vals"][i]), m["gp"]["svals"][i]) for i in range(3)],
            "line_pts": [
                (float(m["gp"]["ratios"][i]), m["gp"]["sratios"][i]) if m["gp"]["ratios"][i] is not None else None
                for i in range(3)
            ],
        },
        {
            "row": 1, "col": 0, "is_op": False, "is_yoy": False,
            "title": "販売費及び一般管理費", "line_name": "販管費率",
            "bars": [(years[i], float(m["sga"]["vals"][i]), m["sga"]["svals"][i]) for i in range(3)],
            "line_pts": [
                (float(m["sga"]["ratios"][i]), m["sga"]["sratios"][i]) if m["sga"]["ratios"][i] is not None else None
                for i in range(3)
            ],
        },
        {
            "row": 1, "col": 1, "is_op": True, "is_yoy": False,
            "title": "営業利益", "line_name": "営業利益率",
            "bars": [(years[i], float(m["op"]["vals"][i]), m["op"]["svals"][i]) for i in range(3)],
            "line_pts": [
                (float(m["op"]["ratios"][i]), m["op"]["sratios"][i]) if m["op"]["ratios"][i] is not None else None
                for i in range(3)
            ],
        },
    ]

    for p in panels:
        px = prim.MARGIN_X + p["col"] * (panel_w + col_gap)
        py = y_grid_top + p["row"] * (panel_h + row_gap)
        is_op = p["is_op"]

        if is_op:
            prim.add_rect(slide, px, py, panel_w, panel_h, fill_hex=prim.BLUE_TINT_SOFT)

        prim.add_connector(
            slide, px, py, px + panel_w, py,
            color_hex=prim.BLUE if is_op else prim.NAVY,
            width_pt=1.35 if is_op else 1.0,
        )

        prim.add_textbox(
            slide, px, py + 0.04, 3.16, 0.24,
            [{"runs": [(p["title"], 10.6, True, prim.BLUE if is_op else prim.NAVY)], "align": PP_ALIGN.LEFT}],
            margin_lr=0.06,
            word_wrap=False,
        )
        prim.add_textbox(
            slide, px + 3.16, py + 0.04, panel_w - 3.16, 0.24,
            [{"runs": [
                (f"折れ線：{p['line_name']}", 8.8, True, prim.BLUE),
                (f"　／　棒：{unit}", 8.2, False, prim.TEXT_MUTED),
            ], "align": PP_ALIGN.RIGHT}],
            margin_lr=0.06,
            word_wrap=False,
        )

        plot_x0 = px + 0.34
        plot_x1 = px + panel_w - 0.16
        plot_w = plot_x1 - plot_x0
        xs = [plot_x0 + plot_w * f for f in (0.17, 0.50, 0.83)]
        bar_w = 0.88

        # Upper ratio polyline band
        y_line_top = py + 0.52
        pts_valid = [(idx, pt[0], pt[1]) for idx, pt in enumerate(p["line_pts"]) if pt is not None]
        line_coords: list[tuple[int, float, float, str]] = []
        if pts_valid:
            vals_only = [v for _, v, _ in pts_valid]
            v_max, v_min = max(vals_only), min(vals_only)
            if p["is_yoy"]:
                span = max(v_max - v_min, 1.0)
                for idx, v, lbl in pts_valid:
                    cy = y_line_top + ((v_max - v) / span) * (y_line_band_h * 0.78)
                    line_coords.append((idx, xs[idx], cy, lbl))
            else:
                span_in = (v_max - v_min) * margin_in_per_pt
                y_start = y_line_top + max(0.0, (y_line_band_h - span_in) * 0.35)
                for idx, v, lbl in pts_valid:
                    cy = y_start + (v_max - v) * margin_in_per_pt
                    line_coords.append((idx, xs[idx], cy, lbl))

        y_sep = py + 0.96
        prim.add_connector(slide, plot_x0, y_sep, plot_x1, y_sep, color_hex=prim.GRID_LINE, width_pt=0.6, dash="sysDot")

        for i in range(len(line_coords) - 1):
            _, x1, y1, _ = line_coords[i]
            _, x2, y2, _ = line_coords[i + 1]
            prim.add_connector(slide, x1, y1, x2, y2, color_hex=prim.BLUE, width_pt=1.85)
        for _idx, cx, cy, lbl in line_coords:
            prim.add_oval_marker(slide, cx, cy, radius_in=0.046, fill_hex=prim.BLUE)
            prim.add_textbox(
                slide, cx - 0.62, cy - 0.24, 1.24, 0.20,
                [{"runs": [(lbl, 9.4, True, prim.BLUE)], "align": PP_ALIGN.CENTER}],
                word_wrap=False,
            )

        if p["is_yoy"]:
            prim.add_textbox(
                slide, xs[0] - 0.62, y_line_top + 0.08, 1.24, 0.20,
                [{"runs": [("対象外", 7.8, False, prim.TEXT_FAINT)], "align": PP_ALIGN.CENTER}],
                word_wrap=False,
            )

        # Lower zero-based vertical bars (handles both all-positive and mixed/negative values cleanly)
        bar_vals = [b[1] for b in p["bars"]]
        max_pos = max([v for v in bar_vals if v > 0.0], default=0.0)
        max_neg = max([-v for v in bar_vals if v < 0.0], default=0.0)
        has_neg = max_neg > 0.0

        y_bar_top = y_sep + 0.25
        y_bar_bot = py + panel_h - (0.48 if has_neg else 0.28)
        avail_bar_h = max(y_bar_bot - y_bar_top, 0.44)
        total_span = max(max_pos + max_neg, 1e-6)
        y_zero = y_bar_top + (max_pos / total_span) * avail_bar_h if has_neg else y_bar_bot

        prim.add_connector(slide, plot_x0, y_zero, plot_x1, y_zero, color_hex=prim.AXIS_LINE, width_pt=0.95)
        prim.add_textbox(
            slide, px, y_zero - 0.11, 0.30, 0.22,
            [{"runs": [("0", 8.2, False, prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}],
            word_wrap=False,
        )

        slot_w = plot_w / 3.0
        for bi, (yr_lbl, bval, blbl) in enumerate(p["bars"]):
            cx = xs[bi]
            bh = (abs(bval) / total_span) * avail_bar_h if (max_pos + max_neg) > 0 else 0.0
            if bval < 0:
                by = y_zero
                bfill = prim.RED if is_op else prim.SLATE_MED
                lbl_y = by + bh + 0.01
                vcol = prim.RED
            else:
                by = y_zero - bh
                if is_op:
                    bfill = prim.BLUE if bi == 2 else prim.SLATE_MED
                else:
                    bfill = prim.NAVY if bi == 2 else prim.SLATE_MED
                lbl_y = by - 0.22
                vcol = prim.BLUE if (is_op and bi == 2) else prim.NAVY

            if bh > 1e-4:
                prim.add_rect(slide, cx - bar_w / 2.0, by, bar_w, bh, fill_hex=bfill, line_hex=None)
            prim.add_textbox(
                slide, cx - 0.62, lbl_y, 1.24, 0.21,
                [{"runs": [(blbl, 9.6, bi == 2 or is_op, vcol)], "align": PP_ALIGN.CENTER}],
                word_wrap=False,
            )
            yr_pt = prim.fit_pt(yr_lbl, slot_w - 0.06, 8.6, bold=(bi == 2), min_pt=7.2)
            prim.add_textbox(
                slide, cx - slot_w / 2.0, py + panel_h - 0.25, slot_w, 0.22,
                [{"runs": [(yr_lbl, yr_pt, bi == 2, prim.NAVY if bi == 2 else prim.TEXT_MUTED)], "align": PP_ALIGN.CENTER}],
                word_wrap=False,
            )

    md_lines = [
        f"- 4面推移データ（実額：{unit}、比率：%）:",
        "",
        f"| 面 | 指標 | {years[0]} | {years[1]} | {years[2]} |",
        "|---|---|---:|---:|---:|",
        f"| 売上高 | 実額（{unit}） | {m['rev']['svals'][0]} | {m['rev']['svals'][1]} | {m['rev']['svals'][2]} |",
        f"| 売上高 | 前年比 | 対象外 | {bundle['s_rev_yoy_1']} | {bundle['s_rev_yoy_2']} |",
        f"| 売上総利益 | 実額（{unit}） | {m['gp']['svals'][0]} | {m['gp']['svals'][1]} | {m['gp']['svals'][2]} |",
        f"| 売上総利益 | 粗利率 | {m['gp']['sratios'][0]} | {m['gp']['sratios'][1]} | {m['gp']['sratios'][2]} |",
        f"| 販売費及び一般管理費 | 実額（{unit}） | {m['sga']['svals'][0]} | {m['sga']['svals'][1]} | {m['sga']['svals'][2]} |",
        f"| 販売費及び一般管理費 | 販管費率 | {m['sga']['sratios'][0]} | {m['sga']['sratios'][1]} | {m['sga']['sratios'][2]} |",
        f"| 営業利益 | 実額（{unit}） | {m['op']['svals'][0]} | {m['op']['svals'][1]} | {m['op']['svals'][2]} |",
        f"| 営業利益 | 営業利益率 | {m['op']['sratios'][0]} | {m['op']['sratios'][1]} | {m['op']['sratios'][2]} |",
    ]
    return md_lines


def render_pl_visual(slide, visual: dict[str, Any], body_top: float) -> tuple[str, list[str]]:
    page = int(visual.get("page", 1))
    years = [str(y) for y in visual.get("years", [])]
    rows = visual.get("rows", [])
    unit = str(visual.get("unit") or "百万円")
    bundle = compute_pl_bundle(years, rows, unit)

    if page == 1:
        return "pl_page1_table", render_pl_page1(slide, bundle, body_top)
    if page == 2:
        return "pl_page2_diff", render_pl_signed_2period(
            slide, bundle, pair_key="pl_01", prev_idx=0, curr_idx=1, body_top=body_top
        )
    if page == 3:
        return "pl_page3_diff", render_pl_signed_2period(
            slide, bundle, pair_key="pl_12", prev_idx=1, curr_idx=2, body_top=body_top
        )
    if page == 4:
        return "pl_page4_4panel", render_pl_page4(slide, bundle, body_top)
    raise ValueError(f"PL visual page must be 1..4, got {page}")


# ---------------------------------------------------------------------------
# Generic Native Editable Bar & Line Chart Renderers
# ---------------------------------------------------------------------------
def _nice_axis_ticks(v_min: float, v_max: float, max_ticks: int = 5) -> tuple[float, float, list[float]]:
    if abs(v_max - v_min) < 1e-9:
        if abs(v_max) < 1e-9:
            return 0.0, 1.0, [0.0, 1.0]
        pad = abs(v_max) * 0.25
        v_min, v_max = min(0.0, v_min - pad), max(0.0, v_max + pad)
    raw_range = v_max - v_min
    rough = raw_range / max(max_ticks - 1, 1)
    mag = 10.0 ** math.floor(math.log10(max(rough, 1e-9)))
    step = mag
    for mult in (1.0, 2.0, 2.5, 5.0, 10.0):
        cand = mult * mag
        if cand >= rough - 1e-12:
            step = cand
            break
    lo = math.floor(v_min / step) * step
    hi = math.ceil(v_max / step) * step
    ticks: list[float] = []
    cur = lo
    while cur <= hi + step * 1e-6:
        ticks.append(0.0 if abs(cur) < 1e-9 else round(cur, 6))
        cur += step
    return lo, hi, ticks


def render_bar_chart(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    labels: list[str],
    values: list[float],
    unit: str,
) -> list[str]:
    """Native PowerPoint bar chart (vertical for compact series, horizontal for many/long labels)."""
    if not labels or len(labels) != len(values):
        raise ValueError("bar visual requires non-empty labels and values of equal length")

    meta = f"単位：{unit}" if unit else ""
    prim.add_section_header(slide, x, y, w, title, right_meta=meta, rule_color=prim.NAVY)

    n = len(labels)
    max_lbl_len = max(len(lbl) for lbl in labels)
    use_horizontal = (n > 6) or (n >= 4 and max_lbl_len > 10)

    if use_horizontal:
        top_y = y + 0.40
        avail_h = max(h - 0.46, 1.40)
        row_step = min(avail_h / n, 0.62)
        bar_h = min(row_step * 0.48, 0.28)

        label_w = min(2.40, w * 0.36)
        val_w = min(1.25, w * 0.20)
        plot_x = x + label_w + 0.10
        plot_w = max(w - label_w - val_w - 0.20, 1.50)

        max_v = max(max(values), 0.0)
        min_v = min(min(values), 0.0)
        span = max(max_v - min_v, 1e-6)
        zero_x = plot_x + (abs(min_v) / span) * plot_w

        prim.add_connector(slide, zero_x, top_y, zero_x, top_y + row_step * n, color_hex=prim.AXIS_LINE, width_pt=0.95)

        for idx, (lbl, val) in enumerate(zip(labels, values)):
            ry = top_y + idx * row_step
            by = ry + (row_step - bar_h) / 2.0

            lbl_pt = prim.fit_pt(lbl, label_w - 0.04, 9.6 if n <= 6 else 8.8, bold=False, min_pt=7.6)
            prim.add_textbox(
                slide, x, ry, label_w, row_step,
                [{"runs": [(lbl, lbl_pt, False, prim.NAVY)], "align": PP_ALIGN.LEFT}],
                vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
            )

            bw = (abs(val) / span) * plot_w if abs(val) > 1e-12 else 0.0
            if val >= 0:
                bx = zero_x
                bcol = prim.BLUE
                vcol = prim.NAVY
            else:
                bx = zero_x - bw
                bcol = prim.RED
                vcol = prim.RED
            if bw > 1e-4:
                prim.add_rect(slide, bx, by, bw, bar_h, fill_hex=bcol)

            val_s = fmt_generic_val(val)
            v_pt = prim.fit_pt(val_s, val_w - 0.04, 9.4, bold=True, min_pt=8.0)
            prim.add_textbox(
                slide, plot_x + plot_w + 0.08, ry, val_w, row_step,
                [{"runs": [(val_s, v_pt, True, vcol)], "align": PP_ALIGN.RIGHT}],
                vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
            )
    else:
        plot_top = y + 0.44
        label_band_h = 0.44
        axis_w = 0.72
        plot_x = x + axis_w
        plot_w = w - axis_w - 0.12
        plot_h = max(h - 0.44 - label_band_h - 0.18, 1.40)
        plot_bot = plot_top + plot_h

        max_v = max(max(values), 0.0)
        min_v = min(min(values), 0.0)
        lo, hi, ticks = _nice_axis_ticks(min_v, max_v, max_ticks=5)
        span = max(hi - lo, 1e-6)

        pad_top = 0.28
        pad_bot = 0.28 if min_v < 0 else 0.04
        usable_h = max(plot_h - pad_top - pad_bot, 0.80)

        def val_to_y(v: float) -> float:
            return plot_top + pad_top + ((hi - v) / span) * usable_h

        for t in ticks:
            ty = val_to_y(t)
            is_z = abs(t) < 1e-9
            prim.add_connector(
                slide, plot_x, ty, plot_x + plot_w, ty,
                color_hex=prim.AXIS_LINE if is_z else prim.GRID_LINE,
                width_pt=0.95 if is_z else 0.6,
                dash=None if is_z else "sysDot",
            )
            prim.add_textbox(
                slide, x, ty - 0.11, axis_w - 0.08, 0.22,
                [{"runs": [(fmt_generic_val(t), 8.2, is_z, prim.NAVY if is_z else prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}],
                word_wrap=False,
            )

        zero_y = val_to_y(0.0)
        slot_w = plot_w / n
        bar_w = min(slot_w * 0.48, 1.05)

        for idx, (lbl, val) in enumerate(zip(labels, values)):
            cx = plot_x + slot_w * (idx + 0.5)
            bx = cx - bar_w / 2.0
            vy = val_to_y(val)
            bh = abs(vy - zero_y)

            if val >= 0:
                by = vy
                bcol = prim.BLUE
                lbl_y = by - 0.25
                vcol = prim.NAVY
            else:
                by = zero_y
                bcol = prim.RED
                lbl_y = by + bh + 0.02
                vcol = prim.RED

            if bh > 1e-4:
                prim.add_rect(slide, bx, by, bar_w, bh, fill_hex=bcol)

            val_s = fmt_generic_val(val)
            v_pt = prim.fit_pt(val_s, slot_w - 0.04, 9.6, bold=True, min_pt=8.0)
            prim.add_textbox(
                slide, plot_x + slot_w * idx, lbl_y, slot_w, 0.24,
                [{"runs": [(val_s, v_pt, True, vcol)], "align": PP_ALIGN.CENTER}],
                vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
            )

            cat_pt = prim.fit_pt(lbl, slot_w - 0.06, 9.2, bold=False, min_pt=7.6)
            prim.add_textbox(
                slide, plot_x + slot_w * idx, plot_bot + 0.04, slot_w, label_band_h,
                [{"runs": [(lbl, cat_pt, False, prim.NAVY)], "align": PP_ALIGN.CENTER}],
                vertical_anchor=MSO_ANCHOR.TOP, word_wrap=False,
            )

    md_lines = [
        f"- 棒グラフ（単位：{unit or '—'}）:",
        "",
        f"| 項目 | 値（{unit or '数値'}） |",
        "|---|---:|",
    ]
    for lbl, val in zip(labels, values):
        md_lines.append(f"| {lbl} | {fmt_generic_val(val)} |")
    return md_lines


def render_line_chart(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    labels: list[str],
    values: list[float],
    unit: str,
) -> list[str]:
    """Native PowerPoint polyline chart with markers, value labels, and dashed horizontal gridlines."""
    if not labels or len(labels) != len(values):
        raise ValueError("line visual requires non-empty labels and values of equal length")

    meta = f"単位：{unit}" if unit else ""
    prim.add_section_header(slide, x, y, w, title, right_meta=meta, rule_color=prim.NAVY)

    n = len(labels)
    plot_top = y + 0.46
    label_band_h = 0.42
    axis_w = 0.78
    plot_x = x + axis_w
    plot_w = w - axis_w - 0.16
    plot_h = max(h - 0.46 - label_band_h - 0.18, 1.40)
    plot_bot = plot_top + plot_h

    v_min_raw = min(values)
    v_max_raw = max(values)
    # Include 0 when values are reasonably close to 0 or cross zero
    lo_in = min(v_min_raw, 0.0) if v_min_raw <= 0.0 else (0.0 if v_min_raw < v_max_raw * 0.45 else v_min_raw)
    hi_in = max(v_max_raw, 0.0) if v_max_raw >= 0.0 else 0.0
    lo, hi, ticks = _nice_axis_ticks(lo_in, hi_in, max_ticks=5)
    span = max(hi - lo, 1e-6)

    pad_top = 0.30
    pad_bot = 0.18
    usable_h = max(plot_h - pad_top - pad_bot, 0.80)

    def val_to_y(v: float) -> float:
        return plot_top + pad_top + ((hi - v) / span) * usable_h

    for t in ticks:
        ty = val_to_y(t)
        is_z = abs(t) < 1e-9
        prim.add_connector(
            slide, plot_x, ty, plot_x + plot_w, ty,
            color_hex=prim.AXIS_LINE if is_z else prim.GRID_LINE,
            width_pt=0.95 if is_z else 0.6,
            dash=None if is_z else "sysDot",
        )
        prim.add_textbox(
            slide, x, ty - 0.11, axis_w - 0.08, 0.22,
            [{"runs": [(fmt_generic_val(t), 8.2, is_z, prim.NAVY if is_z else prim.TEXT_FAINT)], "align": PP_ALIGN.RIGHT}],
            word_wrap=False,
        )

    # Bottom x-axis rule
    prim.add_connector(slide, plot_x, plot_bot, plot_x + plot_w, plot_bot, color_hex=prim.BORDER, width_pt=0.85)

    slot_w = plot_w / n
    coords: list[tuple[float, float, str, float]] = []
    for idx, (lbl, val) in enumerate(zip(labels, values)):
        cx = plot_x + slot_w * (idx + 0.5)
        cy = val_to_y(val)
        coords.append((cx, cy, lbl, val))

    for i in range(len(coords) - 1):
        x1, y1, _, _ = coords[i]
        x2, y2, _, _ = coords[i + 1]
        prim.add_connector(slide, x1, y1, x2, y2, color_hex=prim.BLUE, width_pt=2.0)

    for idx, (cx, cy, lbl, val) in enumerate(coords):
        is_last = (idx == n - 1)
        prim.add_oval_marker(slide, cx, cy, radius_in=0.055 if is_last else 0.048, fill_hex=prim.BLUE)
        val_s = fmt_generic_val(val)
        v_pt = prim.fit_pt(val_s, max(slot_w, 0.90), 9.8 if is_last else 9.0, bold=True, min_pt=7.8)
        prim.add_textbox(
            slide, cx - max(slot_w / 2.0, 0.48), cy - 0.27, max(slot_w, 0.96), 0.22,
            [{"runs": [(val_s, v_pt, True, prim.BLUE if is_last else prim.NAVY)], "align": PP_ALIGN.CENTER}],
            word_wrap=False,
        )
        cat_pt = prim.fit_pt(lbl, max(slot_w - 0.04, 0.60), 9.0, bold=is_last, min_pt=7.4)
        prim.add_textbox(
            slide, cx - slot_w / 2.0, plot_bot + 0.05, slot_w, label_band_h,
            [{"runs": [(lbl, cat_pt, is_last, prim.NAVY if is_last else prim.TEXT_MUTED)], "align": PP_ALIGN.CENTER}],
            vertical_anchor=MSO_ANCHOR.TOP, word_wrap=False,
        )

    md_lines = [
        f"- 折れ線グラフ（単位：{unit or '—'}）:",
        "",
        f"| 時点・項目 | 値（{unit or '数値'}） |",
        "|---|---:|",
    ]
    for lbl, val in zip(labels, values):
        md_lines.append(f"| {lbl} | {fmt_generic_val(val)} |")
    return md_lines
