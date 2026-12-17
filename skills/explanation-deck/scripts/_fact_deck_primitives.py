"""Shared drawing primitives, typography measurement, and PDF utilities for fact decks."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from typing import Any

from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

try:
    from PIL import ImageFont
except ImportError:  # pragma: no cover
    ImageFont = None  # type: ignore[assignment]

try:
    import fitz
except ImportError:  # pragma: no cover
    fitz = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Canvas Geometry & Editorial Palette (White / Navy / Single Blue / Amber / Red)
# ---------------------------------------------------------------------------
FONT_NAME = "Noto Sans JP"

SLIDE_W = 13.333333
SLIDE_H = 7.5
MARGIN_X = 0.55
CONTENT_W = SLIDE_W - 2.0 * MARGIN_X  # 12.233333
X_LEFT = MARGIN_X

WHITE = "#FFFFFF"
NAVY = "#0F2537"
DEEP_NAVY = "#0B1B2B"
MID_BLUE = "#335C81"
OXFORD_BLUE = "#1E4E8C"
BLUE = "#1E4E8C"
BLUE_CODE_ON_DARK = "#DCEAFF"
BLUE_TINT = "#EDF4FD"
BLUE_TINT_SOFT = "#F5F9FE"
BLUE_BORDER = "#B9D3F5"
BLUE_BORDER_SOFT = "#C2D8F5"

AMBER = "#B45309"
AMBER_BADGE = "#B45309"
AMBER_TINT = "#FDF5EC"
AMBER_BORDER_SOFT = "#E7C19A"

BURGUNDY = "#9B2226"
RED = "#9B2226"

SLATE_DARK = "#4A5058"
SLATE_MED = "#767D87"
STEEL = "#8B919A"
SLATE_LIGHT = "#D0D5DC"
RULE_MID = "#D0D5DC"
BAR_NEG_FILL = "#E2E5EA"
BAR_NEG_BORDER = "#767D87"

HEADER_BG = "#F5F6F8"
HEADER_TINT = "#F5F6F8"
PALE_BLUE = "#EDF1F6"
BG_WHISPER = "#F8F9FA"
INK = "#161B22"
TEXT_MAIN = "#161B22"
TEXT_MUTED = "#626870"
TEXT_FAINT = "#888E96"
COVER_SUB = "#D0D5DC"
COVER_MUTED = "#90969E"
COVER_BODY = "#E4E7EB"
LINE_MUTED = "#D5D9DF"
GRID_LINE = "#E8EAEE"
AXIS_LINE = "#9CA2AA"
BORDER = "#CDD2D8"
BORDER_LIGHT = "#E4E7EB"


# ---------------------------------------------------------------------------
# Font Discovery & Text Width Measurement
# ---------------------------------------------------------------------------
_PIL_FONT_CACHE: dict[tuple[str | None, bool], Any] = {}
_RESOLVED_FONT_PATHS: dict[str | None, tuple[Path | None, Path | None]] = {}


def _ensure_static_noto_from_variable(vf_path: Path) -> tuple[Path | None, Path | None]:
    """Instantiate cached static Regular (400) and Bold (700) TTFs from a variable NotoSansJP font."""
    try:
        from fontTools.ttLib import TTFont
        from fontTools.varLib.instancer import instantiateVariableFont
    except ImportError:
        return None, None

    st = vf_path.stat()
    cache_dir = Path(tempfile.gettempdir()) / "fact_deck_static_noto_cache" / f"{st.st_size}_{int(st.st_mtime)}"
    reg_out = cache_dir / "NotoSansJP-Regular.ttf"
    bold_out = cache_dir / "NotoSansJP-Bold.ttf"
    if reg_out.is_file() and bold_out.is_file():
        return reg_out, bold_out

    cache_dir.mkdir(parents=True, exist_ok=True)
    for wght, style, ps_name, out_path in (
        (400, "Regular", "NotoSansJP-Regular", reg_out),
        (700, "Bold", "NotoSansJP-Bold", bold_out),
    ):
        if out_path.is_file():
            continue
        tt = TTFont(str(vf_path))
        inst = instantiateVariableFont(tt, {"wght": wght}, inplace=False)
        for rec in inst["name"].names:
            if rec.nameID in (1, 16):
                rec.string = FONT_NAME
            elif rec.nameID in (2, 17):
                rec.string = style
            elif rec.nameID == 4:
                rec.string = f"{FONT_NAME} {style}"
            elif rec.nameID == 6:
                rec.string = ps_name
        inst["OS/2"].usWeightClass = wght
        if wght >= 700:
            inst["OS/2"].fsSelection = (inst["OS/2"].fsSelection | 0x20) & ~0x40
            inst["head"].macStyle = inst["head"].macStyle | 0x01
        else:
            inst["OS/2"].fsSelection = (inst["OS/2"].fsSelection | 0x40) & ~0x20
            inst["head"].macStyle = inst["head"].macStyle & ~0x01
        tmp_out = out_path.with_suffix(".tmp.ttf")
        inst.save(str(tmp_out))
        tmp_out.replace(out_path)
    return reg_out, bold_out


def _discover_font_files(font_dir: Path | None = None) -> tuple[Path | None, Path | None]:
    """Locate static Regular and Bold Noto Sans JP TTF/OTF files, instantiating from variable font if needed."""
    key = str(font_dir) if font_dir else None
    if key in _RESOLVED_FONT_PATHS:
        return _RESOLVED_FONT_PATHS[key]

    search_dirs: list[Path] = []
    if font_dir and font_dir.is_dir():
        search_dirs.append(font_dir)
    env_dir = os.environ.get("FACT_DECK_FONT_DIR", "").strip()
    if env_dir:
        p = Path(env_dir).expanduser()
        if p.is_dir():
            search_dirs.append(p)
    search_dirs.extend(
        [
            Path.home() / "Library/Fonts",
            Path("/Library/Fonts"),
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
        ]
    )

    reg_path: Path | None = None
    bold_path: Path | None = None
    var_path: Path | None = None

    for root in search_dirs:
        if not root.is_dir():
            continue
        for candidate in (
            root / "NotoSansJP-Regular.ttf",
            root / "NotoSansJP-Regular.otf",
        ):
            if candidate.is_file() and reg_path is None:
                reg_path = candidate
        for candidate in (
            root / "NotoSansJP-Bold.ttf",
            root / "NotoSansJP-Bold.otf",
        ):
            if candidate.is_file() and bold_path is None:
                bold_path = candidate
        for candidate in (
            root / "NotoSansJP[wght].ttf",
            root / "NotoSansJP-VF.ttf",
        ):
            if candidate.is_file() and var_path is None:
                var_path = candidate
        if reg_path and bold_path:
            break

    # Fallback recursive lookup for Linux distro font layouts
    if not (reg_path and bold_path) and var_path is None:
        for root in search_dirs:
            if not root.is_dir():
                continue
            for p in root.rglob("NotoSansJP*.*"):
                if p.suffix.lower() not in (".ttf", ".otf"):
                    continue
                name_l = p.name.lower()
                if "bold" in name_l and bold_path is None:
                    bold_path = p
                elif "regular" in name_l and reg_path is None:
                    reg_path = p
                elif var_path is None:
                    var_path = p

    if not (reg_path and bold_path) and var_path is not None:
        s_reg, s_bold = _ensure_static_noto_from_variable(var_path)
        if s_reg and s_bold:
            reg_path, bold_path = s_reg, s_bold

    final_reg = reg_path or var_path
    final_bold = bold_path or var_path or reg_path
    _RESOLVED_FONT_PATHS[key] = (final_reg, final_bold)
    return final_reg, final_bold


def _get_pil_font(bold: bool, font_dir: Path | None = None) -> Any:
    if ImageFont is None:
        return None
    cache_key = (str(font_dir) if font_dir else None, bold)
    if cache_key in _PIL_FONT_CACHE:
        return _PIL_FONT_CACHE[cache_key]
    reg_p, bold_p = _discover_font_files(font_dir)
    target = bold_p if bold else reg_p
    font_obj = None
    if target is not None:
        try:
            font_obj = ImageFont.truetype(str(target), 100)
        except OSError:
            font_obj = None
    _PIL_FONT_CACHE[cache_key] = font_obj
    return font_obj


def measure_text_pt(
    text: str,
    size_pt: float,
    bold: bool = False,
    font_dir: Path | None = None,
) -> float:
    """Measure approximate text width in points using PIL or Unicode East Asian width."""
    if not text:
        return 0.0
    font_obj = _get_pil_font(bold, font_dir=font_dir)
    if font_obj is not None:
        scale = 1.04 if bold and "wght" in str(getattr(font_obj, "path", "")) else 1.0
        return float(font_obj.getlength(text)) * (size_pt / 100.0) * scale

    # Deterministic fallback when no TTF is installed
    units = 0.0
    for ch in text:
        ea = unicodedata.east_asian_width(ch)
        if ea in ("F", "W"):
            units += 1.02
        elif ch in "ilI.,:;|!()[]":
            units += 0.34
        elif ch == " ":
            units += 0.30
        elif ch.isdigit():
            units += 0.58
        else:
            units += 0.60
    if bold:
        units *= 1.06
    return units * size_pt


def measure_text_in(
    text: str,
    size_pt: float,
    bold: bool = False,
    font_dir: Path | None = None,
) -> float:
    return measure_text_pt(text, size_pt, bold=bold, font_dir=font_dir) / 72.0


def fit_pt(
    text: str,
    max_width_in: float,
    desired_pt: float,
    bold: bool = False,
    min_pt: float = 7.4,
    font_dir: Path | None = None,
) -> float:
    max_w_pt = max(max_width_in * 72.0 - 6.0, 18.0)
    sz = desired_pt
    while sz > min_pt and measure_text_pt(text, sz, bold=bold, font_dir=font_dir) > max_w_pt:
        sz = round(sz - 0.2, 1)
    return max(sz, min_pt)


def estimate_wrapped_lines(
    text: str,
    width_in: float,
    size_pt: float,
    bold: bool = False,
    font_dir: Path | None = None,
) -> int:
    if not text:
        return 0
    max_w_pt = max(width_in * 72.0 - 6.0, 20.0)
    total = 0
    for para in text.split("\n"):
        if not para:
            total += 1
            continue
        cur = ""
        lines = 1
        for ch in para:
            cand = cur + ch
            if measure_text_pt(cand, size_pt, bold=bold, font_dir=font_dir) > max_w_pt and cur:
                lines += 1
                cur = ch
            else:
                cur = cand
        total += lines
    return total


def truncate_to_width(
    text: str,
    max_width_in: float,
    size_pt: float,
    bold: bool = False,
    font_dir: Path | None = None,
) -> str:
    """Truncate text cleanly with ellipsis only if it exceeds max_width_in even at min size."""
    max_w_pt = max(max_width_in * 72.0 - 4.0, 18.0)
    if measure_text_pt(text, size_pt, bold=bold, font_dir=font_dir) <= max_w_pt:
        return text
    s = text
    while len(s) > 1 and measure_text_pt(s + "…", size_pt, bold=bold, font_dir=font_dir) > max_w_pt:
        s = s[:-1]
    return s + "…"


# ---------------------------------------------------------------------------
# Native PowerPoint Drawing Primitives
# ---------------------------------------------------------------------------
def rgb(hex_str: str) -> RGBColor:
    return RGBColor.from_string(hex_str.lstrip("#"))


def set_run_font(run, size_pt: float, bold: bool = False, color_hex: str = TEXT_MAIN) -> None:
    run.font.name = FONT_NAME
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    run.font.color.rgb = rgb(color_hex)
    rPr = run._r.get_or_add_rPr()
    rPr.set("lang", "ja-JP")
    for tag in ("a:ea", "a:cs"):
        for existing in rPr.findall(qn(tag)):
            rPr.remove(existing)
        el = OxmlElement(tag)
        el.set("typeface", FONT_NAME)
        rPr.append(el)


def populate_text_frame(
    tf,
    paragraphs: list[dict[str, Any]],
    vertical_anchor=MSO_ANCHOR.MIDDLE,
    margin_lr: float = 0.0,
    margin_tb: float = 0.0,
    word_wrap: bool = True,
) -> None:
    tf.clear()
    tf.word_wrap = word_wrap
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = vertical_anchor
    tf.margin_left = Inches(margin_lr)
    tf.margin_right = Inches(margin_lr)
    tf.margin_top = Inches(margin_tb)
    tf.margin_bottom = Inches(margin_tb)

    p_idx = 0
    for pspec in paragraphs:
        runs = pspec["runs"]
        if len(runs) == 1 and "\n" in runs[0][0]:
            text_all, sz, bold, col = runs[0][:4]
            sub_lines = text_all.split("\n")
            for sub_i, sub_txt in enumerate(sub_lines):
                p = tf.paragraphs[0] if p_idx == 0 else tf.add_paragraph()
                p_idx += 1
                p.alignment = pspec.get("align", PP_ALIGN.LEFT)
                p.space_before = Pt(pspec.get("space_before", 0) if sub_i == 0 else 0)
                p.space_after = Pt(pspec.get("space_after", 0) if sub_i == len(sub_lines) - 1 else 0)
                p.line_spacing = pspec.get("line_spacing", 1.15)
                r = p.add_run()
                r.text = sub_txt
                set_run_font(r, sz, bold=bold, color_hex=col)
            continue

        p = tf.paragraphs[0] if p_idx == 0 else tf.add_paragraph()
        p_idx += 1
        p.alignment = pspec.get("align", PP_ALIGN.LEFT)
        p.space_before = Pt(pspec.get("space_before", 0))
        p.space_after = Pt(pspec.get("space_after", 0))
        p.line_spacing = pspec.get("line_spacing", 1.15)
        for rspec in runs:
            r = p.add_run()
            r.text = rspec[0]
            set_run_font(r, rspec[1], bold=rspec[2], color_hex=rspec[3])
            if len(rspec) >= 5 and rspec[4] and str(rspec[4]).startswith(("http://", "https://")):
                r.hyperlink.address = str(rspec[4])


def add_textbox(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    paragraphs: list[dict[str, Any]],
    vertical_anchor=MSO_ANCHOR.MIDDLE,
    margin_lr: float = 0.0,
    margin_tb: float = 0.0,
    word_wrap: bool = True,
):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    populate_text_frame(
        tb.text_frame,
        paragraphs,
        vertical_anchor=vertical_anchor,
        margin_lr=margin_lr,
        margin_tb=margin_tb,
        word_wrap=word_wrap,
    )
    return tb


def add_linked_textbox(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    runs: list[tuple[str, float, bool, str, str | None]],
    align=PP_ALIGN.LEFT,
    vertical_anchor=MSO_ANCHOR.MIDDLE,
    margin_lr: float = 0.0,
    word_wrap: bool = True,
):
    return add_textbox(
        slide,
        x,
        y,
        w,
        h,
        [{"runs": runs, "align": align, "line_spacing": 1.12}],
        vertical_anchor=vertical_anchor,
        margin_lr=margin_lr,
        word_wrap=word_wrap,
    )


def add_rect(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    fill_hex: str | None = None,
    line_hex: str | None = None,
    line_pt: float = 0.75,
    rounded: bool = False,
    corner_adj: float = 0.14,
    paragraphs: list[dict[str, Any]] | None = None,
    vertical_anchor=MSO_ANCHOR.MIDDLE,
    margin_lr: float = 0.04,
    margin_tb: float = 0.0,
    word_wrap: bool = True,
):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    sh = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    if rounded and hasattr(sh, "adjustments") and len(sh.adjustments) > 0:
        sh.adjustments[0] = corner_adj
    if fill_hex:
        sh.fill.solid()
        sh.fill.fore_color.rgb = rgb(fill_hex)
    else:
        sh.fill.background()
    if line_hex:
        sh.line.color.rgb = rgb(line_hex)
        sh.line.width = Pt(line_pt)
    else:
        sh.line.fill.background()
    sh.shadow.inherit = False
    if paragraphs is not None:
        populate_text_frame(
            sh.text_frame,
            paragraphs,
            vertical_anchor=vertical_anchor,
            margin_lr=margin_lr,
            margin_tb=margin_tb,
            word_wrap=word_wrap,
        )
    return sh


def add_node_box(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    fill_hex: str | None = None,
    line_hex: str | None = None,
    line_pt: float = 0.75,
    rounded: bool = True,
    corner_adj: float = 0.10,
    paragraphs: list[dict[str, Any]] | None = None,
    margin_lr: float = 0.12,
):
    return add_rect(
        slide,
        x,
        y,
        w,
        h,
        fill_hex=fill_hex,
        line_hex=line_hex,
        line_pt=line_pt,
        rounded=rounded,
        corner_adj=corner_adj,
        paragraphs=paragraphs,
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        margin_lr=margin_lr,
        margin_tb=0.0,
        word_wrap=False,
    )


def add_connector(
    slide,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    color_hex: str = BORDER,
    width_pt: float = 0.85,
    dash: str | None = None,
    cap: str = "flat",
):
    conn = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT,
        Inches(x1),
        Inches(y1),
        Inches(x2),
        Inches(y2),
    )
    conn.line.color.rgb = rgb(color_hex)
    conn.line.width = Pt(width_pt)
    conn.shadow.inherit = False
    ln = conn.line._get_or_add_ln()
    ln.set("cap", cap)
    if dash:
        prst = OxmlElement("a:prstDash")
        prst.set("val", dash)
        ln.append(prst)
    return conn


def add_line(
    slide,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    color_hex: str = LINE_MUTED,
    width_pt: float = 0.9,
    cap: str = "sq",
):
    """Straight connector with normalized endpoints for clean orthogonal joins."""
    xa, xb = (x1, x2) if x1 <= x2 else (x2, x1)
    ya, yb = (y1, y2) if y1 <= y2 else (y2, y1)
    return add_connector(slide, xa, ya, xb, yb, color_hex=color_hex, width_pt=width_pt, cap=cap)


def add_hline(slide, x: float, y: float, w: float, color_hex: str = BORDER, thickness_pt: float = 0.75):
    return add_connector(slide, x, y, x + w, y, color_hex=color_hex, width_pt=thickness_pt, cap="flat")


def add_oval_marker(slide, cx: float, cy: float, radius_in: float = 0.048, fill_hex: str = BLUE) -> None:
    ov = slide.shapes.add_shape(
        MSO_SHAPE.OVAL,
        Inches(cx - radius_in),
        Inches(cy - radius_in),
        Inches(2.0 * radius_in),
        Inches(2.0 * radius_in),
    )
    ov.fill.solid()
    ov.fill.fore_color.rgb = rgb(fill_hex)
    ov.line.color.rgb = rgb(WHITE)
    ov.line.width = Pt(1.1)
    ov.shadow.inherit = False


def add_section_header(
    slide,
    x: float,
    y: float,
    w: float,
    title: str,
    right_meta: str = "",
    rule_color: str = NAVY,
) -> None:
    add_hline(slide, x, y, w, color_hex=rule_color, thickness_pt=1.05)
    t_col = rule_color if rule_color != BORDER else NAVY
    if right_meta:
        meta_w = min(2.40, w * 0.36) if len(right_meta) > 8 else min(1.40, w * 0.28)
        title_w = max(0.80, w - meta_w - 0.12)
        t_pt = fit_pt(title, title_w, desired_pt=9.8, bold=True, min_pt=8.0)
        disp_title = truncate_to_width(title, title_w, t_pt, bold=True)
        m_pt = fit_pt(right_meta, meta_w - 0.04, desired_pt=8.2, bold=False, min_pt=7.0)
        disp_meta = truncate_to_width(right_meta, meta_w - 0.04, m_pt, bold=False)
        add_textbox(
            slide,
            x,
            y + 0.04,
            title_w,
            0.25,
            [{"runs": [(disp_title, t_pt, True, t_col)], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=False,
        )
        add_textbox(
            slide,
            x + w - meta_w,
            y + 0.04,
            meta_w,
            0.25,
            [{"runs": [(disp_meta, m_pt, False, TEXT_MUTED)], "align": PP_ALIGN.RIGHT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=False,
        )
    else:
        t_pt = fit_pt(title, w - 0.04, desired_pt=9.8, bold=True, min_pt=8.2)
        disp_title = truncate_to_width(title, w - 0.04, t_pt, bold=True)
        add_textbox(
            slide,
            x,
            y + 0.04,
            w,
            0.25,
            [{"runs": [(disp_title, t_pt, True, t_col)], "align": PP_ALIGN.LEFT}],
            vertical_anchor=MSO_ANCHOR.MIDDLE,
            word_wrap=False,
        )


def add_legend_swatch(
    slide,
    x: float,
    y: float,
    label: str,
    fill_hex: str,
    *,
    line_hex: str | None = None,
    label_w: float = 1.10,
) -> float:
    sw_w, sw_h = 0.16, 0.12
    add_rect(
        slide,
        x,
        y + 0.05,
        sw_w,
        sw_h,
        fill_hex=fill_hex,
        line_hex=line_hex,
        line_pt=0.85,
        rounded=False,
    )
    add_textbox(
        slide,
        x + sw_w + 0.06,
        y,
        label_w,
        0.22,
        [{"runs": [(label, fit_pt(label, label_w, 8.6, False, 7.4), False, TEXT_MAIN)], "align": PP_ALIGN.LEFT}],
        vertical_anchor=MSO_ANCHOR.MIDDLE,
        word_wrap=False,
    )
    return x + sw_w + 0.06 + label_w


def set_cell_borders(
    cell,
    top_hex: str | None = None,
    bottom_hex: str | None = None,
    left_hex: str | None = None,
    right_hex: str | None = None,
    top_pt: float = 0.6,
    bottom_pt: float = 0.6,
    left_pt: float = 0.6,
    right_pt: float = 0.6,
) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for tag, col, w_pt in (
        ("a:lnT", top_hex, top_pt),
        ("a:lnB", bottom_hex, bottom_pt),
        ("a:lnL", left_hex, left_pt),
        ("a:lnR", right_hex, right_pt),
    ):
        for old in list(tcPr.findall(qn(tag))):
            tcPr.remove(old)
        ln = OxmlElement(tag)
        if col is None:
            ln.append(OxmlElement("a:noFill"))
        else:
            ln.set("w", str(int(w_pt * 12700)))
            ln.set("cap", "flat")
            ln.set("cmpd", "sng")
            ln.set("algn", "ctr")
            sf = OxmlElement("a:solidFill")
            srgb = OxmlElement("a:srgbClr")
            srgb.set("val", col.lstrip("#").upper())
            sf.append(srgb)
            ln.append(sf)
        tcPr.append(ln)


def attach_slide_jump(shape, src_slide, target_slide) -> None:
    """Attach native PowerPoint internal slide jump (ppaction://hlinksldjump)."""
    rId = src_slide.part.relate_to(target_slide.part, RT.SLIDE)
    cNvPr = shape._element.nvSpPr.cNvPr
    for old in list(cNvPr.findall(qn("a:hlinkClick"))):
        cNvPr.remove(old)
    hl = OxmlElement("a:hlinkClick")
    hl.set(qn("r:id"), rId)
    hl.set("action", "ppaction://hlinksldjump")
    cNvPr.insert(0, hl)


def format_short_url_label(url: str, max_len: int = 44) -> str:
    if len(url) <= max_len:
        return url
    m = re.match(r"https?://([^/]+)(/.*)?$", url)
    if not m:
        return "原典リンク"
    host = m.group(1)
    path = m.group(2) or ""
    tail = path.rstrip("/").split("/")[-1] if path else ""
    if tail and len(host) + len(tail) + 5 <= max_len:
        return f"{host}/…/{tail}"
    return f"{host}/…（原典リンク）"


# ---------------------------------------------------------------------------
# PPTX Theme Font Patching & PDF Export / Link / Bookmark Pipeline
# ---------------------------------------------------------------------------
def patch_theme_fonts(pptx_path: Path) -> None:
    """Force theme and master font definitions to Noto Sans JP and remove default outer shadows."""
    tmp_path = pptx_path.with_suffix(".tmp.pptx")
    with zipfile.ZipFile(pptx_path, "r") as zin, zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for name in zin.namelist():
            data = zin.read(name)
            if name.endswith(".xml") and (name.startswith("ppt/theme/") or name.startswith("ppt/slideMasters/")):
                data = re.sub(rb'typeface="[^"]*"', f'typeface="{FONT_NAME}"'.encode("utf-8"), data)
            if name.startswith("ppt/theme/") and name.endswith(".xml"):
                data = re.sub(rb"<a:outerShdw\b[^>]*>.*?</a:outerShdw>", b"", data, flags=re.S)
            zout.writestr(name, data)
    tmp_path.replace(pptx_path)


def find_soffice() -> str:
    candidates = [
        shutil.which("soffice"),
        "/opt/homebrew/bin/soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        "/usr/bin/soffice",
    ]
    for cand in candidates:
        if cand and Path(cand).exists():
            return cand
    raise RuntimeError("LibreOffice (soffice) was not found on PATH or standard install locations.")


def convert_to_pdf(pptx_path: Path, pdf_path: Path, font_dir: Path | None = None) -> None:
    soffice = find_soffice()
    with tempfile.TemporaryDirectory(prefix="fact_deck_lo_") as tmp_str:
        tmp = Path(tmp_str)
        lo_profile = tmp / "lo_profile"
        target_fonts = lo_profile / "user/fonts"
        target_fonts.mkdir(parents=True, exist_ok=True)

        resolved_dir = font_dir
        if resolved_dir is None:
            env_dir = os.environ.get("FACT_DECK_FONT_DIR", "").strip()
            if env_dir:
                p = Path(env_dir).expanduser()
                if p.is_dir():
                    resolved_dir = p

        if resolved_dir and resolved_dir.is_dir():
            for fp in resolved_dir.iterdir():
                if fp.is_file():
                    shutil.copy2(fp, target_fonts / fp.name)
        else:
            reg_p, bold_p = _discover_font_files(None)
            for fp in {reg_p, bold_p}:
                if fp and fp.is_file():
                    shutil.copy2(fp, target_fonts / fp.name)

        cmd = [
            soffice,
            "-env:UserInstallation=" + lo_profile.as_uri(),
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(tmp),
            str(pptx_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"LibreOffice failed on {pptx_path.name}: {proc.stderr}\n{proc.stdout}")
        gen_pdf = tmp / pptx_path.with_suffix(".pdf").name
        if not gen_pdf.is_file():
            raise RuntimeError(f"Expected PDF not produced by LibreOffice: {gen_pdf}")
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(gen_pdf, pdf_path)


def postprocess_pdf(
    pdf_path: Path,
    goto_by_page: dict[int, list[dict[str, Any]]],
    uri_by_page: dict[int, list[dict[str, Any]]],
    toc: list[list[Any]],
) -> tuple[int, int, int]:
    """
    Inject PDF internal LINK_GOTO annotations, external LINK_URI annotations,
    and hierarchical PDF bookmarks (TOC) in a single atomic save.
    """
    if fitz is None:
        raise RuntimeError("PyMuPDF (pymupdf / fitz) is required for PDF link and bookmark injection.")

    doc = fitz.open(str(pdf_path))
    n_goto = 0
    n_uri = 0

    for pg_1, recs in goto_by_page.items():
        if not (1 <= pg_1 <= len(doc)):
            continue
        page = doc[pg_1 - 1]
        for r in recs:
            target_p = int(r["target_page"])
            if not (1 <= target_p <= len(doc)):
                continue
            x, y, w, h = r["rect_in"]
            rect = fitz.Rect(x * 72.0, y * 72.0, (x + w) * 72.0, (y + h) * 72.0)
            page.insert_link({"kind": fitz.LINK_GOTO, "from": rect, "page": target_p - 1})
            n_goto += 1

    for pg_1, recs in uri_by_page.items():
        if not (1 <= pg_1 <= len(doc)):
            continue
        page = doc[pg_1 - 1]
        existing_uris = {lk.get("uri") for lk in page.get_links() if lk.get("kind") == fitz.LINK_URI}
        for r in recs:
            url = str(r["url"]).strip()
            if not url.startswith(("http://", "https://")) or url in existing_uris:
                continue
            x, y, w, h = r["rect_in"]
            rect = fitz.Rect(x * 72.0, y * 72.0, (x + w) * 72.0, (y + h) * 72.0)
            page.insert_link({"kind": fitz.LINK_URI, "from": rect, "uri": url})
            existing_uris.add(url)
            n_uri += 1

    if toc:
        doc.set_toc(toc, collapse=2)

    tmp_pdf = pdf_path.with_suffix(".tmp.pdf")
    doc.save(str(tmp_pdf), garbage=3, deflate=True)
    doc.close()
    shutil.move(str(tmp_pdf), str(pdf_path))
    return n_goto, n_uri, len(toc)
