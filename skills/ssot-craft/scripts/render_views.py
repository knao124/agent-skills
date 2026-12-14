#!/usr/bin/env python3
"""Render Views (Study Guide, Pitch Outline, QA Drill) and run Layer-1 checks from SSOT YAML files.

Usage:
  python3 render_views.py --project <dir>
  python3 render_views.py render --project <dir> [--views study,pitch,drill]
  python3 render_views.py check --project <dir> [--strict]
  python3 render_views.py init <target_dir> [--title "プロジェクト名"] [--force]
  python3 render_views.py --selftest
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

try:
    import yaml
except ImportError:
    print(
        "Missing dependency: PyYAML is required. Install it with: python3 -m pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)


DEFAULT_EPISTEMIC_BADGE: dict[str, str] = {
    "fact": "【事実】",
    "unverified_claim": "【未検証申告】",
    "estimate": "【推論・試算】",
    "assumption": "【仮定】",
    "judgment": "【判断】",
    "calculation": "【算出値】",
    "open_question": "【要確認・未確定】",
    # Backward-compatible generic M&A alias
    "seller_claim": "【先方申告・未検証】",
}

DEFAULT_EPISTEMIC_DESC: dict[str, str] = {
    "fact": "検証済み事実（一次資料・決算書・契約原本・公式統計・実測等で確認済）",
    "unverified_claim": "外部申告・未検証（先方資料・相手説明・二次情報など原本未突合）",
    "estimate": "自社推論・試算（構造診断・仮説・シミュレーション・見込み）",
    "calculation": "算出値。未検証の入力や仮定が含まれる場合は試算",
    "assumption": "仮定。成立する条件を明記",
    "judgment": "判断。主体と理由を明記",
    "open_question": "要確認・未確定（現時点で裏付け不在・DDや追加調査で確認が必要）",
}

STATUS_BADGE: dict[str, str] = {
    "draft_by_ai": "🤖 AI仮置き（未腹落ち・要口頭試問）",
    "calibrating": "🟡 自分の言葉で突合中（数字・論理を確認待ち）",
    "owned_by_human": "✅ 自分の言葉で確定済",
}

STATUS_SHORT: dict[str, str] = {
    "draft_by_ai": "🤖 仮置き",
    "calibrating": "🟡 突合中",
    "owned_by_human": "✅ 確定",
}

PLACEHOLDER_RE = re.compile(
    r"\b(?:TBD|TODO|FIXME|XXX)\b|仮置き|要追記|未記入|\{\{[^}]+\}\}",
    re.IGNORECASE,
)

WEAK_SOURCE_RE = re.compile(
    r"^(?:TBD|TODO|不明|未記載|なし|未確認|N/?A|-|\?)+$",
    re.IGNORECASE,
)


@dataclass
class Issue:
    code: str
    severity: str  # FAIL | WARN | INFO
    message: str

    def format(self) -> str:
        return f"[{self.severity} {self.code}] {self.message}"


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: YAML root must be a mapping")
    return data


def is_unverified_epistemic(epistemic: str) -> bool:
    low = epistemic.lower()
    return low == "unverified_claim" or "claim" in low or "unverified" in low


def is_open_question_epistemic(epistemic: str) -> bool:
    low = epistemic.lower()
    return low == "open_question" or "open" in low or "question" in low


def build_epistemic_badges(facts_doc: dict[str, Any]) -> dict[str, str]:
    badges = dict(DEFAULT_EPISTEMIC_BADGE)
    meta = facts_doc.get("meta") if isinstance(facts_doc.get("meta"), dict) else {}
    legend = meta.get("epistemic_legend") if isinstance(meta.get("epistemic_legend"), dict) else {}
    for key, desc in legend.items():
        if key not in badges:
            short = str(desc).split("（", 1)[0].split("(", 1)[0].strip() or key
            badges[key] = f"【{short}】"
    return badges


# S1-13: This skill also runs on its own, without pptx-craft or python-pptx.
ACTION_RE = re.compile(
    r"(?:取引|出資|投資|取得|買収|売却|譲渡|設立|上場|契約|合意|判断|承認|決議|決定|実行|"
    r"融資|送金|調達|請求|保証|借入れ?|返済|回収|相殺(?:決済)?|支払|流出|離反|撤退|転売|計上)"
    r"(?:し|する|すべき|せず|され|でき|を行|を実行|を決議)|"
    r"借り(?:た|る|て|ま|入)|支払(?:っ|う|い)|貸し付け|買い取|買い付け|見極め|離れ(?:る|た|て|ま)|"
    r"(?:請求|流出)(?:が起き|が発生|は.{0,15}億円)|保証(?:ゼロ|なし)とする|"
    r"(?:を|から|へ(?!の)|円|[%％])[^、。]{0,14}(?P<label>取得|借入|相殺|支払|返済|送金|出資|請求|(?<!年)回収)$"
)
ACTOR_RE = re.compile(
    r"(?:当社|同社|自社|対象会社|発行会社|第三者委(?:員会)?|特別調査委(?:員会)?|顧客(?:企業)?|銀行|株主|"
    r"監査人|経営陣|取締役会|投資家|買い手|売り手|売主|買主|取引先|社長|会長|法人|"
    r"株式会社[一-龥ァ-ヶーA-Za-z0-9]{1,24}|[一-龥ァ-ヶーA-Za-zＡ-Ｚ]+社|[ァ-ヶー]{3,}|[A-Z]{2,}[0-9]*)"
    r"(?:氏|様)?\s*(?:は|が|の(?=取得|買収|出資|判断|決定|請求|保証|借入|返済|流出|離反|売却|相殺))"
)


def missing_actors(value: Any, field: str) -> list[Issue]:
    if not isinstance(value, str):
        return []
    issues = []
    for raw in re.split(r"[。！？!?\n]+", value):
        sentence = raw.strip()
        if re.match(r"^(?:出典|出所|参考文献|Source)\s*[:：]", sentence, re.I):
            continue
        if re.match(r"^.{1,20}(?:とは[、,]?|[:：]).*(?:こと|もの|制度|倍率|契約条項|を指す|をいう)$", sentence):
            continue
        # 「顧客が離れる前に」の顧客は、後続の取得や判断の主体には数えない。
        clause = re.sub(r"顧客が(?:離れる|離反する)前に", "", sentence)
        action = ACTION_RE.search(clause)
        if action:
            subject = ACTOR_RE.search(clause)
            if not subject or subject.start() >= action.start(action.lastgroup or 0):
                issues.append(Issue(
                    "S1-13", "WARN",
                    f"{field}「{sentence}」で動作主を検出できません。誰が・誰に・何をするかを確認してください",
                ))
    return issues


def check_restricted(records: dict[str, dict[str, Any]], beats: list) -> list[Issue]:
    """Keep restricted records out of public references, including legacy ledgers."""
    errors = []
    private = set()
    slides = set()

    def fail(reason):
        errors.append(Issue("S1-14", "FAIL", reason))

    for fid, row in records.items():
        if type(row.get("restricted", False)) is not bool:
            fail("restricted は true または false で指定してください")
        if row.get("restricted"):
            private.add(str(fid).strip())
            sid = str(row.get("slide_id") or "").strip()
            if sid:
                slides.add(sid)
    if not private:
        return errors

    def intersects(refs, ids):
        return any(str(key).strip() in ids for key in (refs if isinstance(refs, list) else [refs]))

    for row in records.values():
        if not row.get("restricted") and intersects(row.get("input_refs", []), private):
            fail("制限情報を通常項目から参照できない")
    for beat in beats if isinstance(beats, list) else []:
        if not isinstance(beat, dict):
            continue
        if any(intersects(beat.get(field, []), private) for field in ("fact_refs", "counter_refs", "context")):
            fail("閲覧制限のある項目は説明用資料で引用できない")
        if intersects(beat.get("slide_refs", []), slides | private):
            fail("閲覧制限のあるスライドは説明用資料で引用できない")
    return errors


def check_private_text(records, content):
    """Catch literal copies as well as short IDs. Paraphrases require a separate review."""
    private = [r for r in records.values() if r.get("restricted")]
    if not private:
        return
    text = json.dumps(content, ensure_ascii=False, default=str)
    shared = {r.get(k) for r in records.values() if not r.get("restricted")
              for k in ("label","source","detail","source_url") if isinstance(r.get(k), str)}
    for row in private:
        for field in ("id","slide_id","value","detail","label","source","source_url","note"):
            value = row.get(field)
            if not isinstance(value,str) or not value.strip():
                continue
            if field in ("id","slide_id"):
                match = re.search(r"(?<![a-zA-Z0-9_-])"+re.escape(value)+r"(?![a-zA-Z0-9_-])",text)
            elif field == "value":
                match = (len(value)>=2 and value in text) or json.dumps(value,ensure_ascii=False) in text
            else:
                match = len(value)>=4 and value not in shared and value in text
            if match:
                raise ValueError("通常版に制限項目の識別子または本文が混入")


def check_public_view(facts_doc: dict[str, Any], thesis_doc: dict[str, Any]) -> None:
    """Guard direct renderer calls even when CLI validation was skipped."""
    rows = {row["id"]: row for row in facts_doc.get("facts", [])}
    check_private_text(rows, thesis_doc)
    errors = check_restricted(rows, thesis_doc.get("beats", []))
    if errors:
        raise ValueError(errors[0].message)


def check_atomic(records: dict[str, dict[str, Any]], beats: list) -> list[Issue]:
    """Validate a v2 ledger. Formulas are arithmetic only, never executable code."""
    import ast
    import math
    import operator
    errors = []
    kinds = {"fact", "unverified_claim", "assumption", "calculation", "judgment", "open_question"}
    graph = {}
    token = re.compile(r"\{([A-Za-z0-9_.-]+)\}")

    def fail(fid, reason):
        errors.append(Issue("S1-14", "FAIL", f"{fid} {reason}"))

    def numeric(x):
        return type(x) in (float, int) and math.isfinite(x)

    def compute(expr):
        inputs = {}
        def bind(m):
            key = "v" + str(len(inputs))
            value = records[m[1]]["number"]
            if not numeric(value):
                raise ValueError("入力は有限の数値に限る")
            inputs[key] = value
            return key

        if len(expr) > 1000 or re.search(r"[^0-9.()+*/\s-]", token.sub("", expr)):
            raise ValueError("許可されない式")
        ops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
               ast.Div: operator.truediv, ast.Pow: operator.pow}
        def visit(node):
            if isinstance(node, ast.Constant) and numeric(node.value):
                return float(node.value)
            if isinstance(node, ast.Name):
                return float(inputs[node.id])
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
                return -visit(node.operand)
            if not isinstance(node, ast.BinOp) or type(node.op) not in ops:
                raise ValueError("四則演算と累乗以外は使用不可")
            result = ops[type(node.op)](visit(node.left), visit(node.right))
            if not numeric(result):
                raise ValueError("実数の範囲外")
            return result
        return visit(ast.parse(token.sub(bind, expr), mode="eval").body)

    for fid, row in records.items():
        kind = row.get("epistemic")
        if kind not in kinds:
            fail(fid, "区分を6種類から選ぶ")
        required = ["as_of", "locator"]
        if kind == "open_question":
            required += ["verification", "decision_impact"]
        if kind == "calculation":
            required += ["formula", "unit"]
        for key in required:
            if not str(row.get(key) or "").strip():
                fail(fid, f"{key} が未記入")
        try:
            date.fromisoformat(str(row.get("as_of")))
        except ValueError:
            fail(fid, "基準日はYYYY-MM-DDで記載")
        if kind in ("fact", "unverified_claim") and not (row.get("source_url") or row.get("source_check")):
            fail(fid, "出典URLか原本の確認状況が必要")
        if "formula" in row and kind != "calculation":
            fail(fid, "算式は計算結果に分離する")
        if "number" in row:
            try:
                if not numeric(row["number"]) or not row.get("unit"):
                    fail(fid, "数値には有限の値と単位が必要")
            except OverflowError:
                fail(fid, "数値が範囲外")
        refs = row.get("input_refs", [])
        if not isinstance(refs, list) or not all(isinstance(x, str) for x in refs):
            fail(fid, "input_refs はIDの配列")
            continue
        graph[fid] = refs
        for key in refs:
            if key not in records:
                fail(fid, f"入力 {key} が存在しない")
        if kind == "calculation":
            expr = str(row.get("formula", ""))
            if not refs or set(refs) != set(token.findall(expr)) or len(refs) != len(set(refs)):
                fail(fid, "式に含まれるIDとinput_refsが一致しない")
                continue
            try:
                digits = row.get("precision", 2)
                if type(digits) is not int or not 0 <= digits <= 12:
                    raise ValueError("precision は0〜12の整数")
                result = round(compute(expr), digits)
                if not numeric(row["number"]) or result != row["number"]:
                    fail(fid, f"再計算値 {result} と number が不一致")
            except (SyntaxError, ArithmeticError, ValueError, KeyError, RecursionError) as exc:
                fail(fid, f"算式を確認できない {exc}")
    from graphlib import TopologicalSorter, CycleError
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        fail("input_refs", f"循環参照 {exc.args[1]}")
    errors.extend(check_restricted(records, beats))
    return errors


def validate(facts_doc: dict[str, Any], thesis_doc: dict[str, Any] | None) -> list[Issue]:
    issues: list[Issue] = []

    f_meta = facts_doc.get("meta")
    if not isinstance(f_meta, dict):
        issues.append(Issue("S1-04", "FAIL", "facts.yaml: `meta` セクションが欠落しています"))
        f_meta = {}
    else:
        if not (f_meta.get("project_name") or f_meta.get("deal_name")):
            issues.append(Issue("S1-04", "FAIL", "facts.yaml: `meta.project_name`（または `deal_name`）が欠落しています"))

    study_only = thesis_doc is None
    t_meta = (thesis_doc or {}).get("meta")
    if not study_only and not isinstance(t_meta, dict):
        issues.append(Issue("S1-04", "FAIL", "thesis.yaml: `meta` セクションが欠落しています"))
        t_meta = {}
    elif not study_only:
        for req_key in ("deck_title", "audience", "decision_asked"):
            if not str(t_meta.get(req_key, "")).strip():
                issues.append(Issue("S1-04", "FAIL", f"thesis.yaml: `meta.{req_key}` が空です"))

    domains = facts_doc.get("domains")
    domain_ids: set[str] = set()
    if not isinstance(domains, list) or not domains:
        issues.append(Issue("S1-04", "FAIL", "facts.yaml: `domains` が空または配列ではありません"))
        domains = []
    else:
        for idx, dom in enumerate(domains):
            if not isinstance(dom, dict):
                issues.append(Issue("S1-04", "FAIL", f"facts.yaml: domains[{idx}] がオブジェクトではありません"))
                continue
            did = str(dom.get("id", "")).strip()
            if not did:
                issues.append(Issue("S1-04", "FAIL", f"facts.yaml: domains[{idx}].id が空です"))
                continue
            if did in domain_ids:
                issues.append(Issue("S1-01", "FAIL", f"重複Domain ID: `{did}`"))
            domain_ids.add(did)
            if not str(dom.get("title", "")).strip():
                issues.append(Issue("S1-04", "FAIL", f"Domain `{did}`: `title` が空です"))

    badges = build_epistemic_badges(facts_doc)
    allowed_epistemic = set(badges.keys())

    facts = facts_doc.get("facts")
    fact_map: dict[str, dict[str, Any]] = {}
    slide_ids: set[str] = set()
    if not isinstance(facts, list) or not facts:
        issues.append(Issue("S1-04", "FAIL", "facts.yaml: `facts` が空または配列ではありません"))
        facts = []
    else:
        for idx, fact in enumerate(facts):
            if not isinstance(fact, dict):
                issues.append(Issue("S1-04", "FAIL", f"facts.yaml: facts[{idx}] がオブジェクトではありません"))
                continue
            fid = str(fact.get("id", "")).strip()
            if not fid:
                issues.append(Issue("S1-04", "FAIL", f"facts.yaml: facts[{idx}].id が空です"))
                continue
            if fid in fact_map:
                issues.append(Issue("S1-01", "FAIL", f"重複Fact ID: `{fid}`"))
            fact_map[fid] = fact
            if not fact.get("restricted"):
                issues.extend(missing_actors(fact.get("value"), f"facts.yaml / Fact `{fid}` / `value`"))

            sid = str(fact.get("slide_id", "") or "").strip()
            if sid:
                if sid in slide_ids:
                    issues.append(
                        Issue(
                            "S1-01",
                            "FAIL",
                            f"重複Slide ID: `{sid}`（Fact `{fid}`：Atomicスライドは 1 Fact = 1 Slide で一意にしてください）",
                        )
                    )
                slide_ids.add(sid)

            for req_key in ("domain", "epistemic", "label", "value", "detail", "source", "updated_at"):
                if not str(fact.get(req_key, "")).strip():
                    issues.append(Issue("S1-04", "FAIL", f"Fact `{fid}`: 必須フィールド `{req_key}` が空です"))

            dom = str(fact.get("domain", "")).strip()
            if dom and dom not in domain_ids:
                issues.append(Issue("S1-02", "FAIL", f"Fact `{fid}`: 未定義の domain `{dom}`"))

            ep = str(fact.get("epistemic", "")).strip()
            if ep and ep not in allowed_epistemic:
                issues.append(Issue("S1-02", "FAIL", f"Fact `{fid}`: 未定義の epistemic `{ep}`"))

            src = str(fact.get("source", "")).strip()
            if not fact.get("restricted") and ep == "fact" and src and WEAK_SOURCE_RE.match(src):
                issues.append(
                    Issue(
                        "S1-10",
                        "WARN",
                        f"Fact `{fid}` は `epistemic: fact` ですが `source` が不明瞭（`{src}`）です → 一次出典を明記するか `unverified_claim` / `open_question` へ区分を変更してください",
                    )
                )

    beats = (thesis_doc or {}).get("beats")
    version = f_meta.get("schema_version")
    if type(version) is int and version == 2:
        issues.extend(check_atomic(fact_map, beats))
    else:
        if "schema_version" in f_meta and (type(version) is not int or version != 1):
            issues.append(Issue("S1-14", "FAIL", "schema_version は整数の 2 を指定してください"))
        issues.extend(check_restricted(fact_map, beats))
    try:
        check_private_text(fact_map, thesis_doc)
    except ValueError as exc:
        issues.append(Issue("S1-14", "FAIL", str(exc)))
    if study_only:
        return issues
    cited_ids: set[str] = set()
    beat_ids: set[str] = set()
    owned_count = 0
    pending_beats: list[str] = []

    if not isinstance(beats, list) or not beats:
        issues.append(Issue("S1-04", "FAIL", "thesis.yaml: `beats` が空または配列ではありません"))
        beats = []
    else:
        for idx, beat in enumerate(beats):
            if not isinstance(beat, dict):
                issues.append(Issue("S1-04", "FAIL", f"thesis.yaml: beats[{idx}] がオブジェクトではありません"))
                continue
            bid = str(beat.get("id", "")).strip() or f"beats[{idx}]"
            if bid in beat_ids:
                issues.append(Issue("S1-01", "FAIL", f"重複Beat ID: `{bid}`"))
            beat_ids.add(bid)
            issues.extend(missing_actors(beat.get("core_message"), f"thesis.yaml / Beat `{bid}` / `core_message`"))

            for req_key in ("id", "order", "title", "status", "audience_question", "core_message", "speaker_cue"):
                val = beat.get(req_key)
                if val is None or not str(val).strip():
                    issues.append(Issue("S1-04", "FAIL", f"Beat `{bid}`: 必須フィールド `{req_key}` が空です"))

            status = str(beat.get("status", "")).strip()
            if status and status not in STATUS_BADGE:
                issues.append(
                    Issue(
                        "S1-05",
                        "FAIL",
                        f"Beat `{bid}`: 未定義の status `{status}`（draft_by_ai / calibrating / owned_by_human のいずれかを指定）",
                    )
                )
            elif status == "owned_by_human":
                owned_count += 1
                for owned_req in ("speaker_cue", "what_we_cut", "anticipated_pushback"):
                    if not str(beat.get(owned_req, "")).strip():
                        issues.append(
                            Issue(
                                "S1-08",
                                "WARN",
                                f"Beat `{bid}` は `owned_by_human` ですが `{owned_req}` が空です",
                            )
                        )
                for text_field in ("core_message", "speaker_cue"):
                    txt = str(beat.get(text_field, ""))
                    if PLACEHOLDER_RE.search(txt):
                        issues.append(
                            Issue(
                                "S1-08",
                                "WARN",
                                f"Beat `{bid}` は `owned_by_human` ですが `{text_field}` に未確定・仮置き表現が残っています",
                            )
                        )
            else:
                pending_beats.append(f"{bid}({status})")

            refs = beat.get("fact_refs", [])
            if not isinstance(refs, list) or (not refs and not beat.get("_answer_lines")):
                issues.append(
                    Issue(
                        "S1-09",
                        "WARN",
                        f"Beat `{bid}`: `fact_refs` が空です（裏付けファクトなしの主張）",
                    )
                )
                refs = []

            for ref in refs:
                ref_s = str(ref).strip()
                cited_ids.add(ref_s)
                if ref_s not in fact_map:
                    issues.append(
                        Issue("S1-03", "FAIL", f"Beat `{bid}`: 存在しない Fact ID `{ref_s}` を参照")
                    )
                else:
                    f_obj = fact_map[ref_s]
                    ep = str(f_obj.get("epistemic", ""))
                    if f_obj.get("restricted"):
                        continue
                    if is_unverified_epistemic(ep):
                        issues.append(
                            Issue(
                                "S1-06",
                                "WARN",
                                f"Beat `{bid}`: 未検証申告 `{ref_s}` ({f_obj.get('label', '')}) を参照中 → 説明時は『未検証・確認要』と明示すること",
                            )
                        )
                    elif is_open_question_epistemic(ep):
                        issues.append(
                            Issue(
                                "S1-07",
                                "WARN",
                                f"Beat `{bid}`: 要確認論点 `{ref_s}` ({f_obj.get('label', '')}) を参照中 → 確認計画・判断ゲートとセットで語ること",
                            )
                        )

    # Include transitive inputs without copying every source into the pitch.
    if isinstance(f_meta, dict) and f_meta.get("schema_version") == 2:
        pending = list(cited_ids)
        while pending:
            parent = pending.pop()
            refs = fact_map.get(parent, {}).get("input_refs", [])
            for key in refs if isinstance(refs, list) else []:
                if isinstance(key, str) and key not in cited_ids:
                    cited_ids.add(key)
                    pending.append(key)
                    ep = fact_map.get(key, {}).get("epistemic")
                    if ep not in ("fact", "calculation"):
                        issues.append(Issue("S1-06", "WARN", f"計算や判断の入力 {key} は {ep}。実績扱いを避け、前提を明示"))
        for beat in beats:
            if not isinstance(beat, dict) or not isinstance(beat.get("fact_refs"), list):
                continue
            for key in beat["fact_refs"]:
                if isinstance(key, str) and fact_map.get(key, {}).get("epistemic") in ("assumption", "judgment"):
                    issues.append(Issue("S1-06", "WARN", f"引用 {key} は仮定または判断。実績と区別"))
    uncited = [fid for fid in fact_map if fid not in cited_ids and not fact_map[fid].get("restricted")]
    if uncited:
        issues.append(
            Issue(
                "S1-11",
                "INFO",
                f"説明用の構成案から参照していない項目（{len(uncited)}件）: {', '.join(uncited)}",
            )
        )

    total_beats = len(beats)
    if total_beats > 0:
        pct = int(round(100 * owned_count / total_beats))
        rem = f" / 未確定: {', '.join(pending_beats)}" if pending_beats else "（全ビート確定済）"
        issues.append(
            Issue(
                "S1-12",
                "INFO",
                f"自分の言葉化進捗: {owned_count}/{total_beats} ビート確定（{pct}%）{rem}",
            )
        )

    return issues


def render_study_guide(facts_doc: dict[str, Any]) -> str:
    meta = facts_doc["meta"]
    title = meta.get("project_name") or meta.get("deal_name") or "無題プロジェクト"
    as_of = meta.get("as_of", "")
    sources = meta.get("primary_sources") or meta.get("source_deck") or ""
    badges = build_epistemic_badges(facts_doc)
    facts = facts_doc.get("facts", [])

    from graphlib import TopologicalSorter
    deps = {f["id"]: f.get("input_refs", []) for f in facts}
    uncertain = {f["id"] for f in facts if f["epistemic"] not in ("fact","calculation")}
    for key in TopologicalSorter(deps).static_order():
        if uncertain.intersection(deps.get(key, [])):
            uncertain.add(key)
    by_domain: dict[str, list[dict[str, Any]]] = {}
    counts: dict[str, int] = {}
    open_items: list[dict[str, Any]] = []
    for f in facts:
        by_domain.setdefault(f["domain"], []).append(f)
        ep = f["epistemic"]
        counts[ep] = counts.get(ep, 0) + 1
        if not f.get("restricted") and (is_open_question_epistemic(ep) or is_unverified_epistemic(ep)):
            open_items.append(f)

    lines = [
        f"# View①（理解用）：{title} ナレッジ整理",
        "",
        f"> **自動生成ファイル** — 正本: `ssot/facts.yaml`（基準日: {as_of} / 主な一次資料: {sources}）",
        "> このViewは「自分が全体像を網羅的に理解・復習するため」の倉庫。ここをそのまま他人に説明しない。",
        "",
        "## 情報区分の凡例",
    ]
    legend = meta.get("epistemic_legend") or DEFAULT_EPISTEMIC_DESC
    for k, desc in legend.items():
        lines.append(f"- {badges.get(k, f'【{k}】')}: {desc}")
    lines.append("")

    count_parts = [f"{badges.get(k, k)} {v}件" for k, v in counts.items()]
    lines.append(f"**登録ファクト数**: 計 {len(facts)} 件（{' / '.join(count_parts)}）")
    lines.append("")

    if open_items:
        lines.append("## 未検証申告・要確認論点サマリ（DD / 検証リスト）")
        for f in open_items:
            badge = badges.get(f["epistemic"], f"【{f['epistemic']}】")
            lines.append(f"- `{f['id']}` {badge} **{f['label']}**: {f['value']}")
        lines.append("")

    domains = list(facts_doc.get("domains", []))
    private = [f for f in facts if f.get("restricted")]
    if private:
        lines.insert(1, "\n社内限り・末尾の制限情報を含め第三者への開示禁止")
        for key in by_domain:
            by_domain[key] = [f for f in by_domain[key] if not f.get("restricted")]
        by_domain[None] = private
        domains.append({"id": None, "title": "付録　社内限り・第三者開示禁止"})
    for dom in domains:
        lines.append(f"## {dom['title']}")
        if dom.get("summary"):
            lines.append(f"*{dom['summary']}*")
        lines.append("")
        for f in by_domain.get(dom["id"], []):
            badge = badges.get(f["epistemic"], f"【{f['epistemic']}】")
            if f["epistemic"] == "calculation" and f["id"] in uncertain:
                badge = "【試算・実績未確認】"
            lines.append(f"### `{f['id']}` {badge} {f['label']}")
            lines.append(f"- **要点**: {f['value']}")
            lines.append(f"- **詳細**: {f['detail']}")
            lines.append(f"- **出所**: {f['source']}（更新: {f['updated_at']}）")
            for field, title in (("as_of", "基準日"), ("source_url", "参照先"), ("locator", "該当箇所"),
                                 ("verified_by", "照合者"), ("source_check", "確認状況"), ("legacy_id", "旧ID"),
                                 ("formula", "算式"), ("verification", "確認方法"), ("decision_impact", "判断への影響")):
                if f.get(field):
                    lines.append(f"- {title}　{f[field]}")
            if f.get("input_refs"):
                lines.append("- 参照ID　" + "、".join(f["input_refs"]))
            if f.get("restricted"):
                lines.append("- 社内限り・第三者開示禁止")
            sid = str(f.get("slide_id", "") or "").strip()
            chart_pat = str(f.get("chart_pattern", "") or "").strip()
            if sid or chart_pat:
                meta_parts = []
                if sid:
                    meta_parts.append(f"Slide ID: `{sid}`")
                if chart_pat:
                    meta_parts.append(f"推奨図表: {chart_pat}")
                lines.append(f"- **Atomicスライド**: {' / '.join(meta_parts)}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_pitch_outline(
    facts_doc: dict[str, Any],
    thesis_doc: dict[str, Any],
    issues: list[Issue],
) -> str:
    check_public_view(facts_doc, thesis_doc)
    meta = thesis_doc["meta"]
    badges = build_epistemic_badges(facts_doc)
    fact_map = {f["id"]: f for f in facts_doc.get("facts", [])}
    beats = sorted(thesis_doc.get("beats", []), key=lambda b: b.get("order", 0))

    owned = sum(1 for b in beats if b.get("status") == "owned_by_human")
    total = len(beats)

    lines = [
        f"# View②（説明用）：{meta['deck_title']}",
        "",
        f"> **自動生成ファイル** — 正本: `ssot/thesis.yaml` ＋ `ssot/facts.yaml`（更新: {meta.get('updated_at', '')}）",
        f"> **想定聞き手**: {meta['audience']}",
        f"> **求める意思決定**: {meta['decision_asked']}",
        f"> **自分の言葉化・暗記の進捗**: **{owned} / {total} ビート確定済**",
        "",
        f"## 30秒エレベーターピッチ（{total}ビート一覧）",
        "",
        "| # | ビート | 状態 | 1文メッセージ |",
        "| :-: | --- | --- | --- |",
    ]
    for b in beats:
        st = STATUS_SHORT.get(b["status"], b["status"])
        msg = str(b["core_message"]).replace("\n", " ").replace("|", "｜")
        title = str(b["title"]).replace("|", "｜")
        lines.append(f"| {b['order']} | {title} | {st} | {msg} |")
    lines.append("")

    for b in beats:
        lines.append("---")
        lines.append(f"## Beat {b['order']} (`{b['id']}`): {b['title']}")
        lines.append(f"- **状態**: {STATUS_BADGE.get(b['status'], b['status'])}")
        lines.append(f"- **聞き手の疑問**: {b['audience_question']}")
        lines.append(f"- **コアメッセージ（1文）**: **{b['core_message']}**")
        lines.append(f"- **暗記・口頭説明フック（30秒）**: {b['speaker_cue']}")
        lines.append(f"- **あえて捨てた情報（引き算）**: {b.get('what_we_cut', '')}")
        lines.append(f"- **想定ツッコミ＆返し**: {b.get('anticipated_pushback', '')}")
        slide_refs = b.get("slide_refs")
        beat_chart = str(b.get("chart_pattern", "") or "").strip()
        if (isinstance(slide_refs, list) and slide_refs) or beat_chart:
            pptx_parts = []
            if isinstance(slide_refs, list) and slide_refs:
                refs_fmt = ", ".join(f"`{str(r).strip()}`" for r in slide_refs if str(r).strip())
                if refs_fmt:
                    pptx_parts.append(f"引用スライド: {refs_fmt}")
            if beat_chart:
                pptx_parts.append(f"推奨図表: {beat_chart}")
            if pptx_parts:
                lines.append(f"- **PPTX再構成メモ**: {' / '.join(pptx_parts)}")
        lines.append("")
        lines.extend(b.get("_answer_lines", []))
        lines.append("### 裏付けファクト（`ssot/facts.yaml` から自動引用）")
        for ref in b.get("fact_refs", []):
            f = fact_map.get(ref)
            if not f:
                lines.append(f"- ⚠️ `{ref}`: MISSING IN SSOT")
            else:
                badge = badges.get(f["epistemic"], f"【{f['epistemic']}】")
                sid = str(f.get("slide_id", "") or "").strip()
                chart_pat = str(f.get("chart_pattern", "") or "").strip()
                extra = []
                if sid:
                    extra.append(f"Slide: `{sid}`")
                if chart_pat:
                    extra.append(f"図表: {chart_pat}")
                suffix = f" [{' / '.join(extra)}]" if extra else ""
                lines.append(f"- `{ref}` {badge} **{f['label']}**: {f['value']}{suffix}")
        lines.append("")

    if issues:
        lines.append("---")
        lines.append("## SSOT整合・注意チェック結果")
        for iss in issues:
            lines.append(f"- {iss.format()}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_qa_drill(facts_doc: dict[str, Any], thesis_doc: dict[str, Any]) -> str:
    check_public_view(facts_doc, thesis_doc)
    meta = thesis_doc["meta"]
    badges = build_epistemic_badges(facts_doc)
    fact_map = {f["id"]: f for f in facts_doc.get("facts", [])}
    beats = sorted(thesis_doc.get("beats", []), key=lambda b: b.get("order", 0))

    lines = [
        f"# View③（口頭試問・暗記ドリル）：{meta['deck_title']}",
        "",
        "> **自動生成ファイル** — 正本: `ssot/thesis.yaml` ＋ `ssot/facts.yaml`",
        "> **使い方**: まず「問題編」だけを見て、資料を閉じた状態で 1 問 30 秒ずつ声に出して答える。その後「解答・暗記フック編」と照合する。",
        "",
        "## Part 1: 問題編（資料を閉じて口頭で答える）",
        "",
    ]

    for b in beats:
        st = STATUS_SHORT.get(b["status"], b["status"])
        lines.append(f"### Q{b['order']} (`{b['id']}` / {st}): {b['audience_question']}")
        pushback = str(b.get("anticipated_pushback", "")).strip()
        if pushback:
            q_part = pushback.split("→", 1)[0].strip()
            lines.append(f"- **追加ツッコミ**: {q_part}")
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "## Part 2: 解答・暗記フック編（SSOT 照合用）",
            "",
        ]
    )

    for b in beats:
        lines.append(f"### A{b['order']} (`{b['id']}`): {b['title']}")
        lines.append(f"- **30秒フック**: {b['speaker_cue']}")
        lines.append(f"- **言い切りメッセージ**: {b['core_message']}")
        if b.get("anticipated_pushback"):
            lines.append(f"- **ツッコミへの返し**: {b['anticipated_pushback']}")
        lines.extend(b.get("_answer_lines", []))
        refs_summary = []
        for ref in b.get("fact_refs", []):
            f = fact_map.get(ref)
            if f:
                badge = badges.get(f["epistemic"], f"【{f['epistemic']}】")
                refs_summary.append(f"`{ref}`{badge} {f['value']}")
        if refs_summary:
            lines.append(f"- **暗記すべき根拠数字**: {' / '.join(refs_summary)}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def scaffold_project(target_dir: Path, title: str | None, force: bool) -> int:
    ssot_dir = target_dir / "ssot"
    views_dir = target_dir / "views"
    ssot_dir.mkdir(parents=True, exist_ok=True)
    views_dir.mkdir(parents=True, exist_ok=True)

    template_dir = Path(__file__).resolve().parent.parent / "assets" / "templates"
    facts_dst = ssot_dir / "facts.yaml"
    thesis_dst = ssot_dir / "thesis.yaml"
    readme_dst = target_dir / "README.md"

    for dst in (facts_dst, thesis_dst):
        if dst.exists() and not force:
            print(f"Refusing to overwrite existing file (use --force): {dst}", file=sys.stderr)
            return 1

    today = date.today().isoformat()
    facts_src = template_dir / "facts.yaml"
    thesis_src = template_dir / "thesis.yaml"

    if facts_src.exists() and thesis_src.exists():
        facts_text = facts_src.read_text(encoding="utf-8")
        thesis_text = thesis_src.read_text(encoding="utf-8")
    else:
        facts_text = (
            f'meta:\n'
            f'  project_name: "{title or "新規プロジェクト"}"\n'
            f'  as_of: "{today}"\n'
            f'  primary_sources: "一次資料一覧を記載"\n'
            f'  epistemic_legend:\n'
            f'    fact: "検証済み事実（一次資料・実測・公式統計等で確認済）"\n'
            f'    unverified_claim: "外部申告・未検証（先方資料・相手説明など原本未突合）"\n'
            f'    estimate: "自社推論・試算（構造診断・仮説・シミュレーション）"\n'
            f'    open_question: "要確認・未確定（現時点で裏付け不在・追加調査要）"\n'
            f'domains:\n'
            f'  - id: overview\n'
            f'    title: "1. 全体像"\n'
            f'    summary: "領域の要約"\n'
            f'facts:\n'
            f'  - id: F-OV-01\n'
            f'    domain: overview\n'
            f'    epistemic: fact\n'
            f'    label: "最初の事実"\n'
            f'    value: "要点"\n'
            f'    detail: "詳細"\n'
            f'    source: "一次資料名"\n'
            f'    updated_at: "{today}"\n'
        )
        thesis_text = (
            f'meta:\n'
            f'  deck_title: "{title or "新規プロジェクト"}：コアストーリー"\n'
            f'  audience: "想定聞き手を記載"\n'
            f'  decision_asked: "求める意思決定を記載"\n'
            f'  updated_at: "{today}"\n'
            f'beats:\n'
            f'  - id: B-01\n'
            f'    order: 1\n'
            f'    title: "結論"\n'
            f'    status: draft_by_ai\n'
            f'    audience_question: "結局何を決めるの？"\n'
            f'    core_message: "結論の1文"\n'
            f'    speaker_cue: "30秒で語るフック"\n'
            f'    fact_refs:\n'
            f'      - F-OV-01\n'
            f'    what_we_cut: "冒頭で省いた細部"\n'
            f'    anticipated_pushback: "想定ツッコミ → 返し"\n'
        )

    if title:
        facts_text = re.sub(
            r'(project_name:\s*)"[^"]*"',
            rf'\1"{title}"',
            facts_text,
            count=1,
        )
        thesis_text = re.sub(
            r'(deck_title:\s*)"[^"]*"',
            rf'\1"{title}：コアストーリー"',
            thesis_text,
            count=1,
        )
    facts_text = re.sub(r'(as_of:\s*)"[^"]*"', rf'\1"{today}"', facts_text, count=1)
    thesis_text = re.sub(r'(updated_at:\s*)"[^"]*"', rf'\1"{today}"', thesis_text, count=1)

    facts_dst.write_text(facts_text, encoding="utf-8")
    thesis_dst.write_text(thesis_text, encoding="utf-8")

    if not readme_dst.exists() or force:
        proj_label = title or "SSOT プロジェクト"
        readme_dst.write_text(
            f"# {proj_label}: SSOT → 複数View 運用フォルダ\n\n"
            "## 構成\n\n"
            "- `ssot/facts.yaml`: 検証済み事実・未検証申告・推論試算・要確認の正本\n"
            "- `ssot/thesis.yaml`: 聞き手・意思決定・ビート骨格・暗記フック・成熟状態の正本\n"
            "- `views/01_study_guide.md`: View①（理解用・自動生成）\n"
            "- `views/02_pitch_outline.md`: View②（説明用・自動生成）\n"
            "- `views/03_qa_drill.md`: View③（口頭試問ドリル・自動生成）\n\n"
            "## 再生成コマンド\n\n"
            "```bash\n"
            f"python3 {Path(__file__).resolve()} --project .\n"
            "```\n",
            encoding="utf-8",
        )

    print(f"Initialized SSOT project at: {target_dir}")
    print(f"  - {facts_dst}")
    print(f"  - {thesis_dst}")
    print(f"  - {readme_dst}")
    return 0


def study_fields(doc):
    """Supply optional display fields in memory. Never guess a new subject or date."""
    domains = list(doc.get("domains", []))
    known = {d["id"] for d in domains}
    rows = []
    for row in doc["facts"]:
        domain = row.get("domain") or "未分類"
        if domain not in known:
            domains.append(dict(id=domain, title=domain))
            known.add(domain)
        rows.append(dict(row, domain=domain, detail=row.get("detail") or row.get("note") or "補足なし",
                         updated_at=row.get("updated_at") or "編集日未記録",
                         source=row.get("source") or "出典未記録"))
    return dict(doc, domains=domains, facts=rows)


def run_render_or_check(
    project_dir: Path,
    do_render: bool,
    views: set[str],
    strict: bool,
) -> int:
    ssot_dir = project_dir / "ssot"
    views_dir = project_dir / "views"
    facts_path = ssot_dir / "facts.yaml"
    thesis_path = ssot_dir / "thesis.yaml"

    study_only = views == {"study"}
    if do_render:
        for choice, name in (("pitch","02_pitch_outline.md"), ("drill","03_qa_drill.md")):
            if choice in views:
                (views_dir / name).unlink(missing_ok=True)
    if not facts_path.exists() or (not study_only and not thesis_path.exists()):
        print(
            f"Missing SSOT files in {ssot_dir}. Run `init` first or check --project path.",
            file=sys.stderr,
        )
        return 2

    facts_doc = load_yaml(facts_path)
    thesis_doc = None if study_only else load_yaml(thesis_path)
    if facts_doc.get("meta", {}).get("schema_version") == 2:
        try:
            from research_register import validate_ledger
            validate_ledger(facts_doc)
            facts_doc = study_fields(facts_doc)
        except (KeyError, TypeError, ValueError) as exc:
            print(f"台帳の検査で停止 {exc}", file=sys.stderr)
            return 1
    extra = []
    for beat in (thesis_doc or {}).get("beats") or []:
        if isinstance(beat, dict):
            beat.pop("_answer_lines", None)
    if thesis_doc and facts_doc.get("meta", {}).get("schema_version") == 2:
        try:
            from iterate import inspect, answer_lines
            _, report = inspect(project_dir)
            thesis_doc["beats"] = [b for b in thesis_doc["beats"] if b["id"] not in report["withdrawn"]]
            for b in thesis_doc["beats"]:
                review = report["links"][b["id"]]
                lines = ["- 要検討　" + msg for msg in review["review"]]
                if lines:
                    extra.append(Issue("S1-15", "WARN", b["id"] + " " + "、".join(review["review"])))
                for field, label in (("counter_refs", "反証"), ("context", "参考")):
                    for ref in b.get(field, []):
                        lines.append(f"- {label}　{ref}　{report['evidence'][ref]['value']}")
                for key in review["questions"]:
                    lines.extend(answer_lines(key, report["questions"][key]))
                for key in review["records"]:
                    row = report["evidence"][key]
                    lines.append("- 出典・留保　" + "　".join(str(x) for x in
                        (key, row["epistemic"], row["value"], row.get("source"), row["locator"],
                         row.get("verified_by"), row.get("source_check"), row.get("note")) if x))
                b["_answer_lines"] = lines
        except (ValueError, KeyError, TypeError) as exc:
            print(f"説明と調査の照合で停止 {exc}", file=sys.stderr)
            return 1
    issues = validate(facts_doc, thesis_doc) + extra

    fails = [i for i in issues if i.severity == "FAIL"]
    warns = [i for i in issues if i.severity == "WARN"]

    if do_render and not fails:
        views_dir.mkdir(parents=True, exist_ok=True)
        if "study" in views:
            study_path = views_dir / "01_study_guide.md"
            study_path.write_text(render_study_guide(facts_doc), encoding="utf-8")
            print(f"Generated: {study_path}")
        if "pitch" in views:
            pitch_path = views_dir / "02_pitch_outline.md"
            pitch_path.write_text(
                render_pitch_outline(facts_doc, thesis_doc, issues), encoding="utf-8"
            )
            print(f"Generated: {pitch_path}")
        if "drill" in views:
            drill_path = views_dir / "03_qa_drill.md"
            drill_path.write_text(
                render_qa_drill(facts_doc, thesis_doc), encoding="utf-8"
            )
            print(f"Generated: {drill_path}")
    elif do_render and fails:
        print("Render aborted due to FAIL validation errors:", file=sys.stderr)

    if issues:
        print("\n[Checks / Notes]")
        for iss in issues:
            print(f"  - {iss.format()}")

    if fails:
        return 1
    if strict and warns:
        return 1
    return 0


def run_selftest() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "demo"
        rc = scaffold_project(root, title="セルフテスト案件", force=True)
        assert rc == 0, f"init failed: {rc}"

        rc = run_render_or_check(root, do_render=True, views={"study", "pitch", "drill"}, strict=False)
        assert rc == 0, f"render failed on template: {rc}"

        study = (root / "views" / "01_study_guide.md").read_text(encoding="utf-8")
        pitch = (root / "views" / "02_pitch_outline.md").read_text(encoding="utf-8")
        drill = (root / "views" / "03_qa_drill.md").read_text(encoding="utf-8")

        assert "セルフテスト案件" in study
        assert "1 / 3 ビート確定済" in pitch
        assert "[WARN S1-06]" in pitch, "Expected S1-06 unverified_claim warning"
        assert "[WARN S1-07]" in pitch, "Expected S1-07 open_question warning"
        assert "[INFO S1-11]" in pitch and "F-BASE-03" in pitch, "Expected uncited fact F-BASE-03"
        assert "Part 1: 問題編" in drill and "Part 2: 解答・暗記フック編" in drill

        # V2 checks must fail closed on broken or unsafe arithmetic.
        from copy import deepcopy
        example = load_yaml(root / "ssot" / "facts.yaml")
        example_thesis = load_yaml(root / "ssot" / "thesis.yaml")
        for fid, changes in [
            ("F-PLAN-01", {"number": 5001}),
            ("F-PLAN-02", {"formula": "{F-PLAN-01}/0+{F-PLAN-03}"}),
            ("F-PLAN-02", {"formula": "print({F-PLAN-01}+{F-PLAN-03})"}),
            ("F-PLAN-02", {"input_refs": ["NOT-FOUND"]}),
            ("F-PLAN-01", {"input_refs": ["F-PLAN-02"]}),
            ("F-PLAN-03", {"restricted": True}),
            ("F-BASE-01", {"restricted": True}),
            ("F-RISK-01", {"verification": ""}),
            ("F-RISK-01", {"decision_impact": ""}),
            ("F-BASE-01", {"locator": None}),
        ]:
            case = deepcopy(example)
            next(f for f in case["facts"] if f["id"] == fid).update(changes)
            assert any(i.code == "S1-14" for i in validate(case, example_thesis)), (fid, changes)

        # S1-13: A previous sentence or the name of the lender is not the borrower.
        actor_facts = load_yaml(root / "ssot" / "facts.yaml")
        actor_thesis = load_yaml(root / "ssot" / "thesis.yaml")
        fact = actor_facts["facts"][0]
        beat = actor_thesis["beats"][0]
        fact["value"] = "当社は設備を取得した。売掛金と相殺した。2/16には銀行から17.50億円を借りた。"
        beat["core_message"] = "増資とTOBで63%を取得し、銀行保証ゼロとする。"
        hits = [i for i in validate(actor_facts, actor_thesis) if i.code == "S1-13"]
        assert len(hits) == 3 and all(i.severity == "WARN" for i in hits), hits
        assert all(fact["id"] in i.message and "value" in i.message for i in hits[:2]), hits
        assert beat["id"] in hits[2].message and "core_message" in hits[2].message, hits
        assert "17.50億円" in hits[1].message and "[WARN S1-13]" in render_pitch_outline(actor_facts, actor_thesis, hits)

        fact["value"] = "対象会社は銀行から17億円を借りた。A社がB社への売掛金と購入債務を相殺した。"
        beat["core_message"] = "当社は既存株主から対象会社の株式の63%を取得する。"
        assert not [i for i in validate(actor_facts, actor_thesis) if i.code == "S1-13"]
        for text in [120, "17億円", "借入残高", "初期費用1億円を2年回収", "代金を当社が回収", "出典：設備を取得した経緯", "TOBとは市場外で株式を取得すること"]:
            assert not missing_actors(text, "value"), text
        for text in [
            "銀行から追加借入", "売却を決議した", "支払を請求した", "債務を保証する", "資金が流出した",
            "顧客が離れる前に救済出資でこの事業を取得できるかを見極める",
        ]:
            assert missing_actors(text, "core_message"), text

        # Negative / error detection tests (S1-01, S1-02, S1-03, S1-05, S1-08, S1-09, S1-10)
        bad_facts = {
            "meta": {"project_name": "BadCase", "as_of": "2026-04-01"},
            "domains": [{"id": "d1", "title": "D1", "summary": "S1"}],
            "facts": [
                {
                    "id": "F-1",
                    "domain": "d1",
                    "epistemic": "fact",
                    "label": "L1",
                    "value": "V1",
                    "detail": "D1",
                    "source": "TBD",
                    "updated_at": "2026-04-01",
                },
                {
                    "id": "F-1",
                    "domain": "unknown_dom",
                    "epistemic": "unknown_ep",
                    "label": "L2",
                    "value": "V2",
                    "detail": "D2",
                    "source": "src",
                    "updated_at": "2026-04-01",
                },
            ],
        }
        bad_thesis = {
            "meta": {"deck_title": "Bad", "audience": "Board", "decision_asked": "Approve"},
            "beats": [
                {
                    "id": "B-1",
                    "order": 1,
                    "title": "T1",
                    "status": "owned_by_human",
                    "audience_question": "Q?",
                    "core_message": "TBD claim",
                    "speaker_cue": "cue",
                    "fact_refs": ["F-MISSING"],
                    "what_we_cut": "",
                    "anticipated_pushback": "",
                },
                {
                    "id": "B-2",
                    "order": 2,
                    "title": "T2",
                    "status": "bogus_status",
                    "audience_question": "Q2?",
                    "core_message": "M2",
                    "speaker_cue": "C2",
                    "fact_refs": [],
                },
            ],
        }
        bad_issues = validate(bad_facts, bad_thesis)
        codes = {i.code for i in bad_issues}
        for expected in ("S1-01", "S1-02", "S1-03", "S1-05", "S1-08", "S1-09", "S1-10"):
            assert expected in codes, f"Missing expected code {expected}; got {sorted(codes)}"

        # Legacy alias compatibility check (seller_claim -> S1-06)
        legacy_facts = {
            "meta": {
                "deal_name": "Legacy",
                "as_of": "2026-04-01",
                "epistemic_legend": {
                    "fact": "事実",
                    "seller_claim": "先方申告",
                    "custom_estimate": "独自推論",
                },
            },
            "domains": [{"id": "d1", "title": "D1", "summary": "S1"}],
            "facts": [
                {
                    "id": "F-L1",
                    "domain": "d1",
                    "epistemic": "seller_claim",
                    "label": "Cash",
                    "value": "100",
                    "detail": "unverified",
                    "source": "IM",
                    "updated_at": "2026-04-01",
                }
            ],
        }
        legacy_thesis = {
            "meta": {"deck_title": "Legacy", "audience": "IC", "decision_asked": "Go"},
            "beats": [
                {
                    "id": "B-1",
                    "order": 1,
                    "title": "T1",
                    "status": "draft_by_ai",
                    "audience_question": "Q",
                    "core_message": "M",
                    "speaker_cue": "C",
                    "fact_refs": ["F-L1"],
                    "what_we_cut": "X",
                    "anticipated_pushback": "Y",
                }
            ],
        }
        legacy_codes = {i.code for i in validate(legacy_facts, legacy_thesis)}
        assert "S1-06" in legacy_codes, f"Legacy seller_claim not flagged: {legacy_codes}"

        # Optional pptx-craft metadata (slide_id, chart_pattern, slide_refs) & duplicate slide_id check
        pptx_facts = {
            "meta": {"project_name": "PptxBridge", "as_of": "2026-04-01"},
            "domains": [{"id": "d1", "title": "D1", "summary": "S1"}],
            "facts": [
                {
                    "id": "F-P1",
                    "domain": "d1",
                    "epistemic": "fact",
                    "label": "増減要因",
                    "value": "+100",
                    "detail": "詳細",
                    "source": "実績",
                    "updated_at": "2026-04-01",
                    "slide_id": "A-01",
                    "chart_pattern": "発散棒",
                },
                {
                    "id": "F-P2",
                    "domain": "d1",
                    "epistemic": "open_question",
                    "label": "棚上げ疑問",
                    "value": "未確定",
                    "detail": "追加確認待ち",
                    "source": "議事録",
                    "updated_at": "2026-04-01",
                    "slide_id": "A-02",
                    "chart_pattern": "決定木",
                },
            ],
        }
        pptx_thesis = {
            "meta": {"deck_title": "PptxBridge", "audience": "Board", "decision_asked": "Go"},
            "beats": [
                {
                    "id": "B-1",
                    "order": 1,
                    "title": "結論",
                    "status": "owned_by_human",
                    "audience_question": "Q",
                    "core_message": "M",
                    "speaker_cue": "C",
                    "fact_refs": ["F-P1"],
                    "what_we_cut": "X",
                    "anticipated_pushback": "Y",
                    "slide_refs": ["S-01", "A-01"],
                    "chart_pattern": "ウォーターフォール",
                }
            ],
        }
        pptx_issues = validate(pptx_facts, pptx_thesis)
        assert not [i for i in pptx_issues if i.severity == "FAIL"], f"Unexpected FAIL: {pptx_issues}"
        pptx_study = render_study_guide(pptx_facts)
        pptx_pitch = render_pitch_outline(pptx_facts, pptx_thesis, pptx_issues)
        assert "Slide ID: `A-01`" in pptx_study and "推奨図表: 発散棒" in pptx_study
        assert "引用スライド: `S-01`, `A-01`" in pptx_pitch and "推奨図表: ウォーターフォール" in pptx_pitch
        assert "[Slide: `A-01` / 図表: 発散棒]" in pptx_pitch

        dup_slide_facts = {
            **pptx_facts,
            "facts": [
                pptx_facts["facts"][0],
                {**pptx_facts["facts"][1], "slide_id": "A-01"},
            ],
        }
        dup_issues = validate(dup_slide_facts, pptx_thesis)
        assert any(i.code == "S1-01" and "Slide ID" in i.message for i in dup_issues), (
            f"Duplicate slide_id not flagged: {dup_issues}"
        )

    print("selftest ok (init, render 3 views, S1-01..S1-14 checks, legacy epistemic alias, optional pptx metadata)")
    return 0


def default_project_dir() -> Path:
    script_parent = Path(__file__).resolve().parent.parent
    if (script_parent / "ssot" / "facts.yaml").exists():
        return script_parent
    return Path.cwd()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Support shorthand without subcommand: `render_views.py --project <dir>` or `--selftest`
    if "--selftest" in argv:
        return run_selftest()

    subcommands = {"init", "render", "check"}
    if not argv or argv[0] not in subcommands:
        argv = ["render"] + argv

    ap = argparse.ArgumentParser(description="SSOT View renderer & Layer-1 consistency checker.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Scaffold a new SSOT project directory from templates")
    p_init.add_argument("target_dir", help="Directory to create/initialize")
    p_init.add_argument("--title", default=None, help="Project / deal title")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing template files")

    p_render = sub.add_parser("render", help="Validate SSOT and generate View markdown files")
    p_render.add_argument("--project", default=None, help="Project directory containing ssot/ (default: auto/cwd)")
    p_render.add_argument(
        "--views",
        default="study,pitch,drill",
        help="Comma-separated views to render: study,pitch,drill (default: all)",
    )
    p_render.add_argument("--strict", action="store_true", help="Exit non-zero on WARN as well as FAIL")

    p_check = sub.add_parser("check", help="Run Layer-1 validation without writing View files")
    p_check.add_argument("--project", default=None, help="Project directory containing ssot/ (default: auto/cwd)")
    p_check.add_argument("--strict", action="store_true", help="Exit non-zero on WARN as well as FAIL")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        return scaffold_project(Path(args.target_dir).expanduser().resolve(), args.title, args.force)

    proj = Path(args.project).expanduser().resolve() if args.project else default_project_dir()
    if args.cmd == "check":
        return run_render_or_check(proj, do_render=False, views=set(), strict=args.strict)

    views = {v.strip().lower() for v in args.views.split(",") if v.strip()}
    return run_render_or_check(proj, do_render=True, views=views, strict=args.strict)


if __name__ == "__main__":
    raise SystemExit(main())
