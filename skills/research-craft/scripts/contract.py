"""Validate a pair locally. The schema files are bundled next to this script."""

import hashlib
import json
import math
import re
import unicodedata
from copy import deepcopy
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker

HERE = Path(__file__).resolve().parents[1]
PLACEHOLDER_AXES = frozenset({"確認対象", "その他", "未設定", "TBD", "TODO", "分類", "論点"})
_PLACEHOLDER_AXES_UPPER = frozenset(
    unicodedata.normalize("NFKC", x).strip().upper() for x in PLACEHOLDER_AXES
)
_PLACEHOLDER_STOP_WHEN_STEMS = frozenset(
    {
        "根拠の所在または不足資料を特定する",
        "確認する",
        "調査する",
    }
)
_CURRENT_SCHEMA_VERSION = None

# Built-in domain pack registry embedded so ALL 6 skills enforce identical G1/G2 rules
# even when assets/packs/ is not bundled in the calling skill. Overridden by assets/packs/*.yaml when present.
BUILTIN_PACKS: dict[str, dict] = {
    "general": {
        "kind": "domain_pack",
        "id": "general",
        "legacy_analysis": "一般",
        "strict_trees": False,
        "trees": [
            {"name": "対象全体像", "role": "orientation_and_whole"},
            {"name": "構成要素・構造", "role": "entity_decomposition"},
            {"name": "動態・論点・例外", "role": "exceptions_and_events"},
        ],
        "tier_floors": {"core": 3, "supporting": 2, "minor": 1},
        "mandatory_backbone_slots": [
            "G0_SCOPE_MAP",
            "G1_COMPONENTS",
            "G2_MECHANISM_AND_LIMITS",
        ],
        "has_entity_templates": True,
    },
    "corporate": {
        "kind": "domain_pack",
        "id": "corporate",
        "legacy_analysis": "企業分析",
        "strict_trees": True,
        "trees": [
            {"name": "全社", "role": "orientation_and_whole"},
            {"name": "個別事業", "role": "entity_decomposition"},
            {"name": "個別事象", "role": "exceptions_and_events"},
        ],
        "tier_floors": {"core": 4, "supporting": 2, "minor": 1},
        "mandatory_backbone_slots": [
            "C0_ENTITY_MAP",
            "C1_SCOPE",
            "C2_PORTFOLIO_PL",
            "C3_PERF_CHANGE",
            "C4_CASH_CONVERSION",
            "C6_LIQUIDITY",
            "C8_GOVERNANCE",
            "E1_EVENTS_SCAN",
        ],
        "has_entity_templates": True,
    },
    "book-synthesis": {
        "kind": "domain_pack",
        "id": "book-synthesis",
        "legacy_analysis": "一般",
        "strict_trees": False,
        "trees": [
            {"name": "全体体系・入口定義", "role": "orientation_and_whole"},
            {"name": "主張ロジック・仕組み", "role": "entity_decomposition"},
            {"name": "実例・反証・適用限界", "role": "exceptions_and_events"},
        ],
        "tier_floors": {"core": 3, "supporting": 2, "minor": 1},
        "mandatory_backbone_slots": [
            "BK0_ENTRY_TERMS",
            "BK1_WHOLE_MAP",
            "BK2_THESIS_TREE",
            "BK3_CASES_AND_LIMITS",
        ],
        "has_entity_templates": True,
    },
    "tech-architecture": {
        "kind": "domain_pack",
        "id": "tech-architecture",
        "legacy_analysis": "一般",
        "strict_trees": False,
        "trees": [
            {"name": "全体構成・境界", "role": "orientation_and_whole"},
            {"name": "コンポーネント・データフロー", "role": "entity_decomposition"},
            {"name": "非機能・運用・障害リスク", "role": "exceptions_and_events"},
        ],
        "tier_floors": {"core": 3, "supporting": 2, "minor": 1},
        "mandatory_backbone_slots": [
            "TA0_CONTEXT_BOUNDARY",
            "TA1_COMPONENTS",
            "TA2_NFR_AND_FAILURE",
        ],
        "has_entity_templates": True,
    },
    "market-industry": {
        "kind": "domain_pack",
        "id": "market-industry",
        "legacy_analysis": "一般",
        "strict_trees": False,
        "trees": [
            {"name": "市場定義・規模", "role": "orientation_and_whole"},
            {"name": "バリューチェーン・競争構造", "role": "entity_decomposition"},
            {"name": "規制・技術変化・論点", "role": "exceptions_and_events"},
        ],
        "tier_floors": {"core": 3, "supporting": 2, "minor": 1},
        "mandatory_backbone_slots": [
            "MI0_MARKET_DEF",
            "MI1_VALUE_CHAIN",
            "MI2_DRIVERS_AND_RISKS",
        ],
        "has_entity_templates": True,
    },
}


class Bad(ValueError):
    pass


def need(cond, code, what):
    if not cond:
        raise Bad(f"{code}  {what}")


class Strict(yaml.SafeLoader):
    pass


def unique(loader, node, *args, **kw):
    d = {}
    for k, v in node.value:
        key = loader.construct_object(k, deep=True)
        need(
            isinstance(key, str) and key not in d,
            "YAML_KEY",
            f"キーの重複または文字列以外のキー  {key}",
        )
        d[key] = loader.construct_object(v, deep=True)
    return d


Strict.add_constructor("tag:yaml.org,2002:map", unique)


def read(path):
    v = yaml.load(Path(path).read_text(), Loader=Strict)
    try:
        json.dumps(v, allow_nan=False)
    except (TypeError, ValueError) as err:
        raise Bad("YAML_VALUE  日付は引用符で囲み、数値には有限値を使う") from err
    return v


@lru_cache
def validator(k):
    s = read(HERE / "references" / (k + ".schema.yaml"))
    Draft202012Validator.check_schema(s)
    return Draft202012Validator(s, format_checker=FormatChecker())


def typed(engine, data):
    error = next(engine.iter_errors(data), None)
    if error:
        raise Bad(f"SCHEMA  {error.json_path}  {error.message[:240]}")


def current_schema_version() -> str | None:
    return _CURRENT_SCHEMA_VERSION


def effective_pack(obj: dict) -> str:
    """Resolve effective domain pack ID from v2.0 domain_pack or v1.0 analysis."""
    if obj.get("domain_pack"):
        return obj["domain_pack"]
    return "corporate" if obj.get("analysis") == "企業分析" else "general"


def load_pack_spec(pack_id: str, packs_dir: Path | None = None) -> dict | None:
    """Load declarative pack YAML from assets/packs/<pack_id>.yaml if available,
    falling back to the embedded BUILTIN_PACKS registry so all 6 skills enforce G1/G2 identically.
    Returns None only for unknown/custom pack IDs not found on disk or in BUILTIN_PACKS.
    """
    base = Path(packs_dir) if packs_dir is not None else HERE / "assets/packs"
    path = base / f"{pack_id}.yaml"
    if path.is_file():
        spec = read(path)
        spec["has_entity_templates"] = bool(spec.get("entity_templates"))
        return spec
    if packs_dir is None and pack_id in BUILTIN_PACKS:
        return deepcopy(BUILTIN_PACKS[pack_id])
    return None


def resolve_design_path(base: Path, ref: str) -> Path | None:
    """Resolve a design_ref path/directory relative to base."""
    if not ref:
        return None
    direct = (Path(base) / ref).resolve()
    if direct.is_file():
        return direct
    if direct.is_dir():
        for name in ("output.yaml", "design.yaml"):
            cand = direct / name
            if cand.is_file():
                return cand
    if not ref.endswith(".yaml"):
        cand = (Path(base) / f"{ref}.yaml").resolve()
        if cand.is_file():
            return cand
    return None


def _collect_pack_and_overlay_slots(d: dict, base: Path | None = None) -> set[str]:
    slots: set[str] = set()
    pack = load_pack_spec(effective_pack(d))
    if pack:
        slots.update(pack.get("mandatory_backbone_slots", []))
        for s in pack.get("slots", []):
            if s.get("slot_id"):
                slots.add(s["slot_id"])
        for tier_slots in (pack.get("entity_templates") or {}).values():
            for s in tier_slots:
                if s.get("slot_id"):
                    slots.add(s["slot_id"])
    packs_dirs = [HERE / "assets/packs", HERE.parent / "ssot-craft/assets/packs"]
    for ov_ref in d.get("overlays", []):
        cands: list[Path] = []
        if base is not None:
            cands.append(Path(base) / ov_ref)
        cands.append(Path(ov_ref))
        for pdir in packs_dirs:
            cands.extend(
                [
                    pdir / "overlays" / f"{ov_ref}.yaml",
                    pdir / "overlays/bm" / f"{ov_ref}.yaml",
                    pdir / f"{ov_ref}.yaml",
                ]
            )
        for cand in cands:
            if cand.is_file():
                try:
                    ov = read(cand)
                    for op in ov.get("operations", []):
                        if op.get("slot_id"):
                            slots.add(op["slot_id"])
                        if op.get("target_slot"):
                            slots.add(op["target_slot"])
                except Exception:
                    pass
                break
    return slots


def verify_design_lineage(
    a_data: dict,
    d_data: dict,
    design_data: dict,
    *,
    base: Path | None = None,
    design_dir: Path | None = None,
    exec_out_path: Path | None = None,
    design_path: Path | None = None,
) -> None:
    """Shared Stage 1 (設計) -> Stage 2 (実査) lineage check used by both
    ssot-craft/scripts/validate.py --check-files and research-craft/scripts/reconcile.py --check-files.
    """
    if exec_out_path is not None and design_path is not None:
        need(
            Path(design_path).resolve() != Path(exec_out_path).resolve(),
            "DESIGN_REF",
            "design_ref に自分自身の出力ファイルを指定できません",
        )
    need(isinstance(design_data, dict), "DESIGN_REF", "設計成果物の本体を読み込めません")
    need(
        bool(design_data.get("questions")) and bool(design_data.get("branches")),
        "DESIGN_REF",
        "設計成果物に枝・問いが含まれていません",
    )
    need(
        effective_pack(design_data) == effective_pack(d_data),
        "DESIGN_REF",
        f"設計成果物と実査成果物の domain_pack が一致しません ({effective_pack(design_data)} != {effective_pack(d_data)})",
    )
    need(
        all(q.get("coverage") == "未調査" for q in design_data.get("questions", [])),
        "DESIGN_REF",
        "design_ref の設計成果物に未調査以外の問いが含まれています（実査結果や自己参照は不可）",
    )

    design_branches = {x["id"] for x in design_data.get("branches", [])}
    design_questions = {x["id"] for x in design_data.get("questions", [])}
    design_slots = {
        x["slot_id"]
        for x in (*design_data.get("branches", []), *design_data.get("questions", []))
        if x.get("slot_id")
    }
    design_entities = {
        x["id"] for x in (design_data.get("orientation") or {}).get("entities", [])
    }

    exec_branches = {x["id"] for x in d_data.get("branches", [])}
    exec_questions = {x["id"] for x in d_data.get("questions", [])}
    exec_slots = {
        x["slot_id"]
        for x in (*d_data.get("branches", []), *d_data.get("questions", []))
        if x.get("slot_id")
    }
    exec_entities = {
        x["id"] for x in (d_data.get("orientation") or {}).get("entities", [])
    }
    gap_ids = {g["question_id"] for g in a_data.get("gaps", [])}
    pack_slots = _collect_pack_and_overlay_slots(d_data, base) | _collect_pack_and_overlay_slots(
        design_data, design_dir
    )

    known_targets = (
        design_branches
        | design_questions
        | design_slots
        | design_entities
        | exec_branches
        | exec_questions
        | exec_slots
        | exec_entities
        | gap_ids
        | pack_slots
    )
    for sd in d_data.get("scope_decisions", []):
        need(
            sd["target_id"] in known_targets,
            "SCOPE_DECISION",
            f"scope_decisions.target_id ({sd['target_id']}) が設計成果物・パック・台帳に存在しません",
        )

    non_active_dispositions = ("deferred", "excluded", "pending_prereq", "subsumed", "merged")
    sd_entity_targets = {
        sd["target_id"]
        for sd in d_data.get("scope_decisions", [])
        if sd["target_kind"] == "entity" and sd["disposition"] in non_active_dispositions
    }
    tc_entity_targets = {
        tc["target_id"]
        for tc in d_data.get("tree_changes", [])
        if tc.get("action") in ("mark_out_of_scope", "reclassify_tier")
        and tc["target_id"] in design_entities
    }
    sd_slot_targets = {
        sd["target_id"]
        for sd in d_data.get("scope_decisions", [])
        if sd["target_kind"] in ("backbone_slot", "branch")
        and sd["disposition"] in non_active_dispositions
    }
    tc_slot_targets = {
        tc["target_id"]
        for tc in d_data.get("tree_changes", [])
        if tc.get("action") == "mark_out_of_scope"
        and tc["target_id"] in design_slots
    }

    dropped_entities = sorted(
        design_entities - exec_entities - sd_entity_targets - tc_entity_targets
    )
    need(
        not dropped_entities,
        "DESIGN_REF",
        f"設計エンティティが scope_decisions / tree_changes なしで脱落しています: {dropped_entities}",
    )
    dropped_slots = sorted(design_slots - exec_slots - sd_slot_targets - tc_slot_targets)
    need(
        not dropped_slots,
        "DESIGN_REF",
        f"設計スロットが scope_decisions / tree_changes なしで脱落しています: {dropped_slots}",
    )


def branch_children_map(branches: list[dict] | dict[str, dict]) -> dict[str | None, list[str]]:
    """Return {parent_id: [child_branch_ids...]} preserving input branch order."""
    rows = list(branches.values()) if isinstance(branches, dict) else list(branches)
    children: dict[str | None, list[str]] = {}
    for row in rows:
        children.setdefault(row.get("parent_id"), []).append(row["id"])
    return children


def branch_depth_map(branches_by_id: dict[str, dict]) -> dict[str, int]:
    """Return {branch_id: depth} where parent_id is None => depth 0 (L2), child => 1 (L3), etc."""
    if isinstance(branches_by_id, list):
        branches_by_id = {b["id"]: b for b in branches_by_id}
    depths: dict[str, int] = {}

    def depth_of(bid: str, seen: set[str]) -> int:
        if bid in depths:
            return depths[bid]
        need(bid not in seen, "CYCLE", str(bid))
        parent = branches_by_id[bid].get("parent_id")
        if parent is None:
            depths[bid] = 0
            return 0
        need(parent in branches_by_id, "FK", f"{bid} に存在しない親枝 {parent}")
        d = depth_of(parent, seen | {bid}) + 1
        depths[bid] = d
        return d

    for bid in branches_by_id:
        depth_of(bid, set())
    return depths


def branch_descendants(branch_id: str, children_map: dict[str | None, list[str]]) -> list[str]:
    """Return [branch_id, ...all recursive descendant branch IDs] in DFS preorder."""
    result: list[str] = []
    seen: set[str] = set()

    def walk(bid: str) -> None:
        if bid in seen:
            return
        seen.add(bid)
        result.append(bid)
        for child in children_map.get(bid, []):
            walk(child)

    walk(branch_id)
    return result


def branch_coverage(
    branch_id: str,
    branches: list[dict] | dict[str, dict],
    questions: list[dict] | dict[str, dict],
) -> str:
    """Canonical recursive coverage rollup shared by ssot-craft (tree.html),
    understanding-deck (paginate.py / render.py / viewer.py), and contract.py.

    Returns one of: '矛盾あり' | '確認済' | '一部確認' | '未確認' | '未調査'.
    """
    children = branch_children_map(branches)
    desc = set(branch_descendants(branch_id, children))
    q_rows = list(questions.values()) if isinstance(questions, dict) else list(questions)
    qs = [q for q in q_rows if q.get("branch_id") in desc]
    if not qs:
        return "未調査"
    if any(q.get("counter_refs") for q in qs):
        return "矛盾あり"
    covs = {q["coverage"] for q in qs}
    if covs == {"確認済"}:
        return "確認済"
    if covs & {"確認済", "一部確認"}:
        return "一部確認"
    if "未確認" in covs:
        return "未確認"
    return "未調査"


def evidence_warnings(e: dict) -> list[str]:
    """Return non-fatal design-smell warnings (e.g., >2 intra-tree cross_links in same L1 tree,
    excluding legitimate cross-segment links between distinct segment containers in entity trees,
    plus single-fact direct ref over-duplication across >=3 distinct questions).
    """
    warnings: list[str] = []
    branches = {b["id"]: b for b in e.get("branches", [])}
    questions = {q["id"]: q for q in e.get("questions", [])}
    entities = {
        ent["id"]: ent for ent in (e.get("orientation", {}) or {}).get("entities", [])
    }

    def branch_of(node_id: str) -> str | None:
        if node_id in branches:
            return node_id
        if node_id in questions:
            return questions[node_id].get("branch_id")
        return None

    def root_branch_of(bid: str | None) -> str | None:
        cur = bid
        seen_b: set[str] = set()
        while cur and cur in branches and cur not in seen_b:
            seen_b.add(cur)
            parent = branches[cur].get("parent_id")
            if not parent:
                return cur
            cur = parent
        return cur

    def is_segment_container(bid: str | None) -> bool:
        if not bid or bid not in branches:
            return False
        br = branches[bid]
        ent_id = br.get("entity_id")
        if ent_id and entities.get(ent_id, {}).get("kind") == "segment":
            return True
        return bool(br.get("is_container") and br.get("split_type") == "entity_instance")

    intra_counts: dict[str, int] = {}
    for cl in e.get("cross_links", []):
        b_from = branch_of(cl.get("from_id", ""))
        b_to = branch_of(cl.get("to_id", ""))
        if not b_from or not b_to:
            continue
        t_from = branches[b_from].get("tree")
        t_to = branches[b_to].get("tree")
        if t_from and t_from == t_to:
            r_from = root_branch_of(b_from)
            r_to = root_branch_of(b_to)
            if r_from != r_to and is_segment_container(r_from) and is_segment_container(r_to):
                continue
            intra_counts[t_from] = intra_counts.get(t_from, 0) + 1
    for tree, count in intra_counts.items():
        if count > 2:
            warnings.append(
                f"CROSS_LINK_SMELL  {tree} 内の同一ツリー横断リンクが {count} 件あります（枝設計の分割軸を見直してください）"
            )

    sole_ref_qs: dict[str, list[str]] = {}
    for q in questions.values():
        refs = q.get("refs") or []
        if len(refs) == 1:
            sole_ref_qs.setdefault(refs[0], []).append(q["id"])
    for fid, qids in sole_ref_qs.items():
        if len(qids) >= 3:
            warnings.append(
                f"REF_DUP  事実 {fid} が {len(qids)} 個の問い ({', '.join(qids)}) の唯一の直接根拠として重複しています（問いの統合または context への降格を検討）"
            )
    return warnings


def index(rows, key="id"):
    values = {r[key]: r for r in rows}
    need(len(values) == len(rows), "DUP_ID", f"{key} が重複")
    return values


def check_fk(keys, lookup, where):
    for k in keys:
        need(k in lookup, "FK", f"{where} に存在しない参照 {k}")


def graph(nodes, edges):
    seen = set()

    def visit(k, path):
        need(k not in path, "CYCLE", str(k))
        if k in seen:
            return
        refs = edges(nodes[k])
        check_fk(refs, nodes, k)
        for child in refs:
            visit(child, path | {k})
        seen.add(k)

    for key in nodes:
        visit(key, set())


def access(data, limit):
    if isinstance(data, dict):
        if "access" in data:
            seq = ["公開", "社内", "限定"]
            need(
                seq.index(data["access"]) <= seq.index(limit), "ACCESS", str(data.get("id", "資料"))
            )
        for v in data.values():
            access(v, limit)
    elif isinstance(data, list):
        for v in data:
            access(v, limit)


def ordered(pages):
    need([p["page"] for p in pages] == list(range(1, len(pages) + 1)), "PAGE_NO", "掲載順・連番")


def protected(a, pages):
    if a.get("stage") == "本編" or "approved_pages" in a:
        need(
            a.get("approved_pages") == pages,
            "COPY",
            "承認時のページと本文・順序・図表が一致しません",
        )
    if a.get("approved_titles"):
        need([p["title"] for p in pages] == a["approved_titles"], "COPY", "確定見出しが不一致")


def require_files(files, *formats):
    need(set(formats) <= files, "FILES", str(sorted(set(formats) - files)))


def check_evidence(e, *, schema_version: str | None = None):
    ver = schema_version or _CURRENT_SCHEMA_VERSION
    if ver is None:
        is_v2 = any(
            k in e
            for k in ("domain_pack", "orientation", "scope_decisions", "cross_links", "tree_changes")
        )
    else:
        is_v2 = ver == "2.0"

    s = index(e["sources"])
    b = index(e["branches"])
    f = index(e["facts"])
    q = index(e["questions"])
    graph(b, lambda x: [x["parent_id"]] if x["parent_id"] else [])
    for item in b.values():
        if item["parent_id"]:
            need(b[item["parent_id"]]["tree"] == item["tree"], "TREE", item["id"])

    pack_id = effective_pack(e)
    pack = load_pack_spec(pack_id)
    if is_v2 and e.get("domain_pack") and pack is None:
        need(
            str(e["domain_pack"]).startswith("custom:"),
            "PACK_UNKNOWN",
            f"未知の domain_pack です: {e['domain_pack']}（組み込みパックまたは custom: 接頭辞を使用してください）",
        )

    if e.get("analysis") == "企業分析":
        need(
            {r["tree"] for r in b.values()} == {"全社", "個別事業", "個別事象"},
            "TREE",
            "企業分析の3本",
        )
    if is_v2 and pack and pack.get("strict_trees"):
        expected_trees = {t["name"] for t in pack.get("trees", [])}
        need(
            {r["tree"] for r in b.values()} == expected_trees,
            "TREE",
            f"{pack['id']} のトップツリーが一致しません",
        )

    # Legacy GRAIN check (runs BEFORE empty-leaf check so v1.0 mixed/total preserve exact errors)
    siblings = {}
    for row in b.values():
        if not is_v2:
            need(
                all(k in row for k in ("axis", "grain", "granularity_level")),
                "GRAIN",
                row["id"],
            )
        if (not is_v2) or (
            "split_type" not in row and all(k in row for k in ("axis", "grain", "granularity_level"))
        ):
            if all(k in row for k in ("axis", "grain", "granularity_level")):
                key = (row["tree"], row["parent_id"])
                level = (row["axis"], row["grain"], row["granularity_level"])
                need(level == siblings.setdefault(key, level), "GRAIN", row["id"])

    need(
        len(e["reading_order"]) == len(q) and set(e["reading_order"]) == set(q),
        "READING_ORDER",
        "未回答を含む全問を指定してください",
    )
    graph(f, lambda x: [x["supersedes"]] if "supersedes" in x else [])
    graph(f, lambda x: x.get("calculation", {}).get("inputs", []))
    observations = {}
    for fid, r in f.items():
        key = tuple(
            r.get(k) for k in ("subject", "metric", "period", "definition", "unit", "status")
        )
        observation = key + (r.get("number", r["value"]),)
        origin = fid
        while "supersedes" in f[origin]:
            origin = f[origin]["supersedes"]
        need(
            observations.setdefault(observation, origin) == origin,
            "DUP_FACT",
            f"{fid} の再掲は同じ事実の出典に加えてください",
        )
        check_fk(r["source_ids"], s, fid)
        for sid in r["source_ids"]:
            access(s[sid], r["access"])
        if "number" in r:
            value = (
                unicodedata.normalize("NFKC", r["value"])
                .replace("−", "-")
                .replace("△", "-")
                .replace("▲", "-")
                .replace(",", "")
            )
            m = re.fullmatch(
                r"\s*([+-]?\d+(?:\.\d+)?)\s*"
                + re.escape(unicodedata.normalize("NFKC", r["unit"]))
                + r"(増|減)?\s*",
                value,
            )
            need(m, "DISPLAY", fid)
            shown = Decimal(m[1])
            if m[2] == "減" and shown > 0:
                shown = -shown
            from decimal import ROUND_HALF_UP

            need(
                Decimal(str(r["number"])).quantize(shown, rounding=ROUND_HALF_UP) == shown,
                "DISPLAY",
                fid,
            )
        if r.get("supersedes"):
            old = f[r["supersedes"]]
            need(
                r["source_ids"]
                and old["source_ids"]
                and {(s[k]["title"], s[k]["revision"]) for k in old["source_ids"]}
                != {(s[k]["title"], s[k]["revision"]) for k in r["source_ids"]},
                "CORRECTION",
                fid,
            )
            need(
                all(old[k] == r[k] for k in ("subject", "metric", "period", "definition"))
                and old.get("unit") == r.get("unit")
                and old["source_ids"] != r["source_ids"],
                "CORRECTION",
                fid,
            )
        if "calculation" not in r:
            continue
        calc = r["calculation"]
        op = calc["operation"]
        args = [f[x] for x in calc["inputs"]]
        if r["status"] == "事実":
            need(all(x["status"] == "事実" for x in args), "UNVERIFIED", fid)
        need(all("number" in x for x in args), "NUMBER", fid)
        for x in args:
            access(x, r["access"])
        need(len({x["unit"] for x in args}) == 1, "UNIT", fid)
        xs = [Decimal(str(x["number"])) for x in args]
        if op in ("差", "増減率"):
            need(
                len({(x["definition"], x["metric"], x["subject"]) for x in args}) == 1, "BASIS", fid
            )
        if op == "合計":
            expected = sum(xs)
        else:
            need(len(xs) == 2, "ARITY", fid)
            x, y = xs
            if op == "差":
                expected = y - x
            else:
                need(x != 0, "ZERO", fid)
                expected = (y - x if op == "増減率" else y) * 100 / x
        need(r["unit"] == ("%" if op in ["増減率", "比率"] else args[0]["unit"]), "UNIT", fid)
        need(
            math.isclose(expected, r["number"], rel_tol=1e-10, abs_tol=1e-10),
            "CALC",
            f"{fid} の計算結果は {expected}",
        )
    check_fk(e["reading_order"], q, "reading_order")
    for qid, r in q.items():
        check_fk([r["branch_id"]], b, qid)
        if not is_v2:
            need(
                "granularity_level" in r
                and r["granularity_level"] == b[r["branch_id"]]["granularity_level"],
                "GRAIN",
                qid,
            )
        elif "granularity_level" in r and "granularity_level" in b[r["branch_id"]]:
            need(
                r["granularity_level"] == b[r["branch_id"]]["granularity_level"],
                "GRAIN",
                qid,
            )
        keys = r["refs"] + r["context"] + r["counter_refs"]
        check_fk(keys, f, qid)
        need(len(keys) == len(set(keys)), "ROLE", qid)
        need(all(f[x]["status"] == "事実" for x in r["refs"]), "UNVERIFIED", qid)
        if r.get("counter_refs"):
            need(r.get("conflict", "").strip(), "CONFLICT", qid)
            need(r["coverage"] != "確認済", "CONFLICT", f"{qid} は反証があるため確認済にできません")
        if r["coverage"] == "確認済":
            need(not r.get("request"), "GAP", qid)
        if r.get("evolved_from"):
            need(
                all(isinstance(x, str) and x.strip() for x in r["evolved_from"]),
                "GAP",
                f"{qid}.evolved_from",
            )

    # G3: Parent-owned decomposition (SPLIT), Hybrid ban (HYBRID_BRANCH),
    # Placeholder ban (PLACEHOLDER), Empty-leaf ban (EMPTY_BRANCH)
    children = branch_children_map(b)
    depths = branch_depth_map(b)
    branch_q_counts: dict[str, int] = {}
    for r in q.values():
        branch_q_counts[r["branch_id"]] = branch_q_counts.get(r["branch_id"], 0) + 1

    # Pass 1: HYBRID_BRANCH / is_container consistency across all branches first
    for bid, row in b.items():
        has_children = bool(children.get(bid))
        direct_q_count = branch_q_counts.get(bid, 0)
        if row.get("is_container") is True:
            need(
                has_children and direct_q_count == 0,
                "HYBRID_BRANCH",
                f"{bid} は is_container: true ですが子枝の有無または直接問いと矛盾します",
            )
        if is_v2 and has_children and direct_q_count > 0:
            need(
                False,
                "HYBRID_BRANCH",
                f"{bid} は子枝と直接問いを同時に持つハイブリッド枝です（コンテナ枝と葉枝を分離してください）",
            )

    # Pass 2: SPLIT, PLACEHOLDER, EMPTY_BRANCH
    for bid, row in b.items():
        has_children = bool(children.get(bid))
        direct_q_count = branch_q_counts.get(bid, 0)
        if has_children and (is_v2 or row.get("split_type") or row.get("split_axis")):
            need(
                bool(row.get("split_type")) and bool(row.get("split_axis")),
                "SPLIT",
                f"{bid} には split_type と split_axis が必要です",
            )
            if depths[bid] >= 1:
                br_rule = row.get("boundary_rule")
                need(
                    isinstance(br_rule, dict)
                    and all(
                        isinstance(br_rule.get(k), str) and br_rule[k].strip()
                        for k in ("unit", "split_example", "keep_example")
                    ),
                    "SPLIT",
                    f"{bid}（L{depths[bid] + 2}親枝）には boundary_rule が必要です",
                )
        axes_to_check = []
        if row.get("split_axis") is not None:
            axes_to_check.append(row["split_axis"])
        if is_v2 and row.get("axis") is not None:
            axes_to_check.append(row["axis"])
        norm_tree = unicodedata.normalize("NFKC", row["tree"]).strip()
        norm_label = unicodedata.normalize("NFKC", row["label"]).strip()
        for ax in axes_to_check:
            norm_ax = unicodedata.normalize("NFKC", ax).strip()
            need(
                norm_ax.upper() not in _PLACEHOLDER_AXES_UPPER
                and norm_ax != norm_tree
                and norm_ax != norm_label,
                "PLACEHOLDER",
                f"{bid} の分割軸 {ax!r} はプレースホルダです",
            )
        if is_v2:
            norm_sw = unicodedata.normalize("NFKC", row.get("stop_when", "")).strip()
            sw_stem = norm_sw.rstrip("。.")
            need(
                sw_stem not in _PLACEHOLDER_STOP_WHEN_STEMS
                and sw_stem.upper() not in _PLACEHOLDER_AXES_UPPER,
                "PLACEHOLDER",
                f"{bid} の stop_when が未記入の雛形のままです",
            )
        need(
            has_children or direct_q_count > 0,
            "EMPTY_BRANCH",
            f"{bid} は子枝も問いも持たない空枝です",
        )

    # Index orientation entities early so G4 subsumed_by FK and G2 can both use them
    entities: dict[str, dict] = {}
    if is_v2:
        need("orientation" in e, "ENTITY_COV", "v2.0 には orientation が必要です")
    if "orientation" in e:
        entities = index(e["orientation"]["entities"])

        def _entity_parent_edges(ent: dict) -> list[str]:
            edges: list[str] = []
            pid = ent.get("parent_entity_id")
            if pid:
                edges.append(pid)
            seg_ref = ent.get("segment")
            if seg_ref:
                for cand_id, cand in entities.items():
                    if seg_ref in (cand_id, cand["name"]):
                        if cand_id not in edges:
                            edges.append(cand_id)
                        break
            return edges

        # R2-P0-2: Detect cycles across BOTH parent_entity_id AND segment references
        graph(entities, _entity_parent_edges)

    active_slots = {x["slot_id"] for x in (*b.values(), *q.values()) if x.get("slot_id")}
    superseded_facts = {fact["supersedes"] for fact in f.values() if fact.get("supersedes")}

    # G4(b)(c): ScopeDecision integrity (active whenever scope_decisions is present)
    scope_decisions = e.get("scope_decisions", [])
    seen_sd_keys: dict[tuple[str, str], str] = {}
    seen_sd_by_id: dict[str, str] = {}
    for sd in scope_decisions:
        sd_key = (sd["target_id"], sd["target_kind"])
        need(
            sd_key not in seen_sd_keys,
            "SCOPE_DECISION",
            f"scope_decisions に同一対象 ({sd['target_id']}, {sd['target_kind']}) が重複しています",
        )
        seen_sd_keys[sd_key] = sd["disposition"]
        if sd["target_id"] in seen_sd_by_id:
            need(
                seen_sd_by_id[sd["target_id"]] == sd["disposition"],
                "SCOPE_DECISION",
                f"scope_decisions で {sd['target_id']} に矛盾する disposition が混在しています",
            )
        seen_sd_by_id[sd["target_id"]] = sd["disposition"]

    valid_subsumed_targets = set(b) | set(q) | set(entities) | active_slots
    disposed_dispositions = ("deferred", "excluded", "pending_prereq", "subsumed", "merged")
    disposed_targets = {
        sd["target_id"]
        for sd in scope_decisions
        if sd["disposition"] in disposed_dispositions
    }
    subsumed_edges: dict[str, list[str]] = {}
    prereq_edges: dict[str, list[str]] = {}
    for sd in scope_decisions:
        disp = sd["disposition"]
        if disp == "excluded":
            refs = sd.get("evidence_refs", [])
            need(bool(refs), "SCOPE_DECISION", f"{sd['target_id']} の除外には evidence_refs が必要です")
            check_fk(refs, f, sd["target_id"])
            need(
                all(f[fid]["status"] == "事実" for fid in refs),
                "UNVERIFIED",
                f"{sd['target_id']} の除外根拠は確定事実のみ使用できます",
            )
            need(
                all(fid not in superseded_facts for fid in refs),
                "SCOPE_DECISION",
                f"{sd['target_id']} の除外根拠に訂正前の事実が含まれています",
            )
        elif disp == "pending_prereq":
            prereq = sd.get("prerequisite_question_id")
            need(bool(prereq), "SCOPE_DECISION", f"{sd['target_id']} には prerequisite_question_id が必要です")
            check_fk([prereq], q, sd["target_id"])
            need(
                prereq != sd["target_id"],
                "SCOPE_DECISION",
                f"{sd['target_id']} が自分自身を前提問いに指定できません",
            )
            need(
                q[prereq]["coverage"] != "確認済",
                "SCOPE_DECISION",
                f"{sd['target_id']} の前提問い {prereq} はすでに確認済です",
            )
            prereq_edges.setdefault(sd["target_id"], []).append(prereq)
        elif disp in ("subsumed", "merged"):
            sub = sd.get("subsumed_by")
            need(bool(sub), "SCOPE_DECISION", f"{sd['target_id']} には subsumed_by が必要です")
            need(
                sub != sd["target_id"],
                "SCOPE_DECISION",
                f"{sd['target_id']} の subsumed_by が自己参照です",
            )
            need(
                sub in valid_subsumed_targets,
                "FK",
                f"{sd['target_id']} の subsumed_by ({sub}) が存在しません",
            )
            subsumed_edges.setdefault(sd["target_id"], []).append(sub)

    # R3-P2-1: Detect circular pending_prereq chains AND forbid targeting disposed questions
    visited_pre: set[str] = set()

    def _walk_prereq(node: str, path: set[str]) -> None:
        need(
            node not in path,
            "SCOPE_DECISION",
            f"pending_prereq の循環参照 (CYCLE): {node}",
        )
        if node in visited_pre:
            return
        for nxt in prereq_edges.get(node, []):
            _walk_prereq(nxt, path | {node})
        visited_pre.add(node)

    for start_node in prereq_edges:
        _walk_prereq(start_node, set())

    for sd in scope_decisions:
        if sd["disposition"] == "pending_prereq":
            prereq = sd["prerequisite_question_id"]
            need(
                prereq not in disposed_targets,
                "SCOPE_DECISION",
                f"{sd['target_id']} の前提問い {prereq} 自体が処分済み（deferred/excluded/pending_prereq等）です",
            )

    # R2-P0-1: Detect circular subsumed_by chains AND forbid subsuming into disposed targets
    visited_sub: set[str] = set()

    def _walk_subsumed(node: str, path: set[str]) -> None:
        need(
            node not in path,
            "SCOPE_DECISION",
            f"subsumed_by の循環参照 (CYCLE): {node}",
        )
        if node in visited_sub:
            return
        for nxt in subsumed_edges.get(node, []):
            _walk_subsumed(nxt, path | {node})
        visited_sub.add(node)

    for start_node in subsumed_edges:
        _walk_subsumed(start_node, set())

    for sd in scope_decisions:
        if sd["disposition"] in ("subsumed", "merged"):
            sub = sd["subsumed_by"]
            need(
                sub not in disposed_targets,
                "SCOPE_DECISION",
                f"{sd['target_id']} の subsumed_by ({sub}) 自体が処分済み（deferred/excluded/subsumed等）です",
            )

    # Cross-links and tree_changes FK validation
    valid_nodes = set(b) | set(q)
    for cl in e.get("cross_links", []):
        need(cl["from_id"] in valid_nodes, "FK", f"cross_links.from_id に存在しない参照 {cl['from_id']}")
        need(cl["to_id"] in valid_nodes, "FK", f"cross_links.to_id に存在しない参照 {cl['to_id']}")
        need(cl["from_id"] != cl["to_id"], "CROSS_LINK", f"自己参照は不可: {cl['from_id']}")
        if cl["relation"] == "contradicts":
            for nid in (cl["from_id"], cl["to_id"]):
                if nid in q:
                    need(
                        q[nid]["coverage"] != "確認済",
                        "CONFLICT",
                        f"{nid} には contradicts リンクがあるため確認済にできません",
                    )
                elif nid in b:
                    need(
                        branch_coverage(nid, b, q) != "確認済",
                        "CONFLICT",
                        f"枝 {nid} には contradicts リンクがあるため全問確認済にできません",
                    )

    valid_tc_targets = set(b) | set(q) | set(entities) | disposed_targets | active_slots
    for tc in e.get("tree_changes", []):
        if tc.get("trigger_fact_ids"):
            check_fk(tc["trigger_fact_ids"], f, f"tree_changes:{tc['target_id']}")
        if tc.get("action") in ("split_question", "merge_question") and tc.get("to_ids"):
            check_fk(tc["to_ids"], q, f"tree_changes:{tc['target_id']}.to_ids")
            need(
                tc["target_id"] in valid_tc_targets or tc["target_id"] in tc.get("from_ids", []),
                "FK",
                f"tree_changes.target_id ({tc['target_id']}) が存在しません",
            )
        else:
            need(
                tc["target_id"] in valid_tc_targets,
                "FK",
                f"tree_changes.target_id ({tc['target_id']}) が存在しません",
            )

    # G1: Backbone accounting (v2.0 when pack spec is available)
    if is_v2 and pack and pack.get("mandatory_backbone_slots"):
        decided_slots = {
            sd["target_id"]
            for sd in scope_decisions
            if sd["target_kind"] == "backbone_slot"
            and sd["disposition"] in disposed_dispositions
        }
        missing_slots = sorted(set(pack["mandatory_backbone_slots"]) - (active_slots | decided_slots))
        need(not missing_slots, "BACKBONE", f"必須バックボーンスロットが未計上です: {missing_slots}")

    # G2: Orientation Entity Completeness & Tier Floor
    if "orientation" in e:
        has_ent_tpl = bool(pack.get("has_entity_templates") or pack.get("entity_templates")) if pack else False
        if is_v2 and has_ent_tpl:
            need(
                len(entities) >= 1,
                "ENTITY_COV",
                f"{pack['id']} パックでは orientation.entities に1件以上の構成主体が必要です",
            )
        for row in b.values():
            if row.get("entity_id"):
                check_fk([row["entity_id"]], entities, row["id"])
        for qid, r in q.items():
            if r.get("entity_id"):
                check_fk([r["entity_id"]], entities, qid)

        default_floors = {"core": 3, "supporting": 2, "minor": 1}
        tier_floors = (pack.get("tier_floors") if pack else None) or default_floors

        decided_entities = {
            sd["target_id"]
            for sd in scope_decisions
            if sd["target_kind"] == "entity"
            and sd["disposition"] in disposed_dispositions
        }

        # R2-P0-2: Build parent->children map of active entities; a segment is exempt ONLY if
        # it has at least one active NON-segment descendant entity.
        active_children_by_ent: dict[str, set[str]] = {eid: set() for eid in entities}
        for other_id, other in entities.items():
            if other_id in decided_entities:
                continue
            pid = other.get("parent_entity_id")
            if pid and pid in active_children_by_ent:
                active_children_by_ent[pid].add(other_id)
            seg_ref = other.get("segment")
            if seg_ref:
                for cand_id, cand in entities.items():
                    if cand_id != other_id and seg_ref in (cand_id, cand["name"]):
                        active_children_by_ent[cand_id].add(other_id)
                        break

        def _has_active_non_segment_descendant(seg_id: str) -> bool:
            stack = list(active_children_by_ent.get(seg_id, ()))
            seen_d: set[str] = {seg_id}
            while stack:
                cur_id = stack.pop()
                if cur_id in seen_d:
                    continue
                seen_d.add(cur_id)
                if cur_id in decided_entities:
                    continue
                if entities[cur_id]["kind"] != "segment":
                    return True
                stack.extend(active_children_by_ent.get(cur_id, ()))
            return False

        def is_entity_descendant(child_id: str, anc_id: str) -> bool:
            cur = entities.get(child_id)
            seen_e: set[str] = set()
            while cur and cur["id"] not in seen_e:
                seen_e.add(cur["id"])
                pid = cur.get("parent_entity_id")
                if pid == anc_id:
                    return True
                if pid and pid in entities:
                    cur = entities[pid]
                    continue
                seg_ref = cur.get("segment")
                if seg_ref:
                    anc = entities.get(anc_id)
                    if anc and seg_ref in (anc_id, anc["name"]):
                        return True
                    next_seg = next(
                        (
                            c
                            for cid, c in entities.items()
                            if cid != cur["id"] and seg_ref in (cid, c["name"])
                        ),
                        None,
                    )
                    if next_seg:
                        cur = next_seg
                        continue
                break
            return False

        def effective_branch_entity(bid: str) -> str | None:
            cur: str | None = bid
            while cur is not None:
                ent_id = b[cur].get("entity_id")
                if ent_id:
                    return ent_id
                cur = b[cur].get("parent_id")
            return None

        entity_q_counts: dict[str, int] = {eid: 0 for eid in entities}
        for qid, r in q.items():
            q_ent = r.get("entity_id")
            b_ent = effective_branch_entity(r["branch_id"])
            if q_ent and b_ent and q_ent != b_ent:
                need(
                    is_entity_descendant(q_ent, b_ent),
                    "ENTITY_COV",
                    f"{qid} の entity_id ({q_ent}) が所属枝の entity_id ({b_ent}) と矛盾します",
                )
            target_eid = q_ent or b_ent
            if target_eid in entity_q_counts:
                entity_q_counts[target_eid] += 1

        for eid, ent in entities.items():
            if ent["kind"] == "segment" and _has_active_non_segment_descendant(eid):
                continue
            floor = tier_floors.get(ent["tier"], default_floors[ent["tier"]])
            count = entity_q_counts[eid]
            need(
                count >= floor or eid in decided_entities,
                "ENTITY_COV",
                f"{eid} ({ent['tier']}) の問い数 {count} が下限 {floor} 未満です",
            )

        # R3-P2-5: Forbid subsuming a non-segment entity into a segment container with 0 direct questions
        for sd in scope_decisions:
            if sd["disposition"] in ("subsumed", "merged") and sd["target_kind"] == "entity":
                tgt_ent = entities.get(sd["target_id"])
                sub_ent = entities.get(sd.get("subsumed_by", ""))
                if (
                    sub_ent is not None
                    and sub_ent["kind"] == "segment"
                    and (tgt_ent is None or tgt_ent["kind"] != "segment")
                ):
                    need(
                        entity_q_counts.get(sub_ent["id"], 0) > 0,
                        "SCOPE_DECISION",
                        f"{sd['target_id']} の subsumed_by ({sub_ent['id']}) は直接の問いが0件の segment コンテナです",
                    )

    # G5: Orphan Fact Accounting (v2.0)
    if is_v2:
        referenced: set[str] = set()
        for r in q.values():
            referenced.update(r["refs"])
            referenced.update(r["context"])
            referenced.update(r["counter_refs"])
        for sd in scope_decisions:
            referenced.update(sd.get("evidence_refs", []))
        stack = list(referenced)
        while stack:
            fid = stack.pop()
            fact = f.get(fid)
            if not fact:
                continue
            deps = list(fact.get("calculation", {}).get("inputs", []))
            if "supersedes" in fact:
                deps.append(fact["supersedes"])
            for dep in deps:
                if dep not in referenced:
                    referenced.add(dep)
                    stack.append(dep)
        for fid, fact in f.items():
            if fid in referenced:
                need(
                    "unassigned_reason" not in fact,
                    "ORPHAN_FACT",
                    f"{fid} は問い・除外根拠等から参照されているため unassigned_reason を付けられません",
                )
            else:
                need(
                    fact.get("unassigned_reason")
                    in ("context_only", "out_of_scope", "pending_tree_update"),
                    "ORPHAN_FACT",
                    f"{fid} はどの問い・除外根拠からも参照されておらず unassigned_reason もありません",
                )

    return s, b, f, q


def check_visual(v, e):
    if not e:
        need(not v.get("series") and not v.get("source_id"), "FK", "図表の元データ")
        return
    s, _, f, _ = e
    check_fk(v.get("series", []), f, "series")
    need(all("number" in f[x] for x in v.get("series", [])), "NUMBER", "図表")
    series = [f[k] for k in v.get("series", [])]
    need(len({x["unit"] for x in series}) <= 1, "UNIT", "図表")
    if len(series) > 1 and v["type"] not in ("通期PL", "部門利益増減", "上期費用構成"):
        keys = {(x["subject"], x["metric"], x["definition"]) for x in series}
        if len(keys) == 1:
            periods = [tuple(int(n) for n in re.findall(r"\d+", x["period"])) for x in series]
            need(periods == sorted(periods), "ORDER", "時系列が逆順です")
            if len(set(periods)) != len(periods):
                need(
                    v["series"] == [k for k in f if k in v["series"]], "ORDER", "定義順が異なります"
                )
        else:
            need(v["series"] == [k for k in f if k in v["series"]], "ORDER", "定義順が異なります")
    if v.get("display_values") is not None:
        need(
            v["display_values"] == [f[k]["value"] for k in v.get("series", [])],
            "DISPLAY",
            "図表の表示値",
        )
    if v.get("short_labels") is not None:
        need(
            len(v["short_labels"]) == len(v.get("series", [])),
            "SERIES",
            "short_labels の件数が series と一致しません",
        )
    if v.get("bar_tones") is not None:
        need(
            len(v["bar_tones"]) == len(v.get("series", [])),
            "SERIES",
            "bar_tones の件数が series と一致しません",
        )
    if v.get("reference_line") is not None:
        rl = v["reference_line"]
        need(bool(v.get("series")), "SERIES", "reference_line には series が必要です")
        need(
            not isinstance(rl.get("value"), bool) and math.isfinite(float(rl["value"])),
            "NUMBER",
            "reference_line.value は有限数値である必要があります",
        )
        s_vals = [float(x["number"]) for x in series]
        lo_v, hi_v = min(s_vals), max(s_vals)
        ref_v = float(rl["value"])
        scale_ref = max(hi_v - lo_v, abs(hi_v), abs(lo_v), 1.0)
        need(
            (lo_v - 1.5 * scale_ref <= ref_v <= hi_v + 0.75 * scale_ref)
            and (lo_v < 0.0 or ref_v >= 0.0),
            "NUMBER",
            f"reference_line.value ({ref_v:g}) が系列範囲 [{lo_v:g}, {hi_v:g}] から大きく逸脱しています",
        )
    if v.get("kpi_strip") is not None:
        need(2 <= len(v["kpi_strip"]) <= 4, "KPI", "kpi_strip は 2〜4 項目で指定してください")
    if v.get("table") is not None:
        tbl = v["table"]
        ncols = len(tbl.get("headers", []))
        need(2 <= ncols <= 8, "TABLE", "table.headers は 2〜8 列で指定してください")
        if tbl.get("col_widths") is not None:
            need(
                len(tbl["col_widths"]) == ncols
                and all(not isinstance(w, bool) and float(w) > 0 for w in tbl["col_widths"]),
                "TABLE",
                "table.col_widths は headers と同数の正値である必要があります",
            )
        if tbl.get("aligns") is not None:
            need(
                len(tbl["aligns"]) == ncols,
                "TABLE",
                "table.aligns の列数が headers と一致しません",
            )
        need(bool(tbl.get("rows")), "TABLE", "table.rows は 1 行以上必要です")
        def _has_visible_text(val) -> bool:
            return bool(re.sub(r"[\s\u200b-\u200f\u2060\ufeff]+", "", str(val)))

        for r_idx, row in enumerate(tbl["rows"], 1):
            cells = row.get("cells", [])
            need(
                len(cells) == ncols,
                "TABLE",
                f"table.rows[{r_idx}] の列数が headers ({ncols}) と一致しません",
            )
            for c_idx, cell in enumerate(cells, 1):
                if isinstance(cell, dict):
                    ct = str(cell.get("text", ""))
                    need(
                        _has_visible_text(ct),
                        "TABLE",
                        f"table.rows[{r_idx}].cells[{c_idx}] が空です（意図的な空欄は「—」等を明示してください）",
                    )
                    if "sub" in cell:
                        need(
                            _has_visible_text(cell["sub"]),
                            "TABLE",
                            f"table.rows[{r_idx}].cells[{c_idx}].sub が空です",
                        )
                else:
                    need(
                        _has_visible_text(cell),
                        "TABLE",
                        f"table.rows[{r_idx}].cells[{c_idx}] が空です（意図的な空欄は「—」等を明示してください）",
                    )
    if v.get("panels") is not None:
        need(2 <= len(v["panels"]) <= 3, "PANEL", "panels は 2〜3 列で指定してください")
        for p_idx, pan in enumerate(v["panels"], 1):
            need(bool(pan.get("items")), "PANEL", f"panels[{p_idx}].items が空です")
    if v.get("callout") is not None:
        need(bool(v["callout"].get("items")), "CALLOUT", "callout.items が空です")
    if "source_id" in v:
        k = v["source_id"]
        check_fk([k], s, "excerpt")
        if "quote" in s[k]:
            need(v["excerpt"] in s[k]["quote"], "EXCERPT", k)


def check_story(st, e):
    cs = index(st["claims"])
    order = st["order"]
    check_fk(order, cs, "order")
    need(
        {x for x, c in cs.items() if c["decision"] in ["採用", "検討中"]} == set(order),
        "WITHDRAWN",
        "採否と説明順が一致しない",
    )
    if st.get("evidence_id") or any(c["fact_ids"] for c in cs.values()):
        need(
            e and (e["id"], e["revision"]) == (st.get("evidence_id"), st.get("evidence_revision")),
            "VERSION",
            "根拠の版",
        )
    fs = index(e["facts"]) if e else {}
    superseded = {fact["supersedes"] for fact in fs.values() if fact.get("supersedes")}
    for k, c in cs.items():
        check_fk(c["fact_ids"], fs, k)
        need(
            all(x not in superseded for x in c["fact_ids"]),
            "STALE",
            f"{k} が訂正前の事実を参照しています",
        )
        if c["basis"] == "事実":
            need(all(fs[x]["status"] == "事実" for x in c["fact_ids"]), "UNVERIFIED", k)
    index(st["gaps"], "question_id")
    return cs


def local(root, name):
    path = (root / name).resolve()
    need(path.is_relative_to(root.resolve()), "PATH", name)
    return path


def existing(path):
    need(path.is_file() and path.stat().st_size, "FILES", str(path))
    return path


def pdf_source(source, assets, catalog):
    import pymupdf

    row = catalog.get(source["id"])
    if row:
        need(
            all(row[k] == source[k] for k in ("title", "revision", "locator")),
            "SOURCE",
            source["id"],
        )
        path = existing(assets / row["pdf"])
        page = row["physical"]
        if "physical" in source:
            need(page == source["physical"], "PAGE", source["id"])
    else:
        path = existing(assets / source["location"])
        match = re.fullmatch(r"p\.\s*(\d+)", source["locator"])
        page = source.get("physical", int(match[1]) if match else None)
        row = {}
    with pymupdf.open(path) as doc:
        need(type(page) == int and 1 <= page <= len(doc), "PAGE", source["id"])

        def normalize(s):
            return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))

        content = normalize(doc[page - 1].get_text())
        digest = source.get("sha256") or row.get("sha256")
        if digest:
            need(hashlib.sha256(path.read_bytes()).hexdigest() == digest, "SOURCE", "PDFの版")
        else:
            need(
                all(normalize(source[k]) in content for k in ("title", "revision", "locator")),
                "SOURCE",
                "ページ上の版表示かPDFのsha256が必要です",
            )
        if source.get("quote"):
            need(normalize(source["quote"]) in content, "EXCERPT", source["id"])
    return path, page, row


def verify_files(a, b, base, assets):
    for item in b["files"]:
        path = existing(local(base, item["path"]))
        if item["format"] == "pptx" and b.get("kind") in (
            "understanding.output",
            "explanation.output",
            "slides.output",
        ):
            from pptx import Presentation

            prs = Presentation(path)
            stamp = prs.core_properties.comments or ""
            if stamp.startswith("deck-v1:"):
                expected = "deck-v1:" + digest(b["data"]["pages"]) + ":" + fingerprint(prs)
                need(stamp == expected, "COPY", "原稿またはPPTXが生成後に変更されました")
    catalog = read(assets / "catalog.yaml") if (assets / "catalog.yaml").is_file() else {}
    for data in (a.get("data", {}), b.get("data", {})):
        for material in data.get("materials", []):
            location = material.get("location", "")
            if location and not re.match("https?://", location):
                existing(assets / location)
        for s in data.get("evidence", data).get("sources", []):
            for m in a.get("data", {}).get("materials", []):
                if (
                    not s.get("location")
                    and m["title"] == s["title"]
                    and m["revision"] == s["revision"]
                    and "location" in m
                ):
                    s = dict(s, location=m["location"])
            loc = s.get("location", "")
            if s["id"] in catalog or (
                loc.lower().endswith(".pdf") and not re.match("https?://", loc)
            ):
                pdf_source(s, assets, catalog)
            elif loc and not re.match("https?://", loc):
                existing(assets / loc)
        for link in data.get("page_links", []):
            import pymupdf

            with pymupdf.open(existing(base / link["document"])) as pdf:
                need(link["page"] <= len(pdf), "PAGE", link["document"])


def verify_gaps(gaps, questions, scope_decisions=(), tree_changes=()):
    for g in gaps:
        gid = g["question_id"]
        q = questions.get(gid)
        direct_verbatim = bool(q and all(q[k] == g[k] for k in ("question", "purpose", "period")))
        refined_tc = any(
            tc.get("action") == "refine_question"
            and tc.get("target_id") == gid
            for tc in tree_changes
        )
        direct = direct_verbatim or bool(q and refined_tc)
        evolved_qs = [item for item in questions.values() if gid in item.get("evolved_from", [])]
        evolved_ids = {item["id"] for item in evolved_qs}
        has_evolve_tc = any(
            tc.get("action") in ("split_question", "merge_question", "refine_question")
            and (
                (
                    tc.get("target_id") in evolved_ids
                    and (gid in tc.get("from_ids", []) or tc.get("target_id") == gid)
                )
                or (
                    tc.get("target_id") == gid
                    and bool(set(tc.get("to_ids", [])) & evolved_ids)
                )
            )
            for tc in tree_changes
        )
        evolved = bool(evolved_qs) and has_evolve_tc
        disposed = any(
            sd.get("target_id") == gid
            and sd.get("target_kind") in ("gap", "question")
            and sd.get("disposition")
            in ("excluded", "merged", "subsumed", "deferred", "pending_prereq")
            for sd in scope_decisions
        )
        need(direct or evolved or disposed, "GAP", gid)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def fingerprint(prs):
    # Include editable table cells, shape order, position, and embedded excerpt images.
    return digest(
        [
            [
                (
                    sh._element.xml,
                    hashlib.sha256(sh.image.blob).hexdigest() if hasattr(sh, "image") else "",
                )
                for sh in slide.shapes
            ]
            for slide in prs.slides
        ]
    )


def validate_pair(
    domain, a, b, schemas=None, *, base=None, check_files=False, assets=None, after=None
):
    global _CURRENT_SCHEMA_VERSION
    v = schemas or (validator("input"), validator("output"))
    typed(v[0], a)
    typed(v[1], b)
    need(
        a["schema_version"] == b["schema_version"],
        "VERSION",
        f"入出力の schema_version が一致しません ({a['schema_version']} != {b['schema_version']})",
    )
    need(
        a["id"] == b["input_id"] and a["revision"] == b["input_revision"],
        "VERSION",
        "入力のIDまたは版",
    )
    need(a["example"] == b["example"], "EXAMPLE", "作例と実案件の混在")
    access(a, a["access"])
    access(b, b["access"])
    access(a, b["access"])
    if "unresolved" in a:
        need(
            b["state"] == "入力不足" and not b["files"] and "data" not in b,
            "BLOCKED",
            "未入力の項目が残ったまま成果物を確定できない",
        )
        return True
    done = b["state"] == "完了"
    prev_version = _CURRENT_SCHEMA_VERSION
    _CURRENT_SCHEMA_VERSION = (
        "2.0"
        if (a.get("schema_version") == "2.0" or b.get("schema_version") == "2.0")
        else b.get("schema_version")
    )
    try:
        if "data" in b:
            if a["kind"] in ["research.input", "story.input"]:
                need(
                    b["data"]["revision"] == b["revision"],
                    "VERSION",
                    "本体の版と出力の版が一致しない",
                )
            index(b["files"], "path")
            domain(a["data"], b["data"], {x["format"] for x in b["files"]}, done)
            if after:
                need(base is not None or a["example"], "PATH", "案件ディレクトリを指定してください")
                after(a, b, base or HERE / "examples", check_files)
    finally:
        _CURRENT_SCHEMA_VERSION = prev_version
    if check_files:
        need(base is not None, "PATH", "出力先を指定してください")
    if base:
        for item in b["files"]:
            path = local(base, item["path"])
            need(path.suffix.lower() == "." + item["format"], "FILES", item["path"])
        if check_files:
            verify_files(a, b, base, assets or base)
    return True


def load_files(pair, inp, out, check_files=False, assets=None):
    a, b = read(inp), read(out)
    for item in b["files"] if isinstance(b, dict) and isinstance(b.get("files"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            need(
                (Path(out).parent / item["path"]).resolve()
                not in (Path(inp).resolve(), Path(out).resolve()),
                "PATH",
                "入出力を上書きできません",
            )
    pair(
        a,
        b,
        base=Path(out).resolve().parent,
        check_files=check_files,
        assets=assets or Path(inp).resolve().parent,
    )
    return a, b


def cli(load_pair):
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--check-files", action="store_true")
    parser.add_argument("--assets", type=Path)
    args = parser.parse_args()
    try:
        if args.output:
            load_pair(args.input, args.output, args.check_files, args.assets)
        else:
            a = read(args.input)
            typed(validator("input"), a)
            access(a, a["access"])
            if args.check_files:
                verify_files(a, {"files": []}, args.input.parent, args.assets or args.input.parent)
    except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as e:
        parser.error(str(e))
    print("OK", args.input)
