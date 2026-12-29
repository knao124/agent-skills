#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml", "jsonschema", "python-pptx>=1.0", "pymupdf>=1.24,<2", "pillow", "fonttools"]
# ///
"""Layer-1 mechanical linter for PPTX slide decks.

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
                                 [--actors "A社,B社"] [--max-chars 750] [--max-colors 5] [--json]
  python3 pptx_lint.py --selftest
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt


@dataclass
class Issue:
    severity: str  # FAIL | WARN
    rule: str      # L1-01 .. L1-14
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

# L1-02: Untranslated internal design / SSOT jargon leaked onto Japanese slides (WARN)
JP_CHAR_RE = re.compile(r'[\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff]')
INTERNAL_JARGON_PATTERNS = [
    (
        re.compile(r'\b(?:draft_by_ai|owned_by_human|unverified_claim|open_question|fact_refs|what_we_cut|speaker_cue|audience_question|epistemic)\b'),
        '内部管理の英語キー・ステータス名がスライド面に直書きされています（初見の日本人に伝わる日本語へ翻訳してください）',
    ),
    (
        re.compile(r'\b(?:Atomic\s*(?:Slide|スライド|[A-Z]-\d+)|Synthesis\s*(?:Slide|スライド|[A-Z]-\d+)|Beat\s*(?:[B\d]|骨格))\b', re.I),
        '内部設計の英語ラベル（Atomic/Synthesis/Beat）がスライド面に残っています（事実スライド・集約スライド・説明のまとまり等の日本語へ翻訳してください）',
    ),
]

# L1-02: Unnatural count-quantifier AI headings in short titles/box headers (WARN)
COUNT_HEADING_SLOP_RE = re.compile(
    r'(?:\d+|[０-９]+|[二三四五六七八九])\s*(?:本柱|段階の|つの|シナリオ|観点|条件)'
    r'|の\s*(?:\d+|[０-９]+)\s*(?:軸|施策|要素)'
    r'|(?:主要|重点|優先|重要|確認|検証|改善|再建|成長).{0,6}(?:\d+|[０-９]+)\s*(?:点|項目|施策|軸)'
)

# L1-02: Cover / divider AI-slop metadata (WARN)
COVER_PAGE_COUNT_RE = re.compile(
    r'本編\s*\d+\s*(?:頁|ページ|枚)|(?:補足資料|Appendix)\s*[:：]?\s*(?:全\s*)?\d+\s*(?:頁|ページ|枚)(?!\s*(?:で|に|の|より|から|を|へ|参照|を参照))',
    re.I,
)
COVER_PIPE_EYEBROW_RE = re.compile(r'[^|｜\n]{2,30}\s*[|｜]\s*[^|｜\n]{2,30}\s*[|｜]\s*[^|｜\n]{2,30}')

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


# L1-12: Flag candidates for review, never infer who did what.
DEFAULT_ACTOR = (
    r'当社|同社|自社|対象会社|発行会社|第三者委(?:員会)?|特別調査委(?:員会)?|監査等委員会|監査役会?|委員会|'
    r'顧客(?:企業)?|銀行|株主|監査人|経営陣|取締役会|投資家|買い手|売り手|売主|買主|取引先|社長|会長|法人|'
    r'システム|基盤|モジュール|サービス|チーム|読者|著者|開発者|利用者|運用者|部門|組織|政府|当局|'
    r'株式会社[一-龥ァ-ヶーA-Za-z0-9]{1,24}|[一-龥ァ-ヶーA-Za-zＡ-Ｚ]+社|[ァ-ヶー]{3,}|[A-Z]{2,}[0-9]*'
)
ACTION_RE = re.compile(
    r'(?:取引|出資|投資|取得|買収|売却|譲渡|設立|上場(?!している)|契約|合意|判断|承認|決議|決定|実行|'
    r'融資|送金|調達|請求|保証|借入れ?|返済|回収|相殺(?:決済)?|支払|流出|離反|撤退|転売|計上)'
    r'(?:し(?!にく)|する|すべき|せず|され|でき|を行|を実行|を決議)|'
    r'借り(?:た|る|て|ま|入)|支払(?:っ|う|い)|貸し付け|買い取|買い付け|見極め|離れ(?:る|た|て|ま)|'
    r'(?:請求|流出)(?:が起き|が発生|は.{0,15}億円)|保証(?:ゼロ|なし)とする'
)
# An abbreviated label still describes an action if it gives an object, amount or counterparty.
ACTION_LABEL_RE = re.compile(
    r'(?:を|から|へ(?!の)|に(?=請求|出資|送金)|と(?=相殺)|円|[%％](?!の))[^、。（）()]{0,16}?'
    r'(?P<label>取得|買収|売却|譲渡|借入|相殺(?:決済)?|'
    r'請求|決議|支払|前払|(?<!年)回収|転売|出資|返済|送金|保証|実行|計上)(?=$|[（(、])'
)
SOURCE_RE = re.compile(r'^(?:[※*＊]\s*\d*\s*)?(?:出典|出所|資料出所|参考文献|ソース|原資料抜粋|sources?)\s*[:：\s]', re.I)
BULLET_RE = re.compile(r'^(?:[・•●■◆▶✓①-⑳]|[-*]\s|[0-9０-９]+[.．)）](?!\d))')
TRANSFER_RE = re.compile(r'送金|譲渡|貸し付け|融資|相殺|借入|借り')
ARROW_RE = re.compile(r'(?:→|⇒|➜|->|=>)')


def actor_pattern(actors: list[str] | None) -> re.Pattern[str]:
    names = '|'.join(re.escape(a.strip()) for a in actors or [] if a.strip())
    # 「銀行から」「対象会社の株を」は相手や対象。「当社の取得」のような動作主の「の」は認める。
    return re.compile(
        rf'(?:{names or DEFAULT_ACTOR})(?:日本法人|銀行|社長|副社長|氏|様)?'
        r'(?:（[^）\n]{1,24}）|\([^)\n]{1,24}\))?\s*'
        r'(?:(?P<subject>は|が|の(?=取得|買収|出資|判断|決定|請求|保証|借入|返済|流出|離反|売却|相殺))'
        r'|(?P<other>から|に|へ|と|の|を))'
    )


def action_text(frame) -> str:
    # PowerPoint stores list markers separately from paragraph text.
    return '\n'.join(
        ('•' if p.level or p._p.xpath('./a:pPr/a:buChar|./a:pPr/a:buAutoNum|./a:pPr/a:buBlip') else '') + p.text
        for p in frame.paragraphs
    ).strip()


def missing_counterparty(sentence: str, position: int, others: list[re.Match]) -> bool:
    verb = TRANSFER_RE.match(sentence, position)
    if not verb:
        return False
    before = sentence[:position]
    if verb[0] in ('借り', '借入'):
        if verb[0] == '借り' and re.search(r'(?:土地|建物|設備|事務所|車両)を$', before):
            return False
        return not re.search(r'から|借入先|より', before)
    if verb[0] == '相殺':
        return not (any(m['other'] in ('に', 'へ', 'と') for m in others)
                    or re.search(r'対[^、。]{1,12}売掛金|に対する|への', before))
    return not (any(m['other'] in ('に', 'へ') for m in others)
                or re.search(r'(?:社|銀行|氏|先|法人|売主|買主|様)(?:に|へ)', before))


def action_warnings(text: str, actor: re.Pattern[str], location: str, slide: int) -> list[Issue]:
    if re.match(r'^(?:用語の意味|用語解説|用語集)(?:\s|[:：])', text):
        return []
    warnings = []
    # A paragraph break separates items. A lead may put each sentence on its own line.
    text = re.sub(r'(?<=[をへのとに、はが])\n|(?<=から)\n', '', text)
    if location == 'リード文・見出し':
        text = re.sub(r'(?<=。)\n(?!\n)', '', text)
    carry = False
    had_counterparty = False
    prefix, repeats = '', 0
    for raw in re.findall(r'[^。！？!?\n]+|\n+', text.replace('\v', '')):
        sentence = raw.strip()
        inherited, carry = carry, False
        previous_party, had_counterparty = had_counterparty, False
        if (not sentence or SOURCE_RE.match(sentence)
                or re.match(r'^.{1,20}(?:とは[、,]?|[:：]).*(?:こと|もの|制度|倍率|契約条項|を指す|をいう)$', sentence)):
            prefix, repeats = '', 0
            continue
        isolated = location.startswith('表') or BULLET_RE.match(sentence) or ARROW_RE.search(sentence)
        parties = [m for m in actor.finditer(sentence)
                   if not (m['other'] == 'を' and re.fullmatch(r'[A-Z]{2,}|[ァ-ヶー]{3,}', m[0][:-1]))]
        subjects = [m for m in parties if m['subject']]
        subject = subjects[0] if subjects else None
        start = subject[0] if subject and subject.start() == 0 and subject['subject'] == 'は' and not isolated else ''
        repeats = repeats + 1 if start and start == prefix else 1
        prefix = start
        if repeats == 3:
            warnings.append(Issue('WARN', 'L1-12', slide,
                                  f'{location}で「{prefix}」が3文続きます。主語が明らかなら繰り返しを省けます'))
        # Never carry an inferred actor across another sentence, an item boundary or a change of roles.
        carry = bool(not isolated and len(subjects) == 1 and subject['subject'] in ('は', 'が')
                     and (len(parties) == 1 or (len(parties) == 2 and parties[1]['other'] == 'から')))
        had_counterparty = len(parties) > 1
        action = ACTION_RE.search(sentence) or ACTION_LABEL_RE.search(sentence)
        if not action:
            continue
        position = action.start(action.lastgroup or 0)
        others = [m for m in parties if m['other'] and m.start() < position]
        continuation = (inherited and not isolated and not subjects and len(others) <= 1
                        and not (previous_party and others)
                        and not re.search(r'一方|代わって|代わりに|に対し[、て]|され[たる]|が、', sentence)
                        and (not others or others[0]['other'] in ('に', 'へ', 'から')))
        arrows = ARROW_RE.split(sentence)
        if (len(arrows) == 2 and not any(m['subject'] for m in actor.finditer(arrows[1]))
                and (ACTION_RE.search(arrows[1]) or ACTION_LABEL_RE.search(arrows[1]))):
            reason = '矢印の向きと動作主を確認し、送り手・渡すもの・受け手を明記してください'
        elif re.search(r'(?<!の)顧客(?:と銀行)?が(?:離れ|離反)', sentence):
            reason = '誰の顧客か、誰が判断・行動するかを確認してください'
        elif (re.search(r'[%％][^、。]{0,10}取得', sentence)
              and not re.search(r'株式(?!公開買付)|株の|持分|議決権|保有分|株を|株[0-9０-９]', sentence)):
            reason = '誰が誰から何の持分を取得するかを確認してください'
        elif ('相殺' in sentence and '売掛金' in sentence
              and not re.search(r'対[^、。]{1,12}売掛金|に対する売掛金|への売掛金', sentence)):
            reason = '誰が誰への売掛金をどの債務と相殺したかを確認してください'
        elif missing_counterparty(sentence, position, others):
            reason = '取引の相手を確認し、借入先・送金先・相殺の相手などを明記してください'
        elif not continuation and (not subject or subject.start() >= position):
            reason = '動作主を検出できません。誰が・誰に・何をするかを確認してください'
            if location == '本文・図' and action.lastgroup == 'label':
                reason = '動作主を検出できません。図では矢印の向きと送り手・受け手を確認してください'
        else:
            continue
        carry = False
        warnings.append(Issue('WARN', 'L1-12', slide, f'{location}「{sentence}」{reason}'))
    return warnings


# L1-13: Collect definitions in reading order, independently of the XML drawing order.
@dataclass
class ReadingBlock:
    slide: int
    top: int
    left: int
    text: str
    heading: bool


SYMBOL = r'[①-⑳]|(?<![A-Za-zＡ-Ｚ])(?:[XYZＸＹＺ][A-ZＡ-Ｚ]?|[ABＡＢ])社(?!員|長|内)|(?<![A-Z0-9-])[AFS]-\d{2,}(?!\d)'
SYMBOL_RE = re.compile(SYMBOL)
ABBR = r'(?<![A-Za-z0-9-])(?:[A-Z]{2,6}-[A-Z]{2,4}|[A-Z][A-Z0-9]{1,11})(?![A-Za-z0-9-])'
ACRONYM_RE = re.compile(r'(?<![A-Za-z0-9-])(?:[A-Z]{2,6}-[A-Z]{2,4}|[A-Z]{2,6})(?![A-Za-z0-9-])')
COMMON_ACRONYMS = frozenset({
    'PDF', 'URL', 'HTML', 'HTTP', 'HTTPS', 'PPTX', 'YAML', 'JSON', 'CSV', 'PNG', 'SVG',
    'API', 'SQL', 'CSS', 'XML', 'UTF', 'SHA', 'ID', 'NO', 'OK', 'NG', 'VS', 'FY', 'CY',
    'Q1', 'Q2', 'Q3', 'Q4', 'H1', 'H2', 'IT', 'AI', 'DX', 'IR', 'PR', 'HR', 'EC', 'IP',
    'OS', 'UI', 'UX', 'PC', 'TV', 'SMS', 'PL', 'CF', 'KPI', 'B2B', 'B2C', 'CEO', 'CFO',
    'COO', 'CTO', 'IPO', 'ROE', 'ROA', 'PER', 'PBR', 'EPS', 'ARR', 'MRR', 'NRR', 'GRR',
    'CAC', 'LTV', 'SLA', 'RTO', 'RPO', 'SDK', 'CLI', 'CPU', 'RAM', 'SSD', 'DNS', 'TLS',
    'SSL', 'SSH', 'MVP', 'FAQ', 'ABC', 'XYZ', 'JP', 'US', 'UK', 'EU', 'TOB',
    'ISO', 'POS', 'QA', 'DD', 'IM', 'ODM', 'OEM', 'EMS', 'MPEG', 'ESG', 'BPO', 'ERP', 'CRM',
    'MES', 'CAD', 'CAM', 'BOM', 'EOL', 'ROI', 'EBIT', 'EBITDA', 'CAGR', 'WACC', 'DCF',
    'LBO', 'NDA', 'LOI', 'MOU', 'OKR', 'TCO', 'YOY', 'QOQ', 'MOM',
})
TERM = rf'{SYMBOL}|{ABBR}|[一-龥々ァ-ヶー]{{2,24}}'
TERM_RE = re.compile(rf'(?:{TERM})(?=とは(?!異な|いえ|限ら)|は[^。\n、]{{1,60}}を(?:指す|いう|意味する))')
ALIAS_RE = re.compile(rf'[一-龥々ァ-ヶーぁ-んA-Za-z]{{2,}}[（(](?:以下[、, ]*)?[「"]?({SYMBOL}|{ABBR})[」"]?[）)]')
MULTI_ALIAS_RE = re.compile(r'[一-龥々ァ-ヶーぁ-んA-Za-z]{2,}[（(](?:以下[、, ]*)?[「"]?([A-Z0-9][A-Z0-9\s/-]{1,32})[」"]?[）)]')
QUOTED_BRAND_RE = re.compile(r'「([^「」\n]{2,36})」')
KATA_BRAND_RE = re.compile(r'[ァ-ヶー]{2,}([A-Z]{2,6})(?![A-Za-z0-9-])')
UPPER_KATA_BRAND_RE = re.compile(r'(?<![A-Za-z0-9-])([A-Z]{2,6})[ァ-ヶー]{2,}')
CORP_PREFIX_RE = re.compile(r'株式会社\s*([A-Z][A-Z0-9\s&-]{1,24})')
CORP_SHA_RE = re.compile(r'(?<![A-Za-z0-9-])([A-Z]{2,8}(?:\s+[A-Z]{2,8})*)社')
JP_MIXED_CORP_RE = re.compile(
    r'[一-龥々ァ-ヶー]{2,}([A-Z]{2,6})(?=銀行|信託|証券|商事|電機|重工|工業|製作所|製薬|ホールディングス|グループ|社|向け|協業|案件|基板)'
)
MULTI_WORD_BRAND_RE = re.compile(r'(?<![A-Za-z0-9-])([A-Z]{2,8}(?:\s+[A-Z]{2,8}){2,})(?![A-Za-z0-9-])')
NOUN_QUALIFIED_BRAND_RE = re.compile(
    r'(?<![A-Za-z0-9-])([A-Z]{2,6})(?=案件|事業|サービス|製品|アプリ|ツール|ブランド|システム|基盤|協業|提携|クラウド|モデル|店舗|認証|規格|向け|端末|基板|工場)'
)
LABEL_RE = re.compile(rf'(?:{SYMBOL}|{ABBR})(?:[・、/と](?:{SYMBOL}|{ABBR}))*(?=[:：＝=]|は)')
ROLE = r'仕入先|販売先|取引先|売掛先|発注先|転売先|売主|買主|貸主|借主|買い手|売り手|供給元|代理店|対象会社'
PAGE_RE = re.compile(
    r'(?<![A-Za-z])(?:p[.．]|スライド|slide)\s*(\d+)(?!\d|枚)|'
    r'(?:第\s*)?(\d+)\s*(?:頁|ページ)(?=目?の|参照|を参照|で|に)', re.I)
SOURCE_PAGE_PREFIX_RE = re.compile(
    r'(?:PDF|IM|DD|報告書|有報|有価証券報告書|補足資料|決算短信|決算書|財務諸表|試算表|年報|開示|適時開示|別紙|原資料|資料|抜粋|契約書|計画書|中計|説明会|第\d+版|第\d+期|\d{2,4}/\d{1,2}期|\d{4}年\d{1,2}月期|FY\d{2,4})(?:\s*(?:\d{2,4}/\d{1,2}期|第\d+期|FY\d{2,4}))?[・／/\s（(]*$',
    re.I,
)
EXCERPT_LOCATOR_RE = re.compile(
    r'^p[.．]\s*\d+(?:\s*[〜～–、,/-]\s*\d+)?\s*[（(][^）)\n]{1,40}[）)]$',
    re.I,
)
PAGE_LIST_RE = re.compile(r'p[.．]\s*\d+(?:\s*[〜～–、,/-]\s*\d+)+', re.I)
NAMED_REF_RE = re.compile(r'「([^「」\n]{2,40})」(?:を|のページを)?参照')


def proper_noun_tokens(text: str) -> Iterator[str]:
    """Yield uppercase brand/company/qualified proper-noun tokens exempt from undefined-acronym warnings."""
    for m in MULTI_ALIAS_RE.finditer(text):
        for tok in ACRONYM_RE.finditer(m.group(1)):
            yield tok[0]
    for m in QUOTED_BRAND_RE.finditer(text):
        inner = m.group(1)
        if re.search(r'[一-龥々ァ-ヶーぁ-ん\s]', inner):
            for tok in ACRONYM_RE.finditer(inner):
                yield tok[0]
    for m in KATA_BRAND_RE.finditer(text):
        yield m.group(1)
    for m in UPPER_KATA_BRAND_RE.finditer(text):
        yield m.group(1)
    for m in CORP_PREFIX_RE.finditer(text):
        for tok in ACRONYM_RE.finditer(m.group(1)):
            yield tok[0]
    for m in CORP_SHA_RE.finditer(text):
        if SYMBOL_RE.fullmatch(m.group(0)):
            continue
        for tok in ACRONYM_RE.finditer(m.group(1)):
            yield tok[0]
    for m in JP_MIXED_CORP_RE.finditer(text):
        yield m.group(1)
    for m in MULTI_WORD_BRAND_RE.finditer(text):
        for tok in ACRONYM_RE.finditer(m.group(1)):
            yield tok[0]
    for m in NOUN_QUALIFIED_BRAND_RE.finditer(text):
        yield m.group(1)


def definitions(text: str) -> Iterator[tuple[str, int]]:
    """Yield (name, offset) only for true glossary introductions, never for a bare mention."""
    for m in TERM_RE.finditer(text):
        yield m[0], m.start()
    for m in ALIAS_RE.finditer(text):
        yield m[1], m.start(1)
    for m in LABEL_RE.finditer(text):
        # Skip trailing token of a multi-word uppercase brand name (e.g. 「UZ APPSは…」).
        if m.start() >= 2 and re.search(r'[A-Z]{2,}\s+$', text[:m.start()]):
            continue
        # Distinguish a glossary entry from an ordinary topic like 「X社は購入した」.
        tail = text[m.end():]
        if tail.startswith('は') and not re.match(
                rf'は(?:[^。、\n]{{0,28}}(?:{ROLE}|取引番号|売買番号|取引の番号)(?=です|で|だ|[。、\n]|$)|'
                r'[^。、\n]{1,24}(?:売掛金|購入債務|買掛金|貸付金|会社)(?=です|である|だ|[。、\n]|$)|'
                r'[^。、\n]{1,60}を(?:指す|いう)|[一-龥ァ-ヶーA-Z]{2,12}の[一-龥ァ-ヶーA-Z]{2,16}(?=[、。\n]|$)|'
                r'[ァ-ヶーA-Z]{3,24}(?=[、。\n]|$))', tail):
            continue
        for label in re.finditer(rf'{SYMBOL}|{ABBR}', m[0]):
            yield label[0], m.start() + label.start()
    for m in re.finditer(rf'{SYMBOL}|{ABBR}', text):
        before, after = text[:m.start()], text[m.end():]
        if m.start() >= 2 and re.search(r'[A-Z]{2,}\s+$', before):
            continue
        if (re.match(r'[（(][一-龥ァ-ヶーぁ-ん]{2,24}[）)]', after)
                or ('①' <= m[0] <= '⑳' and is_item_number(text, m.start())
                    and re.match(r'\s+[^。、\n]{1,30}(?:売掛金|債務|取引|購入|代金)', after))
                or re.search(rf'(?:{ROLE})(?:である|の)?$', before)
                or re.match(r'と(?:呼ぶ|表記する|記す|する)', after)):
            yield m[0], m.start()


def is_item_number(text: str, offset: int) -> bool:
    # 「① 会社概要」「①調査、②交渉」「論点①②③のうち」は見出し・連番。「④を回収」「売掛金④」は参照。
    before = text[:offset].rstrip(' \t　')
    after = text[offset + 1:].lstrip()
    if before.endswith('第') and after.startswith('章'):
        return True
    if (after and '①' <= after[0] <= '⑳') or (before and '①' <= before[-1] <= '⑳'):
        return True
    if not after or re.match(r'は(?!じめに)|[がをのとにへも・〜～①-⑳）)]|から|だけ', after):
        return False
    if not before or before[-1] in '。\n、,：:／/｜|（(はがをに':
        return True
    return bool(re.search('[①-⑳]', before)) and not re.search(
        r'(?:売掛金|購入債務|買掛金|貸付金|債務|取引|債権)$', before
    )


def reference_warnings(
    blocks: list[ReadingBlock],
    slide_count: int,
    *,
    check_undefined_acronyms: bool = False,
    cover_slide: bool = False,
) -> list[Issue]:
    blocks.sort(key=lambda b: (b.slide, b.top, b.left))
    first: dict[str, tuple[int, int]] = {}
    proper_known: set[str] = set()
    headings: dict[str, int] = {}
    for index, block in enumerate(blocks):
        if block.heading:
            headings.setdefault(block.text, block.slide)
        for name, offset in definitions(block.text):
            first[name] = min(first.get(name, (index, offset)), (index, offset))
        proper_known.update(proper_noun_tokens(block.text))
        if cover_slide and block.slide == 1:
            for m in ACRONYM_RE.finditer(block.text):
                tok = m[0]
                if len(tok) >= 3 and not SYMBOL_RE.fullmatch(tok):
                    proper_known.add(tok)

    # Ordinary terms require evidence of a later definition. Symbols are checked even without one.
    names = sorted((n for n in first if not SYMBOL_RE.fullmatch(n)), key=len, reverse=True)
    terms = '|'.join(re.escape(n) if JP_CHAR_RE.search(n) else rf'(?<![A-Za-z0-9-]){re.escape(n)}(?![A-Za-z0-9-])'
                     for n in names)
    uses = re.compile(SYMBOL + ('|' + terms if terms else ''))
    warnings = []
    seen = set()
    for index, block in enumerate(blocks):
        text, page = block.text, block.slide
        # A standalone range in a contents table or excerpt locator caption is not a forward slide ref.
        if PAGE_LIST_RE.fullmatch(text) or EXCERPT_LOCATOR_RE.fullmatch(text):
            continue
        targets = [
            int(m[1] or m[2])
            for m in PAGE_RE.finditer(text)
            if not SOURCE_PAGE_PREFIX_RE.search(text[:m.start()])
        ]
        targets.extend(headings.get(m[1], 0) for m in NAMED_REF_RE.finditer(text))
        for target in targets:
            if page < target <= slide_count and (page, target) not in seen:
                seen.add((page, target))
                warnings.append(Issue('WARN', 'L1-13', page, f'後のp.{target}を参照しています。必要な前提を先に示してください'))
        if not block.heading:
            continue
        for m in uses.finditer(text):
            name = m[0]
            if (page, name) in seen or ('①' <= name <= '⑳' and is_item_number(text, m.start())):
                continue
            where = first.get(name)
            if where is None:
                reason = '初出までに定義が見つかりません'
            elif where <= (index, m.start()):
                continue
            else:
                definition = blocks[where[0]]
                if definition.slide > page:
                    reason = f'初めての定義が後のp.{definition.slide}にあります'
                elif definition.top > block.top:
                    reason = '初めての定義が同じページの下部・脚注にあります'
                else:
                    reason = '同じページの後の箇所で初めて定義しています'
            seen.add((page, name))
            warnings.append(Issue('WARN', 'L1-13', page, f'見出し・リード文に「{name}」が登場します。{reason}。初出で説明してください'))
        if check_undefined_acronyms:
            for m in ACRONYM_RE.finditer(text):
                name = m[0]
                if text[m.end():].startswith(('…', '...')):
                    continue
                if (
                    name in COMMON_ACRONYMS
                    or name in first
                    or name in proper_known
                    or SYMBOL_RE.fullmatch(name)
                    or (page, name) in seen
                ):
                    continue
                seen.add((page, name))
                warnings.append(
                    Issue(
                        'WARN',
                        'L1-13',
                        page,
                        f'見出し・リード文に「{name}」が登場します。初出までに定義が見つかりません。初出で説明してください',
                    )
                )
    return warnings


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


def approved_copy_issues(prs, rows: list[dict]) -> list[Issue]:
    """Compare only explicitly named text boxes on the mapped output pages."""
    if not isinstance(rows, list) or not rows:
        raise ValueError('確定稿には1件以上のページを指定してください')

    def normalize(value: str) -> str:
        return re.sub(r'\s+', '', value)

    def text_boxes(shapes):
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from text_boxes(shape.shapes)
            elif shape.has_text_frame:
                yield shape

    seen = set()
    issues = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'page', 'title', 'lead'}:
            raise ValueError('確定稿の各行にはpage, title, leadを指定してください')
        page = row['page']
        if type(page) is not int or page < 1 or page in seen:
            raise ValueError('pageには重複しない正の整数を指定してください')
        seen.add(page)
        for field in ('title', 'lead'):
            if not isinstance(row[field], str) or not normalize(row[field]):
                raise ValueError(f'p.{page}の{field}には空でない文字列を指定してください')
        if page > len(prs.slides):
            issues.append(Issue('FAIL', 'L1-14', page, '確定稿に対応するページがありません'))
            continue
        boxes = list(text_boxes(prs.slides[page - 1].shapes))
        for field in ('title', 'lead'):
            name = 'approved-' + field
            matches = [box for box in boxes if box.name == name]
            if len(matches) != 1:
                issues.append(Issue('FAIL', 'L1-14', page, f'{name}が{len(matches)}個あり、照合できません'))
            elif normalize(matches[0].text) != normalize(row[field]):
                issues.append(Issue('FAIL', 'L1-14', page, f'{name}が確定稿と一致しません'))
    return issues


def lint_pptx(
    path: str,
    *,
    audience: str = 'internal',
    external_names: list[str] | None = None,
    actors: list[str] | None = None,
    max_chars: int = 750,
    max_bullet_chars: int = 160,
    max_accent_colors: int = 5,
    deck_type: str = "general",
) -> list[Issue]:
    prs = Presentation(path)
    slide_w = int(prs.slide_width)
    slide_h = int(prs.slide_height)
    tol = int(Inches(0.08))  # ~5.7pt tolerance for edge clipping
    jitter_min = int(Inches(0.02))
    jitter_max = int(Inches(0.09))

    issues: list[Issue] = []
    ext_names = [n.strip() for n in (external_names or []) if n.strip()]
    actor = actor_pattern(actors)
    deck_left_bar_slides: list[int] = []
    reading_blocks: list[ReadingBlock] = []

    # Run XML-sensitive table & layout craftsmanship audits BEFORE python-pptx property accessors mutate lazy rPr/spPr nodes
    craft_issues = check_table_craftsmanship(prs) + check_layout_craftsmanship(prs)
    for s_idx, slide in enumerate(prs.slides, start=1):
        # Ignore navigation numbers only on a tree with real internal jumps.
        is_tree = deck_type == 'understanding' and any(
            sh.name == 'toc-jump' and sh._element.xpath('.//a:hlinkClick[@action="ppaction://hlinksldjump"]')
            for sh in slide.shapes
        )
        slide_texts: list[str] = []
        accent_colors: set[str] = set()
        text_boxes: list[tuple[int, int, int, int, str]] = []
        left_edges: list[int] = []
        kpi_callouts: list[str] = []
        thin_vbars: list[tuple[int, int, int, int]] = []
        floating_hbars: list[tuple[int, int, int, int]] = []
        card_rects: list[tuple[int, int, int, int]] = []

        # Standard PowerPoint section layouts and custom chapter dividers.
        check_actions = s_idx > 1 and not re.search(
            r'section header|divider|title slide|中表紙|中扉|セクション見出し|タイトル スライド',
            slide.slide_layout.name, re.I,
        )
        if check_actions and len(slide.shapes) <= 5:
            check_actions = not any(
                re.match(r'^(?:第[0-9０-９一二三四五六七八九十]+章|Chapter\s+\d+)', shape_text(sh), re.I)
                for sh in slide.shapes
            )
        title = slide.shapes.title
        lead_warnings: list[Issue] = []
        body_warnings: list[Issue] = []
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

            # Track thin colored bars & card containers for L1-10 (CSS border-left & floating mini-bar slop)
            if left is not None and top is not None and width is not None and height is not None:
                fill_hex = None
                try:
                    fl = sh.fill
                    if fl and fl.type is not None and fl.fore_color and fl.fore_color.rgb is not None:
                        fill_hex = str(fl.fore_color.rgb)
                except Exception:
                    pass
                if (
                    not txt
                    and fill_hex is not None
                    and not is_neutral_hex(fill_hex)
                    and Inches(0.30) <= width <= Inches(1.60)
                    and Inches(0.015) <= height <= Inches(0.09)
                    and top < slide_h * 0.55
                ):
                    floating_hbars.append((left, top, width, height))
                elif (
                    s_idx > 1
                    and top >= slide_h * 0.11
                    and not txt
                    and fill_hex is not None
                    and not is_neutral_hex(fill_hex)
                    and Inches(0.025) <= width <= Inches(0.14)
                    and height >= Inches(0.45)
                ):
                    thin_vbars.append((left, top, width, height))
                elif (
                    s_idx > 1
                    and top >= slide_h * 0.11
                    and width >= Inches(1.1)
                    and height >= Inches(0.45)
                    and width < slide_w * 0.92
                    and height < slide_h * 0.80
                    and fill_hex is not None
                ):
                    card_rects.append((left, top, width, height))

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
                if JP_CHAR_RE.search(txt):
                    for pat, msg in INTERNAL_JARGON_PATTERNS:
                        m = pat.search(txt)
                        if m:
                            issues.append(Issue('WARN', 'L1-02', s_idx, f'{msg}: 「{m.group(0)}」'))
                # L1-02: Cover/divider page-count metadata & 3-segment pipe eyebrow
                if s_idx == 1 or not check_actions:
                    m_pc = COVER_PAGE_COUNT_RE.search(txt)
                    if m_pc:
                        issues.append(Issue(
                            'WARN', 'L1-02', s_idx,
                            f'表紙・中扉にページ数メタデータがあります（人間は表紙に頁数を書かないため削除を検討）: 「{m_pc.group(0)}」',
                        ))
                if s_idx == 1:
                    m_pe = COVER_PIPE_EYEBROW_RE.search(txt)
                    if m_pe:
                        issues.append(Issue(
                            'WARN', 'L1-02', s_idx,
                            f'表紙に3要素以上のパイプ区切りメタ帯（A | B | C）があります（AI定型キッカーの削除を検討）: 「{m_pe.group(0)[:40]}」',
                        ))

                is_lead = (
                    s_idx > 1
                    and left is not None
                    and top is not None
                    and width is not None
                    and slide_h * 0.05 <= top <= slide_h * 0.22
                    and width >= slide_w * 0.55
                )
                nav = is_tree and (
                    sh.name == 'toc-jump'
                    or ' → ' in txt
                    or txt.endswith('分類と現在地')
                    or re.match(r'^案内 \d+/\d+|^事実 [0-9]+  (?:未検証|要確認|疑問)|^収録範囲|^p\.\d+', txt)
                )
                if not nav and not SOURCE_RE.match(txt):
                    heading = sh == title or (top is not None and top <= slide_h * 0.22)
                    reading_blocks.append(ReadingBlock(s_idx, top if top is not None else slide_h, left or 0, txt, heading or (deck_type != 'general' and not is_tree)))
                if check_actions:
                    if is_lead:
                        lead_warnings.extend(action_warnings(action_text(sh.text_frame), actor, 'リード文・見出し', s_idx))
                    else:
                        body_warnings.extend(action_warnings(action_text(sh.text_frame), actor, '本文・図', s_idx))

                # L1-11: Unnatural mid-sentence explicit line break in top lead message
                if is_lead:
                    lead_lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
                    if (
                        len(lead_lines) >= 2
                        and not lead_lines[0].startswith(('・', '•', '■', '1.', '①'))
                        and (
                            lead_lines[0].endswith('、')
                            or (not lead_lines[0].endswith(('。', '！', '？', '）', ')', '】')) and '。' in lead_lines[1])
                        )
                    ):
                        issues.append(Issue(
                            'WARN', 'L1-11', s_idx,
                            f'リード文の1文途中（読点等）に不自然な明示改行があります（原則は句点「。」で改行）: 「{lead_lines[0][-22:]} / {lead_lines[1][:18]}」',
                        ))

                # Per-paragraph checks
                for p in sh.text_frame.paragraphs:
                    ptxt = p.text.strip()
                    if not ptxt:
                        continue
                    # L1-02: Unnatural count-quantifier AI headings (short titles/headers only)
                    if len(ptxt) <= 34 and not ptxt.endswith('。'):
                        cm = COUNT_HEADING_SLOP_RE.search(ptxt)
                        if cm and not re.search(r'3本柱|３本柱|三本柱', cm.group(0)):
                            issues.append(Issue(
                                'WARN', 'L1-02', s_idx,
                                f'見出しに不自然な個数表記があります（自然な日本語見出しへ）: 「{ptxt}」',
                            ))
                    # L1-01: overly long single bullet/paragraph (exempt auto-generated tree TOC chrome)
                    if not is_tree and len(ptxt) > max_bullet_chars:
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
                        # Value labels follow the data point. Right/center aligned
                        # labels do not share a left margin with body text.
                        if deck_type == 'general' or (
                            sh.text_frame.paragraphs[0].alignment in (None, PP_ALIGN.LEFT)
                            and not re.fullmatch(r'[+−△▲–—.,%0-9-]+', txt)
                        ):
                            left_edges.append(left)

            # Table checks (L1-04, L1-02, L1-09)
            if getattr(sh, 'has_table', False):
                tbl = sh.table
                uncentered_cells = 0
                nonempty_cells = 0
                tiny_font_cells = 0
                min_tbl_pt: float | None = None
                for r_i, row in enumerate(tbl.rows):
                    cells = [c.text.strip() for c in row.cells]
                    for c_i, cell in enumerate(row.cells):
                        ct = cell.text.strip()
                        if not ct:
                            continue
                        if not SOURCE_RE.match(ct):
                            reading_blocks.append(ReadingBlock(s_idx, top if top is not None else slide_h, left or 0, ct, False))
                        if check_actions:
                            location = f'表{r_i + 1}行{c_i + 1}列'
                            body_warnings.extend(action_warnings(action_text(cell.text_frame), actor, location, s_idx))
                        nonempty_cells += 1
                        if cell.vertical_anchor != MSO_ANCHOR.MIDDLE:
                            uncentered_cells += 1
                        for cp in cell.text_frame.paragraphs:
                            for cr in cp.runs:
                                if (cr.text or '').strip() and cr.font and cr.font.size:
                                    pt_v = cr.font.size.pt
                                    if min_tbl_pt is None or pt_v < min_tbl_pt:
                                        min_tbl_pt = pt_v
                                    if pt_v < 9.0:
                                        tiny_font_cells += 1
                                        break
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
                # L1-09: Table cell vertical centering & tiny font checks (aggregated per table)
                if nonempty_cells >= 2 and uncentered_cells >= max(2, nonempty_cells // 2):
                    issues.append(Issue(
                        'WARN', 'L1-09', s_idx,
                        f'表セルの垂直中央揃え（cell.vertical_anchor=MIDDLE）が未設定です（{uncentered_cells}/{nonempty_cells}セル）。text_frameではなくcell.vertical_anchorを設定してください',
                    ))
                if tiny_font_cells > 0 and min_tbl_pt is not None:
                    issues.append(Issue(
                        'WARN', 'L1-09', s_idx,
                        f'表内に極小フォント（最小 {min_tbl_pt:.1f}pt < 9.0pt、{tiny_font_cells}箇所）があります。視認性確保のため 9.5〜10pt 以上を推奨',
                    ))
                if left is not None and top is not None and width is not None and height is not None:
                    if left < -tol or top < -tol or (left + width) > (slide_w + tol) or (top + height) > (slide_h + tol):
                        issues.append(Issue('FAIL', 'L1-05', s_idx, '表がスライド領域外にはみ出しています'))

        issues.extend(lead_warnings)
        issues.extend(body_warnings)

        # L1-01: Total slide character density (exempt auto-generated 3-column tree TOC slides)
        total_chars = sum(len(re.sub(r'\s+', '', t)) for t in slide_texts)
        if not is_tree and total_chars > max_chars:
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

        # L1-10: CSS border-left / Notion-style thick vertical accent bars attached to cards
        left_bar_hits = 0
        for bx, by, bw, bh in thin_vbars:
            for cx, cy, cw, ch in card_rects:
                if (
                    abs(bx - cx) <= Inches(0.08)
                    and abs(by - cy) <= Inches(0.10)
                    and bh >= ch * 0.70
                ):
                    left_bar_hits += 1
                    break
        if left_bar_hits >= 1:
            deck_left_bar_slides.append(s_idx)
        if left_bar_hits >= 2:
            issues.append(Issue(
                'WARN', 'L1-10', s_idx,
                f'左太アクセントバー（CSS border-left 風）のカードが {left_bar_hits} 個あります。AI 生成感が強いため水平線・表・白場整列への置換を検討',
            ))

        # L1-10: Floating short decorative horizontal accent bars (classic AI cover/divider slop)
        standalone_hbars = [
            hb for hb in floating_hbars
            if not any(abs(hb[0] - cx) <= Inches(0.08) and abs(hb[2] - cw) <= Inches(0.15) for cx, cy, cw, ch in card_rects)
        ]
        if standalone_hbars:
            issues.append(Issue(
                'WARN', 'L1-10', s_idx,
                f'見出し上等に浮遊する短い飾り横線（ミニアクセントバー）が {len(standalone_hbars)} 本あります。構造的意味がない AI 装飾のため削除を検討',
            ))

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

    has_cover_slide = (
        len(prs.slides) >= 2
        and deck_type in ('understanding', 'explanation')
        and any(
            '基準日' in shape_text(sh)
            for sh in prs.slides[0].shapes
        )
    )
    issues.extend(
        reference_warnings(
            reading_blocks,
            len(prs.slides),
            check_undefined_acronyms=(deck_type in ('understanding', 'explanation')),
            cover_slide=has_cover_slide,
        )
    )

    # L1-10 deck-wide check if left-accent bar pattern is repeated across 3+ slides
    if len(deck_left_bar_slides) >= 3 and not any(i.rule == 'L1-10' for i in issues):
        issues.append(Issue(
            'WARN', 'L1-10', 0,
            f'左太アクセントバー（CSS border-left 風）枠がデッキ全体で {len(deck_left_bar_slides)} スライドに反復使用されています（p.{", p.".join(str(x) for x in deck_left_bar_slides[:5])}）。水平線や構造化テーブルへの見直しを検討',
        ))

    issues.extend(craft_issues)
    return issues


PROSE_NUM_RE = re.compile(r'([-+−△▲]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(百万円|億円|万円|千円|%|％|万通|万件)')
_RANGE_SEP = r'(?:[〜～~−–—-]|から)'
_KNOWN_UNIT_PAT = (
    r'(?:百万円|億円|万円|千円|円|万通|万件|万回|万枚|億枚|万点|万人|万店舗|万店|万社|万局|'
    r'兆[一-龥ぁ-んァ-ヶー]{0,2}|億[一-龥ぁ-んァ-ヶー]{0,2}|万[一-龥ぁ-んァ-ヶー]{0,2}|'
    r'千[一-龥ぁ-んァ-ヶー]{1,2}|k[件人円社店回枚]|'
    r'人月|ポイント|トン|リットル|バレル|キロ|メートル|グラム|'
    r'(?:pt|hrs?|kg|mg|km|cm|mm|kL|mL|ml|kW|MW|GB|TB|MB|bps|ha|t|L|g|h|m)(?![A-Za-z])|%|％|'
    r'施設(?!基準)|店舗|店|局(?!面|所|長|内|間|員|側|外)|件|通|回|枚|点|時間|人|名|社|個(?!別|人|体|々|性)|部(?!分|門|署|屋|位|品|長|下|隊|材)|か所|箇所|ヶ所|ヵ所|分(?!の)|秒|倍|'
    r'日|週(?!間)|か月|ヶ月|ヵ月|年間|年(?!度|代|目)|割|本|台|棟|床|席|駅|校|院|品目|口座|契約|株|口|坪|㎡|平米|世帯|戸|室|区画|拠点|工場|事業所|営業所|支店|顧客|会員|ユーザー)'
)
_OPEN_SUFFIX_PAT = r'(?:[一-龥]{1,4}|[ァ-ヶー]{1,8}|[A-Za-z%％]{1,4})'
_ALWAYS_EXEMPT_SUFFIXES = {
    '条', '項', '号', '章', '節', '款', '編', '頁', 'ページ',
    '段階', 'ステップ', '層', '列', '版', '次', '目', '代目', '番目', '回目', '年目',
    '期', '年度', '年', '月', '世紀', '年代', '割負担', '割', '回算定', '時間登録', 'パーセンタイル',
}
_SMALL_STRUCT_SUFFIXES = {
    '大項目', '大分類', '大区分', '大枠', '大前提', '大', '窓口', '区分', '項目', '観点',
    '分類', '分野', '領域', '制度', '基準', '手順', '要素', '構成要素', '結節点',
    'パターン', 'レイヤー', 'テーマ', '施策', '対策', '課題', '方針', '柱',
    '要望', '論点', '系統', '種', '種類', 'つ', '対', '案', '対立', '誤解', '例', '枝',
    '名義', '通り', '箇所', '行', '県', '象限',
}
_SMALL_STRUCT_PREFIXES = (
    '大項目', '大分類', '大区分', '大枠', '大前提', '窓口', '区分', '項目', '観点',
    '分類', '分野', '領域', '制度', '基準', '手順', '要素', '構成要素', '結節点',
    'パターン', 'レイヤー', 'テーマ', '施策', '対策', '課題', '方針', '柱',
    '要望', '論点', '系統', '種類', '対立', '誤解', '名義',
)
_QUANT_CONTEXT_PREFIX_RE = re.compile(r'(?:全国|全|合計|計|約|延べ|累計|総)\s*$')
_KANJI_NUM_RE = re.compile(
    rf'(?<![一-龥])([一二三四五六七八九壱弐参〇零十拾百千万億]{{2,12}})\s*({_KNOWN_UNIT_PAT})'
)
_KANJI_IDIOM_WORDS = {
    '一方', '一切', '一般', '一定', '万一', '十分', '百歩', '千万', '十全', '百分',
    '十字', '十二分', '一朝', '百聞', '万全', '千差', '十中', '百出', '一瞬', '一度',
}
_FULLWIDTH_TRANS = str.maketrans(
    '０１２３４５６７８９，．ｔＬｋｍｇｈＫＭＢＡ-Ｚａ-ｚ'[:20],
    '0123456789,.tLkmghKM'[:20],
)


def _normalize_fw_digits_units(text: str) -> str:
    """Normalize full-width digits and ASCII letters so full-width tokens cannot bypass numeric extraction."""
    out = []
    for ch in text:
        o = ord(ch)
        if 0xFF10 <= o <= 0xFF19:  # ０-９
            out.append(chr(o - 0xFF10 + ord('0')))
        elif 0xFF21 <= o <= 0xFF3A:  # Ａ-Ｚ
            out.append(chr(o - 0xFF21 + ord('A')))
        elif 0xFF41 <= o <= 0xFF5A:  # ａ-ｚ
            out.append(chr(o - 0xFF41 + ord('a')))
        elif ch == '，':
            out.append(',')
        elif ch == '．':
            out.append('.')
        else:
            out.append(ch)
    return ''.join(out)


def _parse_kanji_num(s: str) -> int | None:
    """Parse Japanese kanji numeral compounds containing place-value kanji (十/百/千/万/億)."""
    if not any(k in s for k in '十拾百千万億'):
        return None
    digits = {
        '〇': 0, '零': 0, '一': 1, '壱': 1, '二': 2, '弐': 2, '三': 3, '参': 3,
        '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9,
    }
    small = {'十': 10, '拾': 10, '百': 100, '千': 1000}
    large = {'万': 10000, '億': 100000000}
    total = 0
    sec = 0
    cur = 0
    for ch in s:
        if ch in digits:
            cur = digits[ch]
        elif ch in small:
            sec += (cur if cur else 1) * small[ch]
            cur = 0
        elif ch in large:
            sec += cur
            total += (sec if sec else 1) * large[ch]
            sec = 0
            cur = 0
        else:
            return None
    val = total + sec + cur
    return val if val > 0 else None
_COMPOUND_OKU_MAN_RE = re.compile(
    rf'(?<![0-9,])(\d+(?:,\d{{3}})*)\s*億\s*(\d+(?:,\d{{3}})*)\s*万\s*({_KNOWN_UNIT_PAT})?'
)
_COMPOUND_MAN_UNIT_RE = re.compile(
    rf'(?<![0-9,])(\d+(?:,\d{{3}})*)\s*万\s*(\d+(?:,\d{{3}})*)\s*({_KNOWN_UNIT_PAT})'
)
_PREFIX_CURR_RE = re.compile(r'([¥￥$€])\s*(\d+(?:,\d{3})*(?:\.\d+)?)')
VISUAL_NUM_RE = re.compile(
    rf'(?<![0-9,])([-+−△▲]?\d+(?:,\d{{3}})*(?:\.\d+)?)\s*({_KNOWN_UNIT_PAT})'
)
_OPEN_NUM_RE = re.compile(
    rf'(?<![0-9,/.-])([-+−△▲]?\d+(?:,\d{{3}})*(?:\.\d+)?)\s*({_OPEN_SUFFIX_PAT})'
)
_RANGE_NUM_RE = re.compile(
    rf'(?<![0-9,])(\d+(?:,\d{{3}})*(?:\.\d+)?)(兆|億|万|千)?\s*{_RANGE_SEP}\s*(\d+(?:,\d{{3}})*(?:\.\d+)?)\s*({_KNOWN_UNIT_PAT})'
)
_PROD_HOURS_RE = re.compile(r'(\d+(?:\.\d+)?)\s*(?:h|時間)\s*[×x*]\s*(\d+(?:\.\d+)?)')
_SINGULAR_IDIOM_RE = re.compile(r'^(?:あたり|当たり|年|月|でも|につき|ずつ|ごと|平均)')
_DATE_DAY_PREFIX_RE = re.compile(r'(?:\d+月(?:\d+[〜～~−–—-])?|[/-]\d{1,2}[/-](?:\d+[〜～~−–—-])?)$')
_ID_OR_STRUCT_PREFIX_RE = re.compile(
    r'(?:令和|平成|昭和|大正|明治|様式|第|#|p\.|No\.|L\d+-|STEP|ステップ|手順|フェーズ|項目|ケース|パターン|段階|層|案|対立|誤解|第\d+条の)\s*$'
)
_ERA_R_PREFIX_RE = re.compile(r'(?<![A-Za-z])(?:R|H|S|FY|CY|(?:FY|CY)\d{2}[→〜～~-])$')
_CODE_LETTER_PREFIX_RE = re.compile(r'(?<![A-Za-z0-9])[A-Z]$')


def _extract_visual_nums(text: str) -> list[tuple[str, str, int]]:
    """Return [(raw_num, raw_unit, match_end)] using inverted open-world extraction, compound scales, prefix currency, and range-head inheritance."""
    from decimal import Decimal, InvalidOperation

    s = _normalize_fw_digits_units(text or '')
    found: list[tuple[str, str, int]] = []
    consumed: list[tuple[int, int]] = []

    def _is_consumed(pos: int) -> bool:
        return any(a <= pos < b for a, b in consumed)

    def _is_date_or_exempt(start: int, raw_num: str, raw_unit: str) -> bool:
        prefix = s[:start]
        if _ID_OR_STRUCT_PREFIX_RE.search(prefix):
            return True
        if _ERA_R_PREFIX_RE.search(prefix) and re.fullmatch(r'[1-9]\d?', raw_num):
            return True
        if (raw_unit == '日' or not re.fullmatch(_KNOWN_UNIT_PAT, raw_unit)) and _DATE_DAY_PREFIX_RE.search(prefix):
            return True
        if raw_unit == '月' or (raw_unit == '年' and (re.fullmatch(r'(?:19|20)\d\d', raw_num) or (re.fullmatch(r'[2-3]\d', raw_num) and re.match(r'\s*\d{1,2}月', s[start + len(raw_num) + len(raw_unit):])))):
            return True
        if raw_unit == '分' and re.search(r'\d+\s*分の\s*$', prefix + raw_num + raw_unit):
            return True
        if raw_unit == '点' and prefix.endswith(('結節', '論', '観', '要', '着眼', '注意', '問題', '確認', '重要')):
            return True
        if raw_unit == '割' and s[start + len(raw_num) + len(raw_unit):].startswith('負担'):
            return True
        # Skip single-letter identifier tokens like A40, B20, C20, D0 when unit is a trailing alphanumeric fragment
        if _CODE_LETTER_PREFIX_RE.search(prefix) and re.fullmatch(r'[A-Za-z0-9]+', raw_unit):
            return True
        return False

    # 0) Compound Japanese scales ('8億8,669万枚' -> 88669 万枚; '1万9999件' -> 19999 件)
    for m in _COMPOUND_OKU_MAN_RE.finditer(s):
        if _is_consumed(m.start(1)):
            continue
        oku = int(m.group(1).replace(',', ''))
        man = int(m.group(2).replace(',', ''))
        tail_u = m.group(3) or ''
        comb = str(oku * 10000 + man)
        u = ('万' + tail_u) if tail_u else '万'
        consumed.append((m.start(1), m.end()))
        found.append((comb, u, m.end()))

    for m in _COMPOUND_MAN_UNIT_RE.finditer(s):
        if _is_consumed(m.start(1)):
            continue
        man = int(m.group(1).replace(',', ''))
        rem = int(m.group(2).replace(',', ''))
        tail_u = m.group(3)
        if rem < 10000:
            comb = str(man * 10000 + rem)
            consumed.append((m.start(1), m.end()))
            found.append((comb, tail_u, m.end()))

    # 0b) Prefix currencies ('¥9,999', '$9999', '€500')
    curr_map = {'¥': '円', '￥': '円', '$': 'USD', '€': 'EUR'}
    for m in _PREFIX_CURR_RE.finditer(s):
        if _is_consumed(m.start(2)):
            continue
        consumed.append((m.start(), m.end()))
        found.append((m.group(2), curr_map[m.group(1)], m.end()))

    # 1) Range patterns so unitless heads (9999-20時間, 9999から20時間, 9999〜20時間, 378万〜937万円) inherit unit
    for m in _RANGE_NUM_RE.finditer(s):
        if _is_consumed(m.start(1)):
            continue
        head_num, head_scale, tail_num, tail_unit = m.group(1), m.group(2), m.group(3), m.group(4)
        if _is_date_or_exempt(m.start(1), head_num, tail_unit):
            continue
        if head_scale and tail_unit.endswith('円'):
            head_unit = head_scale + '円'
        elif head_scale and len(tail_unit) >= 2 and tail_unit[0] in ('兆', '億', '万', '千'):
            head_unit = head_scale + tail_unit[1:]
        elif head_scale:
            head_unit = head_scale + tail_unit
        else:
            head_unit = tail_unit
        consumed.append((m.start(1), m.end()))
        found.append((head_num, head_unit, m.end()))
        found.append((tail_num, tail_unit, m.end()))

    # 2) Comprehensive quantitative unit tokens (space-tolerant: '9999 件', '達成9999件', '全国62,000局', '9999個', '9999部')
    for m in VISUAL_NUM_RE.finditer(s):
        pos = m.start(1)
        if _is_consumed(pos):
            continue
        raw_num, raw_unit = m.group(1), m.group(2)
        if _is_date_or_exempt(pos, raw_num, raw_unit):
            continue
        if raw_unit and raw_unit[0] in ('兆', '億', '万', '千') and len(raw_unit) > 1:
            while len(raw_unit) > 1 and raw_unit[-1] in 'をにがはでとのもへや等超強弱・、。（）()「」『』':
                raw_unit = raw_unit[:-1]
            if len(raw_unit) > 1 and raw_unit[1] in 'をにがはでとのもへや等超強弱・、。（）()「」『』':
                raw_unit = raw_unit[0]
        if raw_unit == '年間':
            # Only allow small calendar/period phrases when grounded; still extract so fabricated '9999年間' FAILS
            pass
        consumed.append((pos, m.end()))
        found.append((raw_num, raw_unit, m.end()))

    # 3) Open-world catch-all for ANY unlisted unit (incl. <10 like '5バレル'), skipping only true structural indices
    for m in _OPEN_NUM_RE.finditer(s):
        pos = m.start(1)
        if _is_consumed(pos):
            continue
        raw_num, raw_unit = m.group(1), m.group(2)
        if raw_unit in ('百', '百万') and s[m.end():].startswith(('…', '...')):
            raw_unit = '百万円'
        if raw_unit in _ALWAYS_EXEMPT_SUFFIXES or any(raw_unit.startswith(ex) for ex in ('条', '項', '号', '章', '節', '款', '編', '頁', 'ページ', '段階', 'ステップ', '層', '列', '版', '次', '代目', '番目', '回目', '年目', '世紀', '年代', '年度', '期', '改定', '時間', '割', '年更新', '年継続', '年要件', '年基準', '年未満', '年以上', '年間実績', '年分', '年連続', 'か月間')):
            continue
        if _is_date_or_exempt(pos, raw_num, raw_unit):
            continue
        # Skip single-letter/code prefixes with alphanumeric suffix (e.g. 'F1', 'Q2', 'S01', 'B1', 'L1') or fraction denominator ('2/3換算')
        if pos > 0 and s[pos - 1] in '/:':
            continue
        # Skip calendar months (1..12月...) and calendar years (1900..2099)
        if raw_unit.startswith('月') and re.fullmatch(r'(?:[1-9]|1[0-2])', raw_num):
            continue
        if re.fullmatch(r'(?:19|20)\d\d', raw_num):
            continue
        if re.match(r'^(?:以上|未満|以下|超|強|弱|前後|程度|ほど|くらい|ぐらい|から|まで|など|ずつ|おき|ごと|あたり|当たり|に対し|により|として|では|には|とは|への|での|との|より|か|の|を|に|が|は|で|と|も|以下|以降|以前|以内|以外|前後|換算|切替|切上|切捨|固定|上限|下限|基準|未満|相当|規模|前後|達成|未達|対象|前提|同時|併用|重複|新規|既存|単独|複数|合計|平均|標準|通常|緊急|一時|継続|原則|必須|不要|不可|可能|確認|未確認|調査|実施|提出|登録|変更|異動|退職|入社|交代|昇格|就任|解除|削除|停止|取消|違反|適合|復帰|推移|増加|減少|改善|悪化)', raw_unit):
            continue
        # Skip bare ASCII suffixes that are not known units unless uppercase/mixed unit or multi-char katakana/kanji unit
        if re.fullmatch(r'[A-Za-z]{1,4}', raw_unit) and raw_unit not in ('USD', 'EUR', 'GBP', 'JPY', 'pt', 'h', 'hr', 'hrs', 'kg', 'mg', 'km', 'cm', 'mm', 'ml', 'mL', 'kL', 'kW', 'MW', 'GB', 'TB', 'MB', 'bps', 'ha', 't', 'L', 'g', 'm'):
            continue
        cleaned = raw_num.replace(',', '').replace('−', '-').replace('△', '-').replace('▲', '-')
        if cleaned == '1' and (raw_unit.endswith(('平均', 'あたり', '当たり', 'ごと', 'につき', 'ずつ')) or re.search(r'1\s*対\s*$', s[:pos])):
            continue
        if re.fullmatch(r'\d{1,2}', cleaned) and re.search(r'(?:基本料|加算|区分|等級|種別|分類|レベル|ランク|タイプ|コード|様式|コース|プラン|クラス|グレード)\s*$', s[:pos]):
            continue
        try:
            dec_val = Decimal(cleaned)
        except InvalidOperation:
            continue
        # Small structural counts (1..9, NOT preceded by 全国/全/合計/計/約) for structural words only (NEVER 大学 / 9999例 / 9999種類 / 全国9999窓口)
        is_small_struct = (
            raw_unit in _SMALL_STRUCT_SUFFIXES
            or any(raw_unit.startswith(px) for px in _SMALL_STRUCT_PREFIXES)
            or (raw_unit.startswith('大') and not raw_unit.startswith(('大学', '大会', '大臣', '大使', '大企業', '大病院')))
        )
        if is_small_struct and Decimal(1) <= abs(dec_val) <= Decimal(9) and not _QUANT_CONTEXT_PREFIX_RE.search(s[:pos]):
            continue
        consumed.append((pos, m.end()))
        found.append((raw_num, raw_unit, m.end()))

    # 4) Kanji numeral compounds (e.g. '九千九百件', '三百五十万円', '一万二千人')
    for m in _KANJI_NUM_RE.finditer(s):
        if _is_consumed(m.start(1)):
            continue
        kstr, raw_unit = m.group(1), m.group(2)
        if kstr in ('百万', '千万', '十万') and raw_unit == '円':
            continue
        if kstr in _KANJI_IDIOM_WORDS or any(w in (kstr + raw_unit) for w in _KANJI_IDIOM_WORDS):
            continue
        kval = _parse_kanji_num(kstr)
        if kval is None:
            continue
        if raw_unit and raw_unit[0] in ('兆', '億', '万', '千') and len(raw_unit) > 1:
            while len(raw_unit) > 1 and raw_unit[-1] in 'をにがはでとのもへや等・、。（）()「」『』':
                raw_unit = raw_unit[:-1]
        consumed.append((m.start(1), m.end()))
        found.append((str(kval), raw_unit, m.end()))

    return found


def _collect_fact_allowed(fact_list: list[dict]) -> tuple[dict[str, list['Decimal']], dict[str, list['Decimal']]]:
    """Build (by_unit, allowed) numeric lookup tables from a list of facts."""
    from decimal import Decimal, InvalidOperation

    by_unit: dict[str, list[Decimal]] = {}
    allowed: dict[str, list[Decimal]] = {}

    def _add_val(vv: Decimal, nu: str) -> None:
        by_unit.setdefault(nu, []).append(vv)
        for cv, cu in _unit_conversions(vv, nu):
            allowed.setdefault(cu, []).append(cv)

    def _scan_str(txt: str) -> None:
        local_units: set[str] = set()
        for raw_n, raw_u, _ in _extract_visual_nums(txt):
            cleaned_n = raw_n.replace(',', '').replace('−', '-').replace('△', '-').replace('▲', '-')
            try:
                vv = Decimal(cleaned_n)
            except InvalidOperation:
                continue
            nu = _norm_unit(raw_u)
            local_units.add(nu)
            _add_val(vv, nu)
        if len(local_units) == 1:
            sole_u = next(iter(local_units))
            for m_bare in re.finditer(r'(?<![0-9,./-])(\d+(?:,\d{3})*(?:\.\d+)?)(?=[・、，,）)\sをにがはでと])', txt):
                try:
                    _add_val(Decimal(m_bare.group(1).replace(',', '')), sole_u)
                except InvalidOperation:
                    pass
        for m_prod in _PROD_HOURS_RE.finditer(txt):
            try:
                _add_val(Decimal(m_prod.group(1)) * Decimal(m_prod.group(2)), '時間')
            except InvalidOperation:
                pass

    for f in fact_list:
        if 'number' in f:
            try:
                v_num = Decimal(str(f['number']))
            except InvalidOperation:
                v_num = None
            if v_num is not None:
                _add_val(v_num, _norm_unit(f.get('unit', '')))
        for field in ('value', 'definition', 'verification'):
            val_txt = f.get(field, '')
            if isinstance(val_txt, str) and val_txt:
                _scan_str(val_txt)
        notes = f.get('notes')
        if isinstance(notes, list):
            for nt in notes:
                if isinstance(nt, str) and nt:
                    _scan_str(nt)
        elif isinstance(notes, str) and notes:
            _scan_str(notes)
        calc_f = (f.get('calculation') or {}).get('formula', '')
        if isinstance(calc_f, str) and calc_f:
            _scan_str(calc_f)

    for u, vals in by_unit.items():
        uniq_vals = list(dict.fromkeys(vals))
        if len(uniq_vals) >= 2:
            tot = sum(uniq_vals)
            for cv, cu in _unit_conversions(tot, u):
                allowed.setdefault(cu, []).append(cv)
            mean_v = tot / Decimal(len(uniq_vals))
            for cv, cu in _unit_conversions(mean_v, u):
                allowed.setdefault(cu, []).append(cv)
            if tot > 0:
                allowed.setdefault('%', []).append(Decimal(100))
                for vv in uniq_vals:
                    allowed.setdefault('%', []).append(abs(vv * Decimal(100) / tot))
            for i in range(len(uniq_vals)):
                for j in range(len(uniq_vals)):
                    if i == j:
                        continue
                    diff = abs(uniq_vals[j] - uniq_vals[i])
                    for cv, cu in _unit_conversions(diff, u):
                        allowed.setdefault(cu, []).append(cv)
                    pair_sum = abs(uniq_vals[i] + uniq_vals[j])
                    for cv, cu in _unit_conversions(pair_sum, u):
                        allowed.setdefault(cu, []).append(cv)
                    if uniq_vals[i] != 0:
                        allowed.setdefault('%', []).append(abs(uniq_vals[j] * Decimal(100) / uniq_vals[i]))
                        allowed.setdefault('%', []).append(abs((uniq_vals[j] - uniq_vals[i]) * Decimal(100) / uniq_vals[i]))
    return by_unit, allowed


def _norm_unit(unit: str) -> str:
    u = unit.strip()
    if '/' in u:
        u = u.split('/', 1)[0].strip()
    if u.startswith(('万', '億', '兆', '千', 'k')) and len(u) > 1 and u not in ('百万円', '億円', '万円', '千円', 'kg', 'km', 'kL', 'kW'):
        scale = '千' if u[0] == 'k' else u[0]
        base = _norm_unit(u[1:])
        return scale + base
    return {
        '％': '%',
        'h': '時間',
        'hr': '時間',
        'hrs': '時間',
        '施設数': '施設',
        '店': '店舗',
        '名': '人',
        'ヶ月': 'か月',
        'ヵ月': 'か月',
        '年間': '年',
        '箇所': 'か所',
        'ヶ所': 'か所',
        'ヵ所': 'か所',
        'ポイント': 'pt',
        'パーセント': '%',
        '平米': '㎡',
        'トン': 't',
        'リットル': 'L',
    }.get(u, u)


def _unit_conversions(val: 'Decimal', unit: str) -> list[tuple['Decimal', str]]:
    from decimal import Decimal

    u = _norm_unit(unit)
    av = abs(val)
    out = [(av, u)]
    if u == '百万円':
        out.extend([(av / Decimal(100), '億円'), (av * Decimal(1000), '千円'), (av * Decimal(100), '万円'), (av * Decimal(1000000), '円')])
    elif u == '億円':
        out.extend([(av, '億'), (av * Decimal(100), '百万円'), (av * Decimal(10000), '万円'), (av * Decimal(100000000), '円')])
    elif u == '千円':
        out.extend([(av / Decimal(1000), '百万円'), (av / Decimal(100000), '億円'), (av * Decimal(1000), '円')])
    elif u == '万円':
        out.extend([(av, '万'), (av / Decimal(100), '百万円'), (av / Decimal(10000), '億円'), (av * Decimal(10000), '円')])
    elif u == '円':
        out.extend([(av / Decimal(1000), '千円'), (av / Decimal(10000), '万円'), (av / Decimal(1000000), '百万円'), (av / Decimal(100000000), '億円')])
    elif u.startswith('億') and len(u) > 1:
        base = u[1:]
        out.extend([(av * Decimal(10000), '万' + base), (av * Decimal(100000000), base), (av, '億'), (av * Decimal(10000), '万')])
    elif u.startswith('万') and len(u) > 1:
        base = u[1:]
        out.extend([(av / Decimal(10000), '億' + base), (av * Decimal(10000), base), (av, '万')])
    elif u.startswith('千') and len(u) > 1:
        base = u[1:]
        out.extend([(av * Decimal(1000), base), (av / Decimal(10), '万' + base)])
    elif u in ('件', '回', '枚', '人', '店舗', '社', '施設', '通', '点', '局'):
        out.extend([(av / Decimal(1000), '千' + u), (av / Decimal(10000), '万' + u), (av / Decimal(100000000), '億' + u)])
    return out


def _slide_traced_texts(p: dict, *, include_bullets: bool = False) -> list[tuple[str, str]]:
    """Collect (surface_label, text) pairs across ALL slide text & visual fields."""
    out: list[tuple[str, str]] = []
    if p.get('title'):
        out.append(('タイトル', str(p['title'])))
    if p.get('subtitle'):
        out.append(('サブタイトル', str(p['subtitle'])))
    if p.get('message'):
        out.append(('メッセージ', str(p['message'])))
    for cav in p.get('caveats') or []:
        out.append(('注記', str(cav)))
    v = p.get('visual') or {}
    has_editorial = any(v.get(k) for k in ('kpi_strip', 'table', 'panels', 'callout'))
    if include_bullets or has_editorial:
        for b in p.get('bullets') or []:
            out.append(('箇条書き', str(b)))
    if isinstance(v, dict):
        if v.get('title'):
            out.append(('図表タイトル', str(v['title'])))
        for sl in v.get('short_labels') or []:
            out.append(('図表ラベル', str(sl)))
        rl = v.get('reference_line')
        if isinstance(rl, dict) and rl.get('label'):
            out.append(('基準線ラベル', str(rl['label'])))
        for st_idx, st in enumerate(v.get('steps') or [], 1):
            out.append((f'手順{st_idx}', f"{st.get('label', '')} {st.get('text', '')}"))
        for it in v.get('kpi_strip') or []:
            out.append(('KPIカード', f"{it.get('label', '')} {it.get('value', '')} {it.get('sub', '')}"))
        tbl = v.get('table')
        if isinstance(tbl, dict):
            if tbl.get('title'):
                out.append(('表タイトル', str(tbl['title'])))
            for h_idx, h_txt in enumerate(tbl.get('headers') or [], 1):
                out.append((f'表見出し{h_idx}', str(h_txt)))
            for r_idx, row in enumerate(tbl.get('rows') or [], 1):
                for c_idx, cell in enumerate(row.get('cells') or [], 1):
                    if isinstance(cell, dict):
                        ct = f"{cell.get('text', '')} {cell.get('sub', '')}"
                    else:
                        ct = str(cell)
                    out.append((f'表{r_idx}行{c_idx}列', ct))
        for p_idx, pan in enumerate(v.get('panels') or [], 1):
            if pan.get('title'):
                out.append((f'パネル{p_idx}見出し', str(pan['title'])))
            for it in pan.get('items') or []:
                out.append((f'パネル{p_idx}', str(it)))
        co = v.get('callout')
        if isinstance(co, dict):
            if co.get('title'):
                out.append(('要点パネル見出し', str(co['title'])))
            for it in co.get('items') or []:
                out.append(('要点パネル', str(it)))
    return out


def prose_number_issues(
    pages: list[dict],
    facts_by_id: dict[str, dict],
    questions_by_id: dict[str, dict] | None = None,
    claims_by_id: dict[str, dict] | None = None,
    *,
    evidence: dict | None = None,
    strict_bullets: bool = True,
) -> list[Issue]:
    """L1-15: Trace numeric figures across cover, headline, bullets, steps, and structured visual blocks against SSOT facts."""
    from decimal import Decimal, InvalidOperation

    issues: list[Issue] = []
    questions_by_id = questions_by_id or {}
    claims_by_id = claims_by_id or {}
    _, deck_allowed = _collect_fact_allowed(list(facts_by_id.values()))

    # Build explicit derived meta-counts allowed on the Cover slide (source/fact/question/gap/branch/page counts)
    cover_allowed: dict[str, list[Decimal]] = {k: list(v) for k, v in deck_allowed.items()}
    meta_counts: list[tuple[int, tuple[str, ...]]] = [
        (len(facts_by_id), ('件',)),
        (sum(1 for f in facts_by_id.values() if f.get('status') == '事実'), ('件',)),
        (sum(1 for f in facts_by_id.values() if f.get('status') == '未検証'), ('件', '論点')),
        (len(questions_by_id), ('件', '問')),
        (len(pages), ('頁', 'ページ')),
        (sum(1 for q in questions_by_id.values() if q.get('coverage') != '確認済'), ('件', '論点')),
        (sum(1 for q in questions_by_id.values() if q.get('coverage') == '未確認'), ('件', '論点')),
    ]
    if isinstance(evidence, dict):
        meta_counts.append((len(evidence.get('sources') or []), ('系統', '件', '点')))
        meta_counts.append((len(evidence.get('branches') or []), ('枝', '件')))
        ents = (evidence.get('orientation') or {}).get('entities') or []
        if ents:
            meta_counts.append((len(ents), ('社', '拠点', '件', '店舗')))
    for cnt, units in meta_counts:
        if cnt > 0:
            for u in units:
                cover_allowed.setdefault(u, []).append(Decimal(cnt))

    for p in pages:
        if p.get('role') in ('表紙', '目次'):
            role_lbl = '表紙' if p.get('role') == '表紙' else '目次'
            reported_cov: set[str] = set()
            surfaces = _slide_traced_texts(p, include_bullets=(p.get('role') == '表紙'))
            for blk_lbl, txt in surfaces:
                for raw_num, raw_unit, end_pos in _extract_visual_nums(txt or ''):
                    norm_unit = _norm_unit(raw_unit)
                    cleaned = raw_num.replace(',', '').replace('−', '-').replace('△', '-').replace('▲', '-')
                    try:
                        pv = abs(Decimal(cleaned))
                    except InvalidOperation:
                        continue
                    tail = (txt or '')[end_pos:].lstrip()
                    if pv == Decimal(1) and norm_unit in ('店舗', '件', '施設', '枚', '人', '回', '局') and _SINGULAR_IDIOM_RE.match(tail):
                        continue
                    dec_places = len(cleaned.split('.')[1]) if '.' in cleaned else 0
                    tol = Decimal('0.55') * (Decimal(10) ** (-dec_places))
                    if not any(abs(pv - cand) <= tol for cand in cover_allowed.get(norm_unit, [])):
                        token = f'{raw_num}{raw_unit}'
                        if token not in reported_cov:
                            reported_cov.add(token)
                            issues.append(
                                Issue(
                                    'FAIL',
                                    'L1-15',
                                    p['page'],
                                    f'{role_lbl}{blk_lbl}の数値「{token}」が根拠台帳の事実数値またはメタ件数と一致しません',
                                )
                            )
            continue

        fids: set[str] = set(p.get('fact_ids', []))
        fids.update(p.get('visual', {}).get('series', []))
        for qid in p.get('question_ids', []):
            q = questions_by_id.get(qid)
            if q:
                for grp in ('refs', 'context', 'counter_refs'):
                    fids.update(q.get(grp, []))
        for cid in p.get('claim_ids', []):
            c = claims_by_id.get(cid)
            if c:
                fids.update(c.get('fact_ids', []))
        # Include transitive supersedes (both directions) & calculation inputs
        superseded_by: dict[str, list[str]] = {}
        for k_id, f_obj in facts_by_id.items():
            old_id = f_obj.get('supersedes')
            if old_id:
                superseded_by.setdefault(old_id, []).append(k_id)
        stack = list(fids)
        while stack:
            fid = stack.pop()
            fact = facts_by_id.get(fid)
            if not fact:
                continue
            deps = list(fact.get('calculation', {}).get('inputs', []))
            if fact.get('supersedes'):
                deps.append(fact['supersedes'])
            deps.extend(superseded_by.get(fid, []))
            for dep in deps:
                if dep not in fids:
                    fids.add(dep)
                    stack.append(dep)

        linked_facts = [facts_by_id[fid] for fid in fids if fid in facts_by_id]
        by_unit, allowed = _collect_fact_allowed(linked_facts) if linked_facts else ({}, {})
        has_grounding = bool(linked_facts)
        if p.get('role') == '疑問':
            for qid in p.get('question_ids', []):
                q = questions_by_id.get(qid)
                if q:
                    q_txt = ' '.join(str(q.get(k, '')) for k in ('question', 'purpose', 'period', 'checked', 'request'))
                    for raw_n, raw_u, _ in _extract_visual_nums(q_txt):
                        cn = raw_n.replace(',', '').replace('−', '-').replace('△', '-').replace('▲', '-')
                        try:
                            qv = Decimal(cn)
                        except InvalidOperation:
                            continue
                        for cv, cu in _unit_conversions(qv, _norm_unit(raw_u)):
                            allowed.setdefault(cu, []).append(cv)
                        has_grounding = True
        series_units = {
            _norm_unit(facts_by_id[k].get('unit', ''))
            for k in (p.get('visual') or {}).get('series', [])
            if k in facts_by_id and facts_by_id[k].get('unit')
        }
        ra = (p.get('visual') or {}).get('rounding_allowance')
        if ra is not None and not isinstance(ra, bool):
            try:
                ra_dec = Decimal(str(ra))
                for su in (series_units or set(by_unit.keys())):
                    for cv, cu in _unit_conversions(ra_dec, su):
                        allowed.setdefault(cu, []).append(cv)
            except InvalidOperation:
                pass

        # Legacy v1.0 non-editorial bullet prose check (WARN only when strict_bullets=False)
        v_obj = p.get('visual') or {}
        has_editorial = any(v_obj.get(k) for k in ('kpi_strip', 'table', 'panels', 'callout'))
        reported_on_page: set[str] = set()
        if (not strict_bullets) and (not has_editorial):
            for txt in p.get('bullets') or []:
                for m in PROSE_NUM_RE.finditer(txt or ''):
                    raw_num, raw_unit = m.group(1), m.group(2)
                    norm_unit = _norm_unit(raw_unit)
                    if norm_unit not in allowed:
                        continue
                    cleaned = raw_num.replace(',', '').replace('−', '-').replace('△', '-').replace('▲', '-')
                    try:
                        pv = abs(Decimal(cleaned))
                    except InvalidOperation:
                        continue
                    dec_places = len(cleaned.split('.')[1]) if '.' in cleaned else 0
                    tol = Decimal('0.55') * (Decimal(10) ** (-dec_places))
                    if not any(abs(pv - cand) <= tol for cand in allowed[norm_unit]):
                        token = f'{raw_num}{raw_unit}'
                        if token not in reported_on_page:
                            reported_on_page.add(token)
                            issues.append(
                                Issue(
                                    'WARN',
                                    'L1-15',
                                    p['page'],
                                    f'本文の数値「{token}」が紐づく事実IDの数値と一致しません（計算・丸め・引用元を確認してください）',
                                )
                            )

        # Full-surface traceability (message, title, caveats, steps, table, kpi_strip, panels, callout, chart labels, and bullets on v2/editorial):
        # FAIL if zero linked facts, absent from deck SSOT, or contradicting same-unit chart series; WARN if only in another branch's SSOT fact.
        reported_visual: set[str] = set()
        for blk_lbl, txt in _slide_traced_texts(p, include_bullets=strict_bullets):
            for raw_num, raw_unit, end_pos in _extract_visual_nums(txt or ''):
                norm_unit = _norm_unit(raw_unit)
                cleaned = raw_num.replace(',', '').replace('−', '-').replace('△', '-').replace('▲', '-')
                try:
                    pv = abs(Decimal(cleaned))
                except InvalidOperation:
                    continue
                tail = (txt or '')[end_pos:].lstrip()
                if pv == Decimal(1) and norm_unit in ('店舗', '件', '施設', '枚', '人', '回') and _SINGULAR_IDIOM_RE.match(tail):
                    continue
                dec_places = len(cleaned.split('.')[1]) if '.' in cleaned else 0
                tol = Decimal('0.55') * (Decimal(10) ** (-dec_places))
                if has_grounding and any(abs(pv - cand) <= tol for cand in allowed.get(norm_unit, [])):
                    continue
                in_deck = bool(linked_facts) and any(abs(pv - cand) <= tol for cand in deck_allowed.get(norm_unit, []))
                token = f'{raw_num}{raw_unit}'
                if token not in reported_visual:
                    reported_visual.add(token)
                    if (not has_grounding) or (not in_deck) or (norm_unit in series_units):
                        issues.append(
                            Issue(
                                'FAIL',
                                'L1-15',
                                p['page'],
                                f'{blk_lbl}の数値「{token}」が根拠台帳の事実数値と一致しません（事実IDの紐づけまたは数値を修正してください）',
                            )
                        )
                    else:
                        issues.append(
                            Issue(
                                'WARN',
                                'L1-15',
                                p['page'],
                                f'{blk_lbl}の数値「{token}」は別分類の事実を参照しています（該当事実IDの紐づけまたは注記を確認してください）',
                            )
                        )
    return issues


def editorial_text_integrity_issues(
    pages: list[dict],
    evidence: dict | None = None,
    gaps: list[dict] | None = None,
) -> list[Issue]:
    """L1-20: Reject truncated sentences/numbers ('…'/'...' or laundered mid-token '。' cuts) and headline-duplicate bullets."""
    issues: list[Issue] = []
    mid_num_ell_re = re.compile(r'\d+(?:,\d{3})*(?:\.\d+)?[百千万億兆円件名社店局回枚点%％A-Za-z]{0,3}(?:…|\.{3})(?:\s*[）)」』。]|$)')
    dangling_cut_re = re.compile(
        r'(?:→|←|⇒|〜|~|・|、|\d[.,]|\d,\d{1,2}|および(?:[A-Z][a-z]{1,5})?|かつ|ただし|なお|または|(?:^|[^A-Za-z])(?:FY|CY)\d{0,1}|を|が|は|へ|より|として|により|に対し|(?<![こも])の|(?<!こ)と)。$'
    )

    def _canon(txt: str) -> str:
        return (
            (txt or '')
            .replace('法定損益計算書', '法定PL')
            .replace('損益計算書', 'PL')
            .replace('法定貸借対照表', '法定BS')
            .replace('貸借対照表', 'BS')
            .replace('営業キャッシュフロー', '営業CF')
            .replace('キャッシュフロー', 'CF')
            .replace('案件概要書（ティーザー）', 'Teaser')
            .replace('ティーザー', 'Teaser')
        )

    def _norm(txt: str) -> str:
        return re.sub(r'[\s。、．，,.…・（）()「」『』:：\-−]', '', txt or '')

    def _char_cls(ch: str) -> str:
        if not ch:
            return ''
        if ch.isascii() and ch.isalnum():
            return 'alnum'
        o = ord(ch)
        if 0x30A0 <= o <= 0x30FF:
            return 'kata'
        if 0x4E00 <= o <= 0x9FFF:
            return 'kanji'
        if 0x3040 <= o <= 0x309F:
            return 'hira'
        return 'other'

    # Collect ALL evidence & gap source strings (incl. questions[].request!) to detect laundered prefix cuts
    ev_pool: list[str] = []

    def _collect_strings(obj) -> None:
        if isinstance(obj, str):
            s_c = _canon(obj.strip())
            if len(s_c) >= 6:
                ev_pool.append(s_c)
        elif isinstance(obj, dict):
            for v in obj.values():
                _collect_strings(v)
        elif isinstance(obj, list):
            for it in obj:
                _collect_strings(it)

    if isinstance(evidence, dict):
        for sec in ('facts', 'questions', 'sources'):
            _collect_strings(evidence.get(sec))
    if isinstance(gaps, list):
        _collect_strings(gaps)

    _finite_hira_endings = (
        'する', 'なる', 'ある', 'いる', 'できる', 'ない', 'した', 'れた', 'った',
        'ている', 'される', 'られる', 'である', 'です', 'ます', 'べき', 'れる', 'せる',
    )

    def _is_mid_token_laundered_cut(s: str, *, allow_title_suffix: bool = False) -> bool:
        if len(s) < 8 or not ev_pool:
            return False
        raw_stem = ''
        if s.endswith('。'):
            raw_stem = _canon(s[:-1])
        elif allow_title_suffix:
            for sfx in ('（未確認事項）', '（未確認）', '（確認中）'):
                if s.endswith(sfx):
                    raw_stem = _canon(s[: -len(sfx)].strip())
                    break
        if len(raw_stem) < 6:
            return False
        check_stems: list[tuple[str, bool]] = [(raw_stem, False)]
        if '：' in raw_stem:
            after_c = raw_stem.split('：', 1)[1].strip()
            if len(after_c) >= 6:
                check_stems.append((after_c, False))
        # Also include anchored trailing windows (7..10 chars) so paraphrased prefixes still catch mid-word tail cuts
        for base, _ in list(check_stems):
            for wlen in (10, 7):
                if len(base) > wlen:
                    check_stems.append((base[-wlen:], True))
        for cand, is_win in check_stems:
            last_ch = cand[-1]
            c_last = _char_cls(last_ch)
            found_continued = False
            found_complete = False
            for src in ev_pool:
                pos = 0
                while True:
                    idx = src.find(cand, pos)
                    if idx < 0:
                        break
                    pos = idx + 1
                    end_pos = idx + len(cand)
                    if end_pos >= len(src) or src[end_pos] in '。）」』\n・、 （(':
                        if end_pos >= len(src) or src[end_pos] in '。）」』\n（(':
                            found_complete = True
                        continue
                    nxt = src[end_pos]
                    c_nxt = _char_cls(nxt)
                    if c_last == 'alnum' and (
                        c_nxt == 'alnum'
                        or (nxt in '.,' and end_pos + 1 < len(src) and src[end_pos + 1].isdigit())
                    ):
                        found_continued = True
                    elif c_last == 'kata' and (c_nxt == 'kata' or nxt == 'ー'):
                        found_continued = True
                    elif c_last == 'kanji':
                        if last_ch in '円件人名台社店局回枚点' and re.search(r'\d[百千万億]{0,2}' + re.escape(last_ch) + r'$', cand):
                            found_complete = True
                            continue
                        tail_src = src[end_pos : end_pos + 5]
                        if tail_src.startswith(('された', 'され', 'した', 'して', 'する', 'し、', 'である', 'です', 'となっ', 'となり', 'がある', 'があり', 'が計上', 'が存在', 'を確認', 'が必', 'は未', 'を補', 'の整理')):
                            found_complete = True
                        elif len(tail_src) >= 2 and tail_src[0] == 'し' and _char_cls(tail_src[1]) == 'kanji' and re.search(r'[一-龥]{2}$', cand):
                            # Suru-verb ren'yokei chuushiho (e.g. 計上し債務免除) — stem 計上 is complete
                            found_complete = True
                        elif is_win and nxt in '表書一覧' and (end_pos + 1 >= len(src) or src[end_pos + 1] in '。）」』\n、 （('):
                            # Paraphrased doc-type suffix omission (e.g. 月次推移 vs 月次推移表。)
                            found_complete = True
                        elif c_nxt == 'kanji' or (c_nxt == 'hira' and nxt not in 'をにがはでとのもへや'):
                            found_continued = True
                    elif c_last == 'hira' and nxt in ('、', 'が', 'て', 'し', 'れ', 'ら', 'る', 'た', 'な', 'い', 'す', 'ま'):
                        if any(cand.endswith(fe) for fe in _finite_hira_endings):
                            found_complete = True
                        else:
                            found_continued = True
                    elif cand.endswith(('FY', 'CY')) and nxt.isdigit():
                        found_continued = True
            if found_continued and not found_complete:
                return True
        return False

    def _has_unclosed_bracket(s: str) -> bool:
        return (
            s.count('（') > s.count('）')
            or s.count('(') > s.count(')')
            or s.count('「') > s.count('」')
            or s.count('『') > s.count('』')
        )

    def _check_str(pno: int, label: str, txt: str, *, is_title: bool = False) -> None:
        s = (txt or '').strip()
        if not s:
            return
        if mid_num_ell_re.search(s):
            issues.append(Issue('FAIL', 'L1-20', pno, f'{label}が数値の途中で省略記号（…）により途切れています: 「{s[-24:]}」'))
        elif s.endswith('…') or s.endswith('...'):
            issues.append(Issue('FAIL', 'L1-20', pno, f'{label}が文の途中で省略記号（…）により途切れています: 「{s[-24:]}」'))
        elif _has_unclosed_bracket(s):
            issues.append(Issue('FAIL', 'L1-20', pno, f'{label}の括弧が閉じられず途中で切れています: 「{s[-24:]}」'))
        elif dangling_cut_re.search(s):
            issues.append(Issue('FAIL', 'L1-20', pno, f'{label}が途中の語・矢印・助詞・年度表記で不自然に打ち切られています: 「{s[-24:]}」'))
        elif _is_mid_token_laundered_cut(s, allow_title_suffix=is_title):
            issues.append(Issue('FAIL', 'L1-20', pno, f'{label}が根拠文の語・数値の途中で打ち切られています: 「{s[-24:]}」'))

    q_by_id = {q['id']: q for q in (evidence.get('questions') or []) if isinstance(q, dict) and q.get('id')} if isinstance(evidence, dict) else {}
    tok_re = re.compile(r'[一-龥]{2,}|[ァ-ヶー]{2,}|[A-Za-z][A-Za-z0-9]{1,}')
    _q_stop = {
        '株式会社', '対象会社', '未確認', '確認', '確認事項', '億円', '億円超', '百万円', '万円', '千円',
        '影響', '状況', '推移', '水準', '計画', '整理', '方針', '理由', '課題', '必要', '範囲', '内容',
        '経緯', '見込', '見込み', '把握', '検証', '事業', '業績', '収益', '損益', '金額', '規模', '比率',
        '割合', '実績', '前提', '条件', '契約', 'リスク', 'データ', '資料', '数値', '比較', '検討',
        '当社', '同社', '今期', '前期', '来期', '通期', '年度', '期間', '合計', '平均', '全体', '個別',
    }

    def _q_terms(txt: str) -> set[str]:
        s_c = _canon(txt)
        terms: set[str] = set()
        for t in tok_re.findall(s_c):
            if t in _q_stop or t.isdigit():
                continue
            terms.add(t)
            # Add 2-char kanji sub-grams for compound words (e.g. 耐震基準不適合建屋 <-> 耐震建替額)
            if len(t) >= 3 and all('\u4e00' <= ch <= '\u9fff' for ch in t):
                for idx_k in range(len(t) - 1):
                    bg = t[idx_k : idx_k + 2]
                    if bg not in _q_stop:
                        terms.add(bg)
        return terms

    # Precompute IDF-weighted term index across all questions (incl. answer & linked gaps) in the evidence ledger
    gaps_by_qid: dict[str, list[str]] = {}
    for g in gaps or []:
        if isinstance(g, dict) and g.get('question_id'):
            gtxt = ' '.join(str(g.get(f, '')) for f in ('what', 'request', 'summary', 'title', 'why'))
            if gtxt.strip():
                gaps_by_qid.setdefault(str(g['question_id']), []).append(gtxt)
    q_term_map: dict[str, set[str]] = {}
    q_norm_texts: dict[str, str] = {}
    df_counts: dict[str, int] = {}
    for qid, qobj in q_by_id.items():
        q_full = ' '.join(
            [str(qobj.get(f, '')) for f in ('question', 'label', 'purpose', 'request', 'checked', 'why', 'summary', 'answer')]
            + gaps_by_qid.get(qid, [])
        )
        q_ts = _q_terms(q_full)
        q_term_map[qid] = q_ts
        q_norm_texts[qid] = _norm(str(qobj.get('question', '')) + ' ' + str(qobj.get('label', '')))
        for t in q_ts:
            df_counts[t] = df_counts.get(t, 0) + 1
    n_qs = max(1, len(q_by_id))

    def _q_idf(t: str) -> float:
        return math.log((1.0 + n_qs) / (1.0 + df_counts.get(t, 0))) + 1.0

    def _msg_q_sim(msg_norm_s: str, msg_ts: set[str], qids_group: list[str]) -> float:
        for qid in qids_group:
            q_n = q_norm_texts.get(qid, '')
            if len(msg_norm_s) >= 10 and q_n and (msg_norm_s in q_n or (len(q_n) >= 12 and q_n in msg_norm_s)):
                return 1.0
        if not msg_ts:
            return 0.0
        q_ts: set[str] = set()
        for qid in qids_group:
            q_ts |= q_term_map.get(qid, set())
        if not q_ts:
            return 0.0
        total_w = sum(_q_idf(t) for t in msg_ts)
        if total_w <= 0:
            return 0.0
        hit_w = sum(_q_idf(t) for t in (msg_ts & q_ts))
        return hit_w / total_w

    for p in pages:
        pno = p.get('page', 0)
        role = p.get('role', '')
        _check_str(pno, 'タイトル', p.get('title', ''), is_title=True)
        _check_str(pno, 'メッセージ', p.get('message', ''))
        _check_str(pno, 'サブタイトル', p.get('subtitle', ''))
        for b in p.get('bullets') or []:
            _check_str(pno, '箇条書き', str(b))
        for c in p.get('caveats') or []:
            _check_str(pno, '注記', str(c))
        v = p.get('visual') or {}
        for pan in v.get('panels') or []:
            _check_str(pno, 'パネル見出し', pan.get('title', ''), is_title=True)
            for it in pan.get('items') or []:
                _check_str(pno, 'パネル項目', str(it))
        co = v.get('callout')
        if isinstance(co, dict):
            _check_str(pno, '要点見出し', co.get('title', ''), is_title=True)
            for it in co.get('items') or []:
                _check_str(pno, '要点項目', str(it))
        tbl = v.get('table')
        if isinstance(tbl, dict):
            for r in tbl.get('rows') or []:
                for cell in r.get('cells') or []:
                    ct = cell.get('text', '') if isinstance(cell, dict) else str(cell)
                    _check_str(pno, '表セル', ct)
        for st in v.get('steps') or []:
            _check_str(pno, '手順', st.get('text', ''))

        # Discriminative IDF-weighted check: verify 疑問 slide message matches its linked question_ids (not another question)
        if role == '疑問' and q_by_id and p.get('question_ids'):
            linked_qids = [qid for qid in p['question_ids'] if qid in q_by_id]
            msg_raw = (p.get('message') or '').strip()
            msg_norm_q = _norm(msg_raw)
            msg_ts = _q_terms(msg_raw)
            if linked_qids and msg_ts:
                own_sim = _msg_q_sim(msg_norm_q, msg_ts, linked_qids)
                other_qids = [qid for qid in q_by_id if qid not in linked_qids]
                best_other_sim = 0.0
                best_other_id = ''
                for oqid in other_qids:
                    osim = _msg_q_sim(msg_norm_q, msg_ts, [oqid])
                    if osim > best_other_sim:
                        best_other_sim = osim
                        best_other_id = oqid
                mismatch = (
                    own_sim < 0.12
                    or (best_other_sim >= 0.85 and best_other_sim > own_sim + 0.20)
                    or (own_sim < 0.30 and best_other_sim >= 0.25 and best_other_sim > own_sim + 0.12)
                )
                if mismatch:
                    detail_hint = f'別論点（{best_other_id}）とより強く一致' if best_other_id and best_other_sim > own_sim else '別論点の文言混入を確認してください'
                    issues.append(
                        Issue(
                            'FAIL',
                            'L1-20',
                            pno,
                            f'未確認事項ページのメッセージが紐づく問い（{",".join(linked_qids)}）の内容と一致していません（{detail_hint}）',
                        )
                    )

        # Headline-duplicate body check on prose-only body slides (reject if first bullet duplicates headline)
        if role not in ('表紙', '目次'):
            has_struct = bool(
                v.get('table') or v.get('panels') or v.get('callout')
                or v.get('series') or v.get('steps') or v.get('source_id')
            )
            bullets = [str(b).strip() for b in (p.get('bullets') or []) if str(b).strip()]
            msg_norm = _norm(p.get('message', ''))
            if not has_struct and bullets and msg_norm:
                b0 = _norm(bullets[0])
                if b0 and (b0 == msg_norm or (len(b0) >= 14 and (msg_norm.startswith(b0) or b0.startswith(msg_norm)))):
                    issues.append(
                        Issue(
                            'FAIL',
                            'L1-20',
                            pno,
                            '本文の先頭箇条書きがメッセージの複製・前方一致になっています（見出しの反復ではなく根拠詳細を記載してください）',
                        )
                    )
    return issues


def headline_chart_issues(pages: list[dict], facts_by_id: dict[str, dict]) -> list[Issue]:
    """L1-16: Warn when a slide headline focuses on profit/profit-growth while chart series only plot revenue."""
    issues: list[Issue] = []
    for p in pages:
        v = p.get('visual') or {}
        if v.get('type') not in ('棒', '折れ線', '構成比', '増減', '表', '複合'):
            continue
        series = v.get('series') or []
        if not series:
            continue
        headline = f"{p.get('title', '')} {p.get('message', '')}"
        if not re.search(r'利益|増益|減益|採算|赤字|黒字', headline):
            continue
        s_facts = [facts_by_id[k] for k in series if k in facts_by_id]
        if s_facts and all('売上' in f.get('metric', '') and '利益' not in f.get('metric', '') for f in s_facts):
            issues.append(
                Issue(
                    'WARN',
                    'L1-16',
                    p['page'],
                    '見出しが利益・増益を主張していますが、図表の系列が売上高のみです（利益・増減系列の追加または見出しの見直しを検討）',
                )
            )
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


def check_pdf_layout(pdf_path: str) -> list[Issue]:
    """L1-17: Check rendered PDF text lines via PyMuPDF for same-line overlap or right-edge clipping."""
    issues: list[Issue] = []
    if not os.path.exists(pdf_path):
        return issues
    try:
        import fitz
    except ImportError:
        return issues
    try:
        doc = fitz.open(pdf_path)
    except Exception:
        return issues
    with doc:
        for pno, pg in enumerate(doc, start=1):
            pw = pg.rect.width
            ph = pg.rect.height
            lines: list[tuple[float, float, float, float, str]] = []
            for blk in pg.get_text('dict').get('blocks', []):
                if blk.get('type') != 0:
                    continue
                for ln in blk.get('lines', []):
                    txt = ''.join(s.get('text', '') for s in ln.get('spans', [])).strip()
                    if not txt:
                        continue
                    x0, y0, x1, y1 = ln['bbox']
                    lines.append((x0, y0, x1, y1, txt))
                    if x1 > pw - 2.0:
                        issues.append(Issue(
                            'FAIL', 'L1-17', pno,
                            f'PDF描画テキストが右端をはみ出しています（x1={x1:.1f}pt / {pw:.1f}pt）: 「{txt[:35]}」',
                        ))
                    if y1 > ph - 3.0:
                        issues.append(Issue(
                            'FAIL', 'L1-17', pno,
                            f'PDF描画テキストが下端をはみ出しています（y1={y1:.1f}pt / {ph:.1f}pt）: 「{txt[:35]}」',
                        ))
            reported: set[tuple[int, int]] = set()
            for i in range(len(lines)):
                ax0, ay0, ax1, ay1, at = lines[i]
                ah = ay1 - ay0
                if ah <= 0:
                    continue
                for j in range(i + 1, len(lines)):
                    bx0, by0, bx1, by1, bt = lines[j]
                    bh = by1 - by0
                    if bh <= 0:
                        continue
                    y_ov = min(ay1, by1) - max(ay0, by0)
                    if y_ov / min(ah, bh) < 0.45:
                        continue
                    x_ov = min(ax1, bx1) - max(ax0, bx0)
                    if x_ov >= 4.0 and (i, j) not in reported:
                        reported.add((i, j))
                        issues.append(Issue(
                            'FAIL', 'L1-17', pno,
                            f'PDF描画テキスト同士が同一行で重なっています（重なり {x_ov:.1f}pt）: 「{at[:24]}」×「{bt[:24]}」',
                        ))
    return issues


def _iter_shapes_flat(shapes):
    """Yield all shapes recursively including shapes inside group shapes."""
    for sh in shapes:
        yield sh
        if sh.shape_type == 6 and hasattr(sh, 'shapes'):
            yield from _iter_shapes_flat(sh.shapes)


def check_table_craftsmanship(prs) -> list[Issue]:
    """L1-18: Enforce Booktabs table craftsmanship (no theme style, explicit noFill vertical borders, no overlaid vertical lines, vertical centering)."""
    issues: list[Issue] = []
    ns = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
    bad_fills = ('a:solidFill', 'a:gradFill', 'a:pattFill', 'a:blipFill')
    for s_idx, slide in enumerate(prs.slides, start=1):
        all_sh = list(_iter_shapes_flat(slide.shapes))
        tbl_boxes: list[tuple[float, float, float, float]] = []
        for sh in all_sh:
            if not getattr(sh, 'has_table', False):
                continue
            tx0 = sh.left / 914400.0
            ty0 = sh.top / 914400.0
            tx1 = tx0 + sh.width / 914400.0
            ty1 = ty0 + sh.height / 914400.0
            tbl_boxes.append((tx0, ty0, tx1, ty1))
            tbl = sh.table
            tblPr = tbl._tbl.find('a:tblPr', ns)
            has_theme_style = tblPr is not None and tblPr.find('a:tableStyleId', ns) is not None
            has_vert_border = False
            missing_vcenter = False
            for row in tbl.rows:
                for cell in row.cells:
                    tcPr = cell._tc.find('a:tcPr', ns)
                    if tcPr is None or tcPr.get('anchor') != 'ctr':
                        missing_vcenter = True
                    if tcPr is None:
                        has_vert_border = True
                    else:
                        for side in ('a:lnL', 'a:lnR'):
                            ln = tcPr.find(side, ns)
                            if (
                                ln is None
                                or ln.find('a:noFill', ns) is None
                                or any(ln.find(bf, ns) is not None for bf in bad_fills)
                            ):
                                has_vert_border = True
            if has_theme_style:
                issues.append(Issue('FAIL', 'L1-18', s_idx, '表に既定テーマスタイル（tableStyleId）が残っています（Booktabs基準：テーマ罫線を除去）'))
            if has_vert_border:
                issues.append(Issue('FAIL', 'L1-18', s_idx, '表の左右罫線に明示的な noFill がないか縦罫線が含まれています（Booktabs基準：縦罫線ゼロ）'))
            if missing_vcenter:
                issues.append(Issue('FAIL', 'L1-18', s_idx, '表セルに上下中央揃え（vertical_anchor=MIDDLE / anchor="ctr"）が未設定の箇所があります'))
        # Check for vertical connector / hairline rect overlaid across any table interior
        if tbl_boxes:
            for sh in all_sh:
                if getattr(sh, 'has_table', False):
                    continue
                x0 = sh.left / 914400.0
                y0 = sh.top / 914400.0
                w = sh.width / 914400.0
                h = sh.height / 914400.0
                if w <= 0.05 and h >= 0.40:
                    cx = x0 + w / 2.0
                    for tx0, ty0, tx1, ty1 in tbl_boxes:
                        if (tx0 + 0.08) < cx < (tx1 - 0.08) and min(y0 + h, ty1) - max(y0, ty0) >= 0.35:
                            issues.append(Issue('FAIL', 'L1-18', s_idx, '表の内部に縦罫線（コネクタ／細線）が重ねて描画されています（Booktabs基準：縦罫線ゼロ）'))
                            break
    return issues


def _shape_fill_luminance(sh) -> float | None:
    """Return relative luminance [0,1] if shape has an explicit solid sRGB fill, else None."""
    try:
        ns = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
        spPr = sh._element.find('.//p:spPr', {'p': 'http://schemas.openxmlformats.org/presentationml/2006/main'})
        if spPr is None:
            return None
        sf = spPr.find('a:solidFill', ns)
        if sf is None:
            return None
        clr = sf.find('a:srgbClr', ns)
        if clr is None or not clr.get('val'):
            return None
        hx = clr.get('val')
        r, g, b = int(hx[0:2], 16) / 255.0, int(hx[2:4], 16) / 255.0, int(hx[4:6], 16) / 255.0
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    except Exception:
        return None


def _visible_text(txt: str) -> str:
    """Strip whitespace and Unicode format chars (Cf, e.g. ZWSP U+200B) so invisible decoys are rejected."""
    import unicodedata

    return ''.join(ch for ch in (txt or '') if not ch.isspace() and unicodedata.category(ch) != 'Cf')


def _shape_has_visible_line(sh) -> bool:
    try:
        ns = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
        spPr = sh._element.find('.//p:spPr', {'p': 'http://schemas.openxmlformats.org/presentationml/2006/main'})
        if spPr is None:
            return False
        ln = spPr.find('a:ln', ns)
        if ln is None or ln.find('a:noFill', ns) is not None:
            return False
        return any(ln.find(tag, ns) is not None for tag in ('a:solidFill', 'a:gradFill', 'a:pattFill'))
    except Exception:
        return False


def _solid_fill_is_invisible(sf, ns: dict[str, str]) -> bool:
    """Return True if a DrawingML a:solidFill renders as invisible/near-white on a light slide canvas."""
    if sf is None:
        return False
    # Check alpha transparency (< 20% opacity = val < 20000 in DrawingML 1/100000 units)
    for child in sf:
        alpha = child.find('a:alpha', ns)
        if alpha is not None:
            try:
                if int(alpha.get('val', '100000')) < 20000:
                    return True
            except ValueError:
                pass
    sc = sf.find('a:schemeClr', ns)
    if sc is not None:
        return sc.get('val') in ('bg1', 'lt1', 'bg2', 'lt2')
    srgb = sf.find('a:srgbClr', ns)
    if srgb is not None and srgb.get('val'):
        hx = srgb.get('val')
        try:
            rr, gg, bb = int(hx[0:2], 16) / 255.0, int(hx[2:4], 16) / 255.0, int(hx[4:6], 16) / 255.0
            rlum = 0.2126 * rr + 0.7152 * gg + 0.0722 * bb
            return rlum >= 0.84
        except ValueError:
            return False
    return False


def _run_effective_pt(r, para, sh, ns: dict[str, str]) -> float:
    """Resolve effective font size (pt) through rPr -> pPr/defRPr -> lstStyle/lvl1pPr/defRPr."""
    if r.font.size is not None:
        return float(r.font.size.pt)
    for el in (
        para._p.find('a:pPr/a:defRPr', ns),
        sh._element.find('.//a:lstStyle/a:lvl1pPr/a:defRPr', ns),
    ):
        if el is not None and el.get('sz'):
            try:
                return int(el.get('sz')) / 100.0
            except ValueError:
                pass
    return 10.5


def _run_is_invisible(r, para, sh, ns: dict[str, str], on_dark_bg: bool) -> bool:
    """Return True if a run renders as invisible (tiny <4pt, transparent alpha<20%, or near-white/bg1/bg2 on light bg)."""
    if _run_effective_pt(r, para, sh, ns) < 4.0:
        return True
    rPr = r._r.find('a:rPr', ns)
    sf = rPr.find('a:solidFill', ns) if rPr is not None else None
    if sf is None:
        p_def = para._p.find('a:pPr/a:defRPr', ns)
        sf = p_def.find('a:solidFill', ns) if p_def is not None else None
    if sf is None:
        lst_def = sh._element.find('.//a:lstStyle/a:lvl1pPr/a:defRPr', ns)
        sf = lst_def.find('a:solidFill', ns) if lst_def is not None else None
    if sf is None:
        return False
    if on_dark_bg:
        # On dark backgrounds, only alpha < 20% makes text invisible
        for child in sf:
            alpha = child.find('a:alpha', ns)
            if alpha is not None:
                try:
                    if int(alpha.get('val', '100000')) < 20000:
                        return True
                except ValueError:
                    pass
        return False
    return _solid_fill_is_invisible(sf, ns)


def _shape_text_is_invisible_white(sh) -> bool:
    """Return True if all visible text runs are invisible (tiny <4pt, transparent, or near-white/bg1/bg2 on light bg)."""
    if not getattr(sh, 'has_text_frame', False):
        return False
    lum = _shape_fill_luminance(sh)
    on_dark_bg = lum is not None and lum < 0.70
    ns = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
    run_invisible = []
    for para in sh.text_frame.paragraphs:
        if para.runs:
            for r in para.runs:
                if not _visible_text(r.text):
                    continue
                run_invisible.append(_run_is_invisible(r, para, sh, ns, on_dark_bg))
        elif _visible_text(para.text):
            p_def = para._p.find('a:pPr/a:defRPr', ns)
            sf = p_def.find('a:solidFill', ns) if p_def is not None else None
            run_invisible.append((not on_dark_bg) and _solid_fill_is_invisible(sf, ns))
    return bool(run_invisible) and all(run_invisible)


def _estimate_rendered_text_h(sh) -> float:
    """Estimate actual rendered text height (inches) inside a textbox shape, ignoring blank padding, Cf chars, and invisible/sub-4pt runs."""
    if not getattr(sh, 'has_text_frame', False):
        return 0.0
    if _shape_text_is_invisible_white(sh):
        return 0.0
    lum = _shape_fill_luminance(sh)
    on_dark_bg = lum is not None and lum < 0.70
    ns = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
    w_in = max(sh.width / 914400.0 - 0.16, 0.3)
    h_in = sh.height / 914400.0
    total_h = 0.0
    for para in sh.text_frame.paragraphs:
        if para.runs:
            vis_runs = [r for r in para.runs if _visible_text(r.text) and not _run_is_invisible(r, para, sh, ns, on_dark_bg)]
            if not vis_runs:
                continue
            ptxt = ''.join(r.text for r in vis_runs)
            pts = [_run_effective_pt(r, para, sh, ns) for r in vis_runs]
        else:
            ptxt = para.text or ''
            if not _visible_text(ptxt):
                continue
            pts = [10.5]
        font_pt = max(pts) if pts else 10.5
        if font_pt < 4.0:
            continue
        ls = float(para.line_spacing) if isinstance(para.line_spacing, (int, float)) and para.line_spacing > 0 else 1.22
        sa_in = (para.space_after.pt / 72.0) if para.space_after is not None else 0.04
        for sub in ptxt.splitlines() or ['']:
            vis_sub = _visible_text(sub)
            eff_w = sum((0.95 if ord(ch) > 127 else 0.55) * font_pt / 72.0 for ch in vis_sub)
            nlines = max(1, int(eff_w / w_in) + (1 if eff_w > w_in and (eff_w % w_in) > 0.02 else 0))
            total_h += nlines * (font_pt * ls / 72.0)
        total_h += sa_in
    return min(h_in, max(total_h + 0.06, 0.16 if total_h > 0 else 0.0))


def check_layout_craftsmanship(prs) -> list[Issue]:
    """L1-19: Detect double horizontal rules (<0.28in apart), hollow panel boxes, and content-aware whitespace imbalance."""
    issues: list[Issue] = []
    sw = prs.slide_width / 914400.0
    for s_idx, slide in enumerate(prs.slides, start=1):
        hrules: list[tuple[float, float, float]] = []  # (y, x0, x1)
        has_footer_rule = False
        is_toc_slide = False
        has_structured_body = False
        body_spans: list[tuple[float, float]] = []  # content-aware (y0, y1) inside body canvas [1.22, 6.42]
        bg_panels: list[tuple[float, float, float, float]] = []  # light-fill or outline-only panel/callout rects
        body_text_boxes: list[tuple[float, float, float, float, float]] = []  # (x0, y0, x1, y1, filled_h)

        for sh in _iter_shapes_flat(slide.shapes):
            x0 = sh.left / 914400.0
            y0 = sh.top / 914400.0
            w = sh.width / 914400.0
            h = sh.height / 914400.0
            x1 = x0 + w
            y1 = y0 + h
            txt = shape_text(sh)
            vis_txt = _visible_text(txt)
            if getattr(sh, 'name', '') == 'toc-jump':
                is_toc_slide = True
            if w >= 8.0 and h <= 0.06 and abs(y0 - 6.89) <= 0.12:
                has_footer_rule = True
            if w >= sw * 0.25 and h <= 0.055:
                hrules.append((y0 + h / 2.0, x0, x1))
            elif getattr(sh, 'has_table', False) and w >= sw * 0.25:
                hrules.append((y0, x0, x1))

            if not (1.22 <= y0 < 6.40 and y1 <= 6.48 and w >= 0.25):
                continue

            if getattr(sh, 'has_table', False):
                has_structured_body = True
                body_spans.append((max(1.22, y0), min(6.42, y1)))
            elif sh.shape_type == 13:  # picture
                has_structured_body = True
                body_spans.append((max(1.22, y0), min(6.42, y1)))
            elif sh.shape_type == 1 and h >= 0.15:  # auto-shape rect/bar
                lum = _shape_fill_luminance(sh)
                has_ln = _shape_has_visible_line(sh)
                if lum is None and not has_ln:
                    # Invisible no-fill/no-line rect: NEVER count as content!
                    pass
                elif w >= 2.8 and h >= 0.65 and ((lum is not None and lum >= 0.85) or (lum is None and has_ln)):
                    # Light-fill OR outline-only surface panel/callout: check for hollow interior; never count raw box as filled content
                    has_structured_body = True
                    bg_panels.append((x0, y0, x1, y1))
                elif not vis_txt and lum is not None and lum < 0.85:
                    # Colored chart bar / diagram box
                    has_structured_body = True
                    body_spans.append((max(1.22, y0), min(6.42, y1)))
            if getattr(sh, 'has_text_frame', False) and vis_txt and h >= 0.14:
                filled_h = _estimate_rendered_text_h(sh)
                if filled_h > 0:
                    anchor = getattr(sh.text_frame, 'vertical_anchor', None)
                    if anchor == MSO_ANCHOR.MIDDLE:
                        cy = (y0 + y1) / 2.0
                        ty0 = max(1.22, cy - filled_h / 2.0)
                        ty1 = min(6.42, cy + filled_h / 2.0)
                    else:
                        ty0 = max(1.22, y0)
                        ty1 = min(6.42, y0 + filled_h + 0.10)
                    body_spans.append((ty0, ty1))
                    body_text_boxes.append((x0, ty0, x1, ty1, filled_h))

        # 1. Double horizontal rule detection (< 0.28in apart)
        hrules.sort(key=lambda t: t[0])
        double_hit = False
        for i in range(len(hrules)):
            ya, ax0, ax1 = hrules[i]
            for j in range(i + 1, len(hrules)):
                yb, bx0, bx1 = hrules[j]
                dy = yb - ya
                if dy >= 0.28:
                    break
                if dy > 0.015:
                    ov = min(ax1, bx1) - max(ax0, bx0)
                    if ov >= 2.5:
                        issues.append(
                            Issue(
                                'FAIL',
                                'L1-19',
                                s_idx,
                                f'水平罫線が二重に近接しています（y={ya:.2f}in と y={yb:.2f}in、間隔 {dy:.2f}in < 0.28in）',
                            )
                        )
                        double_hit = True
                        break
            if double_hit:
                break

        # 2. Hollow panel/callout check (light-fill rect >= 1.80in tall with < 32% vertical text fill)
        if not is_toc_slide and s_idx > 1:
            for rx0, ry0, rx1, ry1 in bg_panels:
                rh = ry1 - ry0
                if rh < 1.80:
                    continue
                inner_bots: list[float] = []
                inner_tops: list[float] = []
                for tx0, ty0, tx1, ty1, _ in body_text_boxes:
                    cx = (tx0 + tx1) / 2.0
                    cy = (ty0 + ty1) / 2.0
                    if rx0 <= cx <= rx1 and ry0 <= cy <= ry1:
                        inner_tops.append(ty0)
                        inner_bots.append(ty1)
                if inner_tops:
                    used_h = max(inner_bots) - min(inner_tops)
                    fill_ratio = used_h / rh
                    if fill_ratio < 0.32:
                        issues.append(
                            Issue(
                                'FAIL',
                                'L1-19',
                                s_idx,
                                f'パネル／要点枠の内部が過度に空洞です（高さ{rh:.2f}inに対し本文充填率 {fill_ratio * 100:.0f}% < 32%）',
                            )
                        )
                        break

        # 3. Content-aware whitespace balance check (applies to rendered deck body slides with footer rule)
        if has_footer_rule and not is_toc_slide and s_idx > 1 and body_spans:
            body_spans.sort()
            merged: list[list[float]] = [[body_spans[0][0], body_spans[0][1]]]
            for y0, y1 in body_spans[1:]:
                if y0 <= merged[-1][1] + 0.08:
                    merged[-1][1] = max(merged[-1][1], y1)
                else:
                    merged.append([y0, y1])
            for a, b in zip(merged, merged[1:]):
                gap = b[0] - a[1]
                if gap > 1.35:
                    issues.append(
                        Issue(
                            'FAIL',
                            'L1-19',
                            s_idx,
                            f'本文ブロック間に過大な空白帯（{gap:.2f}in）が生じています（下端固定ではなく直下配置してください）',
                        )
                    )
                    break
            max_bot = merged[-1][1]
            trailing_in = max(0.0, 6.38 - max_bot)
            blank_ratio = trailing_in / (6.38 - 1.28)
            if (has_structured_body and blank_ratio > 0.54) or trailing_in > 2.65:
                issues.append(
                    Issue(
                        'FAIL',
                        'L1-19',
                        s_idx,
                        f'本文下部の空白比率が過大です（下部余白 {trailing_in:.2f}in / {blank_ratio * 100:.0f}%）。縦配分または補足要素を見直してください',
                    )
                )
    return issues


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

        # PL table with negative cost + missing vertical centering + tiny font (L1-04, L1-09)
        tbl_shape = s.shapes.add_table(2, 2, Inches(0.5), Inches(3.0), Inches(4.0), Inches(1.2))
        tbl_shape.table.cell(0, 0).text = '項目'
        tbl_shape.table.cell(0, 1).text = '金額'
        tbl_shape.table.cell(1, 0).text = '売上原価'
        c_tiny = tbl_shape.table.cell(1, 1)
        r_tiny = c_tiny.text_frame.paragraphs[0].add_run()
        r_tiny.text = '▲120百万円'
        r_tiny.font.size = Pt(7.5)

        # Cover AI-slop metadata: floating mini-bar + pipe eyebrow + page count (L1-02, L1-10)
        hbar = s.shapes.add_shape(1, Inches(0.85), Inches(1.50), Inches(0.90), Inches(0.035))
        hbar.fill.solid()
        hbar.fill.fore_color.rgb = RGBColor(0x2B, 0x5B, 0x84)
        tb_cov = s.shapes.add_textbox(Inches(0.85), Inches(1.70), Inches(10.0), Inches(0.8))
        tb_cov.text_frame.text = '投資委員会資料 | 案件番号 2026-001 | 審議事項\n本編 20頁 ／ 補足資料 5頁'

        # 1b. Second slide with KPI dashboard card slop (L1-08) + count-quantifier heading (L1-02) + CSS border-left cards (L1-10) + mid-sentence lead break (L1-11)
        s_kpi = prs.slides.add_slide(blank)
        h_cnt = s_kpi.shapes.add_textbox(Inches(0.6), Inches(0.35), Inches(6.0), Inches(0.4))
        h_cnt.text_frame.text = '3段階の実行ロードマップ'
        tb_lead = s_kpi.shapes.add_textbox(Inches(0.6), Inches(0.75), Inches(11.5), Inches(0.75))
        tb_lead.text_frame.text = '全国の主要拠点を中心に、\n2業態で展開している。全区画が賃借である。'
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
        # Two CSS border-left accent-bar cards on right side (L1-10)
        for idx_b in range(2):
            y_b = Inches(1.8 + idx_b * 1.6)
            card = s_kpi.shapes.add_shape(1, Inches(7.5), y_b, Inches(4.5), Inches(1.2))
            card.fill.solid()
            card.fill.fore_color.rgb = RGBColor(0xF1, 0xF5, 0xF9)
            bar = s_kpi.shapes.add_shape(1, Inches(7.5), y_b, Inches(0.07), Inches(1.2))
            bar.fill.solid()
            bar.fill.fore_color.rgb = RGBColor(0x1D, 0x4E, 0xD8)

        # Add internal English jargon on Japanese slide (L1-02 WARN)
        jargon_tb = s.shapes.add_textbox(Inches(0.6), Inches(6.2), Inches(6.0), Inches(0.4))
        jargon_tb.text_frame.text = 'Atomic A-01 の状態は draft_by_ai です'
        prs.save(bad_path)
        bad_issues = lint_pptx(bad_path, audience='external', external_names=['テスト社'])
        rules_hit = {i.rule for i in bad_issues}
        sevs = Counter(i.severity for i in bad_issues)
        expected_rules = {'L1-01', 'L1-02', 'L1-03', 'L1-04', 'L1-05', 'L1-06', 'L1-08', 'L1-09', 'L1-10', 'L1-11'}
        missing = expected_rules - rules_hit
        if missing:
            print(f'SELFTEST FAILED: missing rules {missing}, got {bad_issues}', file=sys.stderr)
            return 1
        meta_hits = [i for i in bad_issues if i.rule == 'L1-02' and ('会話指示' in i.message or '構成ガイド' in i.message)]
        if len(meta_hits) < 2:
            print(f'SELFTEST FAILED: conversational meta-heading check did not fire: {bad_issues}', file=sys.stderr)
            return 1
        cnt_hits = [i for i in bad_issues if i.rule == 'L1-02' and '個数表記' in i.message]
        if not cnt_hits:
            print(f'SELFTEST FAILED: count-quantifier heading check did not fire: {bad_issues}', file=sys.stderr)
            return 1
        cov_hits = [i for i in bad_issues if i.rule == 'L1-02' and ('ページ数メタデータ' in i.message or 'パイプ区切りメタ帯' in i.message)]
        if len(cov_hits) < 2:
            print(f'SELFTEST FAILED: cover slop check did not fire: {bad_issues}', file=sys.stderr)
            return 1
        hbar_hits = [i for i in bad_issues if i.rule == 'L1-10' and '短い飾り横線' in i.message]
        if not hbar_hits:
            print(f'SELFTEST FAILED: floating horizontal mini-bar check did not fire: {bad_issues}', file=sys.stderr)
            return 1
        jargon_hits = [i for i in bad_issues if i.rule == 'L1-02' and ('内部管理の英語キー' in i.message or '内部設計の英語ラベル' in i.message)]
        if len(jargon_hits) < 2:
            print(f'SELFTEST FAILED: internal jargon check did not fire: {bad_issues}', file=sys.stderr)
            return 1

        # 2. Clean deck should produce 0 issues (including centered table & single highlight metric)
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
        from lxml import etree as _et
        from pptx.oxml.ns import qn as _qn
        _tPr = tbl2.table._tbl.tblPr
        _sid = _tPr.find(_qn('a:tableStyleId'))
        if _sid is not None:
            _tPr.remove(_sid)
        for r_idx, vals in enumerate([('項目', '金額（百万円）'), ('売上原価', '120')]):
            for c_idx, v in enumerate(vals):
                cell = tbl2.table.cell(r_idx, c_idx)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                _tcPr = cell._tc.get_or_add_tcPr()
                for _side in ('a:lnL', 'a:lnR'):
                    _old = _tcPr.find(_qn(_side))
                    if _old is not None:
                        _tcPr.remove(_old)
                    _ln = _et.SubElement(_tcPr, _qn(_side))
                    _et.SubElement(_ln, _qn('a:noFill'))
                rr = cell.text_frame.paragraphs[0].add_run()
                rr.text = v
                rr.font.size = Pt(10.5)
        s2_b = prs2.slides.add_slide(prs2.slide_layouts[6])
        h_ok = s2_b.shapes.add_textbox(Inches(0.6), Inches(0.4), Inches(6.0), Inches(0.5))
        h_ok.text_frame.text = '直近3期の業績推移'
        single_kpi = s2_b.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(3.0), Inches(1.2))
        rp = single_kpi.text_frame.paragraphs[0].add_run()
        rp.text = '+1.2億円'
        rp.font.size = Pt(26)
        prs2.save(clean_path)

        clean_issues = lint_pptx(clean_path, audience='external', external_names=['テスト社'])
        if clean_issues:
            print(f'SELFTEST FAILED: clean deck had issues: {clean_issues}', file=sys.stderr)
            return 1

        # L1-12: Exercise actual text frames and cells, including the exclusions.
        actor_path = os.path.join(tmp, 'actors.pptx')
        deck = Presentation()
        cover = deck.slides.add_slide(deck.slide_layouts[6])
        cover.shapes.add_textbox(0, 0, Inches(8), Inches(1)).text = '設備を取得する'
        divider = deck.slides.add_slide(deck.slide_layouts[2])
        divider.shapes.title.text = '設備を取得する'
        page = deck.slides.add_slide(deck.slide_layouts[6])
        table = page.shapes.add_table(1, 3, 0, Inches(3), Inches(9), Inches(1)).table
        table.cell(0, 0).text = '増資とTOBで63%を取得し、上限を定める（A社試算）。'
        table.cell(0, 1).text = '17.50億円'
        table.cell(0, 2).text = '取得対価'
        page.shapes.add_textbox(0, Inches(2), Inches(8), Inches(1)).text = '売主 → 2月に設備を取得'
        page.shapes.add_textbox(0, Inches(1), Inches(9), Inches(1)).text = (
            'A社は業績を推計しており、顧客が離れる前に事業を取得できるかを見極める。'
            '2月分の一部は売掛金と相殺した。2/16には銀行から17.50億円を追加で借りた。'
        )
        page.shapes.add_textbox(0, Inches(5), Inches(9), Inches(1)).text = '出典：設備を取得した経緯'
        deck.save(actor_path)
        hits = [i for i in lint_pptx(actor_path, actors=['A社', '銀行', '売主']) if i.rule == 'L1-12']
        assert len(hits) == 5 and all(i.slide == 3 and i.severity == 'WARN' for i in hits), hits
        for hit, fragment in zip(hits, ['誰の顧客', '誰への売掛金', '17.50億円', '表1行1列', '矢印']):
            assert fragment in hit.message, hits
        for text in [
            '増資とTOBで63%を二段階で取得し、銀行保証ゼロとする',
            '2003年に会社分割で設立し、2008年に上場した会社である',
            'B社とC社は63%しか取得しておらず37%が残る',
            '2社同時に買取請求が起きた場合の流出は9億円',
            '銀行から\n17億円借入', '2月に設備を取得', '対象会社の株式を取得する',
            '売主に請求した', '債務を保証する', '決済の可否を判断する',
        ]:
            assert action_warnings(text, actor_pattern(None), '本文', 2), text
        for text in [
            'A社の判断で事業を取得した',
            '当社は銀行から17億円を借りた。対象会社が売主に代金を支払った。',
            'A社がB社からC社株式の63%を取得する', 'A社 →（設備）→ B社',
            'A社がB社への売掛金と購入債務を相殺した', '当社の顧客が離反した',
            '用語の意味\n買収：株式を取得すること', '相殺とは債権と債務を相殺すること',
            '代金を当社が回収', '当社が\n売主から設備を取得した', '初期費用1億円を2年回収',
            '※出典：株式を取得した経緯', '取得比率', '借入', '15.83億円',
        ]:
            assert not action_warnings(text, actor_pattern(None), '本文', 2), text
        custom = actor_pattern([' A+B ', '銀行', ''])
        assert not action_warnings('A+Bは銀行から借りた', custom, '本文', 2)
        assert action_warnings('ABは銀行から借りた', custom, '本文', 2)

        # L1-12: Inherit only an unambiguous subject in the same passage.
        default = actor_pattern(None)
        for passage in [
            'XYZは調査を始めた。設備を取得した。', '当社はTOBを決議した。設備を取得した。',
            'テストサンプルは投資を決定した。\n翌月には、銀行から資金を借りた。',
            '当社は銀行から資金を借りた。設備を取得した。',
            '当社は契約を承認した。\v売主に代金を支払った。',
            '当社は設備を取得した。当社は契約を承認した。',
        ]:
            assert not action_warnings(passage, default, 'リード文・見出し', 2), passage
        assert not action_warnings('A+Bは調査を始めた。出資を決定した。', custom, '本文', 2)
        for passage in [
            '当社は調査を始めた。・設備を取得した。',
            '当社は調査を始めた。\n設備を取得した。',
            '当社は調査を始めた。一方、設備を取得した。',
            'A社はB社と合意した。C社に送金した。', '当社はA社から資金を借りた。B社に送金した。',
            '当社は調査を始めた。B社からC社に送金した。',
            'A社は出資を決めた。17億円を借りた。',
            '当社はB社の株式を譲渡した。', '当社は債権と債務を相殺した。',
            '当社は調査を始めた。売主 → 2月に設備を取得',
            '当社は調査を始めた。調査が終わった。設備を取得した。',
        ]:
            assert action_warnings(passage, default, '本文', 2), passage
        assert action_warnings('当社は調査を始めた。設備を取得した。', default, '表1行1列', 2)
        repeated = action_warnings('XYZは調査した。XYZは契約した。XYZは投資した。', default, '本文', 2)
        assert len(repeated) == 1 and '3文' in repeated[0].message, repeated

        frame = page.shapes.add_textbox(0, 0, Inches(9), Inches(1)).text_frame
        frame.text = '当社は調査を始めた。\n設備を取得した。'
        assert not action_warnings(action_text(frame), default, 'リード文・見出し', 2)
        frame.paragraphs[1].level = 1
        assert action_warnings(action_text(frame), default, 'リード文・見出し', 2)

        # L1-13: Place footnotes first in the XML, last on screen. Check each symbol separately.
        refs = Presentation()
        refs.slides.add_slide(refs.slide_layouts[6])

        def ref_slide(lead, note=''):
            slide = refs.slides.add_slide(refs.slide_layouts[6])
            if note:
                slide.shapes.add_textbox(0, Inches(6), Inches(9), Inches(1)).text = note
            slide.shapes.add_textbox(0, Inches(1), Inches(9), Inches(1)).text = lead
            return slide

        ref_slide('物流KPIを調べ、XYZが交渉する。', 'XYZは当社を指す。KPIは重要業績評価指標を指す。')
        ref_slide('設備はX社の拠点に残った。', 'X社は販売先、XA社は仕入先。')
        ref_slide('X社への売掛金④を購入債務⑦と相殺し、売掛金⑤を回収した。',
                  '④・⑤は調査委員会が付した売買番号、⑦は自社保有設備を指す。')
        s = ref_slide('④の金額とXA社の関係を確認する。TOBと特別調査委員会の詳細はp.6を参照。')
        s.shapes.add_textbox(0, Inches(3), Inches(8), Inches(1)).text = 'スライド7の算式を使用'
        ref_slide('公開買付け（TOB）を検討する。', '特別調査委員会とは、取引を調査する組織をいう。')
        ref_slide('①はじめに　② 会社概要　③ 業績推移。TOBの条件はp.6を参照。')
        s = ref_slide('Y社への支払いと⑳の入金を確認する。')
        s.shapes.add_textbox(0, 0, Inches(9), Inches(.5)).text = '仕入先のY社と最後の入金（⑳）'
        ref_slide('売主のA社、B社（買主）、販売先（Z社）、代理店のYA社。')
        ref_slide('資金の回収。F-02の条件を確認する。F-02は最終契約を指す。')
        ref_slide('X社とA社の取引。「取引先の一覧」を参照。', '出典：報告書 p.12')
        ref_slide('取引先の一覧')
        ref_path = os.path.join(tmp, 'refs.pptx')
        refs.save(ref_path)
        findings = [i for i in lint_pptx(ref_path) if i.rule == 'L1-13']
        expected = {
            2: ['「KPI」', '「XYZ」'], 3: ['「X社」'], 4: ['「④」', '「⑦」', '「⑤」'],
            5: ['「TOB」', '「特別調査委員会」', '後のp.6を参照', '後のp.7を参照'],
            10: ['「F-02」'], 11: ['後のp.12を参照'],
        }
        assert len(findings) == sum(map(len, expected.values())), findings
        for page, fragments in expected.items():
            for fragment in fragments:
                assert any(i.slide == page and fragment in i.message for i in findings), (page, fragment, findings)
        assert all(i.severity == 'WARN' and (i.slide > 4 or '下部・脚注' in i.message) for i in findings)
        assert all('p.6' in i.message for i in findings if '「TOB」' in i.message or '「特別調査委員会」' in i.message)
        for symbol in ['X社', 'XA社', 'Y社', 'YA社', 'Z社', 'A社', 'B社', '①', '⑳']:
            hits = reference_warnings([ReadingBlock(2, 0, 0, f'{symbol}の取引を確認する。', True)], 2)
            assert len(hits) == 1 and '定義が見つかりません' in hits[0].message, (symbol, hits)
        assert not reference_warnings([
            ReadingBlock(2, 0, 0, 'ABC社の業績。① 調査、② 交渉、③ 契約', True),
            ReadingBlock(2, 1, 0, 'p.4〜8、24', False),
            ReadingBlock(2, 2, 0, '④と⑤は取引の番号。⑦：設備の購入費。', False),
            ReadingBlock(3, 0, 0, '売掛金④・⑤と設備代金⑦の関係', True),
            ReadingBlock(4, 0, 0, '⑧は4月の売掛金。売掛金⑧の入金日を確認する。', True),
            ReadingBlock(5, 0, 0, '入金先は販売先のX社。公開買付け（TOB）を提案した。', True),
            ReadingBlock(6, 0, 0, 'X社がTOBに応じた。', True),
        ], 24)

        # 3. L1-07 pdffonts parser unit check
        sample_pdffonts = (
            "name                                 type              encoding         emb sub uni object ID\n"
            "------------------------------------ ----------------- ---------------- --- --- --- ---------\n"
            "ABCDEF+NotoSansJP-Regular            CID TrueType      Identity-H       yes yes yes     10  0\n"
            "GHIJKL+DejaVuSans                    TrueType          WinAnsi          yes yes yes     12  0\n"
        )
        parsed = parse_pdffonts_output(sample_pdffonts)
        assert parsed == ['NotoSansJP-Regular', 'DejaVuSans'], f'pdffonts parse mismatch: {parsed}'

        # L1-14: the same wording elsewhere must not hide a changed lead.
        draft = Presentation()
        draft.slides.add_slide(draft.slide_layouts[6])
        page = draft.slides.add_slide(draft.slide_layouts[6])
        group = page.shapes.add_group_shape()
        for name, label in [('approved-title', '売上\n推移'), ('approved-lead', '前期比  増収')]:
            box = group.shapes.add_textbox(0, 0, Inches(4), Inches(1))
            box.name, box.text = name, label
        row = dict(page=2, title='売上推移', lead='前期比増収')
        assert not approved_copy_issues(draft, [row])
        page.shapes.add_textbox(0, 0, Inches(4), Inches(1)).text = row['lead']
        box.text = '前期比減収'
        result = approved_copy_issues(draft, [row])
        assert len(result) == 1 and result[0].severity == 'FAIL' and 'approved-lead' in result[0].message
        box.name = 'approved-title'
        assert len(approved_copy_issues(draft, [row])) == 2
        assert approved_copy_issues(draft, [dict(row, page=3)])[0].rule == 'L1-14'
        for invalid in ([], [row, row], [dict(row, page=True)], [dict(row, lead=' ')], [{}]):
            try:
                approved_copy_issues(draft, invalid)
            except ValueError:
                continue
            raise AssertionError(invalid)

        # L1-15 / L1-19 built-in selftest checks
        l15_facts = {'F1': {'id': 'F1', 'number': 60, 'unit': '件', 'value': '60件'}}
        l15_pages = [{
            'page': 2, 'role': '事実', 'title': '全国99,999施設', 'message': '基準は9999〜20時間',
            'bullets': [], 'fact_ids': ['F1'],
            'visual': {'type': '表', 'table': {'headers': ['項目', '単価'], 'rows': [{'cells': ['A', '1枚9999円']}]}},
        }]
        l15_hits = [i for i in prose_number_issues(l15_pages, l15_facts) if i.severity == 'FAIL']
        assert len(l15_hits) >= 3, f'L1-15 selftest failed: {l15_hits}'
        l19_prs = Presentation()
        l19_prs.slide_width = Inches(13.333)
        l19_prs.slide_height = Inches(7.5)
        l19_s = l19_prs.slides.add_slide(l19_prs.slide_layouts[6])
        l19_s.shapes.add_shape(1, Inches(0.55), Inches(1.20), Inches(4.5), Inches(0.015))
        l19_s.shapes.add_shape(1, Inches(0.55), Inches(1.30), Inches(4.5), Inches(0.04))
        assert any(i.rule == 'L1-19' and i.severity == 'FAIL' for i in check_layout_craftsmanship(l19_prs))

        print(f'selftest ok (bad: {sevs["FAIL"]} FAIL / {sevs["WARN"]} WARN covering {sorted(rules_hit)}; clean: 0 issues; L1-07 parser ok; L1-12/L1-13/L1-14/L1-15/L1-18/L1-19 checks ok)')
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description='Layer-1 mechanical linter for PPTX decks.')
    ap.add_argument('pptx', nargs='?', help='Path to .pptx file')
    ap.add_argument('--deck-type', choices=['general','understanding','explanation'], default='general')
    ap.add_argument('--input', help='Input YAML with approved_pages')
    ap.add_argument('--output', help='Output YAML for the rendered deck')
    ap.add_argument('--assets', help='Directory with catalog.yaml and source PDFs')
    ap.add_argument('--audience', choices=['internal', 'external'], default='internal')
    ap.add_argument('--external-names', default='', help='Comma-separated counterparty names to check honorifics')
    ap.add_argument('--approved-copy', help='JSON list of approved page, title and lead values')
    ap.add_argument('--actors', default='', help='Comma-separated actor names for L1-12 (default: company names and roles)')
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
        deck_type=args.deck_type,
        external_names=names,
        actors=args.actors.split(','),
        max_chars=args.max_chars,
        max_bullet_chars=args.max_bullet_chars,
        max_accent_colors=args.max_colors,
    )
    prs = Presentation(args.pptx)
    stamp = prs.core_properties.comments or ''
    if stamp.startswith('deck-v1:') or args.input or args.output:
        from contract import digest, fingerprint
        from pathlib import Path
        import validate as _val_mod
        if not stamp.endswith(':' + fingerprint(prs)):
            issues.append(Issue('FAIL', 'L1-14', 0, '生成後に本文・図表・位置が変更されました'))
        if args.input or args.output:
            if not (args.input and args.output):
                ap.error('--input と --output を一緒に指定してください')
            try:
                prev_quiet = getattr(_val_mod, '_QUIET_LINT', False)
                _val_mod._QUIET_LINT = True
                try:
                    inp_doc, doc = _val_mod.load_pair(Path(args.input), Path(args.output), True, Path(args.assets) if args.assets else None)
                finally:
                    _val_mod._QUIET_LINT = prev_quiet
                if not stamp.startswith('deck-v1:' + digest(doc['data']['pages']) + ':'):
                    raise ValueError('承認時の原稿とPPTXが一致しません')
                ev = inp_doc.get('data', {}).get('evidence') or doc.get('data', {}).get('evidence') or {}
                if ev:
                    f_map = {f['id']: f for f in ev.get('facts', [])}
                    q_map = {q['id']: q for q in ev.get('questions', [])}
                    st = inp_doc.get('data', {}).get('story') or doc.get('data', {}).get('story') or {}
                    c_map = {c['id']: c for c in st.get('claims', [])}
                    is_v2_ev = (
                        doc.get('schema_version') == '2.0'
                        or inp_doc.get('schema_version') == '2.0'
                        or any(k in ev for k in ('domain_pack', 'orientation', 'scope_decisions', 'cross_links'))
                    )
                    issues.extend(prose_number_issues(doc['data']['pages'], f_map, q_map, c_map, evidence=ev, strict_bullets=is_v2_ev))
                    issues.extend(editorial_text_integrity_issues(doc['data']['pages'], evidence=ev, gaps=doc.get('data', {}).get('gaps')))
                    issues.extend(headline_chart_issues(doc['data']['pages'], f_map))
            except (ValueError, KeyError, OSError) as exc:
                msg_e = str(exc)
                m_rule = re.search(r'\[(L1-\d+)\]\s*p\.(\d+):\s*(.+)', msg_e)
                if m_rule:
                    issues.append(Issue('FAIL', m_rule.group(1), int(m_rule.group(2)), m_rule.group(3)))
                else:
                    issues.append(Issue('FAIL', 'L1-14', 0, msg_e))
    if args.approved_copy is not None:
        try:
            with open(args.approved_copy, encoding='utf-8') as source:
                approved = json.load(source)
            issues.extend(approved_copy_issues(Presentation(args.pptx), approved))
        except (OSError, ValueError) as exc:
            ap.error(f'--approved-copy: {exc}')
    if args.pdf:
        allowed = [x.strip() for x in args.allowed_fonts.split(',') if x.strip()]
        issues.extend(check_pdf_fonts(args.pdf, allowed))
        issues.extend(check_pdf_layout(args.pdf))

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
