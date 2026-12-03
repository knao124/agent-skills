#!/usr/bin/env python3
"""trajectory.py: Codex の実行記録(rollout)をノードの作業場所に保存し、読める形に起こす。

codex exec は --ephemeral を付けなければ ~/.codex/sessions/YYYY/MM/DD/rollout-*-<thread_id>.jsonl に
全記録(推論の要約、検索、ツールの呼び出しと出力、メッセージ、トークン数)を書く。
このスクリプトは、作業場所の events.jsonl から thread_id を読み、rollout を
<workdir>/trajectory/rollout-<thread_id>.jsonl に写し、trajectory.md(読める形)を書く。

  trajectory.py save <workdir>          1 つの作業場所(nodes/N12 や nodes/N12/judge、roles/<name>)を保存する
  trajectory.py export <dir>            grove-insight の作業場所の全部を保存し直し、trajectories/index.tsv を書く
  trajectory.py show <workdir>          trajectory.md を標準出力に出す

標準ライブラリだけで動く。grove.py は検索役と判定役が終わるたびに save を呼ぶ。
"""
import glob
import json
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
SESSIONS = os.path.expanduser(os.environ.get("CODEX_SESSIONS_DIR", "~/.codex/sessions"))
MAX_OUT = 1500  # trajectory.md に載せるツール出力の上限(文字)。全文は rollout にある


def _thread_ids(workdir):
    ids = []
    ev = os.path.join(workdir, "events.jsonl")
    try:
        with open(ev, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"thread.started"' not in line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                t = o.get("thread_id")
                if t and t not in ids:
                    ids.append(t)
    except FileNotFoundError:
        pass
    return ids


def find_rollout(thread_id):
    # 日付のディレクトリは UTC とローカルのどちらでも作られうるので、直近 3 日を見てから全体を探す
    today = datetime.now(JST)
    for dd in range(0, 3):
        d = today - timedelta(days=dd)
        pat = os.path.join(SESSIONS, f"{d:%Y}", f"{d:%m}", f"{d:%d}", f"rollout-*{thread_id}.jsonl")
        hit = glob.glob(pat)
        if hit:
            return hit[0]
    hit = glob.glob(os.path.join(SESSIONS, "*", "*", "*", f"rollout-*{thread_id}.jsonl"))
    return hit[0] if hit else None


def _clip(s, n=MAX_OUT):
    s = s if isinstance(s, str) else json.dumps(s, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + f"\n…(以下 {len(s) - n} 文字は rollout にある)"


def _text_of(content):
    if isinstance(content, str):
        return content
    out = []
    for c in content or []:
        if isinstance(c, dict):
            out.append(c.get("text") or c.get("output_text") or "")
    return "\n".join(x for x in out if x)


def render(rollout_path):
    """rollout を読み、(markdown, usage dict, counts dict) を返す。"""
    lines, usage, counts = [], {}, {"reasoning": 0, "web_search": 0, "tool_call": 0, "message": 0}
    meta = {}
    with open(rollout_path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            try:
                e = json.loads(raw)
            except Exception:
                continue
            typ, p = e.get("type"), e.get("payload") or {}
            ts = (e.get("timestamp") or "")[11:19]
            if typ == "session_meta":
                meta = p
                continue
            if typ == "turn_context":
                meta.setdefault("model", p.get("model"))
                meta.setdefault("effort", p.get("effort") or p.get("reasoning_effort"))
                continue
            if typ == "event_msg" and p.get("type") == "token_count":
                info = p.get("info") or {}
                tu = info.get("total_token_usage") or {}
                if tu:
                    usage = tu
                continue
            if typ != "response_item":
                continue
            pt = p.get("type")
            if pt == "reasoning":
                summ = "\n".join(s.get("text", "") for s in p.get("summary") or [] if isinstance(s, dict))
                if summ.strip():
                    counts["reasoning"] += 1
                    lines.append(f"### [{ts}] 推論の要約\n\n{summ.strip()}\n")
            elif pt == "message":
                role = p.get("role")
                if role in ("user", "developer", "system"):
                    continue  # 指示は prompt.md にある
                t = _text_of(p.get("content"))
                if t.strip():
                    counts["message"] += 1
                    lines.append(f"### [{ts}] 発言({role})\n\n{t.strip()}\n")
            elif pt in ("web_search_call",):
                counts["web_search"] += 1
                act = p.get("action") or {}
                q = act.get("query") or act.get("url") or json.dumps(act, ensure_ascii=False)
                lines.append(f"### [{ts}] Web 検索\n\n`{_clip(q, 400)}`\n")
            elif pt in ("function_call", "custom_tool_call", "local_shell_call"):
                counts["tool_call"] += 1
                name = p.get("name") or pt
                args = p.get("arguments") or p.get("input") or p.get("action") or ""
                a_s = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
                if "web__run" in a_s or "search_query" in a_s or "web.run" in a_s:
                    counts["web_search"] += a_s.count("{q:") + a_s.count('"q":') or 1
                lines.append(f"### [{ts}] ツール呼び出し: {name}\n\n```\n{_clip(args, 800)}\n```\n")
            elif pt in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
                out = p.get("output")
                if isinstance(out, dict):
                    out = out.get("content") or out.get("output") or json.dumps(out, ensure_ascii=False)
                lines.append(f"<details><summary>出力</summary>\n\n```\n{_clip(out or '')}\n```\n</details>\n")
    head = [
        f"# トラジェクトリー",
        "",
        f"- rollout: `{os.path.basename(rollout_path)}`",
        f"- model: {meta.get('model', '?')}  effort: {meta.get('effort', '?')}",
        f"- 推論の要約 {counts['reasoning']} 件、Web 検索 {counts['web_search']} 回、ツール呼び出し {counts['tool_call']} 回、発言 {counts['message']} 件",
        f"- トークン: " + (", ".join(f"{k}={v}" for k, v in usage.items()) if usage else "記録なし"),
        "",
    ]
    return "\n".join(head + lines), usage, counts


def save(workdir, quiet=True):
    """作業場所の rollout を写して trajectory.md を書く。写せた数を返す。失敗しても例外を出さない。"""
    n = 0
    try:
        ids = _thread_ids(workdir)
        if not ids:
            return 0
        tdir = os.path.join(workdir, "trajectory")
        os.makedirs(tdir, exist_ok=True)
        parts = []
        for t in ids:
            src = find_rollout(t)
            dst = os.path.join(tdir, f"rollout-{t}.jsonl")
            if src and (not os.path.exists(dst) or os.path.getsize(src) != os.path.getsize(dst)):
                shutil.copy2(src, dst)
            if os.path.exists(dst):
                md, usage, counts = render(dst)
                parts.append(md)
                n += 1
                with open(os.path.join(tdir, f"summary-{t}.json"), "w", encoding="utf-8") as f:
                    json.dump({"thread_id": t, "usage": usage, "counts": counts}, f, ensure_ascii=False)
            elif not quiet:
                print(f"rollout が見つからない: {t}", file=sys.stderr)
        if parts:
            with open(os.path.join(workdir, "trajectory.md"), "w", encoding="utf-8") as f:
                f.write("\n\n---\n\n".join(parts))
    except Exception as e:  # 保存の失敗で本処理を止めない
        if not quiet:
            print(f"保存に失敗: {workdir}: {e}", file=sys.stderr)
    return n


def _workdirs(d):
    out = []
    for ev in glob.glob(os.path.join(d, "nodes", "*", "events.jsonl")) + \
              glob.glob(os.path.join(d, "nodes", "*", "judge", "events.jsonl")) + \
              glob.glob(os.path.join(d, "roles", "*", "events.jsonl")):
        out.append(os.path.dirname(ev))
    return sorted(out)


def export(d):
    rows = ["workdir\tthreads\treasoning\tweb_search\ttool_call\tinput_tokens\tcached_input_tokens\toutput_tokens\treasoning_output_tokens"]
    tot = dict.fromkeys(("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens"), 0)
    missing = 0
    for w in _workdirs(d):
        n = save(w)
        if n == 0:
            missing += 1
        c = {"reasoning": 0, "web_search": 0, "tool_call": 0}
        u = dict.fromkeys(tot, 0)
        for s in glob.glob(os.path.join(w, "trajectory", "summary-*.json")):
            try:
                j = json.load(open(s, encoding="utf-8"))
            except Exception:
                continue
            for k in c:
                c[k] += int((j.get("counts") or {}).get(k) or 0)
            for k in u:
                u[k] += int((j.get("usage") or {}).get(k) or 0)
        for k in tot:
            tot[k] += u[k]
        rows.append("\t".join([os.path.relpath(w, d), str(n), str(c["reasoning"]), str(c["web_search"]), str(c["tool_call"])]
                              + [str(u[k]) for k in tot]))
    os.makedirs(os.path.join(d, "trajectories"), exist_ok=True)
    with open(os.path.join(d, "trajectories", "index.tsv"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    print(f"作業場所 {len(rows) - 1} 件、rollout が無いもの {missing} 件。合計トークン: "
          + ", ".join(f"{k}={v:,}" for k, v in tot.items()))
    print(f"→ {os.path.join(d, 'trajectories', 'index.tsv')}")


def main(argv):
    if len(argv) < 3 or argv[1] not in ("save", "export", "show"):
        print(__doc__)
        return 2
    cmd, target = argv[1], os.path.abspath(argv[2])
    if cmd == "save":
        n = save(target, quiet=False)
        print(f"保存した rollout: {n}")
        return 0 if n else 1
    if cmd == "export":
        export(target)
        return 0
    p = os.path.join(target, "trajectory.md")
    if not os.path.exists(p):
        save(target, quiet=False)
    print(open(p, encoding="utf-8").read() if os.path.exists(p) else "trajectory.md が無い")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
