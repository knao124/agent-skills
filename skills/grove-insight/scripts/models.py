#!/usr/bin/env python3
"""models.py: Codex のモデルを系統名から、その系統の最新版の slug に解決する。

  python3 models.py luna terra sol astra     各系統の解決結果を 1 行ずつ出す
  python3 models.py luna                     slug だけを出す(LUNA=$(python3 models.py luna) の形で使う)

- 系統名(luna, terra, sol, astra)か `latest:<系統>` を渡すと、~/.codex/models_cache.json から
  `gpt-<版>-<系統>` の形で visibility が hide でない slug を集め、版を数値で比べて最大を返す
- 版の数字を含む完全な slug(gpt-<版>-<系統> の形)を渡すと、そのまま返す(明示の上書き用)
- キャッシュが無いか一致が無ければ SystemExit で止まる
"""
import json
import os
import re
import sys

CACHE = os.path.expanduser("~/.codex/models_cache.json")


def resolve(name: str) -> str:
    name = (name or "").strip()
    fam = name[len("latest:"):] if name.startswith("latest:") else name
    if re.search(r"\d", fam):
        return fam
    pat = re.compile(rf"^gpt-(\d+(?:\.\d+)*)-{re.escape(fam)}$")
    try:
        models = json.load(open(CACHE, encoding="utf-8")).get("models") or []
    except (OSError, ValueError):
        models = []
    best = None
    for m in models:
        mo = pat.match(str(m.get("slug", "")))
        if mo and m.get("visibility") != "hide":
            v = tuple(int(x) for x in mo.group(1).split("."))
            if best is None or v > best[0]:
                best = (v, m["slug"])
    if best is None:
        raise SystemExit(f"モデル '{name}' を {CACHE} から解決できません。"
                         "--model に完全な slug を渡すか、config.json に書いてください")
    return best[1]


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] in (["-h"], ["--help"]):
        print(__doc__)
        sys.exit(0)
    if len(args) == 1:
        print(resolve(args[0]))  # 1 つだけなら slug のみ(シェルの変数に入れる用)
    else:
        for n in args or ["luna", "terra", "sol", "astra"]:
            print(f"{n}\t{resolve(n)}")
