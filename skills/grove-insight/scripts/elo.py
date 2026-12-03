#!/usr/bin/env python3
"""思索モードの命題の試合(Elo)。

使い方:
    python3 elo.py match <dir> --n 8 [--dry] [--model luna] [--parallel 8] [--timeout-min 20]
    python3 elo.py table <dir>

データ:
    <dir>/ledger/conjectures.json   命題の配列(thinking.md 2 節)。elo と matches をここで更新する(原子的に)
    <dir>/ledger/elo_matches.jsonl  1 試合 1 行で追記
    <dir>/elo/<match id>/           判定役の作業場所(討論つきは ab/ と ba/ の 2 つ)

組み合わせ: status が refuted 以外。試合の少ない命題と上位を交互に軸にし、basis の Jaccard が大きい相手を選ぶ。
同じ組の再戦は、未対戦の組が尽きたときだけ許す。上位 4 件どうしは討論つきで、左右を入れ替えて 2 回判定し、
割れたら引き分け。それ以外は左右をランダムにして 1 回判定する。
Elo: 初期 1200、K=32、引き分け 0.5。--dry は判定をランダムにして codex を呼ばない。
"""
import argparse
import json
import os
import random
import re
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

K = 32
INIT = 1200
TOP = 4
CAPACITY_MSG = "Selected model is at capacity"
STALL_SEC = 90


# ---------- 入出力 ----------

def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def read_jsonl(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(r, dict):
                rows.append(r)
    return rows


def atomic_write_json(path, obj):
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".conj_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_conjectures(d):
    """配列か {"conjectures": [...]} を受ける。(リスト, 書き戻し用の包み関数) を返す。"""
    p = os.path.join(d, "ledger", "conjectures.json")
    raw = read_json(p, None)
    if raw is None:
        sys.exit(f"読めない: {p}")
    if isinstance(raw, dict) and isinstance(raw.get("conjectures"), list):
        lst = raw["conjectures"]

        def wrap(x, raw=raw):
            raw = dict(raw)
            raw["conjectures"] = x
            return raw
    elif isinstance(raw, list):
        lst, wrap = raw, (lambda x: x)
    else:
        sys.exit(f"形式が違う: {p}")
    lst = [c for c in lst if isinstance(c, dict) and c.get("id")]
    for c in lst:
        c.setdefault("elo", INIT)
        c.setdefault("matches", 0)
        try:
            c["elo"] = float(c["elo"])
        except (TypeError, ValueError):
            c["elo"] = float(INIT)
    return lst, wrap, p


# ---------- 組み合わせ ----------

def jaccard(a, b):
    a, b = set(a or []), set(b or [])
    return len(a & b) / len(a | b) if (a | b) else 0.0


def make_pairs(conj, history, n, rng):
    pool = [c for c in conj if c.get("status") != "refuted"]
    if len(pool) < 2:
        return []
    by_id = {c["id"]: c for c in pool}
    met = {}
    for m in history:
        a, b = m.get("a"), m.get("b")
        if a and b:
            k = frozenset((a, b))
            met[k] = met.get(k, 0) + 1
    ranked = sorted(pool, key=lambda c: -c["elo"])
    top = {c["id"] for c in ranked[:TOP]}
    used = {c["id"]: 0 for c in pool}  # この回の出場数
    pairs = []
    for i in range(n):
        if i % 2 == 0:  # 新しい命題(試合の少ないもの)を軸に
            anchor = min(pool, key=lambda c: (used[c["id"]], c["matches"], -c["elo"], rng.random()))
        else:  # 上位を軸に
            anchor = min(pool, key=lambda c: (used[c["id"]], -c["elo"], rng.random()))

        def score(o):
            k = frozenset((anchor["id"], o["id"]))
            prior = met.get(k, 0)
            return (prior,  # 再戦は最後の手段
                    -(jaccard(anchor.get("basis"), o.get("basis"))
                      + 0.15 * (o["id"] in top) - 0.1 * used[o["id"]]
                      - abs(anchor["elo"] - o["elo"]) / 4000),
                    rng.random())
        opp = min((o for o in pool if o["id"] != anchor["id"]), key=score)
        k = frozenset((anchor["id"], opp["id"]))
        met[k] = met.get(k, 0) + 1
        used[anchor["id"]] += 1
        used[opp["id"]] += 1
        a, b = anchor["id"], opp["id"]
        pairs.append({"a": a, "b": b, "debate": a in top and b in top,
                      "rematch": met[k] > 1, "jaccard": round(jaccard(by_id[a].get("basis"), by_id[b].get("basis")), 3)})
    return pairs


# ---------- 判定役 ----------

def basis_lines(c, facts, insights):
    out = []
    for x in c.get("basis") or []:
        if x in facts:
            f = facts[x]
            out.append(f"- {x}: {f.get('claim', '')}" + (f" [{f.get('checked')}]" if f.get("checked") else " [未照合]"))
        elif x in insights:
            out.append(f"- {x}(命題): {insights[x]}")
        else:
            out.append(f"- {x}: (台帳に無い)")
    return "\n".join(out) or "- (無し)"


def side(label, c, facts, insights):
    return (f"### 命題 {label}\n- 主張: {c.get('statement', '')}\n- 考えた道筋: {c.get('reasoning', '')}\n"
            f"- 根拠の事実:\n{basis_lines(c, facts, insights)}\n")


def build_prompt(question, ca, cb, facts, insights, debate):
    steps = ("1. 命題 A と命題 B それぞれについて、根拠の事実から言える最も強い形を書く\n"
             "2. A の立場から B の弱点を、B の立場から A の弱点を、根拠の事実を使って突く\n"
             "3. それを踏まえて判定する\n") if debate else "両者を比べて判定する。\n"
    return f"""# 命題の試合の判定

あなたは研究の評価役である。2 つの命題を比べ、根の問いに照らしてどちらが優れているかを判定する。
Web 検索はしない。下に書かれた情報だけで判断する。書き込みはこの作業ディレクトリの中だけにする。
git の操作、別のエージェントの起動、認証情報や設定ファイルを読むことをしない。

## 根の問い
{question}

{side("A", ca, facts, insights)}
{side("B", cb, facts, insights)}
## 観点
- 証拠との整合: 根拠の事実が命題を支えるか。飛躍や、根拠の範囲を越えた一般化が無いか([未照合] の事実に頼りすぎていないか)
- 新しさ: どの事実も単独では言っていないことを言っているか。事実の言い換えにとどまっていないか
- 確かめやすさ: 何を観測すれば白黒が付くかがはっきりしているか
- 根の問いへの効き: 正しければ根の問いの答えがどれだけ変わるか

## 進め方
{steps}提示順(A が先か)で有利不利を付けない。差が小さいなら draw にする。

## 返却
作業ディレクトリに verdict.json だけを書く:
{{"winner": "A" か "B" か "draw", "reason": "2〜4 文"}}
最終メッセージにも同じ JSON を 1 行で書く。
"""


def parse_verdict(text):
    if not text:
        return None
    for m in reversed(list(re.finditer(r"\{[^{}]*\"winner\"[^{}]*\}", text, re.S))):
        try:
            v = json.loads(m.group(0))
        except json.JSONDecodeError:
            continue
        w = str(v.get("winner", "")).strip().upper()
        if w in ("A", "B", "DRAW"):
            return {"winner": "draw" if w == "DRAW" else w, "reason": str(v.get("reason", ""))[:1500]}
    return None


def kill_own(proc):
    """自分で起動した子(start_new_session でできたプロセスグループ)だけを止める。"""
    if proc.poll() is not None:
        return
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            try:
                proc.send_signal(sig)
            except ProcessLookupError:
                return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def run_judge(job, model, timeout_min):
    w = job["workdir"]
    os.makedirs(w, exist_ok=True)
    with open(os.path.join(w, "prompt.md"), "w", encoding="utf-8") as f:
        f.write(job["prompt"])
    final = os.path.join(w, "final.txt")
    events = os.path.join(w, "events.jsonl")
    errlog = os.path.join(w, "stderr.log")
    cmd = ["codex", "exec", "-m", model, "-c", "model_reasoning_effort=high", "--skip-git-repo-check",
           "-s", "workspace-write", "--ephemeral", "--json", "-o", final, "-C", w, job["prompt"]]
    note = ""
    for attempt in (1, 2):
        for p in (final, os.path.join(w, "verdict.json")):
            if os.path.exists(p):
                os.unlink(p)
        t0 = time.time()
        with open(events, "wb") as ev, open(errlog, "wb") as er:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=ev, stderr=er,
                                    start_new_session=True, cwd=w)
        with open(os.path.join(w, "pid"), "w") as f:
            f.write(f"{proc.pid}\n")
        status = "done"
        while proc.poll() is None:
            time.sleep(2)
            el = time.time() - t0
            if el > STALL_SEC and os.path.getsize(events) == 0:
                status = "stalled"
                kill_own(proc)
                break
            if el > timeout_min * 60:
                status = "timeout"
                kill_own(proc)
                break
        tail = ""
        for p in (errlog, events):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    tail += f.read()[-20000:]
            except OSError:
                pass
        if CAPACITY_MSG in tail and attempt == 1:
            note = "capacity で 90 秒後に再試行"
            time.sleep(90)
            continue
        break
    v = None
    vp = os.path.join(w, "verdict.json")
    if os.path.exists(vp):
        try:
            with open(vp, encoding="utf-8", errors="replace") as f:
                v = parse_verdict(f.read())
        except OSError:
            v = None
    if v is None and os.path.exists(final):
        with open(final, encoding="utf-8", errors="replace") as f:
            v = parse_verdict(f.read())
    usage = None
    for r in read_jsonl(events):
        if r.get("type") == "turn.completed" and isinstance(r.get("usage"), dict):
            usage = r["usage"]
    return {"status": status if v else (status if status != "done" else "no_verdict"),
            "verdict": v, "rc": proc.returncode, "sec": round(time.time() - t0, 1), "usage": usage,
            "note": note}


# ---------- 試合 ----------

def expected(ra, rb):
    return 1.0 / (1.0 + 10 ** ((rb - ra) / 400.0))


def cmd_match(a):
    d = os.path.abspath(os.path.expanduser(a.dir))
    conj, _, cpath = load_conjectures(d)
    mpath = os.path.join(d, "ledger", "elo_matches.jsonl")
    history = read_jsonl(mpath)
    rng = random.Random(a.seed)
    pairs = make_pairs(conj, history, a.n, rng)
    if not pairs:
        sys.exit("試合を組めない(refuted 以外の命題が 2 件未満)")
    if not a.dry:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import models
        a.model = models.resolve(a.model)  # 記録(elo_matches.jsonl)には解決後の slug を残す
    cfg = read_json(os.path.join(d, "config.json"), {})
    question = cfg.get("question", "") if isinstance(cfg, dict) else ""
    facts = {r["fid"]: r for r in read_jsonl(os.path.join(d, "ledger", "facts.jsonl"))
             if isinstance(r.get("fid"), str)}
    ins = read_json(os.path.join(d, "ledger", "insights.json"), {})
    insights = {n.get("id"): n.get("statement", "") for n in (ins.get("nodes", []) if isinstance(ins, dict) else [])
                if isinstance(n, dict)}
    by_id = {c["id"]: c for c in conj}

    used_ids = {m.get("id") for m in history}
    nums = [int(x[1:]) for x in used_ids if isinstance(x, str) and re.fullmatch(r"M\d+", x)]
    base = max(nums, default=0)
    jobs = []
    for i, p in enumerate(pairs):
        p["id"] = f"M{base + i + 1:04d}"
        mdir = os.path.join(d, "elo", p["id"])
        if p["debate"]:
            orders = [("ab", p["a"], p["b"]), ("ba", p["b"], p["a"])]
            p["calls"] = [(os.path.join(mdir, t), l, r) for t, l, r in orders]
        else:
            l, r = (p["a"], p["b"]) if rng.random() < 0.5 else (p["b"], p["a"])
            p["calls"] = [(mdir, l, r)]
        for w, l, r in p["calls"]:
            jobs.append({"match": p["id"], "workdir": w, "left": l, "right": r,
                         "prompt": build_prompt(question, by_id[l], by_id[r], facts, insights, p["debate"])})

    print(f"{len(pairs)} 試合、判定 {len(jobs)} 回(討論つき {sum(p['debate'] for p in pairs)} 試合)"
          + ("  [dry]" if a.dry else f"  model={a.model} 並列 {a.parallel}"))
    t0 = time.time()
    if a.dry:
        # 試合ごとに勝者(命題 id)を 1 つ引き、左右の入れ替えに合わせて A/B に直す。討論つきは 1 割で判定を割る
        truth = {p["id"]: rng.choices([p["a"], p["b"], "draw"], [0.4, 0.4, 0.2])[0] for p in pairs}
        results, seen = [], set()
        for j in jobs:
            w = truth[j["match"]]
            if j["match"] in seen and w != "draw" and rng.random() < 0.1:
                w = j["left"] if w == j["right"] else j["right"]
            seen.add(j["match"])
            ab = "draw" if w == "draw" else ("A" if w == j["left"] else "B")
            results.append({"status": "dry", "verdict": {"winner": ab, "reason": "dry run"}, "sec": 0, "usage": None})
    else:
        with ThreadPoolExecutor(max_workers=max(1, min(8, a.parallel))) as ex:
            results = list(ex.map(lambda j: run_judge(j, a.model, a.timeout_min), jobs))

    # 判定を試合ごとにまとめる(勝者を命題 id に直す)
    per = {}
    for j, r in zip(jobs, results):
        v = r.get("verdict")
        win = None
        if v:
            win = {"A": j["left"], "B": j["right"], "draw": "draw"}[v["winner"]]
        per.setdefault(j["match"], []).append({"left": j["left"], "right": j["right"], "winner": win,
                                               "reason": (v or {}).get("reason", ""), "status": r["status"],
                                               "sec": r.get("sec"), "usage": r.get("usage")})

    # 最新の conjectures.json を読み直し、Elo の変化を当てて書き戻す(他の書き手の追加を潰さない)
    conj2, wrap2, _ = load_conjectures(d)
    cur = {c["id"]: c for c in conj2}
    records, n_ok = [], 0
    for p in pairs:
        vs = per[p["id"]]
        wins = [v["winner"] for v in vs]
        rec = {"id": p["id"], "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "a": p["a"], "b": p["b"],
               "debate": p["debate"], "rematch": p["rematch"], "jaccard": p["jaccard"], "dry": bool(a.dry),
               "model": None if a.dry else a.model, "verdicts": vs}
        if any(w is None for w in wins) or p["a"] not in cur or p["b"] not in cur:
            rec["result"] = "void"
            records.append(rec)
            continue
        if len(set(wins)) == 1:
            res = wins[0]
        else:
            res = "draw"  # 討論つきで割れた
        sa = 1.0 if res == p["a"] else 0.0 if res == p["b"] else 0.5
        ca, cb = cur[p["a"]], cur[p["b"]]
        ea = expected(ca["elo"], cb["elo"])
        before = (ca["elo"], cb["elo"])
        ca["elo"] = round(ca["elo"] + K * (sa - ea), 1)
        cb["elo"] = round(cb["elo"] + K * ((1 - sa) - (1 - ea)), 1)
        ca["matches"] = int(ca.get("matches", 0)) + 1
        cb["matches"] = int(cb.get("matches", 0)) + 1
        rec.update(result="draw" if res == "draw" else ("a" if res == p["a"] else "b"), score_a=sa,
                   elo_before=list(before), elo_after=[ca["elo"], cb["elo"]])
        records.append(rec)
        n_ok += 1
    atomic_write_json(os.path.join(d, "ledger", "conjectures.json"), wrap2(conj2))
    with open(mpath, "a", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    for r in records:
        tag = "討論" if r["debate"] else "1回"
        if r["result"] == "void":
            print(f"{r['id']} {r['a']} vs {r['b']} [{tag}] 無効: " + ", ".join(v["status"] for v in r["verdicts"]))
        else:
            res = {"a": f"{r['a']} 勝ち", "b": f"{r['b']} 勝ち", "draw": "引き分け"}[r["result"]]
            print(f"{r['id']} {r['a']} vs {r['b']} [{tag}{'・再戦' if r['rematch'] else ''}] {res}  "
                  f"{r['elo_before'][0]:.0f}/{r['elo_before'][1]:.0f} → {r['elo_after'][0]:.0f}/{r['elo_after'][1]:.0f}")
    print(f"有効 {n_ok}/{len(records)} 試合、{time.time() - t0:.0f} 秒")
    return 0 if n_ok else 1


def cmd_table(a):
    d = os.path.abspath(os.path.expanduser(a.dir))
    conj, _, _ = load_conjectures(d)
    rows = sorted(conj, key=lambda c: -c["elo"])
    print(f"{'#':>2}  {'id':<6} {'elo':>7} {'matches':>7}  {'status':<9} statement")
    for i, c in enumerate(rows, 1):
        st = re.sub(r"\s+", " ", str(c.get("statement", "")))[:60]
        print(f"{i:>2}  {c['id']:<6} {c['elo']:>7.1f} {int(c.get('matches', 0)):>7}  {str(c.get('status', '')):<9} {st}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("match")
    m.add_argument("dir")
    m.add_argument("--n", type=int, default=8)
    m.add_argument("--dry", action="store_true")
    m.add_argument("--model", default="luna", help="系統名(最新版に解決)か完全な slug")
    m.add_argument("--parallel", type=int, default=8)
    m.add_argument("--timeout-min", type=float, default=20)
    m.add_argument("--seed", type=int, default=None)
    t = sub.add_parser("table")
    t.add_argument("dir")
    a = ap.parse_args()
    sys.exit(cmd_match(a) if a.cmd == "match" else cmd_table(a))


if __name__ == "__main__":
    main()
