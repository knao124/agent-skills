#!/usr/bin/env python3
"""報告書の脚注 [n] を synthesis/footnotes.json から組み立て、検査する(output.md / writing.md の 4.2〜4.3)。

使い方:
    python3 footnotes.py <dir> build [--file report.md]
    python3 footnotes.py <dir> check [--file report.md]

build: report.md の次の 2 つのブロックの中身を書き換える。ブロックの外は触らない。
  <!-- BEGIN:NOTES --> 〜 <!-- END:NOTES -->   本文の末尾の「注」の一覧。各注の末尾に照合の状態の語を付ける
  <!-- BEGIN:FACTS --> 〜 <!-- END:FACTS -->   付録の「注と事実の対応表」(注 / F id / 事実 / 出典 / URL / 照合)
  ブロックの印が無ければ何も書かずにエラーで止まり、置く場所を表示する。
check: 本文(`## 注` より前)の [n] がすべて定義されているか、未使用の注、番号が本文の初出順か、
  注の F id が ledger/facts.jsonl にあるか、M id が ledger/frameworks.json にあるか。
  結果は synthesis/footnotes_check.md。エラーがあれば終了コード 1、警告だけなら 0。

照合の状態の語(注の文の末尾に付く):
  fact と calc: 注の事実(本調査の実験の値を除く)の checked がすべて confirmed なら「原文で確認」、
    一部なら「一部を原文で確認」、それ以外は「未確認」。出典に二次資料(sources.tsv の type が 二次)を含めば「二次資料」
  theory: frameworks.json の origin_status が「記憶由来・未確認」なら「原典は本調査で未確認」
checked の値は grove.py の mark と V ノードの CHECK_MAP に合わせる(confirmed / contradicted / unverifiable、無ければ未照合)。
"""
import argparse
import json
import os
import re
import sys

KINDS = ("fact", "theory", "calc", "experiment")
NOTES_B, NOTES_E = "<!-- BEGIN:NOTES -->", "<!-- END:NOTES -->"
FACTS_B, FACTS_E = "<!-- BEGIN:FACTS -->", "<!-- END:FACTS -->"
CHECK_WORD = {"confirmed": "原文で確認", "contradicted": "原文と不一致", "unverifiable": "原文で確認できず"}
REF_RE = re.compile(r"\[(\d{1,3})\](?!\()")
BOUNDARY_NOTE = re.compile(r"^##\s*注")
BOUNDARY_ANY = re.compile(r"^##\s*(注|付録)")


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:  # 本文の検査と同じ定義を使う(prose_check.py の ID_RE、PID_RE、XD_RE、ALLOW_RE、MECH_RE)
    from prose_check import ID_RE, PID_RE, XD_RE, ALLOW_RE, MECH_RE
except ImportError:  # pragma: no cover
    ID_RE = PID_RE = XD_RE = ALLOW_RE = None
    MECH_RE = {}


def internal_words(t):
    """注の text に含まれる、台帳の番号(許可リストの語を除く)と仕組みの語。"""
    if ID_RE is None:
        return []
    t = re.sub(r"https?://\S+", " ", t)
    masked = ALLOW_RE.sub(lambda m: " " * len(m.group(0)), t)
    hits = [m.group(0) for rx in (ID_RE, PID_RE, XD_RE) for m in rx.finditer(masked)]
    for rx in MECH_RE.values():
        hits += [m.group(0) for m in rx.finditer(t)]
    return hits


def read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def resolve(d, p):
    p = os.path.expanduser(p)
    if os.path.isabs(p):
        return p
    return os.path.join(d, p) if os.path.exists(os.path.join(d, p)) or not os.path.exists(p) else os.path.abspath(p)


def one_line(s, n=120):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def cell(s):
    return str(s or "").replace("|", "\\|").replace("\n", " ")


class Ledger:
    def __init__(self, d):
        self.d = d
        self.facts, self.bad_facts = {}, 0
        p = os.path.join(d, "ledger", "facts.jsonl")
        if os.path.exists(p):
            for line in open(p, encoding="utf-8", errors="replace"):
                line = line.strip()
                if not line:
                    continue
                try:
                    f = json.loads(line)
                except ValueError:
                    self.bad_facts += 1
                    continue
                if isinstance(f, dict) and f.get("fid"):
                    self.facts.setdefault(str(f["fid"]), f)
        self.has_facts = os.path.exists(p)
        # sources.tsv: 列はヘッダーの名前で引く(id url published type first_node title)
        self.sources = {}
        sp = os.path.join(d, "ledger", "sources.tsv")
        if os.path.exists(sp):
            head = None
            for line in open(sp, encoding="utf-8", errors="replace"):
                cols = line.rstrip("\n").split("\t")
                if head is None:
                    head = cols if cols and cols[0] == "id" else ["id", "url", "published", "type", "first_node", "title"]
                    if cols and cols[0] == "id":
                        continue
                if len(cols) < 2:
                    continue
                cols += [""] * (len(head) - len(cols))
                rec = dict(zip(head, cols))
                self.sources[rec["id"]] = rec
        self.fw, self.has_fw = {}, False
        fp = os.path.join(d, "ledger", "frameworks.json")
        if os.path.exists(fp):
            self.has_fw = True
            try:
                obj = json.loads(read(fp))
                for f in obj.get("frameworks") or []:
                    if isinstance(f, dict) and f.get("id"):
                        self.fw[str(f["id"])] = f
            except ValueError:
                pass
        self.nodes = None
        tp = os.path.join(d, "tree.json")
        if os.path.exists(tp):
            try:
                t = json.loads(read(tp))
                self.nodes = t.get("nodes") or {}
            except ValueError:
                pass

    def src(self, fid):
        f = self.facts.get(fid) or {}
        return self.sources.get(str(f.get("sid") or ""), {})

    def is_experiment(self, fid):
        f = self.facts.get(fid) or {}
        return f.get("source_type") == "実験" or str(f.get("url", "")).startswith("local:")


def load_notes(d):
    p = os.path.join(d, "synthesis", "footnotes.json")
    if not os.path.exists(p):
        return None, f"synthesis/footnotes.json が無い: {p}"
    try:
        obj = json.loads(read(p))
    except ValueError as e:
        return None, f"synthesis/footnotes.json を読めない: {e}"
    notes = obj.get("notes") if isinstance(obj, dict) else obj
    if not isinstance(notes, list):
        return None, "synthesis/footnotes.json に notes の配列が無い"
    return [n for n in notes if isinstance(n, dict)], None


def ids(note, key):
    v = note.get(key) or []
    return [str(x) for x in (v if isinstance(v, list) else [v])]


def status_words(note, L):
    words = []
    if note.get("kind") == "theory":
        if any(str((L.fw.get(m) or {}).get("origin_status", "")).startswith("記憶由来") for m in ids(note, "frameworks")):
            words.append("原典は本調査で未確認")
    fs = [f for f in ids(note, "facts") if f in L.facts and not L.is_experiment(f)]
    if fs and note.get("kind") in ("fact", "calc", "theory"):
        n_ok = sum(1 for f in fs if L.facts[f].get("checked") == "confirmed")
        words.append("原文で確認" if n_ok == len(fs) else ("一部を原文で確認" if n_ok else "未確認"))
        if any(L.src(f).get("type") == "二次" for f in fs):
            words.append("二次資料")
    return words


def note_line(note, L):
    text = str(note.get("text", "")).strip()
    w = status_words(note, L)
    if w:
        text = text.rstrip("。") + "。" + "、".join(w)
    return f"- [{note.get('n')}] {text}"


def notes_block(notes, L):
    return "\n".join(note_line(n, L) for n in sorted(notes, key=lambda x: (not isinstance(x.get("n"), int), x.get("n") or 0)))


def facts_block(notes, L):
    out = ["| 注 | F id | 事実 | 出典(題、日付、一次・二次) | URL | 照合 |", "|---|---|---|---|---|---|"]
    for n in sorted(notes, key=lambda x: (not isinstance(x.get("n"), int), x.get("n") or 0)):
        no = f"[{n.get('n')}]"
        fs = ids(n, "facts")
        for fid in fs:
            f = L.facts.get(fid)
            if not f:
                out.append(f"| {no} | {fid} | (台帳に無い) | | | |")
                continue
            s = L.src(fid)
            title = s.get("title") or f.get("entity") or ""
            src = "、".join(x for x in (title, s.get("published") or f.get("published") or "", s.get("type") or "") if x)
            ck = "本調査の実験" if L.is_experiment(fid) else CHECK_WORD.get(f.get("checked"), "未確認")
            out.append(f"| {no} | {fid} | {cell(one_line(f.get('claim'), 120))} | {cell(src)} | {cell(f.get('url') or s.get('url'))} | {ck} |")
        if n.get("kind") == "theory":
            for m in ids(n, "frameworks"):
                fw = L.fw.get(m) or {}
                org = "; ".join(f"{o.get('author', '')} {o.get('year', '')} {o.get('title', '')}".strip()
                                for o in fw.get("origin") or [] if isinstance(o, dict))
                out.append(f"| {no} | — | {cell('理論: ' + str(fw.get('name') or m) + f'({m})')} | {cell(org)} | | "
                           f"{cell(fw.get('origin_status') or '(frameworks.json に無い)')} |")
        if n.get("kind") == "experiment" or (not fs and n.get("kind") != "theory"):
            nodes = ids(n, "nodes")
            out.append(f"| {no} | — | {cell(one_line(n.get('text'), 120))} | "
                       f"{cell('本調査の試算・実験' + ('(' + '、'.join(nodes) + ')' if nodes else ''))} | | — |")
    return "\n".join(out)


def find_block(text, b, e):
    i = text.find(b)
    j = text.find(e, i + len(b)) if i >= 0 else -1
    return (i, j) if i >= 0 and j >= 0 else None


def replace_block(text, b, e, content):
    i, j = find_block(text, b, e)
    return text[: i + len(b)] + "\n" + content + "\n" + text[j:]


def split_body(lines):
    """本文(`## 注` より前。無ければ `## 付録` より前)の行数を返す。"""
    for k, l in enumerate(lines):
        if BOUNDARY_ANY.match(l):
            return k
    return len(lines)


def refs(lines, start=0, skip_blocks=True):
    """[(n, 行番号)] を出現順に。コードとブロックの中は読まない。"""
    out = []
    in_code = in_blk = False
    for k, l in enumerate(lines, start + 1):
        s = l.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if skip_blocks and (NOTES_B in s or FACTS_B in s):
            in_blk = True
        if in_blk:
            if NOTES_E in s or FACTS_E in s:
                in_blk = False
            continue
        if in_code:
            continue
        t = re.sub(r"`[^`]*`", "", re.sub(r"<!--.*?-->", "", l))
        for m in REF_RE.finditer(t):
            out.append((int(m.group(1)), k))
    return out


def cmd_build(d, rp):
    L = Ledger(d)
    notes, err = load_notes(d)
    if err:
        print(f"エラー: {err}", file=sys.stderr)
        return 1
    text = read(rp)
    miss = [f"{b} 〜 {e}" for b, e in ((NOTES_B, NOTES_E), (FACTS_B, FACTS_E)) if not find_block(text, b, e)]
    if miss:
        print(f"エラー: {os.path.basename(rp)} にブロックの印が無い。何も書かずに止める。\n" + "\n".join(f"  - {m}" for m in miss) +
              "\n置く場所: `## 注` の見出しの直後に <!-- BEGIN:NOTES --> と <!-- END:NOTES --> を 2 行で、"
              "付録の「注と事実の対応表」の見出しの直後に <!-- BEGIN:FACTS --> と <!-- END:FACTS --> を 2 行で置く(中身は空でよい)",
              file=sys.stderr)
        return 1
    text = replace_block(text, NOTES_B, NOTES_E, notes_block(notes, L))
    text = replace_block(text, FACTS_B, FACTS_E, facts_block(notes, L))
    tmp = rp + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, rp)
    nf = sum(len(ids(n, "facts")) for n in notes)
    unk = sorted({f for n in notes for f in ids(n, "facts") if f not in L.facts})
    print(f"{rp}: 注 {len(notes)} 件、対応表の事実 {nf} 行を書いた" + (f"。台帳に無い F id: {', '.join(unk)}" if unk else "")
          + "。続けて check を回す")
    return 0


def cmd_check(d, rp):
    L = Ledger(d)
    notes, err = load_notes(d)
    errors, warns = [], []
    if err:
        errors.append(err)
        notes = []
    if not os.path.exists(rp):
        errors.append(f"報告書が無い: {rp}")
        lines = []
    else:
        lines = read(rp).splitlines()
    nb = split_body(lines)
    body_refs = refs(lines[:nb])
    all_refs = body_refs + refs(lines[nb:], start=nb)
    defined = {}
    for n in notes:
        no = n.get("n")
        if not isinstance(no, int):
            errors.append(f"番号が整数でない注: {json.dumps(n, ensure_ascii=False)[:80]}")
            continue
        if no in defined:
            errors.append(f"[{no}] が footnotes.json に 2 回ある")
        defined[no] = n
    # 定義の無い参照
    und = {}
    for no, ln in body_refs:
        if no not in defined:
            und.setdefault(no, []).append(ln)
    for no, lns in sorted(und.items()):
        errors.append(f"本文の [{no}] が footnotes.json に無い(行 {', '.join(map(str, lns[:5]))})")
    # 未使用
    used = {no for no, _ in all_refs}
    for no in sorted(set(defined) - used):
        warns.append(f"[{no}] は本文でも付録でも使われていない: {one_line(defined[no].get('text'), 60)}")
    # 初出順
    first, seen = [], set()
    for no, ln in body_refs:
        if no not in seen:
            seen.add(no)
            first.append((no, ln))
    bad_order = [(k, no, ln) for k, (no, ln) in enumerate(first, 1) if no != k]
    if bad_order:
        k, no, ln = bad_order[0]
        errors.append(f"番号が本文の初出順でない: {k} 番目に初めて出る注が [{no}](行 {ln})。"
                      f"順序の崩れは {len(bad_order)} か所。初出順: " + " ".join(f"[{x}]" for x, _ in first[:30]))
    # id の存在
    if not L.has_facts:
        warns.append("ledger/facts.jsonl が無い。F id を確かめられない")
    for no, n in sorted(defined.items()):
        kind = n.get("kind")
        if kind not in KINDS:
            warns.append(f"[{no}] の kind が {kind}({'/'.join(KINDS)} のどれでもない)")
        for f in ids(n, "facts"):
            if L.has_facts and f not in L.facts:
                errors.append(f"[{no}] の {f} が ledger/facts.jsonl に無い")
            elif (L.facts.get(f) or {}).get("checked") == "contradicted":
                warns.append(f"[{no}] の {f} は照合で原文と食い違った事実(checked: contradicted)")
        for m in ids(n, "frameworks"):
            if m not in L.fw:
                errors.append(f"[{no}] の {m} が ledger/frameworks.json に無い" + ("" if L.has_fw else "(ファイルが無い)"))
        if kind == "theory" and not ids(n, "frameworks"):
            errors.append(f"[{no}] は theory なのに frameworks が空")
        if kind == "fact" and not ids(n, "facts"):
            errors.append(f"[{no}] は fact なのに facts が空")
        if L.nodes is not None:
            for x in ids(n, "nodes"):
                if x not in L.nodes:
                    warns.append(f"[{no}] の {x} が tree.json に無い")
        if not str(n.get("text", "")).strip():
            warns.append(f"[{no}] の text が空")
        for hit in internal_words(str(n.get("text", ""))):
            errors.append(f"[{no}] の text に内部の番号か仕組みの語「{hit}」がある。注の一覧は本文側に出るので、読者の言葉(例: 本調査の試算(付録 B))に直す")
    # ブロック
    text = "\n".join(lines)
    for b, e, make, name in ((NOTES_B, NOTES_E, notes_block, "注の一覧"), (FACTS_B, FACTS_E, facts_block, "注と事実の対応表")):
        pos = find_block(text, b, e)
        if not pos:
            warns.append(f"{name}のブロック {b} 〜 {e} が report.md に無い")
        elif notes and text[pos[0] + len(b):pos[1]].strip() != make(notes, L).strip():
            warns.append(f"{name}のブロックが footnotes.json と合っていない。build を回す")
    if lines and not any(BOUNDARY_NOTE.match(l) for l in lines):
        warns.append("`## 注` の見出しが無い。本文の境界を `## 付録` か文書の末尾にした")
    out = ["# 脚注の検査(footnotes check)", "",
           f"- 対象: {rp}(本文 1〜{nb} 行)、footnotes.json の注 {len(defined)} 件",
           f"- 本文の参照 {len(body_refs)} か所(異なる番号 {len(seen)} 個)、付録を含めた参照 {len(all_refs)} か所",
           f"- 結果: エラー {len(errors)} 件、警告 {len(warns)} 件", "", "## エラー", ""]
    out += [f"- {x}" for x in errors] or ["- 無し"]
    out += ["", "## 警告", ""] + ([f"- {x}" for x in warns] or ["- 無し"])
    od = os.path.join(d, "synthesis")
    os.makedirs(od, exist_ok=True)
    with open(os.path.join(od, "footnotes_check.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"{os.path.join(od, 'footnotes_check.md')}: エラー {len(errors)} 件、警告 {len(warns)} 件")
    for x in errors[:10]:
        print(f"  エラー {x}")
    for x in warns[:10]:
        print(f"  警告 {x}")
    return 1 if errors else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("cmd", choices=("build", "check"))
    ap.add_argument("--file", default="report.md")
    a = ap.parse_args()
    d = os.path.abspath(os.path.expanduser(a.dir))
    rp = resolve(d, a.file)
    if a.cmd == "build":
        if not os.path.exists(rp):
            print(f"エラー: 報告書が無い: {rp}", file=sys.stderr)
            sys.exit(1)
        sys.exit(cmd_build(d, rp))
    sys.exit(cmd_check(d, rp))


if __name__ == "__main__":
    main()
