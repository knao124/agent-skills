# Claude の役を Codex に移すモード

`config.json` の `role_backend` を `"codex"` にすると、Claude のサブエージェント(Agent ツール)で回していた役を、Codex のモデルで回す。検索役、判定役、統合役、証拠の束、実験役は、もとから Codex で動いているので変わらない。本体(Claude Code)の仕事も変わらない。

## 1. 設定

```json
{
  "role_backend": "codex",
  "codex_models": {"fable": "astra", "opus": "sol", "sonnet": "terra"},
  "codex_effort": "high"
}
```

- `role_backend`: `"claude"`(既定)か `"codex"`
- `codex_models`: Claude のモデルを Codex のモデルに読み替える表。値はモデル系統名(`luna`、`terra`、`sol`、`astra`)で書く。`codex_role.py` が起動の直前に `scripts/models.py` でそのモデル系統の最新版の slug に解決する。バージョンまで固定したいときは完全な slug を書く。省いた行は上の既定を使う。既定では最新の Claude Fable の役を GPT シリーズの最新の Astra に、最新の Claude Opus の役を最新の Sol に、最新の Claude Sonnet の役を最新の Terra に読み替える
- `codex_effort`: 読み替えた役の reasoning effort。既定は `high`。論の設計(Fable の役)だけ上げたいときは、起動のときに `--effort xhigh` を足す

始める前に、各モデル系統がどの slug に解決されるかを確かめる。

```bash
python3 scripts/models.py astra sol terra
```

解決できないモデル系統があれば、その行を `codex_models` で別のモデル系統か完全な slug に替えるか、その役だけ Claude に戻す。

## 2. 役ごとの読み替え

| 工程 | 役 | Claude のとき | Codex のとき(`codex_role.py`) | name の例 |
|---|---|---|---|---|
| 準備 | 理論の地図 | Fable | `--as fable` | `map` |
| 3b | 論の設計 | Fable | `--as fable` | `design` |
| 3c | 批判的監査 | Opus | `--as opus` | `audit` |
| 3d | 改訂と骨格 | 3b の Fable に SendMessage | `--as fable --resume-from design` | `revise` |
| 4.0 | 構成案 | 同じ Fable に SendMessage | `--as fable --resume-from revise` | `outline` |
| 4.1 | 要約の執筆 | Opus | `--as opus` | `writer_summary` |
| 4.2 | 本文の執筆 | 同じ執筆役に SendMessage | `--as opus --resume-from writer_summary` | `writer_body` |
| 4.4 | 読者役 | Sonnet | `--as sonnet` | `reader` |
| 4.5 | 文の推敲 | Sonnet | `--as sonnet` | `polish` |
| 4.6 | 要旨の検査 | Haiku | 読み替えない(Haiku のまま) | |
| 5 | HTML 担当 | Sonnet か Opus | `--as sonnet` | `html` |

- 要旨の検査は「弱い読み手」として Haiku を使う検査なので、読み替えの表に入れない。Haiku が使えない環境では `--model luna --effort low` で代える
- 批判的監査は、作者(論の設計役)とは別のモデル系統に置くのが要点である。Codex のモードでは作者が Astra、監査が Sol になり、別のモデルという条件は保たれる。両方を同じモデルにしない
- 読み替えた役は Web 検索をしない(雛形の規則どおり)。`--search` は付けない

## 3. 起動手順

指示の文は synthesis.md、writing.md、frameworks.md、output.md の雛形をそのまま使う。本体は雛形の `{dir}` などを埋めた全文を `synthesis/prompt_<name>.md` に書き、次の形で起動する。Bash の `run_in_background` で起動し、完了通知を待つ。

```bash
cd ~/.claude/skills/grove-insight
python3 scripts/codex_role.py "$DIR" design "$DIR/synthesis/prompt_design.md" --as fable --timeout-min 60
```

続きを頼むとき(Claude のときの SendMessage)は、続きの指示だけを書いたファイルを渡し、`--resume-from` に前の役の name を付ける。

```bash
python3 scripts/codex_role.py "$DIR" revise "$DIR/synthesis/prompt_revise.md" --as fable --resume-from design --timeout-min 60
```

`--resume-from` は `roles/<前の name>/events.jsonl` から Codex のスレッドの id を読み、`codex exec resume <id>` で起動する。resume は `-C` と `-s` を受け付けないので、`codex_role.py` は作業ディレクトリを cwd で、sandbox を `-c sandbox_mode=workspace-write` で渡す。続きの記録は新しい `roles/<name>/` に残り、`resumed_from` にもとの name とスレッドの id が書かれる。

所要の目安(推定、未計測): 論の設計 20〜60 分、改訂 15〜40 分、執筆の本文 20〜50 分。`--timeout-min` はこれより長めに置く。

## 4. Claude 実行時との違い

- 報告ファイルを直接書ける。Claude のサブエージェントは report.md を書けないことがあり、そのときは本文を返答で返し、本体が保存する。Codex の役は作業場所に書き込めるので、執筆役は report.md を自分で書く。雛形の「書き込みは〜だけにする」の範囲はそのまま守らせる
- 返答の最終メッセージは `roles/<name>/final.txt` にあり、`codex_role.py` が末尾の 3 行を標準出力に出す。本体は final.txt と、書かれたファイルを読む
- 推論の要約、ツールの呼び出しと出力、トークン数は `roles/<name>/trajectory.md` に記録される(Claude のサブエージェントの記録は Claude Code のセッションの側に残る)
- 費用は ChatGPT のサブスク枠を使う。Claude の利用枠は本体の分だけになる。トークンは `trajectories/index.tsv` の `roles/` の行で数える
- Astra で回した論の設計の質は、Fable で回したものと並べて確かめていない。初めて使うときは、同じ題材を Fable でも回して比べ、付録 A に結果を書く

## 5. docs/agents.md の書き方

Codex で回した役も Claude のときと同じ表に 1 行ずつ書く。モデルの列には、`codex_role.py` が解決した slug(`roles/<name>/model` と標準出力の `model=` に残る)を書き、「解決後の slug(Fable の役)」の形で読み替えた元の役を添える。
