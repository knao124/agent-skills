#!/usr/bin/env python3
"""骨格の主張と事実が、読者向けの骨格(outline.md)、脚注(footnotes.json)、報告書から落ちていないかを確かめる。

使い方:
    python3 claims_diff.py <dir>                       # 既定の検査
    python3 claims_diff.py <dir> --old A.md --new B.md # 2 つの版の間で消えた C/F/S id と引用数の増減

既定の検査(結果は synthesis/claims_diff.md、標準出力に要約):
  (1) spine.md の全 C と reframe.md の全 R が、outline.md のいずれかの章の `- 担う主張:` の行にあるか
  (2) spine.md の F id が footnotes.json のいずれかの注にあるか(注の F か、同じ S id の F で可)
  (3) report.md の本文(`## 注` より前)に、outline.md の全章の見出しがあるか(番号と記号を除いて照らす)
  spine.md、outline.md、footnotes.json、report.md のどれかが無ければ、何が無いかを書いて終了コード 1。
  reframe.md が無ければ R の検査を省き、そう書く。
版の比較: old にあって new に無い C/F/S id、id の種類ごとの出現数の増減、出現数が減った id。
  結果は synthesis/claims_diff_versions.md と標準出力。
既定の入力のパスは絶対パスか <dir> からの相対。--old / --new はカレントからの相対、無ければ <dir> からの相対。落ちがあれば終了コード 1、無ければ 0。
"""
import argparse
import json
import os
import re
import sys
from collections import Counter

ID_RE = {k: re.compile(r"\b%s\d+\b" % k) for k in ("C", "F", "S")}


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def resolve(d, p):
    """--old / --new のパス: 絶対パスか、カレントからの相対、無ければ <dir> からの相対(今までどおり)。"""
    p = os.path.expanduser(p)
    if os.path.isabs(p) or os.path.exists(p):
        return os.path.abspath(p)
    return os.path.join(d, p)


def in_dir(d, p):
    """既定の入力のパス: 絶対パスか、<dir> からの相対。"""
    p = os.path.expanduser(p)
    return p if os.path.isabs(p) else os.path.join(d, p)


def ids(text, kind):
    return Counter(ID_RE[kind].findall(text))


def ordered(c):
    return sorted(c, key=lambda x: (x[0], int(x[1:])))


def fid_to_sid(d):
    m, bad = {}, 0
    p = os.path.join(d, "ledger", "facts.jsonl")
    if not os.path.exists(p):
        return m, bad
    with open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                continue
            if isinstance(r, dict) and isinstance(r.get("fid"), str) and r.get("sid"):
                m.setdefault(r["fid"], str(r["sid"]))
    return m, bad


def old_vs_new(old_p, new_p):
    op, np_ = read(old_p), read(new_p)
    print(f"old: {old_p}\nnew: {new_p}")
    dropped = False
    print("| 種類 | old の id 数 | new の id 数 | old の出現数 | new の出現数 | 増減 | 消えた id |")
    print("|---|---|---|---|---|---|---|")
    decreased = []
    for k in ("C", "F", "S"):
        o, n = ids(op, k), ids(np_, k)
        gone = [x for x in ordered(o) if x not in n]
        dropped |= bool(gone)
        to, tn = sum(o.values()), sum(n.values())
        print(f"| {k} | {len(o)} | {len(n)} | {to} | {tn} | {tn - to:+d} | {', '.join(gone) or '-'} |")
        decreased += [f"{x} {o[x]}→{n[x]}" for x in ordered(o) if x in n and n[x] < o[x]]
        added = [x for x in ordered(n) if x not in o]
        if added:
            print(f"  新しく出た {k}: {', '.join(added)}")
    if decreased:
        print("出現数が減った id: " + ", ".join(decreased))
    return 1 if dropped else 0


HEAD_STRIP = re.compile(r"^(?:第\s*\d+\s*章|\d+(?:\.\d+)*\s*[.．、:：]?|[A-Z]\s*[.．:：])\s*")


def norm_head(h):
    h = re.sub(r"^#+\s*", "", h.strip())
    h = HEAD_STRIP.sub("", h)
    return re.sub(r"[\s「」『』、。,.:：;；()（）\[\]【】・/／\-—―〜~!?！？\"'`*_]", "", h).lower()


def body_end(lines):
    for k, l in enumerate(lines):
        if re.match(r"^##\s*(注|付録)", l):
            return k
    return len(lines)


def default_check(d, a):
    paths = {"spine": in_dir(d, a.spine), "outline": in_dir(d, a.outline), "footnotes": in_dir(d, a.footnotes),
             "report": in_dir(d, a.report), "reframe": in_dir(d, a.reframe)}
    missing = [f"{k}: {p}" for k, p in paths.items() if k != "reframe" and not os.path.exists(p)]
    out = ["# 主張の落ちの検査(claims_diff)", ""]
    out += [f"- {k}: {p}{'(無い)' if not os.path.exists(p) else ''}" for k, p in paths.items()]
    if missing:
        out += ["", "## 入力が無い", ""] + [f"- {m}" for m in missing] + ["", "検査をしなかった。"]
        write_md(d, "claims_diff.md", out)
        print("入力が無い: " + "; ".join(missing))
        return 1
    sp = read(paths["spine"])
    heads_c = re.findall(r"^#+\s*(C\d+)\b", sp, re.M)
    cs = ordered(Counter(heads_c)) if heads_c else ordered(ids(sp, "C"))
    rs = []
    if os.path.exists(paths["reframe"]):
        rs = sorted(set(re.findall(r"^#{2,4}\s*(R\d+)[.．\s]", read(paths["reframe"]), re.M)), key=lambda x: int(x[1:]))
    ol = read(paths["outline"])
    carried = {}
    chap = None
    chapters = []
    in_toc = False
    for l in ol.splitlines():
        if re.match(r"^##\s", l):
            in_toc = "章立て" in l
            continue
        m = re.match(r"^###\s+(.+)$", l)
        if m and in_toc:
            chap = m.group(1).strip()
            chapters.append(chap)
            continue
        m = re.match(r"^\s*-\s*担う主張\s*[::](.*)$", l)
        if m:
            for x in re.findall(r"(?<![A-Za-z0-9])([CR]\d+)(?![0-9])", m.group(1)):
                carried.setdefault(x, []).append(chap or "(章の外)")
    miss_c = [c for c in cs if c not in carried]
    miss_r = [r for r in rs if r not in carried]
    # (2) F id → 注
    try:
        fobj = json.loads(read(paths["footnotes"]))
        notes = fobj.get("notes") if isinstance(fobj, dict) else fobj
        notes = [n for n in notes or [] if isinstance(n, dict)]
    except ValueError as e:
        notes = []
        out += ["", f"footnotes.json を読めない: {e}"]
    f2s, bad = fid_to_sid(d)
    note_f, note_s = {}, {}
    for n in notes:
        for f in n.get("facts") or []:
            note_f.setdefault(str(f), []).append(n.get("n"))
            if f2s.get(str(f)):
                note_s.setdefault(f2s[str(f)], []).append(n.get("n"))
    sf = ordered(ids(sp, "F"))
    miss_f, via_s = [], []
    for f in sf:
        if f in note_f:
            continue
        s_ = f2s.get(f)
        if s_ and s_ in note_s:
            via_s.append(f"{f}(同じ {s_} の注 [{note_s[s_][0]}])")
            continue
        miss_f.append(f"{f}(S id {s_ or '不明'})")
    # (3) 章の見出し
    rl = read(paths["report"]).splitlines()
    rheads = [norm_head(l) for l in rl[:body_end(rl)] if re.match(r"^#{1,4}\s", l)]
    miss_h = []
    for ch in chapters:
        n_ = norm_head(ch)
        if not n_ or not any(n_ == h or (len(n_) >= 4 and (n_ in h or (len(h) >= 4 and h in n_))) for h in rheads):
            miss_h.append(ch)
    res = 1 if (miss_c or miss_r or miss_f or miss_h or not chapters) else 0
    out += ["", f"- 結果: {'落ちあり' if res else '落ちなし'}", "",
            "| 検査 | 対象 | 落ち |", "|---|---|---|",
            f"| (1) spine の C → outline の担う主張 | {len(cs)} | {len(miss_c)} |",
            f"| (1) reframe の R → outline の担う主張 | {len(rs) if os.path.exists(paths['reframe']) else '(reframe.md が無い。省いた)'} | {len(miss_r)} |",
            f"| (2) spine の F → footnotes.json の注 | {len(sf)}(注の F {len(sf) - len(miss_f) - len(via_s)}、同じ S id {len(via_s)}) | {len(miss_f)} |",
            f"| (3) outline の章 → report.md の本文の見出し | {len(chapters)} | {len(miss_h)} |", ""]
    if not chapters:
        out.append("- outline.md の `## 章立て` の下に `### ` の章が無い")
    if miss_c:
        out.append("- 担う主張に無い C: " + ", ".join(miss_c))
    if miss_r:
        out.append("- 担う主張に無い R: " + ", ".join(miss_r))
    if miss_f:
        out.append("- どの注にも無い F: " + ", ".join(miss_f))
    if via_s:
        out.append("- 同じ出典の注で代えた F: " + ", ".join(via_s))
    if miss_h:
        out.append("- 本文に見出しが無い章: " + " / ".join(miss_h))
    if bad:
        out.append(f"- facts.jsonl の壊れた行: {bad} 件")
    write_md(d, "claims_diff.md", out)
    print(f"{os.path.join(d, 'synthesis', 'claims_diff.md')}: C {len(cs)} 中 落ち {len(miss_c)}、R {len(rs)} 中 落ち {len(miss_r)}、"
          f"F {len(sf)} 中 落ち {len(miss_f)}(同じ S id で {len(via_s)})、章 {len(chapters)} 中 見出しの落ち {len(miss_h)}")
    for x in out:
        if x.startswith("- ") and ("無い" in x or "代えた" in x) and not x.startswith("- spine") :
            print("  " + x[2:][:200])
    return res


def write_md(d, name, lines):
    od = os.path.join(d, "synthesis")
    os.makedirs(od, exist_ok=True)
    with open(os.path.join(od, name), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("--old")
    ap.add_argument("--new")
    ap.add_argument("--spine", default="synthesis/spine.md")
    ap.add_argument("--outline", default="synthesis/outline.md")
    ap.add_argument("--footnotes", default="synthesis/footnotes.json")
    ap.add_argument("--reframe", default="synthesis/reframe.md")
    ap.add_argument("--report", default="report.md")
    a = ap.parse_args()
    d = os.path.abspath(os.path.expanduser(a.dir))
    if bool(a.old) != bool(a.new):
        ap.error("--old と --new は両方指定する")
    if a.old:
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = old_vs_new(resolve(d, a.old), resolve(d, a.new))
        print(buf.getvalue(), end="")
        write_md(d, "claims_diff_versions.md", ["# 版の比較(claims_diff --old / --new)", ""] + buf.getvalue().splitlines())
        sys.exit(rc)
    sys.exit(default_check(d, a))


if __name__ == "__main__":
    main()
