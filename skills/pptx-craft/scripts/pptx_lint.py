#!/usr/bin/env python3
"""Layer-1 mechanical linter for PPTX slide decks (pptx-craft).

Design principles:
  - FAIL: objective defects that must be fixed before review (draft remnants,
    placeholders, shapes clipped outside slide bounds, severe text overlap,
    contradictory negative signs on PL cost rows).
  - WARN: density, AI-slop wording, color semantics / palette bloat, ratio
    without amount, near-miss left alignment jitter, external honorifics.
  - Keep false positives low: tighten overly broad rules and document why.

Usage:
  python3 pptx_lint.py deck.pptx [--audience internal|external]
                                 [--external-names "A社,B社"]
                                 [--max-chars 650] [--max-colors 5] [--json]
  python3 pptx_lint.py --selftest
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches, Pt


@dataclass
class Issue:
    severity: str  # FAIL | WARN
    rule: str      # L1-01 .. L1-08
    slide: int
    message: str


# L1-02: Draft remnants & placeholders (FAIL)
DRAFT_REMNANT_PATTERNS = [
    (re.compile(r'（\s*原本確認要\s*）|\(\s*原本確認要\s*\)'), 'ドラフト注記「原本確認要」が残っています'),
    (re.compile(r'\bTBD\b|\bTODO\b|\bFIXME\b'), '未確定マーカー（TBD/TODO/FIXME）が残っています'),
    (re.compile(r'\{[^}\n]{1,40}\}|<!--.*?-->'), 'テンプレートのプレースホルダが残っています'),
    (re.compile(r'(?:^|[\s・/])パターン\s*[A-ZＡ-Ｚ](?:[:：\s]|$)'), '検討用の仮ラベル「パターンA/B」が残っています'),
    (re.compile(r'hogehoge|ふがふが|サンプル社|ダミー', re.I), 'ダミー文字列が残っています'),
]

# L1-02: AI-slop / weak meta-headings (WARN)
SLOP_PATTERNS = [
    (re.compile(r'3本柱|３本柱|三本柱'), 'AI定型表現「3本柱」があります（具体表現へ）'),
    (re.compile(r'課題解決の目玉|最大の目玉'), '大げさな表現「目玉」があります'),
    (re.compile(r'下表の見方|以下の表の見方'), 'メタ見出し「下表の見方」は内容を表す見出しへ変更を検討'),
    (re.compile(r'土台（[^）]{2,20}）'), '不要な比喩「土台（…）」があります（直接の用語で可）'),
    (re.compile(r'^当社のゴールは|^当社は目指す.{0,15}から逆算し'), '冗長な前置き句があります（結論から直接記述を検討）'),
    (re.compile(r'結果[、,]\s*数字がこうなる|結果として動く数字'), '会話指示の直書き・口語メタ見出しがあります（ビジネス資料に相応しい見出しへ翻訳してください）'),
    (re.compile(r'[（(]\s*何をするか\s*[）)]|どんな会社を.{0,12}どう買うか|そのための\s*PL'), '構成ガイド・会話調のメタ見出しが残っています（内容を表す見出しへ変更してください）'),
]

# L1-03: Positive context keywords where red text is usually inverted semantics
POSITIVE_TEXT_RE = re.compile(r'\+\d|向上|改善|増加|拡大|成長|アップサイド|削減|創出|達成|好評価|プラス')
NEGATIVE_TEXT_RE = re.compile(r'-\d|▲|△|減少|悪化|毀損|低下|リスク|懸念|課題(?!解決)|赤字|不足|未達|制約|注意')

# L1-04: PL cost row labels that should not carry a negative sign (▲)
PL_COST_ROW_RE = re.compile(r'^(?:売上原価|原価|販管費|販売費及び一般管理費|人件費|地代家賃|本部費用|共通費|減価償却費)$')
RATIO_ONLY_RE = re.compile(r'(?:\+|-|▲)?\d+(?:\.\d+)?\s*(?:pt|ポイント|％|%)')
AMOUNT_RE = re.compile(r'\d+(?:,\d{3})*(?:\.\d+)?\s*(?:億円|百万円|万円|千円|円|M円|B円)')

# L1-06: Casual sentence endings inappropriate for external decks
CASUAL_END_RE = re.compile(r'(?:である|だった|する|なる|できる|ない|いる|ある|れる|られる)[。.]?$')
POLITE_END_RE = re.compile(r'(?:です|ます|ました|ません|ください|おります|いたします|ございます|いただけます)[。.]?$')

# L1-08: KPI dashboard card slop detection (giant isolated metric values)
KPI_VALUE_RE = re.compile(
    r'^[+＋\-▲△¥$€]?\s*\d+(?:,\d{3})*(?:\.\d+)?'
    r'(?:\s*(?:→|->|〜|~|–|-)\s*[+＋\-▲△¥$€]?\d+(?:,\d{3})*(?:\.\d+)?)?'
    r'\s*(?:億円|百万円|万円|千円|円|億|万|倍|%|％|pt|ポイント|件|店|店舗|区画|社|名|人|年|ヶ月|ヵ月|か月|x|X)?$'
)
KPI_UNIT_HINT_RE = re.compile(r'億|万|円|倍|%|％|pt|ポイント|件|店|区画|社|名|人|→|->|¥|\$')
NON_KPI_HEADER_RE = re.compile(r'^(?:20\d{2}年?|\d+\s*/\s*\d+|p\.\d+|Step\s*\d+|Phase\s*\d+|第\d+章)$', re.I)


def max_paragraph_pt(p) -> float:
    sizes: list[float] = []
    if p.font and p.font.size:
        sizes.append(p.font.size.pt)
    for r in p.runs:
        if (r.text or '').strip() and r.font and r.font.size:
            sizes.append(r.font.size.pt)
    return max(sizes) if sizes else 0.0


def is_kpi_dashboard_callout(sh, left: int | None, top: int | None, width: int | None, height: int | None, slide_w: int, slide_h: int) -> str | None:
    """Return the giant KPI value string if shape looks like an isolated KPI dashboard card/callout."""
    if not getattr(sh, 'has_text_frame', False):
        return None
    if left is not None and top is not None and width is not None and height is not None:
        # Exclude top header/title band and wide banners
        if top < slide_h * 0.11 or width > slide_w * 0.62:
            return None
    full_txt = (sh.text_frame.text or '').strip()
    if not full_txt or len(full_txt) > 130:
        return None
    for p in sh.text_frame.paragraphs:
        ptxt = p.text.strip()
        if not ptxt or len(ptxt) > 22:
            continue
        if NON_KPI_HEADER_RE.match(ptxt):
            continue
        if max_paragraph_pt(p) >= 20.0 and KPI_VALUE_RE.match(ptxt) and KPI_UNIT_HINT_RE.search(ptxt):
            return ptxt
    return None


def is_red_rgb(rgb: RGBColor | None) -> bool:
    if rgb is None:
        return False
    r, g, b = rgb[0], rgb[1], rgb[2]
    return r >= 170 and g <= 90 and b <= 90


def iter_leaf_shapes(shapes, offset_x: int = 0, offset_y: int = 0):
    """Yield (shape, left, top, width, height) flattening group shapes."""
    for sh in shapes:
        left = (sh.left or 0) + offset_x
        top = (sh.top or 0) + offset_y
        width = sh.width or 0
        height = sh.height or 0
        if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
            # Group children coordinates are relative to group's internal frame;
            # skip coordinate checks for nested children unless safe, still inspect text.
            for child in sh.shapes:
                yield child, None, None, None, None
        else:
            yield sh, left, top, width, height


def shape_text(sh) -> str:
    if getattr(sh, 'has_text_frame', False):
        return sh.text_frame.text or ''
    return ''


def extract_colors_and_red_runs(sh) -> tuple[set[str], list[str]]:
    colors: set[str] = set()
    red_runs: list[str] = []
    if getattr(sh, 'has_text_frame', False):
        for p in sh.text_frame.paragraphs:
            for run in p.runs:
                txt = (run.text or '').strip()
                if not txt:
                    continue
                try:
                    c = run.font.color
                    if c and c.type is not None and c.rgb is not None:
                        hx = str(c.rgb)
                        colors.add(hx)
                        if is_red_rgb(c.rgb):
                            red_runs.append(txt)
                except Exception:
                    pass
    try:
        fill = sh.fill
        if fill and fill.type is not None and fill.fore_color and fill.fore_color.rgb is not None:
            colors.add(str(fill.fore_color.rgb))
    except Exception:
        pass
    return colors, red_runs


def is_neutral_hex(hx: str) -> bool:
    """Ignore grayscale (white/black/grays) when counting accent colors."""
    try:
        r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    except Exception:
        return True
    return max(r, g, b) - min(r, g, b) <= 22


def rect_overlap_ratio(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    if aw <= 0 or ah <= 0 or bw <= 0 or bh <= 0:
        return 0.0
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    ix = max(0, min(ax2, bx2) - max(ax1, bx1))
    iy = max(0, min(ay2, by2) - max(ay1, by1))
    inter = ix * iy
    if inter == 0:
        return 0.0
    smaller = min(aw * ah, bw * bh)
    return inter / smaller


def lint_pptx(
    path: str,
    *,
    audience: str = 'internal',
    external_names: list[str] | None = None,
    max_chars: int = 750,
    max_bullet_chars: int = 160,
    max_accent_colors: int = 5,
) -> list[Issue]:
    prs = Presentation(path)
    slide_w = int(prs.slide_width)
    slide_h = int(prs.slide_height)
    tol = int(Inches(0.08))  # ~5.7pt tolerance for edge clipping
    jitter_min = int(Inches(0.02))
    jitter_max = int(Inches(0.09))

    issues: list[Issue] = []
    ext_names = [n.strip() for n in (external_names or []) if n.strip()]

    for s_idx, slide in enumerate(prs.slides, start=1):
        slide_texts: list[str] = []
        accent_colors: set[str] = set()
        text_boxes: list[tuple[int, int, int, int, str]] = []
        left_edges: list[int] = []
        kpi_callouts: list[str] = []

        for sh, left, top, width, height in iter_leaf_shapes(slide.shapes):
            txt = shape_text(sh).strip()
            colors, red_runs = extract_colors_and_red_runs(sh)
            for hx in colors:
                if not is_neutral_hex(hx):
                    accent_colors.add(hx)

            # L1-03: Positive red text check
            for rtxt in red_runs:
                if POSITIVE_TEXT_RE.search(rtxt) and not NEGATIVE_TEXT_RE.search(rtxt):
                    issues.append(Issue(
                        'WARN', 'L1-03', s_idx,
                        f'ポジティブ文脈に赤文字が使用されています（青+下線等を検討）: 「{rtxt[:40]}」',
                    ))

            # Text frame checks
            if txt:
                slide_texts.append(txt)
                if s_idx > 1:
                    kpi_val = is_kpi_dashboard_callout(sh, left, top, width, height, slide_w, slide_h)
                    if kpi_val:
                        kpi_callouts.append(kpi_val)
                # L1-02: Draft remnants (FAIL) & slop (WARN)
                for pat, msg in DRAFT_REMNANT_PATTERNS:
                    m = pat.search(txt)
                    if m:
                        issues.append(Issue('FAIL', 'L1-02', s_idx, f'{msg}: 「{m.group(0)}」'))
                for pat, msg in SLOP_PATTERNS:
                    m = pat.search(txt)
                    if m:
                        issues.append(Issue('WARN', 'L1-02', s_idx, f'{msg}: 「{m.group(0)}」'))

                # Per-paragraph checks
                for p in sh.text_frame.paragraphs:
                    ptxt = p.text.strip()
                    if not ptxt:
                        continue
                    # L1-01: overly long single bullet/paragraph
                    if len(ptxt) > max_bullet_chars:
                        issues.append(Issue(
                            'WARN', 'L1-01', s_idx,
                            f'1段落/箇条書きが長すぎます（{len(ptxt)}字 > {max_bullet_chars}字）: 「{ptxt[:35]}…」',
                        ))
                    # L1-04: ratio/pt highlight without amount in same paragraph (only for explicit +Xpt / 改善幅)
                    if re.search(r'[+＋]\d+(?:\.\d+)?\s*(?:pt|ポイント)', ptxt) and not AMOUNT_RE.search(ptxt):
                        issues.append(Issue(
                            'WARN', 'L1-04', s_idx,
                            f'pt変化のみで金額換算が併記されていません: 「{ptxt[:45]}」',
                        ))
                    # L1-06: external audience checks
                    if audience == 'external':
                        if len(ptxt) >= 20 and CASUAL_END_RE.search(ptxt) and not POLITE_END_RE.search(ptxt):
                            issues.append(Issue(
                                'WARN', 'L1-06', s_idx,
                                f'社外資料で常体（です・ます以外）の文末を検出: 「{ptxt[-30:]}」',
                            ))

                # Geometry tracking (non-grouped shapes only)
                if left is not None and top is not None and width is not None and height is not None:
                    # L1-05: Clipping outside slide canvas
                    if left < -tol or top < -tol or (left + width) > (slide_w + tol) or (top + height) > (slide_h + tol):
                        issues.append(Issue(
                            'FAIL', 'L1-05', s_idx,
                            f'テキスト枠がスライド領域外にはみ出しています: 「{txt[:30]}」',
                        ))
                    # Only track non-background, reasonably sized textboxes for overlap
                    if width < slide_w * 0.92 and height < slide_h * 0.85 and len(txt) >= 2:
                        text_boxes.append((left, top, width, height, txt))
                        left_edges.append(left)

            # Table checks (L1-04 & L1-02)
            if getattr(sh, 'has_table', False):
                tbl = sh.table
                for r_i, row in enumerate(tbl.rows):
                    cells = [c.text.strip() for c in row.cells]
                    row_blob = ' '.join(cells)
                    if row_blob.strip():
                        slide_texts.append(row_blob)
                        for pat, msg in DRAFT_REMNANT_PATTERNS:
                            m = pat.search(row_blob)
                            if m:
                                issues.append(Issue('FAIL', 'L1-02', s_idx, f'表内に{msg}: 「{m.group(0)}」'))
                    if cells and PL_COST_ROW_RE.match(cells[0]):
                        for val in cells[1:]:
                            if val.startswith('▲') or val.startswith('-'):
                                issues.append(Issue(
                                    'FAIL', 'L1-04', s_idx,
                                    f'PL費用行「{cells[0]}」にマイナス記号が付いています（正の値表記を検討）: 「{val}」',
                                ))
                                break
                if left is not None and top is not None and width is not None and height is not None:
                    if left < -tol or top < -tol or (left + width) > (slide_w + tol) or (top + height) > (slide_h + tol):
                        issues.append(Issue('FAIL', 'L1-05', s_idx, '表がスライド領域外にはみ出しています'))

        # L1-01: Total slide character density
        total_chars = sum(len(re.sub(r'\s+', '', t)) for t in slide_texts)
        if total_chars > max_chars:
            issues.append(Issue(
                'WARN', 'L1-01', s_idx,
                f'スライド文字数が過密です（{total_chars}字 > {max_chars}字）。1メッセージ1スライドへ分割を検討',
            ))

        # L1-03: Accent palette bloat
        if len(accent_colors) > max_accent_colors:
            issues.append(Issue(
                'WARN', 'L1-03', s_idx,
                f'無彩色を除く使用色が多すぎます（{len(accent_colors)}色 > {max_accent_colors}色）。配色を絞ってください',
            ))

        # L1-05: Severe overlap between text boxes (skip when one box clearly acts as container card)
        for i in range(len(text_boxes)):
            ax, ay, aw, ah, atxt = text_boxes[i]
            for j in range(i + 1, len(text_boxes)):
                bx, by, bw, bh, btxt = text_boxes[j]
                ratio = rect_overlap_ratio((ax, ay, aw, ah), (bx, by, bw, bh))
                # Distinguish container card (one completely wraps the other & larger > 2.2x area)
                area_a, area_b = aw * ah, bw * bh
                if ratio >= 0.45:
                    larger_ratio = max(area_a, area_b) / max(1, min(area_a, area_b))
                    if larger_ratio < 2.2:
                        issues.append(Issue(
                            'FAIL', 'L1-05', s_idx,
                            f'テキスト枠同士が大きく重なっています（重なり率 {ratio:.0%}）: 「{atxt[:18]}」×「{btxt[:18]}」',
                        ))

        # L1-05: Minor left-edge alignment jitter among vertically stacked boxes
        left_edges_sorted = sorted(left_edges)
        reported_jitter = False
        for i in range(len(left_edges_sorted) - 1):
            diff = left_edges_sorted[i + 1] - left_edges_sorted[i]
            if jitter_min <= diff <= jitter_max and not reported_jitter:
                issues.append(Issue(
                    'WARN', 'L1-05', s_idx,
                    f'左端の揃えに微小なズレがあります（差 {diff / 12700:.1f}pt）。左端座標の統一を確認してください',
                ))
                reported_jitter = True

        # L1-08: KPI dashboard card slop (3+ isolated giant metric tiles on one slide)
        if len(kpi_callouts) >= 3:
            sample = ' / '.join(kpi_callouts[:4])
            issues.append(Issue(
                'WARN', 'L1-08', s_idx,
                f'KPIダッシュボード風の巨大数字カードが {len(kpi_callouts)} 個並置されています（{sample}）。何の数字か・相互関係が一目で伝わる比較表・ブリッジ図・見出し主導構成へ変更を検討',
            ))

        # L1-06: External company honorific check
        if audience == 'external' and ext_names:
            full_slide = '\n'.join(slide_texts)
            for name in ext_names:
                # Match occurrences not immediately followed by 様 / 殿 / 社様 / グループ
                bare = re.findall(re.escape(name) + r'(?!様|殿|御中|グループ)', full_slide)
                if bare:
                    issues.append(Issue(
                        'WARN', 'L1-06', s_idx,
                        f'社外資料で相手先名「{name}」に敬称（様）が抜けています（{len(bare)}箇所）',
                    ))

    return issues


def parse_pdffonts_output(stdout: str) -> list[str]:
    """Extract normalized font names (stripping 6-char subset prefixes like ABCDEF+) from pdffonts output."""
    fonts: list[str] = []
    lines = stdout.splitlines()
    for line in lines[2:]:  # skip header + separator
        stripped = line.strip()
        if not stripped:
            continue
        # Font name is first whitespace-separated token (or up to font type column)
        m = re.match(r'^(.+?)\s+(?:Type\s+\d|TrueType|CID\s+TrueType|CID\s+Type\s+\d|Type\s+1C|Unknown)', stripped)
        raw_name = m.group(1).strip() if m else stripped.split()[0]
        norm = re.sub(r'^[A-Z]{6}\+', '', raw_name)
        fonts.append(norm)
    return fonts


def check_pdf_fonts(pdf_path: str, allowed_fonts: list[str]) -> list[Issue]:
    """L1-07: Check rendered PDF for unexpected fallback fonts using pdffonts."""
    issues: list[Issue] = []
    if not os.path.exists(pdf_path):
        issues.append(Issue('FAIL', 'L1-07', 0, f'指定された PDF が見つかりません: {pdf_path}'))
        return issues
    pdffonts_bin = shutil.which('pdffonts')
    if not pdffonts_bin:
        issues.append(Issue('WARN', 'L1-07', 0, 'pdffonts が未インストールのため PDF フォント代替検査をスキップしました'))
        return issues
    proc = subprocess.run([pdffonts_bin, pdf_path], capture_output=True, text=True)
    if proc.returncode != 0:
        issues.append(Issue('WARN', 'L1-07', 0, f'pdffonts 実行エラー: {proc.stderr.strip()[:120]}'))
        return issues
    fonts = parse_pdffonts_output(proc.stdout)
    allowed_lower = [a.strip().lower() for a in allowed_fonts if a.strip()]
    unexpected = []
    for f in fonts:
        fl = f.lower()
        if not any(a in fl for a in allowed_lower):
            unexpected.append(f)
    if unexpected:
        uniq = sorted(set(unexpected))
        issues.append(Issue(
            'FAIL', 'L1-07', 0,
            f'PDF に許可外の代替フォントが混入しています（変換ズレの原因）: {", ".join(uniq)}',
        ))
    return issues


def run_selftest() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        # 1. Bad deck should trigger L1-01..L1-06
        bad_path = os.path.join(tmp, 'bad.pptx')
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        blank = prs.slide_layouts[6]
        s = prs.slides.add_slide(blank)

        # Draft remnant + slop + positive red + ratio without amount + external casual + bare company
        tb1 = s.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(5.0), Inches(1.5))
        p1 = tb1.text_frame.paragraphs[0]
        r1 = p1.add_run()
        r1.text = '課題解決の目玉（原本確認要）: テスト社は+7.9pt向上する。'
        r1.font.color.rgb = RGBColor(0xDC, 0x26, 0x26)  # red on positive

        # Overlapping textbox + slight left jitter + conversational meta-heading
        tb2 = s.shapes.add_textbox(Inches(0.55), Inches(0.6), Inches(5.0), Inches(1.5))
        tb2.text_frame.text = '3本柱の推進（何をするか）。結果、数字がこうなる。' + ('あ' * 180)

        # Out-of-bounds textbox
        tb3 = s.shapes.add_textbox(Inches(12.5), Inches(0.5), Inches(3.0), Inches(1.0))
        tb3.text_frame.text = 'はみ出しテキスト'

        # PL table with negative cost
        tbl_shape = s.shapes.add_table(2, 2, Inches(0.5), Inches(3.0), Inches(4.0), Inches(1.2))
        tbl_shape.table.cell(0, 0).text = '項目'
        tbl_shape.table.cell(0, 1).text = '金額'
        tbl_shape.table.cell(1, 0).text = '売上原価'
        tbl_shape.table.cell(1, 1).text = '▲120百万円'

        # 1b. Second slide with KPI dashboard card slop (L1-08)
        s_kpi = prs.slides.add_slide(blank)
        for idx_k, (val, cap) in enumerate([('1.20倍', '倍率指標'), ('10.0億', '資産額'), ('8.5億', '調整後純資産'), ('2.0億', '追加投資')]):
            col = idx_k % 2
            row = idx_k // 2
            box = s_kpi.shapes.add_textbox(Inches(0.6 + col * 3.2), Inches(1.8 + row * 2.1), Inches(2.8), Inches(1.7))
            p_num = box.text_frame.paragraphs[0]
            r_num = p_num.add_run()
            r_num.text = val
            r_num.font.size = Pt(28)
            p_cap = box.text_frame.add_paragraph()
            r_cap = p_cap.add_run()
            r_cap.text = cap
            r_cap.font.size = Pt(10)

        prs.save(bad_path)
        bad_issues = lint_pptx(bad_path, audience='external', external_names=['テスト社'])
        rules_hit = {i.rule for i in bad_issues}
        sevs = Counter(i.severity for i in bad_issues)
        expected_rules = {'L1-01', 'L1-02', 'L1-03', 'L1-04', 'L1-05', 'L1-06', 'L1-08'}
        missing = expected_rules - rules_hit
        if missing:
            print(f'SELFTEST FAILED: missing rules {missing}, got {bad_issues}', file=sys.stderr)
            return 1
        meta_hits = [i for i in bad_issues if i.rule == 'L1-02' and ('会話指示' in i.message or '構成ガイド' in i.message)]
        if len(meta_hits) < 2:
            print(f'SELFTEST FAILED: conversational meta-heading check did not fire: {bad_issues}', file=sys.stderr)
            return 1

        # 2. Clean deck should produce 0 issues (including a single highlight metric + table)
        clean_path = os.path.join(tmp, 'clean.pptx')
        prs2 = Presentation()
        prs2.slide_width = Inches(13.333)
        prs2.slide_height = Inches(7.5)
        s2 = prs2.slides.add_slide(prs2.slide_layouts[6])
        c1 = s2.shapes.add_textbox(Inches(0.6), Inches(0.4), Inches(11.0), Inches(0.8))
        c1.text_frame.text = 'テスト社様向け ご提案の要点'
        c2 = s2.shapes.add_textbox(Inches(0.6), Inches(1.5), Inches(11.0), Inches(1.2))
        c2.text_frame.text = '営業利益率は+7.9pt（+1.2億円）の改善を見込んでおります。'
        tbl2 = s2.shapes.add_table(2, 2, Inches(0.6), Inches(3.2), Inches(5.0), Inches(1.2))
        tbl2.table.cell(0, 0).text = '項目'
        tbl2.table.cell(0, 1).text = '金額（百万円）'
        tbl2.table.cell(1, 0).text = '売上原価'
        tbl2.table.cell(1, 1).text = '120'
        s2_b = prs2.slides.add_slide(prs2.slide_layouts[6])
        single_kpi = s2_b.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(3.0), Inches(1.2))
        rp = single_kpi.text_frame.paragraphs[0].add_run()
        rp.text = '+1.2億円'
        rp.font.size = Pt(26)
        prs2.save(clean_path)

        clean_issues = lint_pptx(clean_path, audience='external', external_names=['テスト社'])
        if clean_issues:
            print(f'SELFTEST FAILED: clean deck had issues: {clean_issues}', file=sys.stderr)
            return 1

        # 3. L1-07 pdffonts parser unit check
        sample_pdffonts = (
            "name                                 type              encoding         emb sub uni object ID\n"
            "------------------------------------ ----------------- ---------------- --- --- --- ---------\n"
            "ABCDEF+NotoSansJP-Regular            CID TrueType      Identity-H       yes yes yes     10  0\n"
            "GHIJKL+DejaVuSans                    TrueType          WinAnsi          yes yes yes     12  0\n"
        )
        parsed = parse_pdffonts_output(sample_pdffonts)
        assert parsed == ['NotoSansJP-Regular', 'DejaVuSans'], f'pdffonts parse mismatch: {parsed}'

        print(f'selftest ok (bad: {sevs["FAIL"]} FAIL / {sevs["WARN"]} WARN covering {sorted(rules_hit)}; clean: 0 issues; L1-07 parser ok)')
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description='Layer-1 mechanical linter for PPTX decks.')
    ap.add_argument('pptx', nargs='?', help='Path to .pptx file')
    ap.add_argument('--audience', choices=['internal', 'external'], default='internal')
    ap.add_argument('--external-names', default='', help='Comma-separated counterparty names to check honorifics')
    ap.add_argument('--max-chars', type=int, default=750)
    ap.add_argument('--max-bullet-chars', type=int, default=160)
    ap.add_argument('--max-colors', type=int, default=5)
    ap.add_argument('--pdf', default='', help='Optional rendered PDF path for L1-07 pdffonts fallback check')
    ap.add_argument('--allowed-fonts', default='NotoSansJP,Noto Sans JP', help='Comma-separated allowed font substrings for --pdf')
    ap.add_argument('--json', action='store_true', help='Output JSON')
    ap.add_argument('--selftest', action='store_true', help='Run built-in self tests')
    args = ap.parse_args()

    if args.selftest:
        return run_selftest()
    if not args.pptx:
        ap.error('pptx path is required unless --selftest is set')

    names = [x.strip() for x in args.external_names.split(',') if x.strip()]
    issues = lint_pptx(
        args.pptx,
        audience=args.audience,
        external_names=names,
        max_chars=args.max_chars,
        max_bullet_chars=args.max_bullet_chars,
        max_accent_colors=args.max_colors,
    )
    if args.pdf:
        allowed = [x.strip() for x in args.allowed_fonts.split(',') if x.strip()]
        issues.extend(check_pdf_fonts(args.pdf, allowed))

    fails = sum(1 for i in issues if i.severity == 'FAIL')
    warns = sum(1 for i in issues if i.severity == 'WARN')

    if args.json:
        print(json.dumps({
            'file': args.pptx,
            'fail': fails,
            'warn': warns,
            'issues': [asdict(i) for i in issues],
        }, ensure_ascii=False, indent=2))
    else:
        for i in issues:
            print(f'{i.severity:4} [{i.rule}] p.{i.slide}: {i.message}')
        print(f'\nSummary: {fails} FAIL / {warns} WARN ({os.path.basename(args.pptx)})')

    return 1 if fails > 0 else 0


if __name__ == '__main__':
    raise SystemExit(main())
