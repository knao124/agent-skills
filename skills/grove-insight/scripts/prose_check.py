#!/usr/bin/env python3
"""report.md の本文に、読者に見せない記号と仕組みの語が残っていないかを確かめる(output.md / writing.md の機械検査)。

使い方:
    python3 prose_check.py <dir> [--file report.md] [--yomiyasu] [--examples N]

本文は `## 注` か `## 付録` で始まる最初の見出しより前。注と付録は検査しない。
HTML のコメント(<!-- BEGIN:NOTES --> など)は読まない。コードブロックは ID と仕組みの語だけを見る(読者に見える)。

エラー(終了コード 1):
  - ID: (?<![A-Za-z0-9])[FSICRNKMP]\\d{1,5}(?![0-9]) に当たるもの、[X: と [D:、M5.p1 の形の pid。
    許可リスト(ALLOW)に当たる語(H100、Kimi K3、F1 スコア など)は除く
  - 仕組みの語: 照合と状態の値、仕組みの部品、内部の場所(synthesis/ ledger/ nodes/)
  - 「確度:」で始まる段落
警告(終了コードは 0 のまま):
  - 段落が 400 字を超える(空白を除いて数える)/ 1 文が 100 字を超える / 段落の最初の文に数値が 3 個以上
  - 同じ図を 2 回以上貼る / 図の alt の「図 n」が前後 2 段落の本文に出てこない / alt に「図 n」が無い
  - NG 語(重要なのは、まとめると、非常に、さまざまな、と言えるでしょう など)
--yomiyasu: ~/.claude/skills/yomiyasu/scripts/yomiyasu_lint.py --doc-type paper を本文にかけ、候補を規則ごとに数えて添える。

結果は <dir>/synthesis/prose_check.md に書き、標準出力に要約を出す。
"""
import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter, OrderedDict

ID_RE = re.compile(r"(?<![A-Za-z0-9])([FSICRNKMP])\d{1,5}(?![0-9])")
PID_RE = re.compile(r"(?<![A-Za-z0-9])M\d+\.p\d+(?![0-9])")
XD_RE = re.compile(r"\[(X|D):")

# ID の正規表現に当たるが台帳の id ではない一般の語。
# 許可リストの語が導入した記号(「Kimi K3」の K3 など)は、文書の中で単独で出ても許す。
# H100 / B200 / GB200 / A100 / Q1〜Q4 / P/E / S&P は ID の文字クラスに入らないので当たらないが、明示のため残す。
ALLOW = [
    r"\b(?:GB|[HBA])\d{2,3}\b",          # GPU の型番: H100、H200、B200、GB200、A100
    r"\bQ[1-4]\b",                       # 四半期
    r"\bP/E\b", r"\bS&P(?:\s*\d+)?",     # 株価収益率、S&P 500
    r"\bF1\s*(?:スコア|score|値|-score)", # F1 スコア
    r"\bKimi[\s-]*K\d+(?:\.\d+)?",        # モデル名 Kimi K2 / K3
    r"\bDeepSeek[\s-]*R\d+",             # モデル名 DeepSeek R1
    r"\bN\s*年",                         # N 年
]
ALLOW_RE = re.compile("|".join(ALLOW))

MECH = OrderedDict([
    ("照合と状態の値", [r"\bpartial\b", r"\bunsupported\b", r"\bunreachable\b", r"\bconfirmed\b", r"\bcontradicted\b",
                  r"\bunverifiable\b", r"\bdraft\b", r"\bquote_missing\b", r"照合済み?", r"未照合"]),
    ("仕組みの部品", [r"台帳", r"ノード", r"節目", r"検索役", r"統合役", r"判定役", r"執筆役", r"批評役", r"組み立て役",
                 r"骨格", r"本体", r"\bspine\b", r"insights\.json"]),
    ("内部の場所", [r"synthesis/", r"ledger/", r"nodes/"]),
])
MECH_RE = {k: re.compile("|".join(v), re.I) for k, v in MECH.items()}

NG = ["重要なのは", "重要なことは", "まとめると", "非常に", "極めて", "大いに", "さまざまな", "様々な",
      "と言えるでしょう", "と言えます", "に他ならない", "本章では", "本節では", "ここでは〜を見て", "鍵となる",
      "不可欠", "掘り下げ", "深掘り", "正直に", "正直なところ"]
NG_RE = re.compile("|".join(re.escape(w).replace("〜", ".{0,20}") for w in NG))

BOUNDARY_RE = re.compile(r"^##\s*(注|付録)")
IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)[^)]*\)")
FIG_NO_RE = re.compile(r"図\s*(\d+)")


def read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def resolve(d, p):
    p = os.path.expanduser(p)
    if os.path.isabs(p):
        return p
    if os.path.exists(os.path.join(d, p)):
        return os.path.join(d, p)
    return os.path.abspath(p)


def body_lines(lines, keep_code=False):
    """本文の行(1 始まりの行番号つき)。HTML コメントの行は空にする。コードブロックの行は keep_code のときだけ残す。"""
    out = []
    in_code = in_cmt = False
    for i, l in enumerate(lines, 1):
        if BOUNDARY_RE.match(l):
            break
        s = l.strip()
        if s.startswith("```"):
            in_code = not in_code
            out.append((i, ""))
            continue
        if in_code:
            out.append((i, l if keep_code else ""))
            continue
        if in_cmt:
            in_cmt = "-->" not in s
            out.append((i, ""))
            continue
        if s.startswith("<!--") and "-->" not in s:
            in_cmt = True
            out.append((i, ""))
            continue
        out.append((i, re.sub(r"<!--.*?-->", "", l)))
    return out


def strip_urls(t):
    t = re.sub(r"\]\([^)]*\)", "]", t)          # リンクと画像の行き先
    return re.sub(r"https?://\S+", "", t)


def plain(t):
    """字数を数えるための素の文。リンクは文字だけ、注の番号と強調の印と空白を落とす。"""
    t = IMG_RE.sub("", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\[\d{1,3}\]", "", t)
    t = re.sub(r"[*_`]", "", t)
    return re.sub(r"\s+", "", t)


def blocks(bl):
    """空行で区切ったまとまり。kind: heading / table / list / image / text"""
    out, cur = [], []

    def flush():
        if cur:
            first = cur[0][1].lstrip()
            if first.startswith("#"):
                kind = "heading"
            elif first.startswith("|"):
                kind = "table"
            elif re.match(r"([-*+]|\d+\.)\s", first):
                kind = "list"
            elif IMG_RE.match(first) and len(cur) == 1:
                kind = "image"
            else:
                kind = "text"
            out.append({"kind": kind, "lines": list(cur)})
            cur.clear()

    for i, l in bl:
        if not l.strip():
            flush()
            continue
        if l.lstrip().startswith("#"):
            flush()
            cur.append((i, l))
            flush()
            continue
        cur.append((i, l))
    flush()
    return out


def sentences(text):
    return [s for s in re.split(r"(?<=[。！？])", text) if s.strip()]


def count_numbers(s):
    """数値の個数。日付は 1 個に数え、注の番号、章・図・表の番号、ID は数えない。"""
    s = ALLOW_RE.sub(" ", strip_urls(re.sub(r"\[\d{1,3}\]", "", s)))  # S&P 500 の 500 などは数えない
    s = re.sub(r"(?<![A-Za-z0-9])[FSICRNKMP]\d{1,5}(?![0-9])", "", s)
    s = re.sub(r"(第|図|表)\s*\d+", "", s)
    n_dates = 0
    for rx in (r"\d{4}\s*[-/年]\s*\d{1,2}(?:\s*[-/月]\s*\d{1,2}\s*日?)?", r"\d{1,2}\s*月\s*\d{1,2}\s*日"):
        n_dates += len(re.findall(rx, s))
        s = re.sub(rx, " ", s)
    return n_dates + len(re.findall(r"\d+(?:[.,]\d+)*", s))


def excerpt(line, start=None, end=None, width=70):
    line = line.strip()
    if start is None:
        return line[:width] + ("…" if len(line) > width else "")
    a = max(0, start - 30)
    b = min(len(line), end + 30)
    return ("…" if a else "") + line[a:b] + ("…" if b < len(line) else "")


def run_yomiyasu(d, lines, nbody):
    lint = os.path.expanduser("~/.claude/skills/yomiyasu/scripts/yomiyasu_lint.py")
    if not os.path.exists(lint):
        return None, f"yomiyasu_lint.py が無い: {lint}"
    tmp = os.path.join(d, "synthesis", ".prose_check_body.md")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines[:nbody]) + "\n")
    try:
        r = subprocess.run([sys.executable, lint, "--doc-type", "paper", "--json", tmp], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=300)
        js = json.loads(r.stdout)
    except Exception as e:
        return None, f"yomiyasu_lint.py の実行に失敗: {e}"
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    c = Counter((f.get("rule"), f.get("severity")) for f in js.get("findings") or [])
    ex = {}
    for f in js.get("findings") or []:
        ex.setdefault(f.get("rule"), []).append((f.get("line"), f.get("snippet") or ""))
    return {"counts": c, "examples": ex, "total": js.get("candidate_count", sum(c.values()))}, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("--file", default="report.md")
    ap.add_argument("--yomiyasu", action="store_true")
    ap.add_argument("--examples", type=int, default=5, help="種類ごとの例の数(既定 5)")
    a = ap.parse_args()
    d = os.path.abspath(os.path.expanduser(a.dir))
    rp = resolve(d, a.file)
    if not os.path.exists(rp):
        print(f"エラー: 報告書が無い: {rp}", file=sys.stderr)
        sys.exit(1)
    lines = read(rp).splitlines()
    bl = body_lines(lines)
    nbody = len(bl)
    body_text = "\n".join(l for _, l in bl)
    nchar = len(body_text)
    nplain = len(plain(body_text))
    boundary = lines[nbody] if nbody < len(lines) else "(無し。全体を本文とみなした)"

    hits = OrderedDict()   # 種類 -> [(行, 抜粋)]
    level = {}             # 種類 -> エラー / 警告

    def add(kind, lv, ln, ex):
        hits.setdefault(kind, []).append((ln, ex))
        level[kind] = lv

    # ID と仕組みの語(コードブロックも見る)
    scan = body_lines(lines, keep_code=True)
    # 許可リストの語が導入した記号(「Kimi K3」の K3 など)は、同じ文書の中では単独で出ても許す
    intro = set()
    for _, l in scan:
        for m in ALLOW_RE.finditer(strip_urls(l)):
            intro |= {x.group(0) for x in ID_RE.finditer(m.group(0))}
    intro_re = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, sorted(intro))) + r")(?![0-9])") if intro else None
    for ln, l in scan:
        if not l.strip():
            continue
        t = strip_urls(l)
        t = ALLOW_RE.sub(lambda m: " " * len(m.group(0)), t)
        if intro_re:
            t = intro_re.sub(lambda m: " " * len(m.group(0)), t)
        for m in PID_RE.finditer(t):
            add("ID: pid(M5.p1 の形)", "エラー", ln, excerpt(t, m.start(), m.end()))
        t2 = PID_RE.sub(lambda m: " " * len(m.group(0)), t)
        for m in XD_RE.finditer(t2):
            add(f"ID: [{m.group(1)}:", "エラー", ln, excerpt(t2, m.start(), m.end()))
        for m in ID_RE.finditer(t2):
            add(f"ID: {m.group(1)}", "エラー", ln, excerpt(t2, m.start(), m.end()))
        for k, rx in MECH_RE.items():
            for m in rx.finditer(l):
                add(f"仕組みの語: {k}", "エラー", ln, excerpt(l, m.start(), m.end()))
        for m in NG_RE.finditer(l):
            add("NG 語", "警告", ln, excerpt(l, m.start(), m.end()))

    # まとまりごとの検査
    bks = blocks(bl)
    img_seen = {}
    for bi, b in enumerate(bks):
        first_ln, first = b["lines"][0]
        if b["kind"] in ("text", "list"):
            head = re.sub(r"^\s*([-*+]|\d+\.)\s+", "", first).lstrip()
            if re.match(r"^(\*\*)?確度(\*\*)?\s*[::]", head):
                add("「確度:」で始まる段落", "エラー", first_ln, excerpt(first))
        if b["kind"] == "text":
            ptxt = " ".join(l.strip() for _, l in b["lines"])
            n = len(plain(ptxt))
            if n > 400:
                add("段落が 400 字を超える", "警告", first_ln, f"{n} 字: " + excerpt(ptxt, width=50))
            ss = sentences(ptxt)
            if ss and count_numbers(ss[0]) >= 3:
                add("段落の最初の文に数値が 3 個以上", "警告", first_ln, f"{count_numbers(ss[0])} 個: " + excerpt(ss[0], width=60))
        if b["kind"] in ("text", "list"):
            units = [" ".join(l.strip() for _, l in b["lines"])] if b["kind"] == "text" else [l for _, l in b["lines"]]
            lns = [first_ln] if b["kind"] == "text" else [ln for ln, _ in b["lines"]]
            for ln, u in zip(lns, units):
                for s in sentences(u):
                    n = len(plain(s))
                    if n > 100:
                        add("1 文が 100 字を超える", "警告", ln, f"{n} 字: " + excerpt(s, width=50))
        # 図
        for ln, l in b["lines"]:
            for m in IMG_RE.finditer(l):
                alt, path = m.group(1), m.group(2)
                if path in img_seen:
                    add("同じ図を 2 回以上貼る", "警告", ln, f"{path}(初出 {img_seen[path]} 行)")
                else:
                    img_seen[path] = ln
                fm = FIG_NO_RE.search(alt)
                if not fm:
                    add("図の alt に「図 n」が無い", "警告", ln, excerpt(l))
                    continue
                no = fm.group(1)
                near = []
                for j in range(max(0, bi - 2), min(len(bks), bi + 3)):
                    for ln2, l2 in bks[j]["lines"]:
                        near.append(IMG_RE.sub("", l2))
                if not any(re.search(r"図\s*" + no + r"(?!\d)", x) for x in near):
                    add("図の前後 2 段落に「図 n」の言及が無い", "警告", ln, f"図 {no}: " + excerpt(l))

    # 書き出し
    n_err = sum(len(v) for k, v in hits.items() if level[k] == "エラー")
    n_warn = sum(len(v) for k, v in hits.items() if level[k] == "警告")
    id_total = sum(len(v) for k, v in hits.items() if k.startswith("ID:"))
    mech_total = sum(len(v) for k, v in hits.items() if k.startswith("仕組みの語"))
    per = lambda n: f"{1000 * n / max(1, nchar):.1f}"
    out = [f"# 本文の検査(prose_check)", "",
           f"- 対象: {rp}",
           f"- 本文: 1〜{nbody} 行(境界: `{boundary.strip()}`)、{nchar:,} 字(改行と空白を含む)、空白を除いて {nplain:,} 字",
           f"- 結果: エラー {n_err} 件、警告 {n_warn} 件",
           f"- ID {id_total} 件(本文 1,000 字あたり {per(id_total)})、仕組みの語 {mech_total} 件(同 {per(mech_total)})", "",
           "## 件数", "", "| 種類 | 区分 | 件数 | 本文 1,000 字あたり |", "|---|---|---|---|"]
    order = sorted(hits, key=lambda k: (level[k] != "エラー", not k.startswith("ID"), k))
    for k in order:
        out.append(f"| {k} | {level[k]} | {len(hits[k])} | {per(len(hits[k]))} |")
    if not hits:
        out.append("| (該当なし) | | 0 | 0.0 |")
    yres = None
    if a.yomiyasu:
        yres, yerr = run_yomiyasu(d, lines, nbody)
        out += ["", "## yomiyasu_lint(--doc-type paper、本文のみ)", ""]
        if yerr:
            out.append(f"- {yerr}")
        else:
            out += [f"- 候補 {yres['total']} 件", "", "| 規則 | 重さ | 件数 |", "|---|---|---|"]
            for (rule, sev), n in sorted(yres["counts"].items(), key=lambda x: -x[1]):
                out.append(f"| {rule} | {sev} | {n} |")
    out += ["", f"## 例(種類ごとに最大 {a.examples} 件。行番号は {os.path.basename(rp)} の行)", ""]
    for k in order:
        out.append(f"### {k}({len(hits[k])} 件)")
        for ln, ex in hits[k][:a.examples]:
            out.append(f"- {ln}: {ex.replace('|', '｜')}")
        out.append("")
    if yres:
        out.append("### yomiyasu_lint の例")
        for rule, exs in yres["examples"].items():
            for ln, sn in exs[:2]:
                out.append(f"- {rule} {ln}: {excerpt(sn, width=60)}")
        out.append("")
    od = os.path.join(d, "synthesis")
    os.makedirs(od, exist_ok=True)
    with open(os.path.join(od, "prose_check.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"{os.path.join(od, 'prose_check.md')}: エラー {n_err} 件、警告 {n_warn} 件。"
          f"ID {id_total}(1,000 字あたり {per(id_total)})、仕組みの語 {mech_total}(同 {per(mech_total)})")
    for k in order:
        print(f"  {level[k]} {k}: {len(hits[k])}")
    if yres:
        print(f"  yomiyasu 候補 {yres['total']} 件")
    sys.exit(1 if n_err else 0)


if __name__ == "__main__":
    main()
