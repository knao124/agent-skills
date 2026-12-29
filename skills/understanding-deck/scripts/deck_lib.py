"""用途共通の編集可能な図表、原資料抜粋、制度設計・機関品質レイアウト描画と変換処理。"""

import argparse
import re
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import _fact_deck_pl as charts
import _fact_deck_primitives as prim
import pymupdf as pdf
from _fact_deck_evidence import _draw_excerpt_image_frame, estimate_lines_safe, fit_font_to_box
from contract import digest, fingerprint, index, local, need, pdf_source, read
from lxml import etree
from pptx import Presentation
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt


def arguments():
    from validate import load_pair

    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--assets", type=Path)
    args = parser.parse_args()
    assets = args.assets or args.input.parent
    a, b = load_pair(args.input, args.output, assets=assets)
    need(b.get("data") and a["data"].get("stage") != "構成案", "STATE", "描画可能な原稿が必要です")
    files = {f["format"]: local(args.output.parent, f["path"]) for f in b["files"]}
    for f in files.values():
        need(f not in (args.input.resolve(), args.output.resolve()), "PATH", str(f))
        f.parent.mkdir(parents=True, exist_ok=True)
    return a, b, assets, files


def presentation():
    prs = Presentation()
    prs.slide_width = Inches(prim.SLIDE_W)
    prs.slide_height = Inches(prim.SLIDE_H)
    return prs


def box(slide, x, y, w, h, text, pt=12, bold=False, color=prim.NAVY, *, center=False, right=False):
    size = prim.fit_pt(text, w, pt, bold, min_pt=8)
    need(
        prim.measure_text_in(text, size, bold) <= w + 0.04,
        "WIDTH",
        "表示幅を超えます。構成案で分割してください " + text,
    )
    align = PP_ALIGN.CENTER if center else PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT
    return prim.add_textbox(
        slide, x, y, w, h, [{"runs": [(text, size, bold, color)], "align": align}], word_wrap=False
    )


def notice(doc):
    return ("架空の記入例　" if doc["example"] else "") + doc["access"]


def _tone_hex(tone, default=prim.NAVY):
    return {
        "accent": prim.OXFORD_BLUE,
        "risk": prim.BURGUNDY,
        "muted": prim.TEXT_MUTED,
        "default": default,
    }.get(tone or "default", default)


def render_rich_message(slide, x, y, w, h, text, emphasis=None, *, max_pt=16.5, min_pt=11.0):
    """Render 1–2 line bold lead message with optional inline semantic accent/risk highlighting."""
    pt, ls = fit_font_to_box(
        text, w, h, max_pt=max_pt, min_pt=min_pt, hard_min_pt=9.5, bold=True, line_spacing=1.22, pad_tb=0.04
    )
    spans = []
    if emphasis:
        pos_map = []
        for em in emphasis:
            needle = em["text"]
            idx = text.find(needle)
            if idx >= 0:
                pos_map.append((idx, idx + len(needle), _tone_hex(em.get("tone"), prim.OXFORD_BLUE)))
        pos_map.sort(key=lambda t: t[0])
        cur = 0
        for st, en, col in pos_map:
            if st < cur:
                continue
            if st > cur:
                spans.append((text[cur:st], pt, True, prim.INK))
            spans.append((text[st:en], pt, True, col))
            cur = en
        if cur < len(text):
            spans.append((text[cur:], pt, True, prim.INK))
    if not spans:
        spans = [(text, pt, True, prim.INK)]
    return prim.add_textbox(
        slide,
        x,
        y,
        w,
        h,
        [{"runs": spans, "align": PP_ALIGN.LEFT, "line_spacing": ls}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        word_wrap=True,
    )


def _set_cell_edge(cell, side, color_hex=None, width_pt=0.5, dash=False):
    tcPr = cell._tc.get_or_add_tcPr()
    tag = qn(f"a:ln{side}")
    old = tcPr.find(tag)
    if old is not None:
        tcPr.remove(old)
    ln = etree.SubElement(tcPr, tag)
    if color_hex is None:
        etree.SubElement(ln, qn("a:noFill"))
    else:
        ln.set("w", str(int(Pt(width_pt))))
        sf = etree.SubElement(ln, qn("a:solidFill"))
        sc = etree.SubElement(sf, qn("a:srgbClr"))
        sc.set("val", color_hex.lstrip("#").upper())
        if dash:
            pd = etree.SubElement(ln, qn("a:prstDash"))
            pd.set("val", "dash")


def _fill_table_cell(cell, runs, *, align="l", margins=(0.08, 0.04, 0.08, 0.04), line_spacing=1.15):
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.margin_left = Inches(margins[0])
    cell.margin_top = Inches(margins[1])
    cell.margin_right = Inches(margins[2])
    cell.margin_bottom = Inches(margins[3])
    tf = cell.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = Inches(margins[0])
    tf.margin_top = Inches(margins[1])
    tf.margin_right = Inches(margins[2])
    tf.margin_bottom = Inches(margins[3])
    amap = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}
    p = tf.paragraphs[0]
    p.alignment = amap.get(align, PP_ALIGN.LEFT)
    p.space_before = Pt(0)
    p.space_after = Pt(0)
    p.line_spacing = line_spacing
    for txt, sz, bold, col in runs:
        run = p.add_run()
        run.text = txt
        prim.set_run_font(run, sz, bold=bold, color_hex=col)


def render_booktabs_table(slide, x, y, w, h, table_spec):
    """Render publication-grade Booktabs table (0 vertical borders, OOXML vertical centering)."""
    cur_y = y
    title = table_spec.get("title")
    tag = table_spec.get("tag")
    if title:
        prim.add_section_header(
            slide, x, cur_y, w, title, right_meta=f"[{tag}]" if tag else "", rule_color=prim.NAVY
        )
        cur_y += 0.34

    headers = table_spec["headers"]
    rows = table_spec["rows"]
    ncols = len(headers)
    nrows = 1 + len(rows)

    raw_w = table_spec.get("col_widths")
    if raw_w and len(raw_w) == ncols:
        total_w = float(sum(raw_w))
        widths = [w * (float(cw) / total_w) for cw in raw_w]
    else:
        widths = [w / ncols] * ncols

    aligns = table_spec.get("aligns") or ["l"] * ncols

    avail_h = max(0.90, h - (cur_y - y))
    hdr_h = min(0.36, max(0.28, avail_h * 0.14))
    body_avail = max(0.60, avail_h - hdr_h)

    # Estimate row weights from longest wrapped cell in each row so tall text rows get breathing room.
    base_pt = 10.2 if len(rows) <= 5 else (9.6 if len(rows) <= 7 else (9.0 if len(rows) <= 9 else 8.4))
    row_lines = []
    for row in rows:
        mx = 1
        for ci, c in enumerate(row["cells"]):
            ct = c["text"] if isinstance(c, dict) else str(c)
            if isinstance(c, dict) and c.get("sub"):
                ct = ct + "\n" + c["sub"]
            lines = sum(
                estimate_lines_safe(part, widths[ci], base_pt, margin_lr=0.09)
                for part in ct.split("\n")
            )
            mx = max(mx, lines)
        row_lines.append(mx)

    total_lines = max(sum(row_lines), 1)
    # Check if base_pt fits within body_avail; step down font size if dense so zero clipping occurs.
    while base_pt > 7.4:
        needed = sum(ln * (base_pt * 1.18 / 72.0) + 0.14 for ln in row_lines)
        if needed <= body_avail + 0.02:
            break
        base_pt = round(base_pt - 0.3, 1)

    hdr_pt = min(9.8, max(8.2, base_pt))
    raw_rh = [ln * (base_pt * 1.18 / 72.0) + 0.14 for ln in row_lines]
    scale = min(1.70, body_avail / max(sum(raw_rh), 0.01))
    row_heights = [max(0.28, rh * scale) for rh in raw_rh]
    if sum(row_heights) > body_avail:
        f = body_avail / sum(row_heights)
        row_heights = [rh * f for rh in row_heights]

    all_h = [hdr_h] + row_heights
    tbl_sp = slide.shapes.add_table(
        nrows, ncols, Inches(x), Inches(cur_y), Inches(w), Inches(sum(all_h))
    )
    tbl = tbl_sp.table
    tblPr = tbl._tbl.tblPr
    for attr in ("bandRow", "firstRow", "bandCol", "firstCol", "lastRow", "lastCol"):
        tblPr.set(attr, "0")
    sid = tblPr.find(qn("a:tableStyleId"))
    if sid is not None:
        tblPr.remove(sid)

    for ci, cw in enumerate(widths):
        tbl.columns[ci].width = Inches(cw)
    for ri, rh in enumerate(all_h):
        tbl.rows[ri].height = Inches(rh)

    def _cmargins(ci):
        ml = 0.15 if (ci > 0 and aligns[ci - 1] == "r" and aligns[ci] == "l") else 0.08
        return (ml, 0.04, 0.08, 0.04)

    for ci, htext in enumerate(headers):
        cell = tbl.cell(0, ci)
        cell.fill.solid()
        cell.fill.fore_color.rgb = prim.rgb(prim.HEADER_TINT)
        _set_cell_edge(cell, "T", prim.NAVY, 1.1)
        _set_cell_edge(cell, "B", prim.NAVY, 0.85)
        _set_cell_edge(cell, "L", None)
        _set_cell_edge(cell, "R", None)
        h_pt_cell = prim.fit_pt(htext, max(widths[ci] - 0.16, 0.3), hdr_pt, True, min_pt=7.5)
        _fill_table_cell(
            cell,
            [(htext, h_pt_cell, True, prim.NAVY)],
            align=aligns[ci],
            margins=_cmargins(ci),
            line_spacing=1.08,
        )

    for r_idx, row in enumerate(rows):
        ri = r_idx + 1
        is_hi = bool(row.get("highlight"))
        is_last = r_idx == len(rows) - 1
        rfill = prim.PALE_BLUE if is_hi else (prim.BG_WHISPER if r_idx % 2 == 1 else prim.WHITE)
        for ci, c in enumerate(row["cells"]):
            cell = tbl.cell(ri, ci)
            cell.fill.solid()
            cell.fill.fore_color.rgb = prim.rgb(rfill)
            _set_cell_edge(cell, "T", None)
            if is_last:
                _set_cell_edge(cell, "B", prim.NAVY, 1.1)
            elif is_hi:
                _set_cell_edge(cell, "B", prim.MID_BLUE, 0.75)
            else:
                _set_cell_edge(cell, "B", prim.BORDER_LIGHT, 0.5)
            _set_cell_edge(cell, "L", None)
            _set_cell_edge(cell, "R", None)

            if isinstance(c, dict):
                txt = c["text"]
                sub = c.get("sub")
                bold = bool(c.get("bold", is_hi or ci == 0))
                col = _tone_hex(c.get("tone"), prim.NAVY if (is_hi or ci == 0) else prim.INK)
                al = c.get("align", aligns[ci])
            else:
                txt = str(c)
                sub = None
                bold = is_hi or ci == 0
                col = prim.NAVY if (is_hi or ci == 0) else prim.INK
                al = aligns[ci]

            runs = [(txt, base_pt, bold, col)]
            if sub:
                runs.append(("\n" + sub, max(7.4, base_pt - 1.1), False, prim.TEXT_MUTED))
            _fill_table_cell(cell, runs, align=al, margins=_cmargins(ci), line_spacing=1.15)

    return cur_y + sum(all_h)


def render_kpi_strip(slide, x, y, w, h, items):
    """Institutional executive summary strip: pure white + navy top/bottom rules + thin vertical hairlines."""
    prim.add_hline(slide, x, y, w, color_hex=prim.NAVY, thickness_pt=1.25)
    prim.add_hline(slide, x, y + h, w, color_hex=prim.RULE_MID, thickness_pt=0.65)
    n = len(items)
    col_w = w / n
    for idx, it in enumerate(items):
        cx = x + idx * col_w
        pad_l = 0.0 if idx == 0 else 0.16
        pad_r = 0.0 if idx == n - 1 else 0.12
        inner_w = max(col_w - pad_l - pad_r, 0.8)
        vcol = _tone_hex(it.get("tone"), prim.NAVY)
        val_txt = it["value"]
        v_pt = prim.fit_pt(val_txt, inner_w, 16.5, True, min_pt=10.5)
        lbl_pt = prim.fit_pt(it["label"], inner_w, 8.8, True, min_pt=7.5)
        paras = [
            {"runs": [(it["label"], lbl_pt, True, prim.TEXT_MUTED)], "align": PP_ALIGN.LEFT, "space_after_pt": 2, "line_spacing": 1.05},
            {"runs": [(val_txt, v_pt, True, vcol)], "align": PP_ALIGN.LEFT, "space_after_pt": 2, "line_spacing": 1.08},
        ]
        if it.get("sub"):
            s_pt, s_ls = fit_font_to_box(it["sub"], inner_w, max(0.32, h - 0.56), max_pt=8.8, min_pt=7.4, line_spacing=1.12, pad_tb=0.02)
            paras.append({"runs": [(it["sub"], s_pt, False, prim.SLATE_DARK)], "align": PP_ALIGN.LEFT, "line_spacing": s_ls})
        prim.add_textbox(
            slide,
            cx + pad_l,
            y + 0.06,
            inner_w,
            h - 0.12,
            paras,
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=True,
        )
        if idx < n - 1:
            prim.add_connector(
                slide, cx + col_w, y + 0.12, cx + col_w, y + h - 0.12,
                color_hex=prim.BORDER_LIGHT, width_pt=0.75,
            )
    return y + h


def _estimate_callout_h(callout, w, max_h=1.50):
    items = callout["items"]
    inner_w = max(w - 0.24, 1.0)
    lines = sum(estimate_lines_safe("▪ " + it, inner_w, 9.6) for it in items)
    needed = 0.36 + lines * (9.6 * 1.18 / 72.0) + len(items) * 0.04 + 0.12
    return min(max_h, max(0.84, needed))


def _apply_hanging_indent(tb, indent_in=0.16):
    """Apply crisp OOXML hanging indent so wrapped bullet lines align under the text, not under ▪."""
    emu = str(int(Inches(indent_in)))
    neg_emu = str(-int(Inches(indent_in)))
    for para in tb.text_frame.paragraphs:
        pPr = para._p.get_or_add_pPr()
        pPr.set("marL", emu)
        pPr.set("indent", neg_emu)


def render_callout_panel(slide, x, y, w, h, callout):
    """Editorial takeaway / alert panel (top hairline rule + whisper fill; ZERO thick CSS border-left)."""
    accent = _tone_hex(callout.get("tone"), prim.NAVY)
    prim.add_rect(slide, x, y, w, h, fill_hex=prim.BG_WHISPER)
    prim.add_hline(slide, x, y, w, color_hex=accent, thickness_pt=1.15)
    prim.add_hline(slide, x, y + h, w, color_hex=prim.RULE_MID, thickness_pt=0.55)
    title = callout["title"]
    items = callout["items"]
    inner_w = max(w - 0.28, 1.0)
    t_h = 0.24
    prim.add_textbox(
        slide,
        x + 0.14,
        y + 0.06,
        inner_w,
        t_h,
        [{"runs": [(title, 9.8, True, accent)], "align": PP_ALIGN.LEFT, "line_spacing": 1.05}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        word_wrap=False,
    )
    body_h = max(0.30, h - t_h - 0.14)
    joined = "\n".join(f"▪ {it}" for it in items)
    b_pt, b_ls = fit_font_to_box(joined, inner_w - 0.16, body_h, max_pt=9.8, min_pt=7.8, line_spacing=1.18, pad_tb=0.04)
    paras = [
        {"runs": [("▪ ", b_pt, True, accent), (it, b_pt, False, prim.INK)], "align": PP_ALIGN.LEFT, "space_after_pt": 2.5, "line_spacing": b_ls}
        for it in items
    ]
    tb = prim.add_textbox(
        slide,
        x + 0.14,
        y + 0.08 + t_h,
        inner_w,
        body_h,
        paras,
        vertical_anchor=MSO_ANCHOR.TOP,
        word_wrap=True,
    )
    _apply_hanging_indent(tb, 0.16)
    return y + h


def render_editorial_panels(slide, x, y, w, h, panels):
    """Render 2–3 side-by-side institutional columns sized tautly to actual content (zero hollow boxes)."""
    n = len(panels)
    gutter = 0.30
    col_w = (w - gutter * (n - 1)) / n
    inner_w = max(col_w - 0.28, 1.2)
    max_needed = 1.20
    for pan in panels:
        items = pan["items"]
        lines = sum(estimate_lines_safe("▪ " + it, inner_w, 11.4) for it in items)
        est = 0.56 + lines * (11.4 * 1.28 / 72.0) + max(len(items) - 1, 0) * 0.11 + 0.26
        max_needed = max(max_needed, est)
    panel_h = min(h, max_needed)
    for idx, pan in enumerate(panels):
        cx = x + idx * (col_w + gutter)
        accent = _tone_hex(pan.get("tone"), prim.NAVY)
        prim.add_rect(slide, cx, y, col_w, panel_h, fill_hex=prim.BG_WHISPER)
        prim.add_hline(slide, cx, y, col_w, color_hex=accent, thickness_pt=1.25)
        prim.add_hline(slide, cx, y + panel_h, col_w, color_hex=prim.RULE_MID, thickness_pt=0.6)
        prim.add_textbox(
            slide,
            cx + 0.14,
            y + 0.10,
            inner_w,
            0.30,
            [{"runs": [(pan["title"], prim.fit_pt(pan["title"], inner_w, 11.2, True, min_pt=8.8), True, accent)], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=False,
        )
        prim.add_hline(slide, cx + 0.14, y + 0.43, inner_w, color_hex=prim.BORDER_LIGHT, thickness_pt=0.55)
        body_y = y + 0.50
        body_h = max(0.60, panel_h - 0.62)
        items = pan["items"]
        joined = "\n".join(f"▪ {it}" for it in items)
        b_pt, b_ls = fit_font_to_box(joined, inner_w - 0.16, body_h, max_pt=11.4, min_pt=8.4, line_spacing=1.26, pad_tb=0.04)
        paras = [
            {
                "runs": [("▪ ", b_pt, True, accent), (it, b_pt, False, prim.INK)],
                "align": PP_ALIGN.LEFT,
                "space_after_pt": 7.5 if len(items) <= 4 else 4.5,
                "line_spacing": b_ls,
            }
            for it in items
        ]
        tb = prim.add_textbox(
            slide,
            cx + 0.14,
            body_y,
            inner_w,
            body_h,
            paras,
            vertical_anchor=MSO_ANCHOR.TOP,
            word_wrap=True,
        )
        _apply_hanging_indent(tb, 0.17)
    return y + panel_h


def render_stacked_composition_bar(slide, x, y, w, h, title, labels, values, unit, bar_tones=None):
    """Compact horizontal 100% stacked bar (ideal above a detailed breakdown Booktabs table)."""
    total = sum(Decimal(str(v)) for v in values)
    total_txt = f"合計　{charts.fmt_generic_val(total)}{unit}"
    prim.add_section_header(slide, x, y, w, title, right_meta=total_txt, rule_color=prim.NAVY)

    palette = [prim.NAVY, prim.MID_BLUE, prim.OXFORD_BLUE, "#8FA6C0", "#C5D3E3", prim.STEEL]
    colors = []
    for i in range(len(labels)):
        if bar_tones and i < len(bar_tones):
            colors.append(_tone_hex(bar_tones[i], palette[i % len(palette)]))
        else:
            colors.append(palette[i % len(palette)])

    # Compact legend strip
    leg_y = y + 0.36
    cx = x
    for lbl, col in zip(labels, colors):
        tw = min(2.3, prim.measure_text_in(lbl, 8.6) + 0.28)
        if cx + tw > x + w:
            break
        prim.add_rect(slide, cx, leg_y + 0.04, 0.13, 0.13, fill_hex=col)
        prim.add_textbox(
            slide, cx + 0.17, leg_y, tw - 0.17, 0.22,
            [{"runs": [(lbl, 8.6, False, prim.INK)], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
        )
        cx += tw + 0.10

    bar_y = leg_y + 0.30
    bar_h = min(0.56, max(0.38, h - 0.74))
    bar_w = w - 1.35
    bx = x
    for lbl, val, col in zip(labels, values, colors):
        ratio = float(Decimal(str(val)) / total) if total > 0 else 0.0
        seg_w = bar_w * ratio
        if seg_w > 0.01:
            prim.add_rect(slide, bx, bar_y, seg_w, bar_h, fill_hex=col, line_hex=prim.WHITE, line_pt=0.75)
            pct = f"{ratio * 100:.1f}%"
            txt = f"{charts.fmt_generic_val(val)}\n({pct})" if seg_w >= 0.85 else (pct if seg_w >= 0.52 else "")
            if txt:
                fg = prim.WHITE if col in (prim.NAVY, prim.MID_BLUE, prim.OXFORD_BLUE, prim.BURGUNDY) else prim.NAVY
                seg_pt = 8.4 if seg_w >= 1.15 else 7.6
                prim.add_textbox(
                    slide, bx + 0.02, bar_y, seg_w - 0.04, bar_h,
                    [{"runs": [(txt, seg_pt, True, fg)], "align": PP_ALIGN.CENTER, "line_spacing": 1.04}],
                    vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=True,
                )
        bx += seg_w

    prim.add_textbox(
        slide, x + bar_w + 0.10, bar_y, 1.25, bar_h,
        [{"runs": [(f"{charts.fmt_generic_val(total)}{unit}", 10.5, True, prim.NAVY)], "align": PP_ALIGN.RIGHT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
    )
    return bar_y + bar_h + 0.10


def _md_cell(val):
    return re.sub(r"\r?\n", "<br>", str(val)).replace("|", r"\|")


def visual_markdown(v):
    """Export structured editorial visual components into Markdown lines for understanding.md."""
    out = []
    if v.get("kpi_strip"):
        out.append("")
        out.append("| 指標 | 値 | 補足 |")
        out.append("|---|---|---|")
        for it in v["kpi_strip"]:
            out.append(f"| {_md_cell(it['label'])} | {_md_cell(it['value'])} | {_md_cell(it.get('sub', ''))} |")
    if v.get("table"):
        tbl = v["table"]
        out.append("")
        if tbl.get("title"):
            out.append(f"**{tbl['title']}**")
        hdrs = [_md_cell(h) for h in tbl["headers"]]
        out.append("| " + " | ".join(hdrs) + " |")
        out.append("| " + " | ".join(["---"] * len(hdrs)) + " |")
        for row in tbl["rows"]:
            cells = []
            for c in row["cells"]:
                if isinstance(c, dict):
                    raw = c["text"] + (f"（{c['sub']}）" if c.get("sub") else "")
                    cells.append(_md_cell(raw))
                else:
                    cells.append(_md_cell(c))
            out.append("| " + " | ".join(cells) + " |")
    if v.get("panels"):
        for pan in v["panels"]:
            out.append("")
            out.append(f"**{pan['title']}**")
            for it in pan["items"]:
                out.append(f"- {it}")
    if v.get("callout"):
        co = v["callout"]
        out.append("")
        out.append(f"> **{co['title']}**")
        for it in co["items"]:
            out.append(f"> - {it}")
    return out


def _humanize_caveat(txt: str) -> str:
    """Replace internal SSOT schema identifiers with reader-facing Japanese terms at render time."""
    s = str(txt or "")
    for raw, friendly in (
        ("scope_decisionsで", "調査範囲方針で"),
        ("scope_decisions", "調査範囲方針"),
        ("pending_prereq", "前提論点の確認待ち"),
        ("out_of_scope", "調査対象外"),
        ("deferred", "後続フェーズ繰延"),
    ):
        s = s.replace(raw, friendly)
    return s


def footer(slide, page, b, source, *, dark=False, total_pages=None):
    cav_col = prim.COVER_MUTED if dark else prim.SLATE_DARK
    rule_col = prim.MID_BLUE if dark else prim.BORDER_LIGHT
    src_col = prim.COVER_MUTED if dark else prim.TEXT_MUTED
    pg_col = prim.COVER_SUB if dark else prim.NAVY
    if page.get("caveats"):
        cav_txt = "　".join(_humanize_caveat(c) for c in page["caveats"])
        cav_w = 9.4 if "branch_id" in page else 12.2
        c_pt, c_ls = fit_font_to_box(cav_txt, cav_w, 0.36, max_pt=9.5, min_pt=7.2, bold=False, line_spacing=1.10, pad_tb=0.01)
        prim.add_textbox(
            slide,
            0.55,
            6.46,
            cav_w,
            0.36,
            [{"runs": [(cav_txt, c_pt, False, cav_col)], "align": PP_ALIGN.LEFT, "line_spacing": c_ls}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=True,
        )
    prim.add_hline(slide, 0.55, 6.89, 12.22, color_hex=rule_col, thickness_pt=0.6)
    box(
        slide,
        0.55,
        6.97,
        9.55,
        0.28,
        ("出典　" + source) if source else "",
        8.5,
        False,
        src_col,
    )
    pg_txt = (
        f"{notice(b)}　{page['page']} / {total_pages}"
        if total_pages
        else f"{notice(b)}　{page['page']}"
    )
    box(slide, 10.10, 6.97, 2.67, 0.28, pg_txt, 8.8, True, pg_col, right=True)


def excerpt(slide, x, y, w, h, source, text, assets):
    catalog = read(assets / "catalog.yaml") if (assets / "catalog.yaml").is_file() else {}
    path, num, row = pdf_source(source, assets, catalog)
    with pdf.open(path) as doc, TemporaryDirectory() as tmp:
        page = doc[num - 1]
        hits = page.search_for(text)
        need(hits, "EXCERPT", "原文が指定ページにありません")
        area = pdf.Rect(row.get("crop", list(page.rect)))
        need(page.rect.contains(area) and not area.is_empty, "CROP", "切り出し範囲")
        selected = [hit for hit in hits if area.contains(hit)]
        need(
            selected and re.sub(r"\s+", "", text) in re.sub(r"\s+", "", page.get_text(clip=area)),
            "CROP",
            "原文を含めてください",
        )
        if "crop" not in row:
            area = pdf.Rect(selected[0])
            for hit in selected:
                area |= hit
            # Snap auto-crop to complete enclosing text lines so left/right/bottom glyphs are never sliced
            line_rects = []
            for blk in page.get_text("dict").get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    lr = pdf.Rect(ln["bbox"])
                    if not lr.is_empty:
                        line_rects.append(lr)
            expanded = pdf.Rect(area)
            for lr in line_rects:
                if lr.intersects(area + (-12, -20, 12, 20)):
                    expanded |= lr
            # Keep horizontal bounds sane (do not drag across a multi-column page unnecessarily)
            max_w = max(area.width * 2.2, page.rect.width * 0.72)
            if expanded.width <= max_w:
                area = expanded
            else:
                area.y0 = min(area.y0, expanded.y0)
                area.y1 = max(area.y1, expanded.y1)
            area = (area + (-16, -18, 16, 18)) & page.rect
        scale = row.get("scale", 3)
        need(1 <= scale <= 6, "CROP", "解像度")
        for rect in selected:
            page.draw_rect(rect + (-1, -1, 1, 1), color=(0.95, 0.5, 0.04), width=1)
        pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=area)
        image = Path(tmp) / "excerpt.png"
        pix.save(image)
        _draw_excerpt_image_frame(
            slide,
            x,
            y,
            w,
            h,
            image,
            pix.width,
            pix.height,
            dict(
                status="事実",
                source=source["title"] + "　" + source["revision"],
                locator=source["locator"],
            ),
            include_source_in_hdr=True,
            src_pt=(area.width, area.height),
        )


def _render_linked_facts_table(
    slide,
    facts: dict,
    fact_ids: list[str],
    top_y: float,
    bottom_y: float = 6.26,
    *,
    existing_texts: list[str] | None = None,
) -> float:
    """Render a concise Booktabs table of linked SSOT facts, skipping rows already duplicated in bullets."""
    linked = [facts[k] for k in fact_ids if k in facts]
    if not linked:
        return top_y
    rem_h = bottom_y - top_y
    if rem_h < 1.35:
        return top_y
    joined_existing = re.sub(r"\s+", "", " ".join(existing_texts or []))
    max_rows = 3 if rem_h >= 2.2 else 2
    f_rows = []
    for ft in linked:
        val_s = str(ft.get("value", "")).replace("-", "−").strip()
        # Take complete first sentence if long (never cut mid-word or leave '…')
        if len(val_s) > 95 and "。" in val_s:
            first_s = val_s.split("。", 1)[0].strip() + "。"
            if len(first_s) <= 105:
                val_s = first_s
        if len(val_s) > 105:
            cut = val_s[:105]
            for sep in ("。", "）", "、"):
                idx_s = cut.rfind(sep)
                if idx_s >= 40:
                    val_s = cut[: idx_s + (1 if sep in ("。", "）") else 0)]
                    break
        norm_val = re.sub(r"\s+", "", val_s)
        # Avoid verbatim repetition of bullet text in the reference table
        if joined_existing and len(norm_val) >= 18 and norm_val[:22] in joined_existing:
            continue
        f_rows.append(
            {
                "cells": [
                    {"text": str(ft.get("metric", "")), "bold": True},
                    str(ft.get("period", "")),
                    val_s,
                ]
            }
        )
        if len(f_rows) >= max_rows:
            break
    if not f_rows:
        return top_y
    return render_booktabs_table(
        slide,
        0.55,
        top_y,
        prim.CONTENT_W,
        min(rem_h, max(1.50, 0.55 + len(f_rows) * 0.68)),
        {
            "title": "根拠台帳の該当事実（参照一覧）",
            "headers": ["指標・項目", "対象時点", "確認済内容・数値"],
            "col_widths": [3.20, 2.20, 6.82],
            "rows": f_rows,
        },
    )


def detail(slide, page, evidence, assets, top=1.62):
    facts = index(evidence.get("facts", []))
    sources = index(evidence.get("sources", []))
    v = page["visual"]
    rows = [facts[k] for k in v.get("series", [])]
    values = page.get("values") or [f["number"] for f in rows]
    unit = page.get("unit") or (rows[0]["unit"] if rows else "")
    labels = v.get("short_labels") or page.get("labels") or [f["period"] for f in rows]
    if not v.get("short_labels") and not page.get("labels") and len(set(labels)) < len(labels):
        labels = [f["subject"] + "　" + f["metric"] for f in rows]
    sid = v.get("source_id")
    if page.get("speaker_note"):
        slide.notes_slide.notes_text_frame.text = page["speaker_note"]

    has_kpi = bool(v.get("kpi_strip"))
    has_tbl = bool(v.get("table"))
    has_pan = bool(v.get("panels"))
    has_co = bool(v.get("callout"))
    layout = v.get("layout", "auto")
    bottom = 6.38

    # 1) Editorial flow / timeline with optional bottom synthesis callout or table
    if v["type"] in ("商流", "時系列"):
        from _fact_deck_evidence import render_flow_body, render_timeline_body

        draw = render_flow_body if v["type"] == "商流" else render_timeline_body
        cur_y = top
        if page["bullets"] and not has_co and not has_tbl:
            box(slide, 0.55, cur_y, 12.22, 0.30, "　".join(page["bullets"]), 11, False, prim.SLATE_DARK)
            cur_y += 0.36
        item = dict(
            id=str(page["page"]),
            status=page.get("badge", "事実"),
            text=page["message"],
            label=page["title"],
            visual=v,
        )
        if has_co or has_tbl:
            flow_top = cur_y
            co_h = _estimate_callout_h(v["callout"], prim.CONTENT_W, max_h=1.48) if has_co else 2.10
            n_before = len(slide.shapes)
            draw(slide, item, flow_top, bottom_y=bottom - co_h - 0.24)
            drawn = list(slide.shapes)[n_before:]
            actual_bot = max(((sh.top + sh.height) / 914400.0 for sh in drawn), default=bottom - co_h - 0.24)
            co_y = min(bottom - co_h, actual_bot + 0.30)
            if has_co:
                actual_co_h = min(bottom - co_y, co_h)
                render_callout_panel(slide, 0.55, co_y, prim.CONTENT_W, actual_co_h, v["callout"])
            elif has_tbl:
                render_booktabs_table(slide, 0.55, co_y, prim.CONTENT_W, bottom - co_y, v["table"])
        else:
            has_lf = bool(page.get("fact_ids"))
            n_before = len(slide.shapes)
            draw(slide, item, cur_y, bottom_y=3.90 if has_lf else bottom)
            drawn = list(slide.shapes)[n_before:]
            actual_bot = max(((sh.top + sh.height) / 914400.0 for sh in drawn), default=bottom)
            if actual_bot < 4.75 and has_lf:
                _render_linked_facts_table(slide, facts, page["fact_ids"], actual_bot + 0.28, bottom_y=6.26)
        return

    # 2) Institutional structured compositions (kpi_strip / table / panels / callout / chart+table)
    if has_kpi or has_tbl or has_pan or has_co:
        cur_y = top
        if has_kpi:
            kpi_h = 1.02
            render_kpi_strip(slide, 0.55, cur_y, prim.CONTENT_W, kpi_h, v["kpi_strip"])
            cur_y += kpi_h + 0.30

        rem_h = max(1.4, bottom - cur_y)

        # 2a) Chart + Table (or Chart + Callout) split/stack composition
        if values and not sid:
            need(len(values) == len(labels), "SERIES", "図表のラベルと数値が対応していません")
            if v["type"] == "構成比" and (layout == "stack" or has_tbl):
                bar_h = 1.32
                render_stacked_composition_bar(
                    slide, 0.55, cur_y, prim.CONTENT_W, bar_h,
                    v.get("title") or page["title"], labels, values, unit,
                    bar_tones=v.get("bar_tones"),
                )
                cur_y += bar_h + 0.18
                rem_h = max(1.2, bottom - cur_y)
                if has_tbl and has_co:
                    co_h = _estimate_callout_h(v["callout"], prim.CONTENT_W, max_h=1.35)
                    tbl_bot = render_booktabs_table(slide, 0.55, cur_y, prim.CONTENT_W, rem_h - co_h - 0.22, v["table"])
                    co_y = min(bottom - co_h, tbl_bot + 0.22)
                    render_callout_panel(slide, 0.55, co_y, prim.CONTENT_W, min(bottom - co_y, max(co_h, 0.96)), v["callout"])
                elif has_tbl:
                    render_booktabs_table(slide, 0.55, cur_y, prim.CONTENT_W, rem_h, v["table"])
                elif has_co:
                    co_h = _estimate_callout_h(v["callout"], prim.CONTENT_W, max_h=min(2.0, rem_h))
                    render_callout_panel(slide, 0.55, cur_y, prim.CONTENT_W, co_h, v["callout"])
                return

            if (layout == "split" or has_tbl) and v["type"] in ("棒", "折れ線"):
                left_w = 5.95
                right_x = 0.55 + left_w + 0.33
                right_w = prim.CONTENT_W - left_w - 0.33
                draw = charts.render_line_chart if v["type"] == "折れ線" else charts.render_bar_chart
                chart_kw = {}
                if v["type"] == "棒":
                    chart_kw = dict(
                        bar_tones=v.get("bar_tones"),
                        reference_line=v.get("reference_line"),
                        force_horizontal=(len(labels) >= 4),
                    )
                if has_co and not has_tbl:
                    draw(slide, 0.55, cur_y, left_w, rem_h, v.get("title") or page["title"], labels, values, unit, **chart_kw)
                    co_h = _estimate_callout_h(v["callout"], right_w, max_h=rem_h)
                    render_callout_panel(slide, right_x, cur_y, right_w, co_h, v["callout"])
                else:
                    co_h = _estimate_callout_h(v["callout"], right_w, max_h=1.48) if has_co else 0.0
                    draw(slide, 0.55, cur_y, left_w, rem_h, v.get("title") or page["title"], labels, values, unit, **chart_kw)
                    tbl_bot = cur_y
                    if has_tbl:
                        tbl_bot = render_booktabs_table(slide, right_x, cur_y, right_w, rem_h - (co_h + 0.24 if has_co else 0.0), v["table"])
                    if has_co:
                        co_y = min(bottom - co_h, tbl_bot + 0.24)
                        render_callout_panel(slide, right_x, co_y, right_w, min(bottom - co_y, co_h), v["callout"])
                return

            # Full-width chart + bottom callout
            co_h = _estimate_callout_h(v["callout"], prim.CONTENT_W, max_h=1.48) if has_co else 0.0
            chart_h = rem_h - (co_h + 0.24 if has_co else 0.0)
            if v["type"] == "構成比":
                charts.render_composition(
                    slide,
                    dict(labels=labels, values=values, total=sum(Decimal(str(x)) for x in values), unit=unit),
                    cur_y, chart_h, v.get("title") or page["title"],
                )
            elif v["type"] == "折れ線":
                charts.render_line_chart(slide, 0.55, cur_y, prim.CONTENT_W, chart_h, v.get("title") or page["title"], labels, values, unit)
            else:
                charts.render_bar_chart(
                    slide, 0.55, cur_y, prim.CONTENT_W, chart_h, v.get("title") or page["title"], labels, values, unit,
                    bar_tones=v.get("bar_tones"), reference_line=v.get("reference_line"),
                )
            if has_co:
                render_callout_panel(slide, 0.55, bottom - co_h, prim.CONTENT_W, co_h, v["callout"])
            return

        # 2b) Full-width or split Table / Panels / Callout (with optional excerpt on right)
        if sid:
            left_w = 5.95
            if has_tbl:
                render_booktabs_table(slide, 0.55, cur_y, left_w, rem_h, v["table"])
            elif has_pan:
                render_editorial_panels(slide, 0.55, cur_y, left_w, rem_h, v["panels"])
            elif has_co:
                co_h = _estimate_callout_h(v["callout"], left_w, max_h=rem_h)
                render_callout_panel(slide, 0.55, cur_y, left_w, co_h, v["callout"])
            excerpt(slide, 6.85, cur_y, 12.78 - 6.85, rem_h, sources[sid], v["excerpt"], assets)
            return

        co_h = _estimate_callout_h(v["callout"], prim.CONTENT_W, max_h=1.48) if (has_co and (has_tbl or has_pan)) else 0.0
        main_h = rem_h - (co_h + 0.22 if co_h else 0.0)
        main_bot = cur_y
        if has_tbl and has_pan:
            # Left Table + Right Panels (two-zone editorial split)
            left_w = 6.25
            right_x = 0.55 + left_w + 0.35
            right_w = prim.CONTENT_W - left_w - 0.35
            b1 = render_booktabs_table(slide, 0.55, cur_y, left_w, main_h, v["table"])
            b2 = render_editorial_panels(slide, right_x, cur_y, right_w, main_h, v["panels"])
            main_bot = max(b1, b2)
        elif has_tbl:
            main_bot = render_booktabs_table(slide, 0.55, cur_y, prim.CONTENT_W, main_h, v["table"])
        elif has_pan:
            main_bot = render_editorial_panels(slide, 0.55, cur_y, prim.CONTENT_W, main_h, v["panels"])
        elif has_co:
            co_h = _estimate_callout_h(v["callout"], prim.CONTENT_W, max_h=rem_h)
            render_callout_panel(slide, 0.55, cur_y, prim.CONTENT_W, co_h, v["callout"])
            return

        if co_h:
            co_y = min(bottom - co_h, main_bot + 0.30)
            actual_co_h = min(bottom - co_y, co_h)
            render_callout_panel(slide, 0.55, co_y, prim.CONTENT_W, actual_co_h, v["callout"])
        return

    # 3) Legacy / standard path (100% backward compatible with all existing v1.0/v2.0 fixtures)
    if (values or sid) and page["bullets"]:
        b_y = top if top <= 1.48 else top - 0.40
        box(slide, 0.55, b_y, 12.22, 0.32, "　".join(page["bullets"]), 11.0, False, prim.SLATE_DARK)
        if top <= 1.48:
            top = b_y + 0.38
    width = 5.95 if sid and values else prim.CONTENT_W
    if values:
        need(v["type"] != "構成比" or not sid, "LAYOUT", "構成比と原文は別ページで提示してください")
        need(len(values) == len(labels), "SERIES", "図表のラベルと数値が対応していません")
        if v["type"] == "表":
            need(len(values) * 0.4 <= 4.65, "LAYOUT", "表を複数ページに分けてください")
            tbl_rows = []
            for label, value in zip(labels, values):
                val_txt = f"{value:,}{unit}".replace("-", "−")
                is_neg = isinstance(value, (int, float, Decimal)) and value < 0
                tbl_rows.append(
                    {
                        "cells": [
                            str(label),
                            {"text": val_txt, "tone": "risk" if is_neg else "default", "bold": True},
                        ]
                    }
                )
            render_booktabs_table(
                slide,
                0.55,
                top,
                width,
                min(4.55, max(2.40, 0.65 + len(tbl_rows) * 0.68)),
                {
                    "title": v.get("title") or page.get("title", ""),
                    "headers": ["項目", f"数値（{unit}）" if unit else "数値"],
                    "col_widths": [round(width * 0.68, 2), round(width * 0.32, 2)],
                    "rows": tbl_rows,
                },
            )
        elif v["type"] == "構成比":
            charts.render_composition(
                slide,
                dict(
                    labels=labels,
                    values=values,
                    total=sum(Decimal(str(x)) for x in values),
                    unit=unit,
                ),
                top,
                max(2.6, 6.32 - top),
                v.get("title") or page["title"],
            )
        elif v["type"] == "折れ線":
            charts.render_line_chart(
                slide, 0.55, top, width, 6.32 - top,
                v.get("title") or page.get("chart_title") or (rows[0]["metric"] if rows else "比較対象と実績"),
                labels, values, unit,
            )
        else:
            charts.render_bar_chart(
                slide, 0.55, top, width, 6.32 - top,
                v.get("title") or page.get("chart_title") or (rows[0]["metric"] if rows else "比較対象と実績"),
                labels, values, unit,
                bar_tones=v.get("bar_tones"),
                reference_line=v.get("reference_line"),
            )
    if sid:
        left = 6.85 if values else 0.55
        excerpt(slide, left, top, 12.78 - left, 6.25 - top, sources[sid], v["excerpt"], assets)
    if not values and not sid:
        lines = page["bullets"] or [
            facts[k]["metric"] + "　" + facts[k]["value"] for k in page.get("fact_ids", [])
        ]
        need(len(lines) * 0.68 <= 4.25, "LAYOUT", "本文を複数ページに分けてください")
        # 3a) Structured 'label：body' prose (e.g. 疑問 slides: 確認目的 / 調査済範囲 / 必要資料) -> clean Booktabs 2-col table
        labeled = []
        for ln in lines:
            if "：" in ln:
                k, val = ln.split("：", 1)
                if 1 <= len(k.strip()) <= 10 and val.strip():
                    labeled.append((k.strip(), val.strip()))
        if len(labeled) == len(lines) and len(labeled) >= 2:
            tbl_rows = [
                {
                    "cells": [
                        {"text": k, "tone": "risk" if any(w in k for w in ("必要", "未確認", "リスク", "反証", "不足")) else "accent", "bold": True},
                        val,
                    ],
                    "highlight": any(w in k for w in ("必要資料", "不足資料", "確認アクション")),
                }
                for k, val in labeled
            ]
            tbl_bot = render_booktabs_table(
                slide,
                0.55,
                top,
                prim.CONTENT_W,
                min(4.45, max(2.40, 0.60 + len(tbl_rows) * 1.15)),
                {
                    "title": "未確認事項の整理・必要資料" if page.get("role") == "疑問" else "要点整理",
                    "headers": ["観点", "内容・確認ポイント"],
                    "col_widths": [2.25, 9.97],
                    "rows": tbl_rows,
                },
            )
            if tbl_bot < 4.55 and page.get("question_ids"):
                q_map = index(evidence.get("questions", []))
                co_items = []
                joined_existing = " ".join(lines)
                msg_existing = re.sub(r"\s+", "", str(page.get("message", "")))
                for qid in page.get("question_ids", [])[:3]:
                    q = q_map.get(qid)
                    if not q:
                        continue
                    cov = q.get("coverage", "") or "未確認"
                    purp = str(q.get("purpose", "")).strip()
                    chk = str(q.get("checked", "")).strip()
                    ans = str(q.get("answer", "")).strip()
                    req = str(q.get("request", "")).strip()
                    qtxt = str(q.get("question", "")).strip()
                    qlbl = str(q.get("label", "")).strip()
                    if purp and purp[:18] not in joined_existing:
                        co_items.append(f"{qid}（{cov}）確認目的：{purp}")
                    elif ans and ans[:18] not in joined_existing:
                        co_items.append(f"{qid}（{cov}）暫定整理：{ans}")
                    elif req and req[:18] not in joined_existing:
                        co_items.append(f"{qid}（{cov}）追加確認事項：{req}")
                    elif qtxt and re.sub(r"\s+", "", qtxt)[:20] not in msg_existing:
                        co_items.append(f"{qid}（{cov}）対象論点：{qtxt}")
                    else:
                        co_items.append(f"{qid}（調査状況：{cov}）— 論点「{qlbl or qid}」は上記必要資料の受領後に確定検証を実施。")
                    if chk and chk[:18] not in joined_existing and len(co_items) < 3:
                        co_items.append(f"{qid} 調査済範囲：{chk}")
                if co_items:
                    co_spec = {
                        "title": "対象論点の確認目的・調査状況（台帳参照）",
                        "tone": "risk" if page.get("role") == "疑問" else "accent",
                        "items": co_items[:3],
                    }
                    co_y = tbl_bot + 0.28
                    co_max = max(0.90, 6.32 - co_y)
                    co_h = _estimate_callout_h(co_spec, prim.CONTENT_W, max_h=min(2.10, co_max))
                    if co_y + co_h <= 6.36:
                        render_callout_panel(slide, 0.55, co_y, prim.CONTENT_W, co_h, co_spec)
            return

        # 3b) Fact/unverified prose slide with linked fact_ids -> bullets + non-redundant grounded Booktabs evidence table
        linked_facts = [facts[k] for k in page.get("fact_ids", []) if k in facts]
        joined_lines = re.sub(r"\s+", "", " ".join(lines))
        has_non_dup_fact = any(
            not (joined_lines and len(re.sub(r"\s+", "", str(ft.get("value", "")))) >= 18 and re.sub(r"\s+", "", str(ft.get("value", "")))[:22] in joined_lines)
            for ft in linked_facts
        )
        if linked_facts and has_non_dup_fact and len(lines) <= 3:
            step_h = min(0.84, 2.35 / max(1, len(lines)))
            box_h = min(0.72, max(0.48, step_h - 0.10))
            cur_y = top
            for j, line in enumerate(lines):
                prim.add_hline(slide, 0.55, cur_y, 12.22, color_hex=prim.BORDER_LIGHT, thickness_pt=0.6)
                b_pt, b_ls = fit_font_to_box(line, 12.10, box_h, max_pt=13.5, min_pt=10.0, bold=(j == 0), line_spacing=1.18, pad_tb=0.03)
                prim.add_textbox(
                    slide, 0.55, cur_y + 0.06, 12.20, box_h,
                    [{"runs": [(line, b_pt, j == 0, prim.NAVY if j == 0 else prim.INK)], "align": PP_ALIGN.LEFT, "line_spacing": b_ls}],
                    vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=True,
                )
                cur_y += step_h
            _render_linked_facts_table(
                slide, facts, page.get("fact_ids", []), cur_y + 0.22, bottom_y=6.26, existing_texts=lines
            )
            return

        # 3c) Standard prose bullets distributed evenly with institutional hairline rhythm (+ question context callout if short)
        step_h = min(1.32, 4.40 / max(1, len(lines)))
        box_h = min(1.02, max(0.56, step_h - 0.16))
        last_bot = top
        for j, line in enumerate(lines):
            y = top + 0.10 + j * step_h
            prim.add_hline(slide, 0.55, y, 12.23, color_hex=prim.BORDER_LIGHT, thickness_pt=0.75)
            b_pt, b_ls = fit_font_to_box(line, 12.10, box_h, max_pt=15.0, min_pt=10.5, bold=(j == 0), line_spacing=1.22, pad_tb=0.04)
            prim.add_textbox(
                slide, 0.55, y + 0.10, 12.20, box_h,
                [{"runs": [(line, b_pt, j == 0, prim.NAVY if j == 0 else prim.INK)], "align": PP_ALIGN.LEFT, "line_spacing": b_ls}],
                vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=True,
            )
            last_bot = y + 0.10 + box_h
        if last_bot < 3.90 and page.get("question_ids"):
            q_map = index(evidence.get("questions", []))
            co_items = []
            for qid in page.get("question_ids", [])[:2]:
                q = q_map.get(qid)
                if not q:
                    continue
                if q.get("purpose"):
                    co_items.append(f"{qid} 確認目的：{q['purpose']}")
                if q.get("checked"):
                    co_items.append(f"{qid} 調査済範囲：{q['checked']}")
            if co_items:
                co_spec = {"title": "対象論点の確認観点・調査範囲（台帳参照）", "tone": "accent", "items": co_items[:3]}
                co_y = last_bot + 0.28
                co_h = _estimate_callout_h(co_spec, prim.CONTENT_W, max_h=min(2.0, 6.28 - co_y))
                if co_y + co_h <= 6.34:
                    render_callout_panel(slide, 0.55, co_y, prim.CONTENT_W, co_h, co_spec)


def cover(slide, page, b, meta_line="", *, total_pages=None):
    """Institutional Deep-Navy Cover (role='表紙') with zero AI-slop ornaments."""
    bg = slide.background
    bg.fill.solid()
    bg.fill.fore_color.rgb = prim.rgb(prim.DEEP_NAVY)

    # Subtle top-right access & revision label
    top_right = notice(b)
    prim.add_textbox(
        slide, 9.20, 0.42, 3.58, 0.28,
        [{"runs": [(top_right, 9.0, True, prim.COVER_MUTED)], "align": PP_ALIGN.RIGHT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
    )

    # Authoritative White Title + Slate Subtitle
    title_txt = page["title"]
    t_pt = prim.fit_pt(title_txt, 12.00, 28, True, min_pt=18)
    prim.add_textbox(
        slide,
        0.55,
        1.48,
        12.00,
        0.95,
        [{"runs": [(title_txt, t_pt, True, prim.WHITE)], "align": PP_ALIGN.LEFT, "line_spacing": 1.15}],
        vertical_anchor=MSO_ANCHOR.BOTTOM,
        word_wrap=True,
    )
    cur_y = 2.58
    if page.get("subtitle"):
        s_pt = prim.fit_pt(page["subtitle"], 12.00, 13.5, False, min_pt=10.5)
        prim.add_textbox(
            slide, 0.55, cur_y, 12.00, 0.40,
            [{"runs": [(page["subtitle"], s_pt, False, prim.COVER_SUB)], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=True,
        )
        cur_y += 0.52

    prim.add_hline(slide, 0.55, cur_y, 12.22, color_hex=prim.MID_BLUE, thickness_pt=0.9)
    cur_y += 0.26

    msg = page["message"]
    m_pt, m_ls = fit_font_to_box(msg, 12.00, 0.72, max_pt=13.5, min_pt=10.5, bold=True, line_spacing=1.28, pad_tb=0.04)
    prim.add_textbox(
        slide, 0.55, cur_y, 12.00, 0.72,
        [{"runs": [(msg, m_pt, True, prim.BLUE_CODE_ON_DARK)], "align": PP_ALIGN.LEFT, "line_spacing": m_ls}],
        vertical_anchor=MSO_ANCHOR.TOP, word_wrap=True,
    )
    cur_y += 0.84

    bullets = page.get("bullets", [])
    if bullets:
        avail_h = max(1.1, 6.00 - cur_y)
        step = min(0.46, avail_h / max(len(bullets), 1))
        for j, line in enumerate(bullets):
            y = cur_y + j * step
            b_pt = prim.fit_pt("▪ " + line, 11.90, 10.8, False, min_pt=8.8)
            prim.add_textbox(
                slide,
                0.55,
                y,
                12.00,
                step,
                [{"runs": [("▪ ", b_pt, True, prim.MID_BLUE), (line, b_pt, False, prim.COVER_BODY)], "align": PP_ALIGN.LEFT}],
                vertical_anchor=MSO_ANCHOR.MIDDLE,
                word_wrap=True,
            )

    # Bottom hairline + date/revision metadata
    prim.add_hline(slide, 0.55, 6.32, 12.22, color_hex=prim.MID_BLUE, thickness_pt=0.6)
    if page.get("caveats"):
        box(slide, 0.55, 6.44, 12.20, 0.28, "　".join(page["caveats"]), 8.5, False, prim.COVER_MUTED)
    left_meta = meta_line or (f"基準日：{page.get('as_of')}" if page.get("as_of") else "")
    if left_meta:
        prim.add_textbox(
            slide, 0.55, 6.84, 8.50, 0.30,
            [{"runs": [(left_meta, 9.5, True, prim.COVER_SUB)], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
        )
    pg_txt = f"1 / {total_pages}" if total_pages else "1"
    prim.add_textbox(
        slide, 10.60, 6.84, 2.17, 0.30,
        [{"runs": [(pg_txt, 9.0, True, prim.COVER_MUTED)], "align": PP_ALIGN.RIGHT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE, word_wrap=False,
    )


def standard(slide, page, evidence, assets, b, heading):
    box(slide, 0.55, 0.15, 12.2, 0.3, heading, 11, True, prim.BLUE)
    box(slide, 0.55, 0.47, 12.2, 0.57, page["title"], 23, True).name = "page-title"
    top = 1.58
    if page["message"] != page["title"]:
        box(slide, 0.55, 1.07, 12.2, 0.42, page["message"], 15, True)
        top += 0.47
    detail(slide, page, evidence, assets, top)
    footer(slide, page, b, page.get("source") or "　".join(page.get("citations", [])))


def save(prs, files, pages, links=None, bookmarks=None):
    prs.save(files["pptx"])
    # Serialization normalizes namespace declarations on links and table cells.
    saved = Presentation(files["pptx"])
    saved.core_properties.comments = "deck-v1:" + digest(pages) + ":" + fingerprint(saved)
    saved.save(files["pptx"])
    prim.patch_theme_fonts(files["pptx"])
    if "pdf" in files:
        prim.convert_to_pdf(files["pptx"], files["pdf"])
        if links or bookmarks:
            prim.postprocess_pdf(files["pdf"], links or {}, {}, bookmarks or [])
