"""Generalized 4-slide PL renderers and native editable bar/line chart renderers."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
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
        return "0.0" if val == 0 else ("△" if val < 0 else "") + fmt_generic_val(abs(val))
    return f"{d:,.1f}"


def fmt_actual_pct(ratio_dec: Decimal | None) -> str:
    if ratio_dec is None:
        return "—"
    d = r1(ratio_dec)
    if d < 0:
        return f"△{abs(d):.1f}%"
    if d == 0:
        return "0.0%" if not ratio_dec else ("△" if ratio_dec < 0 else "") + fmt_generic_val(abs(ratio_dec)) + "%"
    return f"{d:.1f}%"


def fmt_signed_pct(pct_dec: Decimal | None) -> str:
    if pct_dec is None:
        return "—"
    d = r1(pct_dec)
    if d > 0:
        return f"+{d:.1f}%"
    if d < 0:
        return f"−{abs(d):.1f}%"
    return fmt_tick(pct_dec) + "%" if pct_dec else "0.0%"


def fmt_variance_num(diff: Decimal) -> str:
    """Format monetary variance with explicit + or − sign; zero carries no sign."""
    d = r1(diff)
    if d > 0:
        return f"+{d:,.1f}"
    if d < 0:
        return f"−{abs(d):,.1f}"
    return fmt_tick(diff) if diff else "0.0"


def fmt_variance_pt(pt_dec: Decimal | None, with_unit: bool = False) -> str:
    if pt_dec is None:
        return "—"
    d = r1(pt_dec)
    unit = "pt" if with_unit else ""
    if d > 0:
        return f"+{d:.1f}{unit}"
    if d < 0:
        return f"−{abs(d):.1f}{unit}"
    return fmt_tick(pt_dec) + unit if pt_dec else f"0.0{unit}"


def fmt_tick(tick: float | Decimal) -> str:
    return ("+" if tick > 0 else "") + fmt_generic_val(tick)


def fmt_generic_val(v: float | Decimal) -> str:
    """Do not turn e.g. 0.001 or distinct adjacent tick marks into 0."""
    if not math.isfinite(v):
        raise ValueError("グラフには有限の数値を指定してください")
    if v == 0:
        return "0"
    magnitude = Decimal(str(v))
    if isinstance(v, Decimal) and magnitude.adjusted() < -1:
        # Preserve sign and two significant digits even when one-decimal rounding yields zero.
        magnitude = magnitude.quantize(Decimal(1).scaleb(magnitude.adjusted() - 1), rounding=ROUND_HALF_UP)
    return format(magnitude.normalize(), ",f").replace("-", "−")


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
    if is_ratio and 0.5 <= raw_span <= 100:
        return [0.5, 1.0, 2.0, 2.5, 3.0, 4.0, 5.0, 10.0, 20.0, 25.0, 50.0, 100.0]
    exp_min = max(-2, math.floor(math.log10(max(raw_span, 1e-3))) - 2)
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
    min_tick_spacing = max(0.56, max((len(lbl) for lbl in labels), default=0) * 0.08 + 0.10)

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

        k_min = -math.floor(neg_max / step + 1e-9) if neg_max >= step - 1e-9 else 0
        k_max = math.floor(pos_max / step + 1e-9) if pos_max >= step - 1e-9 else 0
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

    if is_exact_zero or val == 0 or axis.px_per_unit <= 0.0:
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

    font_pt = _fit_label(lbl_text, lw, font_pt, bold=lbold)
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
        if tick == 0:
            continue
        tx = axis.x_zero + tick * axis.px_per_unit
        prim.add_connector(slide, tx, y_body_top, tx, y_body_bot, color_hex=prim.GRID_LINE, width_pt=0.65)

    prim.add_connector(slide, axis.x_zero, y_body_top, axis.x_zero, y_body_bot, color_hex=zero_color, width_pt=zero_pt)

    for tick in axis.ticks:
        is_zero = tick == 0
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
def compute_pl_bundle(
    years: list[str], rows: list[list[float | int]], unit: str, *, rounding_allowance: float = 0
) -> dict[str, Any]:
    if len(years) != 3:
        raise ValueError(f"PL visual requires exactly 3 years, got {len(years)}")
    if len(rows) != 3 or any(not isinstance(r, (list, tuple)) or len(r) != 5 for r in rows):
        raise ValueError("PL visual requires rows as 3 periods x 5 values [売上高, 売上原価, 粗利, 販管費, 営業利益]")

    if not all(isinstance(y, str) for y in years) or len({y.strip() for y in years}) != 3 or not all(y.strip() for y in years):
        raise ValueError("PLには異なる3期間を指定してください")
    year_numbers = [re.search(r"(?<![0-9])(?:19|20)[0-9]{2}(?![0-9])", y) for y in years]
    if all(year_numbers):
        series = [int(m.group()) for m in year_numbers]
        if series != list(range(series[0], series[0] + 3)):
            raise ValueError("前年差を求めるため、連続する3期を古い順に指定してください")
    if not all(isinstance(v, (float, int, Decimal)) and not isinstance(v, bool)
               and math.isfinite(v) for row in rows for v in row):
        raise ValueError("PLには有限の数値を指定してください")
    if not (isinstance(rounding_allowance, (int, float, Decimal))
            and not isinstance(rounding_allowance, bool) and 0 <= rounding_allowance <= 1):
        raise ValueError("原典の端数差の許容幅は表示単位で0以上1以下にしてください")
    allowance = to_dec(rounding_allowance)
    decs = [[to_dec(v) for v in period_row] for period_row in rows]
    for year, (rev, cost, gp, sga, op) in zip(years, decs):
        if rev < 0:
            raise ValueError(f"{year}の売上高が負です。対象期間と符号を確認してください")
        residual = max(abs(rev - cost - gp), abs(gp - sga - op))
        if residual > allowance and residual >= Decimal("1e-7"):
            raise ValueError(f"{year}の売上総利益または営業利益が一致しません。丸め前の金額を確認してください")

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
        [float(pl_01[k]["pt_dec"] or Decimal(0)) for k in pt_keys]
        + [float(pl_12[k]["pt_dec"] or Decimal(0)) for k in pt_keys]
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
        [{"runs": [(f"金額は{unit}、比率は売上高に対する割合。前年差は最終期と前期の差（{unit}またはpt）", 8.8, False, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
        word_wrap=False,
    )

    col_widths = [prim.CONTENT_W - 4 * 2.27] + [2.27] * 4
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
    from pptx.oxml.ns import qn as _qn
    tblPr = tbl._tbl.tblPr
    for attr in ("bandRow", "firstRow", "bandCol", "firstCol", "lastRow", "lastCol"):
        tblPr.set(attr, "0")
    _sid = tblPr.find(_qn("a:tableStyleId"))
    if _sid is not None:
        tblPr.remove(_sid)
    for ci, cw in enumerate(col_widths):
        tbl.columns[ci].width = Inches(cw)
    for ri, rh in enumerate(row_heights):
        tbl.rows[ri].height = Inches(rh)

    tblPr = tbl._tbl.tblPr
    tblPr.set("firstRow", "0")
    tblPr.set("bandRow", "0")

    headers = ["項目", years[0], years[1], years[2]]
    hdr_pt = min(_fit_label(y, 1.95, 10.6, bold=True, min_pt=8.0) for y in years)
    latest = bundle["pl_12"]
    deltas = ["直近の前年差", latest["rev"]["s_diff"]]
    for key in PL_KEYS[1:]:
        deltas.extend([latest[key]["s_diff"], latest[key]["s_pt_unit"]])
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
        for ci, txt in enumerate([*vals, deltas[ri]]):
            cell = tbl.cell(ri, ci)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            cell.fill.fore_color.rgb = prim.rgb(rfill)
            prim.set_cell_borders(cell, top_hex=tb, bottom_hex=bb, top_pt=tpt, bottom_pt=bpt)
            align = PP_ALIGN.LEFT if ci == 0 else PP_ALIGN.RIGHT
            is_bold = ci in bold_cols or (ci == 4 and ri in (0, 8, 9))
            col = prim.BLUE if (ri == 9 and ci in (3, 4)) else col_def
            if ci == 4:
                cell.fill.fore_color.rgb = prim.rgb(prim.BLUE_TINT if ri in (8, 9) else prim.HEADER_BG)
            cell_pt = _fit_label(txt, col_widths[ci] - 0.32, fsz, bold=is_bold)
            prim.populate_text_frame(
                cell.text_frame,
                [{"runs": [(txt, cell_pt, is_bold, col)], "align": align}],
                vertical_anchor=MSO_ANCHOR.MIDDLE,
                margin_lr=0.16,
                margin_tb=0.02,
                word_wrap=False,
            )

    md_lines = [
        f"- 3期PL実績表（単位：{unit}、比率は対売上高%）:",
        "",
        "| 項目 | " + " | ".join(years) + " | 直近の前年差 |",
        "|---|---:|---:|---:|---:|",
    ]
    for i, (values, *_) in enumerate(rows_spec[1:], 1):
        md_lines.append("| " + " | ".join([*values, deltas[i]]) + " |")
    return md_lines


# ---------------------------------------------------------------------------
# PL Page 2 & 3: 2-Period Table + Shared-Scale Signed Variance Bars
# ---------------------------------------------------------------------------
def _split_period_header(label: str) -> tuple[str, str | None]:
    if "（" in label and len(label) > 9:
        year, extra = label.split("（", 1)
        return year.strip(), "（" + extra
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
        [{"runs": [("前年差は左が減少、右が増加。前後の比較で金額と比率差の目盛をそれぞれ統一", 8.3, False, prim.TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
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
        p1_pt = _fit_label(l1, hw - 0.08, 9.6, bold=True, min_pt=7.8)
        paras: list[dict[str, Any]] = [
            {"runs": [(l1, p1_pt, True, prim.NAVY)], "align": PP_ALIGN.RIGHT, "line_spacing": 1.04}
        ]
        if l2:
            p2_pt = _fit_label(l2, hw - 0.08, 8.0, bold=True, min_pt=7.0)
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
    scale_h = min(1.0, avail_for_rows / 3.54)

    def rh_s(base_h: float) -> float:
        return round(base_h * scale_h, 4)

    rows = [
        ("amt", "売上高", pl["rev"]["s_prev"], pl["rev"]["s_curr"], float(pl["rev"]["diff"]), pl["rev"]["is_zero_diff"], pl["rev"]["s_diff"], None, False, "", rh_s(0.43), prim.WHITE, prim.BORDER_LIGHT, 0.55, "major"),
        ("amt", "売上原価", pl["cogs"]["s_prev"], pl["cogs"]["s_curr"], float(pl["cogs"]["diff"]), pl["cogs"]["is_zero_diff"], pl["cogs"]["s_diff"], None, False, "", rh_s(0.40), prim.WHITE, None, 0.0, "cost"),
        ("pt", "　　売上原価率", pl["cogs"]["s_ratio_prev"], pl["cogs"]["s_ratio_curr"], None, False, "", float(pl["cogs"]["pt_dec"] or Decimal(0)), pl["cogs"]["is_zero_pt"], pl["cogs"]["s_pt_bar"], rh_s(0.35), prim.WHITE, prim.BORDER, 0.75, "ratio_cost"),
        ("amt", "売上総利益", pl["gp"]["s_prev"], pl["gp"]["s_curr"], float(pl["gp"]["diff"]), pl["gp"]["is_zero_diff"], pl["gp"]["s_diff"], None, False, "", rh_s(0.42), prim.WHITE, None, 0.0, "major"),
        ("pt", "　　粗利率", pl["gp"]["s_ratio_prev"], pl["gp"]["s_ratio_curr"], None, False, "", float(pl["gp"]["pt_dec"] or Decimal(0)), pl["gp"]["is_zero_pt"], pl["gp"]["s_pt_bar"], rh_s(0.35), prim.WHITE, prim.BORDER, 0.75, "ratio_pos"),
        ("amt", "販売費及び一般管理費", pl["sga"]["s_prev"], pl["sga"]["s_curr"], float(pl["sga"]["diff"]), pl["sga"]["is_zero_diff"], pl["sga"]["s_diff"], None, False, "", rh_s(0.40), prim.WHITE, None, 0.0, "cost"),
        ("pt", "　　販管費率", pl["sga"]["s_ratio_prev"], pl["sga"]["s_ratio_curr"], None, False, "", float(pl["sga"]["pt_dec"] or Decimal(0)), pl["sga"]["is_zero_pt"], pl["sga"]["s_pt_bar"], rh_s(0.35), prim.WHITE, prim.BLUE_BORDER, 1.0, "ratio_cost"),
        ("amt", "営業利益", pl["op"]["s_prev"], pl["op"]["s_curr"], float(pl["op"]["diff"]), pl["op"]["is_zero_diff"], pl["op"]["s_diff"], None, False, "", rh_s(0.46), prim.BLUE_TINT, None, 0.0, "op"),
        ("pt", "　　営業利益率", pl["op"]["s_ratio_prev"], pl["op"]["s_ratio_curr"], None, False, "", float(pl["op"]["pt_dec"] or Decimal(0)), pl["op"]["is_zero_pt"], pl["op"]["s_pt_bar"], rh_s(0.38), prim.BLUE_TINT_SOFT, prim.NAVY, 1.5, "ratio_op"),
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
        fsz = min(_fit_label(s_prev, w_prev - 0.08, fsz, bold=is_op),
                  _fit_label(s_curr, w_curr - 0.08, fsz, bold=is_op or is_major or is_ratio_op))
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
    prior_lbl = "前々期・前期"
    latest_lbl = "直近期"
    op_lbl = "直近期の営業利益"
    w_prior = 0.97
    w_latest = 0.64
    w_op = 1.34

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
            idx1, x1, y1, _ = line_coords[i]
            idx2, x2, y2, _ = line_coords[i + 1]
            if idx2 != idx1 + 1:
                continue
            prim.add_connector(slide, x1, y1, x2, y2, color_hex=prim.BLUE, width_pt=1.85)
        for _idx, cx, cy, lbl in line_coords:
            prim.add_oval_marker(slide, cx, cy, radius_in=0.046, fill_hex=prim.BLUE)
            prim.add_textbox(
                slide, cx - 0.62, cy - 0.24, 1.24, 0.20,
                [{"runs": [(lbl, 9.4, True, prim.BLUE)], "align": PP_ALIGN.CENTER}],
                word_wrap=False,
            )

        for idx, pt in enumerate(p["line_pts"]):
            if pt is not None:
                continue
            missing = "対象外" if p["is_yoy"] and idx == 0 else "算出不可"
            prim.add_textbox(
                slide, xs[idx] - 0.62, y_line_top + 0.08, 1.24, 0.20,
                [{"runs": [(missing, 7.8, False, prim.TEXT_FAINT)], "align": PP_ALIGN.CENTER}],
                word_wrap=False,
            )

        # Lower zero-based vertical bars (handles both all-positive and mixed/negative values cleanly)
        bar_vals = [b[1] for b in p["bars"]]
        max_pos = max([v for v in bar_vals if v > 0.0], default=0.0)
        max_neg = max([-v for v in bar_vals if v < 0.0], default=0.0)
        has_neg = max_neg > 0.0

        y_bar_top = y_sep + 0.25
        y_bar_bot = py + panel_h - (0.48 if has_neg else 0.28)
        avail_bar_h = y_bar_bot - y_bar_top
        if avail_bar_h <= 0.12:
            raise ValueError("PL推移図に必要な高さがありません。見出しまたは出典を短くしてください")
        total_span = max_pos + max_neg or 1.0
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
            by = y_zero if bval < 0 else y_zero - bh
            bfill = prim.SLATE_MED if bi < 2 else (prim.BLUE if is_op else prim.NAVY)
            lbl_y = by + bh + 0.01 if bval < 0 else by - 0.22
            vcol = prim.BLUE if (is_op and bi == 2) else prim.NAVY

            if bh > 1e-4:
                prim.add_rect(slide, cx - bar_w / 2.0, by, bar_w, bh, fill_hex=bfill, line_hex=None)
            prim.add_textbox(
                slide, cx - 0.62, lbl_y, 1.24, 0.21,
                [{"runs": [(blbl, 9.6, bi == 2 or is_op, vcol)], "align": PP_ALIGN.CENTER}],
                word_wrap=False,
            )
            yr_pt = _fit_label(yr_lbl, slot_w - 0.06, 8.6, bold=(bi == 2), min_pt=7.2)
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
    page = visual.get("page", 1)
    if type(page) is not int or page not in range(1, 5):
        raise ValueError("PLの頁番号には1〜4の整数を指定してください")
    years = visual.get("years", [])
    rows = visual.get("rows", [])
    unit = str(visual.get("unit") or "百万円")
    bundle = compute_pl_bundle(years, rows, unit, rounding_allowance=visual.get("rounding_allowance", 0))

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
    if v_max == v_min:
        if v_max == 0:
            return 0.0, 1.0, [0.0, 1.0]
        pad = abs(v_max) * 0.25
        v_min, v_max = min(0.0, v_min - pad), max(0.0, v_max + pad)
    raw_range = v_max - v_min
    rough = raw_range / max(max_ticks - 1, 1)
    mag = 10.0 ** math.floor(math.log10(rough))
    step = mag
    for mult in (1.0, 2.0, 2.5, 5.0, 10.0):
        cand = mult * mag
        if cand >= rough:
            step = cand
            break
    # Integer tick indices avoid duplicate labels and floating point accumulation.
    step_dec = Decimal(f"{step:.12g}")
    low = math.floor(to_dec(v_min) / step_dec)
    high = math.ceil(to_dec(v_max) / step_dec)
    ticks = [float(i * step_dec) for i in range(low, high + 1)]
    return ticks[0], ticks[-1], ticks


def _axis_label_width(ticks, width):
    required = max(prim.measure_text_in(fmt_generic_val(t), 8.2, bold=(t == 0)) for t in ticks) + 0.14
    if required > width * 0.30:
        raise ValueError("目盛を表示できません。単位を変更してください")
    return max(0.72, required)


def _check_series(labels, values):
    if len(labels) < 2 or len(labels) != len(values):
        raise ValueError("比較には2点以上の項目と同数の数値が必要です")
    if any(not label.strip() for label in labels) or len({s.strip() for s in labels}) != len(labels):
        raise ValueError("グラフの項目名に空欄または重複があります")
    if not all(isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) and math.isfinite(v) for v in values):
        raise ValueError("グラフには有限の数値を指定してください")


def _fit_label(text, width, size, bold=False, min_pt=7.6):
    pt = prim.fit_pt(text, width, size, bold=bold, min_pt=min_pt)
    if prim.measure_text_in(text, pt, bold=bold) > width:
        raise ValueError(f"グラフの表示幅を超えています。項目名や単位を見直してください（{text}）")
    return pt


def _tone_color(tone: str | None, *, default_hex: str) -> str:
    return {
        "accent": prim.OXFORD_BLUE,
        "risk": prim.BURGUNDY,
        "muted": prim.STEEL,
        "default": default_hex,
    }.get(tone or "default", default_hex)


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
    *,
    bar_tones: list[str] | None = None,
    reference_line: dict | None = None,
    force_horizontal: bool = False,
) -> list[str]:
    """Native PowerPoint bar chart with optional semantic tones and benchmark reference line."""
    _check_series(labels, values)

    meta = f"単位：{unit}" if unit else ""
    prim.add_section_header(slide, x, y, w, title, right_meta=meta, rule_color=prim.NAVY)

    n = len(labels)
    max_lbl_w = max(prim.measure_text_in(lbl, 8.6) for lbl in labels)
    use_horizontal = force_horizontal or n > 6 or max_lbl_w + 0.06 > (w - 0.84) / n
    ref_val = float(reference_line["value"]) if reference_line is not None else None

    # Use one consistent decimal precision across a bar series when large values mix precisions (e.g. 2dp with 0dp/1dp)
    def _dp_count(v: float) -> int:
        s = format(Decimal(str(v)).normalize(), "f")
        return len(s.split(".")[1]) if "." in s else 0

    dps = {_dp_count(float(v)) for v in values}
    max_abs = max((abs(float(v)) for v in values), default=0.0)
    uniform_1dp = len(dps) >= 2 and max_abs >= 100.0

    def _fmt_bar(v: float) -> str:
        if uniform_1dp:
            return f"{float(v):,.1f}".replace("-", "−")
        return fmt_generic_val(v)

    if use_horizontal:
        ref_top_pad = 0.28 if reference_line is not None else 0.0
        top_y = y + 0.38 + ref_top_pad
        avail_h = max(h - 0.44 - ref_top_pad, 1.30)
        row_step = min(avail_h / n, 0.92)
        bar_h = min(row_step * 0.44, 0.34)

        if row_step < 0.22:
            raise ValueError("横棒の項目数が多すぎます。比較を分割してください")
        label_w = min(max(max_lbl_w + 0.12, 1.05), w * 0.44)
        val_w = min(1.15, w * 0.19)
        plot_x = x + label_w + 0.08
        plot_w = max(w - label_w - val_w - 0.16, 1.40)

        all_v = list(values) + ([ref_val] if ref_val is not None else [])
        max_v = max(max(all_v), 0.0)
        min_v = min(min(all_v), 0.0)
        span = max_v - min_v or 1.0
        zero_x = plot_x + (abs(min_v) / span) * plot_w

        prim.add_connector(slide, zero_x, top_y, zero_x, top_y + row_step * n, color_hex=prim.AXIS_LINE, width_pt=0.95)

        shared_lbl_pt = min(
            _fit_label(
                lbl,
                label_w - 0.04,
                9.6 if n <= 6 else 8.8,
                bold=bool(bar_tones and i < len(bar_tones) and bar_tones[i] in ("accent", "risk")),
                min_pt=7.6,
            )
            for i, lbl in enumerate(labels)
        )
        for idx, (lbl, val) in enumerate(zip(labels, values)):
            ry = top_y + idx * row_step
            by = ry + (row_step - bar_h) / 2.0
            tone = bar_tones[idx] if bar_tones and idx < len(bar_tones) else None

            prim.add_textbox(
                slide, x, ry, label_w, row_step,
                [{"runs": [(lbl, shared_lbl_pt, tone in ("accent", "risk"), prim.NAVY)], "align": PP_ALIGN.LEFT}],
                vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
            )

            bw = (abs(val) / span) * plot_w if abs(val) > 1e-12 else 0.0
            if tone is not None:
                bcol = _tone_color(tone, default_hex=prim.NAVY)
                vcol = prim.BURGUNDY if tone == "risk" else (prim.OXFORD_BLUE if tone == "accent" else prim.NAVY)
            elif val >= 0:
                bcol = prim.OXFORD_BLUE
                vcol = prim.NAVY
            else:
                bcol = prim.BURGUNDY
                vcol = prim.BURGUNDY
            bx = zero_x if val >= 0 else zero_x - bw
            if bw > 1e-4:
                prim.add_rect(slide, bx, by, bw, bar_h, fill_hex=bcol)

            val_s = _fmt_bar(val)
            v_pt = _fit_label(val_s, val_w - 0.04, 9.4, bold=True, min_pt=8.0)
            prim.add_textbox(
                slide, plot_x + plot_w + 0.06, ry, val_w, row_step,
                [{"runs": [(val_s, v_pt, True, vcol)], "align": PP_ALIGN.RIGHT}],
                vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
            )

        if reference_line is not None and ref_val is not None:
            rx = plot_x + ((ref_val - min_v) / span) * plot_w
            rcol = _tone_color(reference_line.get("tone"), default_hex=prim.NAVY)
            prim.add_connector(
                slide, rx, top_y - 0.04, rx, top_y + row_step * n + 0.04,
                color_hex=rcol, width_pt=1.0, dash="dash",
            )
            rlbl = str(reference_line["label"])
            rw = min(plot_w * 0.78, max(1.3, prim.measure_text_in(rlbl, 8.0, bold=True) + 0.22))
            rlx = min(max(rx - rw / 2.0, plot_x), plot_x + plot_w - rw)
            prim.add_rect(slide, rlx, top_y - 0.28, rw, 0.22, fill_hex=prim.WHITE, line_hex=rcol, line_pt=0.75)
            rpt = _fit_label(rlbl, rw - 0.08, 8.0, bold=True, min_pt=7.0)
            prim.add_textbox(
                slide, rlx, top_y - 0.28, rw, 0.22,
                [{"runs": [(rlbl, rpt, True, rcol)], "align": PP_ALIGN.CENTER}],
                vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
            )
    else:
        plot_top = y + 0.42
        label_band_h = 0.42
        plot_h = max(h - 0.42 - label_band_h - 0.16, 1.35)
        plot_bot = plot_top + plot_h

        all_v = list(values) + ([ref_val] if ref_val is not None else [])
        max_v = max(max(all_v), 0.0)
        min_v = min(min(all_v), 0.0)
        lo, hi, ticks = _nice_axis_ticks(min_v, max_v, max_ticks=5)
        axis_w = _axis_label_width(ticks, w)
        plot_x = x + axis_w
        plot_w = w - axis_w - 0.12
        span = hi - lo

        pad_top = 0.28
        pad_bot = 0.28 if min_v < 0 else 0.04
        usable_h = max(plot_h - pad_top - pad_bot, 0.80)

        def val_to_y(v: float) -> float:
            return plot_top + pad_top + ((hi - v) / span) * usable_h

        for t in ticks:
            ty = val_to_y(t)
            is_z = t == 0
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

        shared_cat_pt = min(
            _fit_label(lbl, slot_w - 0.06, 9.2, bold=False, min_pt=7.6)
            for lbl in labels
        )
        bar_rects: list[tuple[float, float, float, float]] = []
        for idx, (lbl, val) in enumerate(zip(labels, values)):
            cx = plot_x + slot_w * (idx + 0.5)
            bx = cx - bar_w / 2.0
            vy = val_to_y(val)
            bh = abs(vy - zero_y)
            tone = bar_tones[idx] if bar_tones and idx < len(bar_tones) else None

            if tone is not None:
                bcol = _tone_color(tone, default_hex=prim.NAVY)
                vcol = prim.BURGUNDY if tone == "risk" else (prim.OXFORD_BLUE if tone == "accent" else prim.NAVY)
            elif val >= 0:
                bcol = prim.OXFORD_BLUE
                vcol = prim.NAVY
            else:
                bcol = prim.BURGUNDY
                vcol = prim.BURGUNDY

            if val >= 0:
                by = vy
                lbl_y = by - 0.25
            else:
                by = zero_y
                lbl_y = by + bh + 0.02

            if bh > 1e-4:
                prim.add_rect(slide, bx, by, bar_w, bh, fill_hex=bcol)
                bar_rects.append((bx, by, bx + bar_w, by + bh))

            val_s = _fmt_bar(val)
            v_pt = _fit_label(val_s, slot_w - 0.04, 9.6, bold=True, min_pt=8.0)
            prim.add_textbox(
                slide, plot_x + slot_w * idx, lbl_y, slot_w, 0.24,
                [{"runs": [(val_s, v_pt, True, vcol)], "align": PP_ALIGN.CENTER}],
                vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
            )

            prim.add_textbox(
                slide, plot_x + slot_w * idx, plot_bot + 0.04, slot_w, label_band_h,
                [{"runs": [(lbl, shared_cat_pt, False, prim.NAVY)], "align": PP_ALIGN.CENTER}],
                vertical_anchor=MSO_ANCHOR.TOP, word_wrap=False,
            )

        if reference_line is not None and ref_val is not None:
            ry = val_to_y(ref_val)
            rcol = _tone_color(reference_line.get("tone"), default_hex=prim.NAVY)
            prim.add_connector(slide, plot_x, ry, plot_x + plot_w, ry, color_hex=rcol, width_pt=1.0, dash="dash")
            rlbl = str(reference_line["label"])
            rw = min(plot_w * 0.46, max(1.25, prim.measure_text_in(rlbl, 8.0, bold=True) + 0.20))
            rh = 0.21
            # Test non-colliding candidate positions (center gap between bars, right, left, above/below line)
            cand_xs = [plot_x + (plot_w - rw) / 2.0, plot_x + plot_w - rw, plot_x + 0.04]
            if len(bar_rects) >= 2:
                for b_a, b_b in zip(bar_rects, bar_rects[1:]):
                    gap_mid = (b_a[2] + b_b[0]) / 2.0 - rw / 2.0
                    cand_xs.insert(0, min(max(gap_mid, plot_x + 0.04), plot_x + plot_w - rw))
            cand_ys = [ry - rh - 0.08, ry + 0.08]

            def _overlap_area(px: float, py: float) -> float:
                tot_ov = 0.0
                pad = 0.05
                for rx0, ry0, rx1, ry1 in bar_rects:
                    ox = max(0.0, min(px + rw, rx1 + pad) - max(px, rx0 - pad))
                    oy = max(0.0, min(py + rh, ry1 + pad) - max(py, ry0 - pad))
                    tot_ov += ox * oy
                return tot_ov

            best_xy = (plot_x + plot_w - rw, ry - rh - 0.08)
            best_ov = float("inf")
            for py in cand_ys:
                for px in cand_xs:
                    ov = _overlap_area(px, py)
                    if ov < best_ov:
                        best_ov = ov
                        best_xy = (px, py)
                        if ov == 0.0:
                            break
                if best_ov == 0.0:
                    break
            rlx, rly = best_xy
            prim.add_rect(slide, rlx, rly, rw, rh, fill_hex=prim.WHITE, line_hex=rcol, line_pt=0.75)
            rpt = _fit_label(rlbl, rw - 0.08, 8.0, bold=True, min_pt=7.0)
            prim.add_textbox(
                slide, rlx, rly, rw, rh,
                [{"runs": [(rlbl, rpt, True, rcol)], "align": PP_ALIGN.CENTER}],
                vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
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
    _check_series(labels, values)

    meta = f"単位：{unit}" if unit else ""
    prim.add_section_header(slide, x, y, w, title, right_meta=meta, rule_color=prim.NAVY)

    n = len(labels)
    plot_top = y + 0.46
    label_band_h = 0.42
    plot_h = max(h - 0.46 - label_band_h - 0.18, 1.40)
    plot_bot = plot_top + plot_h

    v_min_raw = min(values)
    v_max_raw = max(values)
    # Include 0 when values are reasonably close to 0 or cross zero
    lo_in = min(v_min_raw, 0.0) if v_min_raw <= 0.0 else (0.0 if v_min_raw < v_max_raw * 0.45 else v_min_raw)
    hi_in = max(v_max_raw, 0.0) if v_max_raw >= 0.0 else 0.0
    lo, hi, ticks = _nice_axis_ticks(lo_in, hi_in, max_ticks=5)
    axis_w = _axis_label_width(ticks, w)
    plot_x = x + axis_w
    plot_w = w - axis_w - 0.16
    span = hi - lo

    pad_top = 0.30
    pad_bot = 0.34
    usable_h = max(plot_h - pad_top - pad_bot, 0.80)

    def val_to_y(v: float) -> float:
        return plot_top + pad_top + ((hi - v) / span) * usable_h

    for t in ticks:
        ty = val_to_y(t)
        is_z = t == 0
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
        v_pt = _fit_label(val_s, slot_w - 0.04, 9.8 if is_last else 9.0, bold=True, min_pt=7.8)
        # Keep values clear of steep slopes and place trough labels below the marker.
        above = True
        neighbours = [coords[j][1] for j in (idx - 1, idx + 1) if 0 <= j < n]
        if min(neighbours) < cy and max(neighbours) <= cy:
            above = False
        label_w = min(slot_w, prim.measure_text_in(val_s, v_pt, bold=True) + 0.06)
        shift = 0.0
        if min(neighbours) < cy < max(neighbours):
            shift = min((slot_w - label_w) * 0.45, label_w / 2 + 0.04) * (1 if neighbours[0] < cy else -1)
        prim.add_textbox(
            slide, cx + shift - label_w / 2.0, cy - 0.29 if above else cy + 0.07, label_w, 0.22,
            [{"runs": [(val_s, v_pt, True, prim.BLUE if is_last else prim.NAVY)], "align": PP_ALIGN.CENTER}],
            word_wrap=False,
        )
        cat_pt = _fit_label(lbl, slot_w - 0.04, 9.0, bold=is_last, min_pt=7.4)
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


def render_composition(slide, visual, top, height, title):
    """Compare components against a shared denominator, including very small shares."""
    labels, values = visual["labels"], visual["values"]
    total = to_dec(visual["total"])
    amounts = [to_dec(v) for v in values]
    notes = visual.get("bases") or [""] * len(labels)
    unit = visual["unit"]
    if (not 2 <= len(labels) <= 6 or len(set(labels)) != len(amounts)
        or len(notes) != len(amounts) or len(labels)!=len(amounts)
        or total <= 0 or min(amounts)<0 or sum(amounts) != total):
        raise ValueError("構成比の対象は同じ単位の2〜6項目。合計・内訳・表示名を確認してください")
    def put(x,y,w,h,text,pt,bold=False,color=prim.NAVY,align=PP_ALIGN.LEFT):
        size=prim.fit_pt(text,w,pt,bold=bold,min_pt=9.0)
        if prim.measure_text_in(text,size,bold=bold)>w+0.02:
            raise ValueError(f"構成比の説明を短くしてください {text}")
        prim.add_textbox(slide,prim.X_LEFT+x,y,w,h,[{"runs":[(text,size,bold,color)],"align":align}],word_wrap=False)
    total_txt=f"合計　{fmt_generic_val(total)}{unit}"
    put(0,top,8.8,.48,title,14,True)
    put(8.85,top,prim.CONTENT_W-8.85,.48,total_txt,14,True,prim.BLUE,PP_ALIGN.RIGHT)
    prim.add_hline(slide,prim.X_LEFT,top+.58,prim.CONTENT_W,color_hex=prim.NAVY,thickness_pt=1)
    put(3.1,top+.64,5.25,.31,"全体に占める割合",10,False,prim.TEXT_MUTED)
    put(8.42,top+.64,1.68,.31,unit,10,False,prim.TEXT_MUTED,PP_ALIGN.RIGHT)
    put(10.23,top+.64,2,.31,"構成比",10,False,prim.TEXT_MUTED,PP_ALIGN.RIGHT)
    md=[total_txt,"","| 内訳 | 数量・金額 | 構成比 | 集計・課金条件 |","| --- | ---: | ---: | --- |"]
    gap=(height-1.54)/len(labels)
    for j,(label,amount,note) in enumerate(zip(labels,amounts,notes)):
        ratio=amount/total
        pct=fmt_generic_val(r1(ratio*100))+"%" if ratio==0 or ratio>=Decimal('0.001') else "0.1%未満"
        y=top+1.01+gap*j
        h=min(.49,gap*.53)
        cy=y+gap*.5-(.13 if note else 0)
        color=prim.BLUE if amount==max(amounts) else prim.SLATE_MED
        put(0,cy-h/2,2.97,h,label,14,True)
        prim.add_rect(slide,prim.X_LEFT+3.1,cy-h*.31,5.25,h*.62,fill_hex=prim.BORDER_LIGHT)
        if amount:
            prim.add_rect(slide,prim.X_LEFT+3.1,cy-h*.31,float(ratio)*5.25,h*.62,fill_hex=color)
        put(8.42,cy-h/2,1.68,h,fmt_generic_val(amount),15,True,prim.NAVY,PP_ALIGN.RIGHT)
        put(10.23,cy-h/2,2,h,pct,16,True,color,PP_ALIGN.RIGHT)
        if note:
            put(0,cy+h*.54,prim.CONTENT_W,.25,note,10.5,False,prim.TEXT_MUTED)
        prim.add_hline(slide,prim.X_LEFT,y+gap,prim.CONTENT_W,color_hex=prim.BORDER_LIGHT,thickness_pt=.7)
        md.append(f"| {label} | {fmt_generic_val(amount)} | {pct} | {note} |")
    source = visual.get("total_source")
    if source:
        put(0,top+height-.4,prim.CONTENT_W,.31,"合計の出典　"+source,9.3,False,prim.TEXT_MUTED)
        md.append("合計の出典　"+source)
    return "composition",md
