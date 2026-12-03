#!/usr/bin/env python3
"""codex_role.py: grove-insight の 1 つの役(統合、要約など)を Codex で起動し、終わるまで待つ。

  codex_role.py <dir> <name> <prompt_file> [--model terra | --as fable|opus|sonnet] [--effort high]
                [--timeout-min 40] [--search] [--resume-from <前の役の name>]

- --as: Claude の役を Codex に置き換えるときに使う。config.json の codex_models(無ければ既定)で
  fable → astra、opus → sol、sonnet → terra に読み替える。effort は codex_effort(既定 high)
- モデルは系統名(luna, terra, sol, astra)で指定し、起動の直前に models.py でその系統の最新版の slug に解決する。
  完全な slug を渡せばそのまま使う
- --resume-from: 前の役(roles/<name>/)の Codex セッションの続きとして起動する(codex exec resume)。
  Claude の SendMessage で同じ文脈に続きを頼む場面(論の設計 → 改訂と骨格 → 読者向けの骨格、要約 → 本文)に当たる

- 作業ルートは <dir>(grove-insight の作業場所)。書き込みは <dir> の中に限られる(workspace-write)
- 記録は <dir>/roles/<name>/ に残す: prompt.md、events.jsonl、stderr.log、final.txt、trajectory.md、trajectory/
- stdin は閉じる。開始から 120 秒たっても events.jsonl が空なら停止扱いにする
- 終了コード: 0 = 正常終了、1 = 失敗(停止・時間切れ・非ゼロ終了)。最後に 1 行の要約を出す

本体は Bash の run_in_background でこれを起動し、完了通知を待つ。
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

STALL_SEC = 120
DEFAULT_CODEX_MODELS = {"fable": "astra", "opus": "sol", "sonnet": "terra"}


def load_cfg(d):
    import json
    try:
        return json.load(open(os.path.join(d, "config.json"), encoding="utf-8"))
    except Exception:
        return {}


def thread_id_of(role_dir):
    import json
    try:
        for line in open(os.path.join(role_dir, "events.jsonl"), encoding="utf-8", errors="replace"):
            if '"thread.started"' in line:
                return json.loads(line).get("thread_id")
    except FileNotFoundError:
        pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("name")
    ap.add_argument("prompt_file")
    ap.add_argument("--model", default=None)
    ap.add_argument("--as", dest="as_role", choices=["fable", "opus", "sonnet"], default=None,
                    help="Claude の役を Codex のモデルに読み替える")
    ap.add_argument("--resume-from", default=None, help="続きとして起動する前の役の name")
    ap.add_argument("--effort", default=None)
    ap.add_argument("--timeout-min", type=float, default=40)
    ap.add_argument("--search", action="store_true", help="Web 検索を許す")
    ap.add_argument("--summary", default="detailed", help="model_reasoning_summary")
    a = ap.parse_args()

    d = os.path.abspath(os.path.expanduser(a.dir))
    cfg = load_cfg(d)
    if a.as_role:
        cm = dict(DEFAULT_CODEX_MODELS, **(cfg.get("codex_models") or {}))
        a.model = a.model or cm[a.as_role]
        a.effort = a.effort or cfg.get("codex_effort") or "high"
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import models
    a.model = models.resolve(a.model or "terra")
    a.effort = a.effort or "high"
    rd = os.path.join(d, "roles", a.name)
    os.makedirs(rd, exist_ok=True)
    shutil.copy(a.prompt_file, os.path.join(rd, "prompt.md"))
    prompt = open(a.prompt_file, encoding="utf-8").read()

    if a.resume_from:
        tid = thread_id_of(os.path.join(d, "roles", a.resume_from))
        if not tid:
            print(f"[{a.name}] 失敗: roles/{a.resume_from}/events.jsonl に thread_id が無い", file=sys.stderr)
            return 1
        # resume は -C と -s を受け付けないので、作業ディレクトリは cwd、sandbox は -c で渡す
        argv = ["codex", "exec", "resume", tid, "-m", a.model, "-c", f"model_reasoning_effort={a.effort}",
                "-c", f"model_reasoning_summary={a.summary}", "-c", "sandbox_mode=workspace-write",
                "--skip-git-repo-check", "-o", os.path.join(rd, "final.txt"), "--json"]
        open(os.path.join(rd, "resumed_from"), "w").write(f"{a.resume_from} {tid}\n")
    else:
        argv = ["codex", "exec", "-m", a.model, "-c", f"model_reasoning_effort={a.effort}",
                "-c", f"model_reasoning_summary={a.summary}",
                "-C", d, "--skip-git-repo-check", "-s", "workspace-write",
                "-o", os.path.join(rd, "final.txt"), "--json"]
    if a.search:
        argv += ["-c", "tools.web_search=true"]
    argv.append(prompt)

    ev_path = os.path.join(rd, "events.jsonl")
    with open(ev_path, "wb") as ev, open(os.path.join(rd, "stderr.log"), "wb") as er:
        po = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=ev, stderr=er, cwd=d, start_new_session=True)
    open(os.path.join(rd, "pid"), "w").write(str(po.pid))
    open(os.path.join(rd, "model"), "w").write(f"{a.model} effort={a.effort}\n")
    t0 = time.time()
    status = "ok"
    while po.poll() is None:
        el = time.time() - t0
        if el > STALL_SEC and os.path.getsize(ev_path) == 0:
            po.kill(); status = "stalled"; break
        if el > a.timeout_min * 60:
            po.kill(); status = "timeout"; break
        time.sleep(5)
    po.wait()
    if status == "ok" and po.returncode != 0:
        status = f"exit {po.returncode}"

    try:
        import trajectory
        trajectory.save(rd)
    except Exception as e:
        print(f"トラジェクトリーの保存に失敗: {e}", file=sys.stderr)
    try:
        import grove
        u = grove.sum_usage(ev_path)
    except Exception:
        u = {}
    mins = (time.time() - t0) / 60
    final = os.path.join(rd, "final.txt")
    tail = open(final, encoding="utf-8", errors="replace").read().strip().splitlines()[-3:] if os.path.exists(final) else []
    print(f"[{a.name}] {status} {mins:.1f} 分 model={a.model} effort={a.effort} "
          f"in={u.get('input_tokens', 0):,} cached={u.get('cached_input_tokens', 0):,} out={u.get('output_tokens', 0):,}")
    for line in tail:
        print("  " + line)
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
