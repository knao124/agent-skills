# 問いの木とスケジューラの仕様

スケジューラ `scripts/grove.py` の仕様を兼ねる。本体はこのファイルを読めば、木の状態を読み書きし、探索制御ができる。

## 1. 作業ディレクトリの構成

`~/research/grove-insight/<slug>/` に置く。

```
docs/instructions.md   ユーザーの原文と、目的・終了条件・許可の整理
brief.md               根の問い、答えの形、成功の条件、初期仮説
config.json            予算と実行の設定(2 節)
tree.json              問いの木(3 節)。grove.py だけが書く
steer.jsonl            本体からスケジューラへの探索制御(6 節)。本体が追記する
nodes/<id>/            ノードごとの作業場所(4 節)
ledger/sources.tsv     出典台帳(S id)
ledger/facts.jsonl     事実台帳(F id)
ledger/insights.json   インサイトの木(synthesis.md 1 節)。本体と統合役が書く
ledger/frameworks.json 理論の地図(素朴な問い、理論、予測、説明できない観測)。理論の地図を作る役と統合役が書く。grove.py は読むだけで、init も上書きしない
ledger/frames.jsonl    T ノードの理論の整理。grove.py が追記する(統合役が frameworks.json に取り込む)
ledger/verdicts.jsonl  予測の検証の判定 {pid, node, verdict, ts}。grove.py が追記する
ckpt/<k>.md            節目ごとの要約(5 節)。grove.py が書く
status.md              現在値。grove.py が 1 分ごとに書き直す
grove.log              スケジューラのログ
synthesis/             組み立ての中間物(synthesis.md)
report.md / report.html / report.pdf
```

## 2. config.json の設定項目

```json
{
  "question": "根の問い(ユーザーの言葉のまま)",
  "today": "YYYY-MM-DD",
  "period": "YYYY-MM-DD〜YYYY-MM-DD",
  "runs": 100,
  "concurrency": 8,
  "max_depth": 6,
  "max_children": 4,
  "wall_minutes": 120,
  "checkpoint_every": 12,
  "model": "luna",
  "effort": "high",
  "judge_effort": "high",
  "worker": "codex",
  "node_timeout_min": 30,
  "search_cap": 20,
  "page_cap": 35,
  "branch_cap": 4,
  "mode": "research",
  "experiment_network": true,
  "experiment_timeout_min": 45,
  "experiment_data_cap_mb": 300,
  "local_data": [],
  "reasoning_summary": "detailed",
  "keep_rollout": true,
  "experiment_model": "",
  "experiment_effort": "",
  "role_backend": "claude",
  "codex_models": {"fable": "astra", "opus": "sol", "sonnet": "terra"},
  "codex_effort": "high"
}
```

- `runs`: 検索役を何本走らせるか。ユーザーの「N 周」はこの値にする(1 周 = 検索役 1 本の掘り)。判定役の呼び出しは数えない
- `concurrency`: 同時に走らせる検索役の本数。ユーザーの「サブエージェント N 本」はこの値にする
- `branch_cap`: 根の直下の枝 1 本あたりの同時実行の上限。同じ調査方針の検索役を 1 つの枝に並べても、4 体前後で新しく出る資料が頭打ちになる。同時数を増やすときは枝を増やす
- `mode`: `research`(既定。集めて洞察する)か `think`(思索モード。thinking.md)を指定する。`think` では kind X と D を使う
- `experiment_*`, `local_data`: 実験ノード(kind X)の設定。X は思索モードのほか、組み立て工程の検証(synthesis.md 3c)でも使う。`experiment_model` と `experiment_effort` が空でなければ、X だけそのモデルで動く(数理モデルを解くなら `sol` と `high`)。`local_data` はユーザーが指定したローカルデータの絶対パス(読み取りのみ)である。X ノードの add に `local_data` があればそれを使い、無ければ config の値を使う
- `reasoning_summary`(既定 `detailed`)、`keep_rollout`(既定 true): Codex の実行記録の保存。`keep_rollout` が true なら `--ephemeral` を付けず、終わるたびに `scripts/trajectory.py` が rollout を `nodes/<id>/trajectory/` と `nodes/<id>/judge/trajectory/` に写し、`trajectory.md` を書く。探索の終わりに `trajectories/index.tsv` を書く
- `role_backend`(既定 `claude`)、`codex_models`、`codex_effort`: Claude のサブエージェントの役を Codex で回すかどうかと、その読み替えの表を指定する。grove.py は読まず、本体と `scripts/codex_role.py --as` が読む(codex_roles.md)
- 指定が無いときは上の値を既定とする。「軽く」なら runs 30 / concurrency 6、「徹底的に」なら runs 200 / concurrency 12 / wall 180 にする

## 3. ノードの構造と種類

```json
{
  "id": "N12", "parent": "N3", "depth": 2,
  "kind": "Q",
  "question": "この枝で答えを出す問い(1 文)",
  "why": "この問いの答えが、親の問いの答えをどう変えるか",
  "where": "答えやヒントが埋まっていそうな場所の仮説",
  "entry": "入口(場、一覧ページ、文書)",
  "terms": ["検索語(英日)"],
  "expect": "何が分かれば何が決まるか。答えによってどの仮説や理論が分かれるか",
  "status": "open",
  "prior": 0.62, "reward": null,
  "created_by": "trunk", "created_at": "ISO8601",
  "started_at": null, "ended_at": null,
  "answer": null, "confidence": null,
  "n_facts": 0, "n_new_sources": 0, "n_primary_new": 0,
  "children": [], "dup_of": null, "insight_ref": null
}
```

各 kind の役割は次のとおり。

| kind | 名前 | 誰が作るか | 検索役の調査方針 |
|---|---|---|---|
| Q | 問い | 本体(第 1 層)、検索役(子の提案) | 問いに答えを出す |
| H | 仮説の検証 | 統合役(インサイトの根拠の弱い箇所) | 仮説を反証しに行く。支持より反証を先に探す |
| C | 食い違いの解消 | 統合役、判定役 | 2 つの資料のどちらが正しいか、それとも条件の違いかを決める |
| W | 広げる | スケジューラ(GEN の選択) | 親の問いに既存の子と違う角度から当たる |
| F | 鮮度 | 本体(予算の 75% 消化時) | 基準日より後に出たものを日付順の場で探す |
| V | 照合 | 本体(組み立ての後) | 主張 5〜8 件の引用を原文と照らす。子を作らず判定役も起動しない。予算の runs に数える |
| X | 軽い実験 | 統合役、着想役(思索モード) | データを実際に読み込み、計算して仮説を確かめる。ネット接続ありの sandbox を使う |
| D | 突き合わせ | 統合役、着想役(思索モード) | 競合する 2〜4 個の仮説の最強形を書き、互いの証拠で崩し、判別テストを出す |
| T | 枠組みの問い | 本体(第 1 層に 2〜4 本) | 素朴な問い 1 つと候補の理論 2〜4 個を、原典とサーベイで確かめる。この対象での予測を観測できる形で書き、当てはまらない条件を書く。期間の制限はかけない。子の既定の kind は H(予測の検証)である |

予測の検証は kind H の変種である。steer の add に `pid`(`M5.p1` の形)を付けたノードと、T の子の H がこれに当たる。検索役は支持より先に反する資料を探し、answer.md の末尾に `## 予測の判定` と `判定: supported|contradicted|mixed|untested` の 1 行を書く。

T と予測の検証で使う欄は次のとおり。

- T: `naive_q`(素朴な問いの id。例 `Q0-3`)と `frameworks`(候補の理論の id か名前の配列)を持つ。id が frameworks.json にあれば、中心の命題、原典の候補、登録済みの予測を検索役に渡す
- 予測の検証: steer の `pid` はノードの `pred_pid` に入る(ノードの `pid` は検索役のプロセス id に使っている)。statement / observable / direction / framework / horizon は add の欄を優先し、無ければ frameworks.json の predictions を pid で引く。どちらにも無ければ statement に問いの文を使い、grove.log に警告を出す
- 検索役が子に付けた pid は、frameworks.json に登録済みのものだけ使う。それ以外は `pid_hint` に残す(id の割り当ては統合役が行う)
- 判定はノードの `verdict` にも入る

status は `open`(未着手)→ `running` → `done` / `failed` と移る。ほかに `pruned`(本体が切ったもの)と `dup`(判定役が重複と判定したもの)がある。

## 4. ノードの処理手順

1. `nodes/<id>/prompt.md` を `references/explorer.md` の雛形で作る。ここには今日の日付、根の問い、根からこのノードまでの道(祖先の問いと、そこで出た答えの要約)、このノードの問い・why・where・entry・terms・expect、既に分かっていること(台帳から、祖先と兄弟の答えと、このノードの語に近い事実を最大 15 件)、既に開いた URL(このノードの部分木と兄弟のもの、最大 40 件。再訪を避ける)、既に探して見つからなかった場所(`ledger/insights.json` の `deadends` のうち、このノードの問い・場所・語に近いもの最大 8 件)、関係するインサイトや仮説(kind H / C のとき)を入れる
2. 次のコマンドで起動する。
   ```bash
   codex exec -m <Luna の解決後の slug> -c model_reasoning_effort=high -C "$W" --skip-git-repo-check \
     -s workspace-write -c tools.web_search=true --ephemeral -o "$W/final.txt" --json \
     "$(cat "$W/prompt.md")" < /dev/null > "$W/events.jsonl" 2> "$W/stderr.log"
   ```
   `subprocess.Popen(..., stdin=DEVNULL, start_new_session=True)` で起動し、pid を `$W/pid` に書く
3. 実行を監視する。起動から 90 秒たっても `events.jsonl` が 0 バイトなら停止扱いとする。`node_timeout_min` を超えたら pid で止める。`Selected model is at capacity` が出て終わったら 90 秒おいて 1 回だけ再試行する。止まったものと失敗したものは `failed` にし、予算は消費したとみなす
4. 結果を回収する。検索役は `findings.jsonl`、`answer.md`、`children.jsonl` を書く(explorer.md 4 節)。壊れた行は捨てて数える。T は `frames.jsonl` も書き、grove.py は各行に `node` と `ts` を足して `ledger/frames.jsonl` に追記する(`source_urls` は台帳の S id に直して `source_ids` に入れ、`origin_status` が原典確認済み・サーベイで確認ならノードの id を添える)。予測の検証では answer.md の `判定:` を読み、`ledger/verdicts.jsonl` に `{pid, node, verdict, ts}` を追記する(pid の無い T の子は statement と framework も書く。判定の行が無ければ untested と note を書く)
5. 台帳に足す(7 節)。新しい出典の数と一次資料の数を数える
6. 判定役を起動する(explorer.md 5 節)。web 検索はなし、effort は `judge_effort` とし、出力は `judge.json` とする
7. 報酬を決め、子ノードを作る(8 節)

## 5. 次のノードの選び方

空きが出るたびに、候補全部から 1 つ選んで起動する。周という区切りは無い。

**候補**
- `open` のノード全部(depth ≤ max_depth。本体が steer の add で足したノード、`created_by: "trunk"` は深さを問わない)
- `done` のノード p ごとに、GEN 候補を 1 つ(p の子が `max_children` 未満で、p.depth < max_depth のとき)。選ばれたら、p の下に kind W のノードを作って起動する

**各候補の値**(Thompson sampling。毎回引き直す)

- 枝の勢い `B(p)`: p の部分木の `done` ノードの報酬を `r_i` として、`Beta(1 + Σr_i, 1 + Σ(1 − r_i))` から 1 回引く。部分木が空なら `Beta(1, 1)` から引く
- open ノード c(親 p): `θ_c ~ Beta(1 + κ·prior_c, 1 + κ·(1 − prior_c))`、κ = 4。値 = `θ_c × B(p) + δ·depth_c`
- GEN 候補(p の下に広げる): `θ ~ Beta(1 + Σr_children, 1 + Σ(1 − r_children))`(p の `done` の子の報酬)。値 = `0.8 × θ × B(parent(p)) + δ·(depth_p + 1)`
- δ = 0.02(同じくらいなら深いほうを選ぶ)

**制約**(値の大きい順に見て、満たす最初の候補を選ぶ)
- 根の直下の枝ごとに、同時実行は `branch_cap`(既定 4)まで(1 つの枝に集中させない)
- `mode` が `think` のとき、X と D の open ノードの値に 1.15 を掛ける
- 同じ親の下で同時に走る W は 1 本まで

**報酬** r ∈ [0, 1](8 節で計算)は、そのノードが根の問いをどれだけ前に進めたかを表す。報酬の高い枝ほど深く掘られ、報酬の低い枝は自然に止まる。

## 6. steer.jsonl による探索制御

本体は `steer.jsonl` に 1 行 1 命令で追記する。grove.py は毎ループで未適用の行を読み、適用した行番号を `tree.json` の `steer_applied` に記録する。

```json
{"op": "add", "parent": "N3", "kind": "H", "question": "...", "why": "...", "where": "...", "entry": "...", "terms": ["..."], "expect": "...", "prior": 0.8, "insight_ref": "I4"}
{"op": "add", "parent": "ROOT", "kind": "T", "question": "...", "naive_q": "Q0-3", "frameworks": ["M1", "M2"], "why": "...", "where": "...", "entry": "...", "terms": ["..."], "expect": "...", "prior": 0.9}
{"op": "add", "parent": "N12", "kind": "H", "pid": "M3.p3", "question": "...", "why": "...", "where": "...", "entry": "...", "terms": ["..."], "expect": "...", "prior": 0.85}
{"op": "prune", "id": "N17", "reason": "根の問いから外れた"}
{"op": "boost", "id": "N9", "prior": 0.9, "urgent": true}
{"op": "budget", "runs": 90}
{"op": "concurrency", "n": 10}
{"op": "wall", "minutes": 150}
{"op": "drain"}
{"op": "stop"}
```

- `add` の parent が `ROOT` なら第 1 層に足す。prior を省くと 0.7 になる
- T には `naive_q` と `frameworks` を、予測の検証の H には `pid` を付ける。`statement`、`observable`、`direction`、`framework`、`horizon` も書けば、frameworks.json より優先する(3 節)。predictions.jsonl の行はこの形なので、そのまま steer.jsonl に足せる
- T と pid つき H も本体の add なので urgent になる
- 本体が足すノードの parent: F と V は `ROOT` にする。H / C / D / X は関係する既存のノードを parent にしてよい。本体の add(`created_by: "trunk"`)は `max_depth` の制限を受けず、深さは親 + 1 で記録する。検索役が出した子の問いは従来どおり `max_depth` で止まる
- F を足すときは、先に `budget` で runs を F の本数ぶん増やす
- `add` で本体が足したノードは `urgent`(既定 true)になり、値に 10 が足されて、枝の上限の範囲で次に起動される。検索役の子の問いとの競争で後回しにさせたくない F・H・C・D・X・V はこのままでよい。急がないものは `"urgent": false` を付ける。`boost` でも `urgent` を切り替えられる
- `prune` は部分木の open ノードもまとめて `pruned` にする。走っているものは止めない
- `budget`: runs を上書きする。予算切れで止まりかけていれば解除する
- `wall`: `wall_minutes` を上書きする(分)。経過時間切れで止まりかけていれば解除する
- `drain`: 新しく起動せず、走っているものの終わりを待って終了する
- `stop`: 走っているものを pid で止めて終了する
- `drain` / `stop` は、その run の中だけ効く。次に `grove.py run` を起動すると解除される(run の起動は明示的な再開とみなす)

## 7. 台帳の仕様

**出典台帳** `ledger/sources.tsv`: `id  url  published  type  first_node  title` の列を持つ。URL は正規化してから引く(スキーム、末尾の `/`、`#` 以降、utm 系の引数を落とす。arXiv は abs / html / pdf と版番号を同じ id にまとめる)。

**事実台帳** `ledger/facts.jsonl`: findings の 1 行に `fid`(F1, F2, ...)、`sid`、`node`、`depth` を足したものである。同じ出典で claim がほぼ同じ(正規化した文字列が一致)ものは足さない。

**出典系統** `origin`: 検索役は findings の各行に、その値か主張を最初に出した一次資料の URL を書く。開いたページが一次資料なら url と同じにし、遡れなければ「不明」とする。同じ一次資料を引き写した記事は、何本あっても 1 つの出典系統である。命題の昇格(synthesis.md 1 節)と論の「台帳での確認」は、出典の数ではなく出典系統の数で数える。`facts_index.py` は origin を正規化して `origin` 列に出す(arXiv の版や abs / pdf の違いはまとめる)。「不明」の二次資料は、何件あっても合わせて 1 つの出典系統として数える。

`stance`(supports / refutes / context)、`about`(どの問いへの答えか)、`fetched_at` は検索役が付ける。`checked` は本体の照合や V ノードで付く(`confirmed` / `contradicted` / `unverifiable`。無ければ未照合)。

他の検索役に「既に分かっていること」として渡す事実には、`[照合済]` か `[未照合]` を付ける。未照合の事実を前提にさせない。未照合の事実を前提にした検索役の答えは、元の誤りをそのまま広げる。

実験ノード(X)の結果は `source_type: "実験"`、`url: "local:nodes/<id>/<path>"` で台帳に入る。

T の findings は `source_type` が `理論` か `実証` で、一次・二次は `primary` の欄に持つ(出典台帳の type はこの欄から決める)。原典やサーベイから理論の命題を引いた行は `stance: "frame"` で、他の検索役の「既に分かっていること」には渡さない。理論の命題そのものは frameworks.json の側に置く。

## 8. 報酬の計算と子ノードの生成

報酬の成分は判定役の `judge.json` と台帳から取る。

- `r_judge`: 判定役の 0〜1 の評価(問いに答えたか、根の問いを前に進めたか、ふつうの検索では出ない情報か)
- `novelty = min(1, n_new_sources / 12)`
- `non_obvious`: 判定役が「ふつうの Web 検索 1〜2 回では出ない情報」と判定したら 1

報酬は、終わったノード全体で各成分を z 化してから `z = 0.6·z_judge + 0.25·z_novelty + 0.15·z_non_obvious` で合わせ、`r = 1 / (1 + e^(−1.5z))` で [0, 1] に戻す。ノードが終わるたびに全部を計算し直す。6 本に満たないうちは素の重み付き和を使う。失敗したノードは r = 0 とする。

z 化するのは、名目の重みと実効の重みをそろえるためである。判定役の採点は幅が狭く、新規出典数は幅が広い。素の重み付き和では、報酬の順位がほぼ新規出典数で決まってしまう。一次資料の割合は成分に入れない。ほぼ常に 1 に近く、ノードの差を表さないからである。

子ノード: 検索役が出した `children.jsonl` のうち、判定役が `dup_of` を付けず `score ≥ 0.35` としたものを、score 順に最大 `max_children` 件、`prior = score` で `open` にする。判定役が「既存の open ノード Nk と重複」と判定したら、作らずに Nk の prior を `max(prior, score)` に上げる。

## 9. 節目の要約と運用

`checkpoint_every` 本終わるごとに、grove.py は `ckpt/<k>.md` を書く。

- 現在値: 消化 / 予算、走っている本数、経過時間、出典数(一次の割合)、事実数、木の最大深さ、深さごとのノード数
- 直近の区間で報酬の高かったノード 5 件(問い、答えの 1 行、報酬)
- 直近の区間で新しく出た出典の割合(区間の新規出典 / 区間の事実の出典)
- 直近の区間の事実の向き(支持、反対、文脈の件数と、支持と反対のうち反対の割合)。支持と反対が合わせて 10 件以上あり、反対が 1 割に満たなければ、H(反証を探す問い)と C を優先して足すよう知らせを出す
- 判定役が拾った食い違い(`conflicts`)。C ノードは自動では作らない。本体か統合役が選んで steer で足す

終了時は `ckpt/final.md` も書く。

予算の 75% を消化したら、grove.py は status.md と ckpt に、F(鮮度)ノードを足すよう知らせを出す。足すのは本体である(SKILL.md 2 節の鮮度)。

運用上の決まり(実装): 失敗したノードの報酬は 0 で、枝の勢いの集計に含める。判定役が失敗したら r_judge = 0.3、子の score = min(0.5, self_score) で閉じる。timeout や停止扱いのノードは返却が一部あっても failed にする。V の `partial` は `unverifiable` として印を付ける。`contradicted` の事実は他の検索役に渡さない。grove.py が SIGTERM で止まったときは子プロセスが残り、次の `run` が引き継ぐ。

本体は ckpt を見て、統合役(synthesis.md 2 節)を回し、steer.jsonl で探索を制御する。スケジューラは本体を待たずに走り続ける。

## 10. 終了条件

次のどれかに当てはまると、grove.py は新しい起動をやめ、走っているものの終わりを待って終了する(`drain` と同じ)。

- 消化が `runs` に達した
- 経過が `wall_minutes` に達した(走っているものは待つ)。`wall_minutes` は探索だけの上限で、組み立ての時間は含まない。走行中に延ばすなら steer の `{"op":"wall","minutes":N}` を使う
- 起動できる候補が無い(open が空で、GEN も全部上限に達している)
- `steer` で `drain` か `stop` が指定された

終了時に `status.md` の先頭へ `FINISHED <理由>` を書く。`run` を起動し直すと、前回の終了状態(drain / stop を含む)を解除し、起動直後に status.md を書き直して FINISHED 行を消す。予算や時間で止まっていたら、先に `budget` / `wall` を steer に書いておく。

## 11. CLI コマンド一覧

```bash
python3 scripts/grove.py init <dir>          # config.json から空の木と台帳を作る(question が空ならエラー、終了コード 1。第 1 層は steer の add で入れる)
python3 scripts/grove.py add-root <dir> '<json>'  # steer.jsonl に parent=ROOT の add を 1 行追記する(op と parent は自動で付く)
python3 scripts/grove.py run <dir>           # スケジューラ本体(前景で走る。背景で起動して使う)
python3 scripts/grove.py status <dir>        # status.md を標準出力に
python3 scripts/grove.py tree <dir> [--depth N]  # 木を字下げで表示(id, kind, status, r, 問い)
python3 scripts/grove.py export <dir>        # report 用の tree_export.json(ノード + 答え + 事実の参照)
python3 scripts/grove.py pick <dir> --n N    # worker=claude のとき、次のノードを選んで prompt.md を書き出す
python3 scripts/grove.py ingest <dir> <id> [--no-judge]  # 外で回したノードを取り込む
python3 scripts/grove.py mark <dir> <F id> confirmed|contradicted|unverifiable [--note ".."]  # 照合の印
python3 scripts/grove.py add-fact <dir> '<json>'  # 本体が検算・訂正した値を事実に足す(1 件か配列。claim と url が必須。node=MAIN、checked 既定 confirmed。F id と S id を出す)
python3 scripts/grove.py run <dir> --dry     # 検索役と判定役を偽物にして木の伸び方だけ試す(課金なし)
GROVE_FAKE=1 python3 scripts/grove.py run <dir>  # --dry と同じ。偽の検索役は T に frames.jsonl を、予測の検証に判定の行を返す
python3 scripts/grove.py --help              # usage を出して終わる。未知のサブコマンドも usage を出し、何も作らない
```
