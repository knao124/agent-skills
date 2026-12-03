#!/usr/bin/env python3
"""統合役に渡す入力を作る。

usage: digest.py <dir> <label> [--all]
  前回の digest 以降に終わったノードの答えと、そのノードの事実を
  <dir>/synthesis/<label>/input.md に書く。--all なら全部。
  T(枠組みの問い)のノードは ledger/frames.jsonl の理論の整理を、予測の検証のノード(pid つき H と T の子の H)は
  ledger/verdicts.jsonl の判定を添える。
  状態は <dir>/synthesis/digest_state.json に残す。label ごとに対象ノードの集合を記録し、
  同じ label で再実行したら同じ集合を出す。新しい label のときだけ未出力のノードを拾う。
"""
import json, os, sys


def load_jsonl(p):
    out = []
    if not os.path.exists(p):
        return out
    for line in open(p, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def main():
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__); sys.exit(0)
    if len(sys.argv) < 3:
        print(__doc__); sys.exit(2)
    d, label = os.path.expanduser(sys.argv[1]), sys.argv[2]
    all_ = "--all" in sys.argv
    tree = json.load(open(os.path.join(d, "tree.json")))
    nodes = tree["nodes"] if isinstance(tree.get("nodes"), dict) else {n["id"]: n for n in tree["nodes"]}
    st_p = os.path.join(d, "synthesis", "digest_state.json")
    state = json.load(open(st_p)) if os.path.exists(st_p) else {}
    seen = set(state.get("seen", []))
    labels = state.get("labels", {})
    if label in labels:
        # 同じ label の再実行は、前回と同じノードの集合を出す(冪等)
        want = set(labels[label])
        done = [n for n in nodes.values() if n["id"] in want]
    elif all_:
        done = [n for n in nodes.values() if n.get("status") in ("done", "failed")]
    else:
        done = [n for n in nodes.values() if n.get("status") in ("done", "failed") and n["id"] not in seen]
    done.sort(key=lambda n: n.get("ended_at") or "")
    ids = {n["id"] for n in done}
    facts = [f for f in load_jsonl(os.path.join(d, "ledger", "facts.jsonl")) if f.get("node") in ids]
    sources = {}
    sp = os.path.join(d, "ledger", "sources.tsv")
    if os.path.exists(sp):
        for i, line in enumerate(open(sp, encoding="utf-8")):
            c = line.rstrip("\n").split("\t")
            if i == 0 or len(c) < 4:
                continue
            sources[c[0]] = c
    frames = [f for f in load_jsonl(os.path.join(d, "ledger", "frames.jsonl")) if f.get("node") in ids]
    verdicts = [v for v in load_jsonl(os.path.join(d, "ledger", "verdicts.jsonl")) if v.get("node") in ids]
    vby = {v.get("node"): v for v in verdicts}
    out = [f"# 統合役の入力 {label}", "", f"新しく終わったノード {len(done)} 本、事実 {len(facts)} 件、"
           f"理論の整理 {len(frames)} 件、予測の判定 {len(verdicts)} 件", ""]
    out.append("## 新しく終わった問いと答え\n")
    for n in done:
        ap = os.path.join(d, "nodes", n["id"], "answer.md")
        ans = open(ap, encoding="utf-8", errors="replace").read().strip() if os.path.exists(ap) else "(答えなし)"
        dp = os.path.join(d, "nodes", n["id"], "debate.md")
        ep = os.path.join(d, "nodes", n["id"], "experiment.md")
        extra = ""
        for p, name in ((dp, "debate.md"), (ep, "experiment.md")):
            if os.path.exists(p):
                extra += f"\n\n### {name}\n" + open(p, encoding="utf-8", errors="replace").read().strip()[:6000]
        tag = ""
        if n["id"] in vby:
            v = vby[n["id"]]
            tag = f" 予測 {v.get('pid') or '(pid なし)'} 判定={v.get('verdict')}"
        out.append(f"### {n['id']} [{n.get('kind')}] d{n.get('depth')} parent={n.get('parent')} "
                   f"status={n.get('status')} r={n.get('reward')}{tag}\n問い: {n.get('question')}\n\n{ans[:5000]}{extra}\n")
    if frames:
        out.append("## 理論の整理(T ノードの frames.jsonl。id の割り当てと重複の統合は統合役が行い、ledger/frameworks.json に取り込む)\n")
        for fr in frames:
            org = "; ".join(f"{o.get('author', '')} {o.get('year', '')} {o.get('title', '')}".strip()
                            for o in fr.get("origin") or [] if isinstance(o, dict)) or "不明"
            out.append(f"### {fr.get('node')} {fr.get('id') or '(id なし)'} {fr.get('name', '')}\n"
                       f"- 原典: {org}(状態: {fr.get('origin_status', '')}、出典 {', '.join(fr.get('source_ids') or []) or '無し'})\n"
                       f"- 中心の命題: {fr.get('core', '')}\n"
                       f"- 機構: {' → '.join(map(str, fr.get('mechanism') or [])) or '無し'}\n"
                       f"- 前提: {'; '.join(map(str, fr.get('assumptions') or [])) or '無し'} / 適用条件: {fr.get('scope', '')}\n"
                       f"- 実証の評価: {fr.get('current_standing', '')}\n"
                       f"- 対立する理論: {', '.join(map(str, fr.get('rivals') or [])) or '無し'} / 当てはまり: {fr.get('fit', '')}({fr.get('fit_reason', '')})")
            for p in fr.get("predictions") or []:
                if isinstance(p, dict):
                    out.append(f"  - 予測 {p.get('pid') or '(pid なし)'}: {p.get('statement', '')}(観測 {p.get('observable', '')}、"
                               f"向き {p.get('direction', '')}、期間 {p.get('horizon', '')})")
            out.append("")
    if verdicts:
        out.append("## 予測の判定(ledger/verdicts.jsonl。frameworks.json の predictions[].verdict と tests に反映する)\n")
        for v in verdicts:
            extra = f" / 予測: {v.get('statement')}(理論 {v.get('framework')}、親 {v.get('parent')})" if not v.get("pid") else ""
            note = f" / {v.get('note')}" if v.get("note") else ""
            out.append(f"- {v.get('pid') or '(pid なし)'} | {v.get('node')} | {v.get('verdict')}{extra}{note}")
        out.append("")
    out.append("## 新しい事実(F id | node | stance | checked | 出典 | claim)\n")
    for f in facts:
        s = sources.get(f.get("sid"), [])
        dom = s[1].split("/")[2] if len(s) > 1 and "://" in s[1] else (s[1] if len(s) > 1 else "")
        out.append(f"- {f.get('fid')} | {f.get('node')} | {f.get('stance','')} | {f.get('checked','未照合')} | "
                   f"{f.get('sid')} {dom} {s[3] if len(s) > 3 else ''} | {f.get('claim','')}")
    od = os.path.join(d, "synthesis", label)
    os.makedirs(od, exist_ok=True)
    open(os.path.join(od, "input.md"), "w", encoding="utf-8").write("\n".join(out) + "\n")
    os.makedirs(os.path.dirname(st_p), exist_ok=True)
    labels[label] = sorted(ids)
    json.dump({"seen": sorted(seen | ids), "labels": labels}, open(st_p, "w"), ensure_ascii=False)
    print(f"{od}/input.md: nodes {len(done)}, facts {len(facts)}, frames {len(frames)}, verdicts {len(verdicts)}")


if __name__ == "__main__":
    main()
