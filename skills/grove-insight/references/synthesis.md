# 台帳の統合と論の組み立て

集めた事実から層のあるインサイトの木を構築する。最後に事実を一度抽象化し、理論の水準で組み直してから、一本の論理に組む。統合の各工程は Claude のサブエージェント(Agent ツール、バックグラウンド)に任せ、本体は判断と照合に集中する。

| 役 | 工程 | 担当 |
|---|---|---|
| 統合役 | 2 節(節目)、3a(最後) | Codex の GPT シリーズの最新の Terra(effort high。`scripts/codex_role.py` で起動) |
| 証拠の束 | 3a | Codex の Terra(effort high、枝ごとに並列) |
| 論の設計役(根幹) | 3b、3d | 最新の Claude Fable(`model: "fable"`) |
| 前提と対立説明の検証、予測を確かめる H、実験 X | 3c | Codex の GPT シリーズの最新の Luna(effort high。X は `experiment_model`。grove.py が起動する) |
| 監査役 | 3c | 最新の Claude Opus(`model: "opus"`) |
| 検査 | 3c、3e | `scripts/abstract_check.py`、`scripts/cite_check.py` |

事実を束ねる仕事(節目の統合、証拠の束)は作業量が大半を占めるので安い Terra に任せ、論を組む仕事は Fable に集め、Opus は別の目で論を攻める役に置く。理論の地図(準備の工程、Fable)とその書き方は frameworks.md にある。Codex のモデルがあることは `python3 scripts/models.py terra >/dev/null && echo ok` で確かめる(explorer.md 1 節と同じ形)。Terra が使えなければ、統合役と証拠の束を最新の Claude Sonnet(`model: "sonnet"`)に置き換える。`config.json` の `role_backend` が `"codex"` なら、論の設計と改訂(Fable の役)は GPT シリーズの最新の Astra、批判的監査(Opus の役)は最新の Sol で回す。雛形は同じで、起動の型と、SendMessage の代わりの `--resume-from` は codex_roles.md にある。

## 1. 台帳の構成

| 層 | ファイル | 単位 | 書く人 |
|---|---|---|---|
| 出典 | `ledger/sources.tsv` | URL(S id) | grove.py |
| 事実 | `ledger/facts.jsonl` | 出典つきの 1 文(F id) | grove.py(検索役の findings から) |
| 枠組み | `ledger/frameworks.json` | 理論と、その予測と判定(M id、pid) | 理論の地図(初版)、統合役(本体が承認)、本体 |
| インサイトの木 | `ledger/insights.json` | 事実を束ねた命題(I id) | 統合役(本体が承認) |

grove.py はほかに 2 つのファイルに追記する。`ledger/frames.jsonl` は T ノードが返した理論の行で、統合役が frameworks.json に取り込む。`ledger/verdicts.jsonl` は pid つき H の判定(`{pid, node, verdict, ts}`)である。

事実は「資料に書いてあること」、枠組みは「事実を説明するために持ち込む理論と、その理論が予測すること」、インサイトは「事実を束ねて言えること」である。インサイトの木は、根に暫定の結論(thesis)を置き、その下に原理と機構、さらにその下に観測と事実をぶら下げる。調査が進むにつれて、葉が増え、枝が組み替わり、根の文が書き換わる。

### 理論の地図を事実台帳と分ける理由

- 確かめ方が違う。事実は原文と照らせば確かめられる。理論は引用しても確かめたことにならず、この対象で予測が当たるかで評価する。理論には予測と判定の欄が要り、事実の 1 行の形には収まらない
- 出どころが違う。枠組みの初版は Fable の記憶から作るので、最初は `記憶由来・未確認` である。事実の台帳に混ぜると、検索役に「既に分かっていること」として渡り、確かめていない理論が事実のように広がる
- 期間が違う。理論の原典は対象期間よりずっと古い。事実の台帳は期間で絞るが、枠組みは絞らない
- 論の形への働きが違う。事実の台帳だけでは、名前の無い機構の命題が予測を持たないまま残り、報告書の段落をつなぐ文になるだけで論の骨格にならない。理論を予測つきで別に持てば、命題を予測の当たり外れで評価でき、論の骨格に使える

T ノードが理論の原典やサーベイを開いたときは、引いた原文を facts.jsonl に `source_type: "理論"`(実証の結果なら `"実証"`)で入れ、frameworks.json の `source_ids` からその出典を指す。理論の命題そのものは frameworks.json にだけ置く。形と書き方は frameworks.md 4 節にある。

### insights.json の構造

```json
{
  "thesis": {"statement": "根の問いへの暫定の答え(1〜2 文。機構を名指しし、数値は 2 個まで)", "version": 3},
  "nodes": [
    {"id": "I60", "parent": "T", "statement": "命題(1〜2 文)",
     "type": "observation | mechanism | pattern | tension | conjecture",
     "level": "observation | mechanism | principle",
     "frames": ["M6"], "predicts": ["M6.p2"], "explains": ["I18", "I51"],
     "topic": ["<依頼の要素 1>", "<依頼の要素 2>"],
     "support": ["F12", "F80"], "counter": ["F44"],
     "from_nodes": ["N3", "N17"], "cross_branch": true,
     "scope": "成り立つ条件・期間・対象",
     "status": "draft | partial | confirmed | weakened | refuted",
     "closure": "確定 | 条件付き | 局所的 | 棄却 | 未解決",
     "tests": ["N31"],
     "history": [{"ckpt": 2, "change": "counter に F44 を追加し partial → weakened", "by": "consolidator"}]}
  ],
  "deadends": [{"node": "N9", "where": "探した場所", "note": "何が無かったか"}],
  "gaps": [{"question": "まだ答えの無い問い", "priority": "high | mid | low", "for": "I4"}]
}
```

`parent` の `"T"` は thesis を指す(kind T のノードとは別物である)。`type` は命題の性格で、今のまま残す。`level` は抽象の層を表す。

| level | 中身 | 書き方 | 木の中の位置 |
|---|---|---|---|
| observation | 資料に書かれた値・事実の束。日付つきの出来事の連鎖もここに置く | 「A で B が C だった」 | mechanism の下 |
| mechanism | 変数を名指しした因果の命題 | 「X が増えると Y が起きる(条件 Z のもとで)」。個別の出来事ではなく、変数の関係で書く | principle か thesis の下 |
| principle | 複数の mechanism を一つの理論(frameworks.json の M id)で説明する命題 | 理論の名前、束ねる mechanism、適用条件 | thesis の直下 |

- `frames`: 当てた理論の M id。principle では必須、mechanism では任意
- `predicts`: この命題から出る予測の pid。principle では 1 個以上が必須
- `explains`: この命題が説明する下位の命題の I id
- `topic`: 依頼の要素の札(依頼の原文の言葉)。1 つの命題に複数付けてよい

thesis の直下には mechanism か principle だけを置く。

### 依頼の要素と topic の扱い

依頼の要素(依頼文に並ぶ個別の項目)は、命題の `topic` に札として付ける。木の枝は機構と原理で立てる。

理由: 依頼の分解をそのまま木の形にすると、依頼の分解 → 第 1 層 → インサイトの最上段 → 骨格 → 報告書の章が一対一に対応し、束ね直す軸を変える工程が無くなる。論の形は依頼の目次のままになり、要素をまたぐ機構(一つの原因が複数の項目に作用する、など)はどの枝の担当にもならない。依頼の項目を網羅する必要はあるが、それは topic の札と、骨格と報告書の「依頼の項目 → 論拠・章」の対応表で示せる。第 1 層の Q は依頼の分解のままでよい。分解は集めるためのもので、論の形は機構で決める。

### 昇格と更新の規則

- 昇格(observation と mechanism): `confirmed` には、独立した 2 つの出典系統の支持(最初に出した一次資料が別のもの。facts.jsonl の `origin` で数え、同じ一次資料を引き写した記事は 1 つの出典系統、origin が「不明」のものは何件あっても合わせて 1 つの出典系統とする。tree.md 7 節)か、一次資料 1 件を本体か V ノードが原文で照合したもの(`checked: confirmed`)が要る。出典系統が 1 つだけなら `partial` 止まりで、報告書では単独出典と書く
- 昇格(principle): 出典の数ではなく予測の当たり外れで決める。frameworks.json の verdict を数える
  - `partial`: 判定済みの予測の過半が `supported` で、`contradicted` は適用条件(scope)で処理してある
  - `confirmed`: 予測 3 個以上が `supported` で、`contradicted` が無い。そのうち 1 個以上は、pid つき H の判定か、登録より後に届いた事実による判定である(後付けだけでは上げない。frameworks.md 6 節)
- 作者と検証役を分ける: 統合役は自分の命題を `confirmed` にしない。observation と mechanism を昇格させるのは本体の照合か V ノードの結果で、principle を昇格させるのは本体である
- 証拠と主張の範囲を合わせる: observation と mechanism は、証拠の種類(論文本文、表、付録、コード、ブログ、二次まとめ)と範囲(版、日付、条件)が命題の範囲に見合わなければ、命題を狭めるか `局所的` にする。principle は狭めず、`scope` に適用条件(当てはまらない条件、時期、対象)を書く
- 書き換えは履歴に残す: 命題を消さず、`status` と `history` の更新で扱う。反証された命題も `refuted` で残す(負の結果も資産である)
- 行き止まりを記録する: 探して無かった場所は `deadends` に書き、次の問いを立てるときに同じ場所を掘らせない

### status と closure の対応

`status` は検証の進み具合(どこまで確かめたか)、`closure` は報告書での言い切りの強さ(どこまで言ってよいか)である。`status` は照合と検証ノードの結果で変わり、`closure` は本体が骨格を決めるときに `status` と証拠の範囲から決める。

| closure | 主に対応する status | 報告書での表記 |
|---|---|---|
| 確定 | confirmed | 言い切る。根拠の出典を付ける |
| 条件付き | confirmed / partial | 成り立つ条件を同じ文に書く |
| 局所的 | partial | 対象・期間・版を限って書き、一般化しない |
| 棄却 | refuted | 棄却した理由と反証の出典を書いて残す |
| 未解決 | draft / partial / weakened | 未解決と書き、何が分かれば決まるかを添える |

`partial` で単独出典のものは、closure にかかわらず単独出典と書く。`weakened` は反対の証拠を並べて弱まったと書く。報告書での語の選び方は writing.md に従う。

## 2. 節目の統合

grove.py が `ckpt/<k>.md` を書くたびに、本体は次を行う。スケジューラは止めない。

1. 入力を作る。`python3 scripts/digest.py <dir> ckpt<k>` で、前回からの答えと事実を `synthesis/ckpt<k>/input.md` にまとめる。digest.py は、T ノードが返した理論(frames.jsonl の行)と pid つき H の判定も input.md に入れる。木の見取り図は `python3 scripts/grove.py tree <dir> --depth 3 > <dir>/synthesis/ckpt<k>/tree.txt` で作る
2. 統合役を起動する(Terra、バックグラウンド)。下の雛形を `synthesis/ckpt<k>/prompt.md` に書き、`python3 scripts/codex_role.py "$DIR" ckpt<k> "$DIR/synthesis/ckpt<k>/prompt.md" --model terra --effort high --timeout-min 30` を Bash の `run_in_background` で起動する。長い入力ほど精度が落ちるので、渡すのは前回からの差分と、現在の木と枠組みに限る。記録(推論の要約を含む)は `roles/ckpt<k>/` に残る
3. 統合役の仕事(雛形の 1〜12)は次のとおり。
   - 新しい事実を既存の命題の support / counter に付ける
   - 枝をまたいで事実を組み合わせ、どの資料も単独では言っていない命題を作る(`cross_branch: true`)
   - 命題の状態を更新し、変わった数を数える(信念の更新数)
   - thesis を書き直す
   - 論理の中で根拠の弱い箇所を見つけ、H ノードを提案する。食い違いに C ノード、`gaps` の high に Q ノードを提案する。思索モードでは、競合する説明に D ノード、データで決まる問いに X ノードを提案する
   - 命題に層を付け、観測を機構に、機構を原理に束ねる。T ノードの理論を frameworks.json に取り込む
   - 原理に予測を登録し、登録済みの予測を新しい事実と pid つき H の判定で判定する
   - どの機構でも説明できない観測を記録する
   - 出力: `synthesis/ckpt<k>/` に `insights.json`、`frameworks.json`、`proposals.jsonl`(steer の add 形式、最大 8 件)、`notes.md`
4. 本体が照合する: 統合役が論の中核に置いた事実のうち、未照合のもの 3〜5 件を本体が WebFetch で原文と照らす。結果は `python3 scripts/grove.py mark <dir> F12 confirmed|contradicted|unverifiable` で台帳に記録する
5. 本体が採否を決める: `insights.json` と `frameworks.json` を `ledger/` に反映し、提案から 6 件以内を選んで `steer.jsonl` に足す。根の問いから外れた枝は `prune` する。統合役が動いている間に本体が frameworks.json を直したとき(ユーザーの追加の観点など)は、反映のときに統合役の出力へ同じ変更を足し直す
6. 停滞を確認する: 信念の更新数が 2 回続けて 0 なら、同じ筋を掘り続けている。W ノードを増やすか、`gaps` から別の筋の Q ノードを立てる。`anomalies` が増え続け、どの理論にも当てはまらないなら、より合う理論を探す T を足す

### 統合役への指示の雛形

````markdown
あなたは調査の統合役である。書き込みは {dir}/synthesis/ckpt{k}/ の中だけにする。サブエージェントは起動しない。Web 検索をしない。文章は日本語。
大きなファイル(facts.jsonl、input.md)は分けて読む。JSON を書いたら python3 -c "import json;json.load(open(...))" で壊れていないことを確かめる。

## 読むもの
- {dir}/brief.md(根の問い、成功の条件、初期の仮説、素朴な問い、機構の仮説)
- 現在のインサイトの木: {dir}/ledger/insights.json(最初の節目では無い。無ければ 1 節の形で新しく作り、命題は I1 から振り、thesis の version は 1 にする。ファイルが無いことを理由に止まらない)
- 現在の理論の地図: {dir}/ledger/frameworks.json(形は {skill}/references/frameworks.md 4 節)
- 前回の節目からの新しい事実、終わった問いと答え、T ノードの理論、pid つき H の判定:
  {dir}/synthesis/ckpt{k}/input.md(全部読む。分けて読んでよい)
- 木の見取り図: {dir}/synthesis/ckpt{k}/tree.txt、節目の要約: {dir}/ckpt/{k}.md
- 照合の印: {dir}/ledger/facts.jsonl の checked 欄(confirmed / contradicted / unverifiable。無ければ未照合)。grep で F id を引く

## 仕事
1. 新しい事実を既存の命題の support / counter に付ける。どの命題にも付かない重要な事実は、新しい命題にする(I id は既存の最大の続きから)。
   答えの「反対の資料・条件の違い」や「まだ分からないこと」に、探して無かった場所が書かれていれば、deadends に
   {"node", "where": "探した場所と探し方", "note": "何が無かったか"} で足す。grove.py はこれを語の近い検索役に渡す
2. 枝をまたいで事実を組み合わせ、どの資料も単独では言っていないが、事実の組から言える命題を探す。
   見つけたら cross_branch: true とし、どの事実の組からどう言えるかを 1 文で statement の後ろに書く
3. 各命題の status と closure を規則に従って更新し、history に {"ckpt": {k}, "change": "...", "by": "consolidator"} を足す。
   規則: observation と mechanism の confirmed には独立した 2 つの出典系統の支持(facts.jsonl の origin で数える)か、本体の照合(checked: confirmed)が要る。
   あなたの判断だけで confirmed にしない(照合済みの事実に支えられた observation を confirmed にするのはよい)。
   証拠の範囲が主張に届かなければ狭める。principle は狭めず scope に適用条件を書く。principle は confirmed にしない。
   命題は消さず、反証されたら refuted で残す
4. thesis を書き直し version を上げる。thesis は 1〜2 文で、機構を名指しし、数値は 2 個までにする。観測と閾値を積み増さない。
   前の版から変えたなら、何が変えたかを notes.md に書く
5. 根拠の弱い箇所を最大 5 つ挙げ、それぞれを確かめる H ノード(反証を探す問い)を proposals.jsonl に書く
6. 事実の食い違いには C ノード、gaps の high には Q ノード{思索モード: 、競合する説明には D ノード、
   手元のデータで決まる問いには X ノード}を提案する。既存の木(tree.txt)の問いと重ねない。提案は 5・6・10・11 を合わせて 8 件まで
7. notes.md に: 信念の更新数(status が変わった命題の数)、thesis の変化と理由、根拠の弱い箇所、提案の理由、
   論の中核に置いた未照合の事実 5 件(F id、claim、url)、層ごとの命題の数、予測の登録数と判定数、anomalies の数
8. 層を付ける。各命題に level を付ける。
   observation = 資料に書かれた値・事実の束。日付つきの出来事の連鎖もここに置く。
   mechanism = 「X が増えると Y が起きる」の形で、変数を名指しした因果の命題。
   principle = 複数の mechanism を一つの理論(frameworks.json の M id)で説明する命題。
   thesis の直下には mechanism か principle だけを置く。依頼の要素による分類は topic の札に書き、木の形に使わない
9. 束ねる。observation が 3 個以上、同じ mechanism で説明できるなら、mechanism を作るか既存に付ける。
   mechanism が 2 個以上、同じ理論で説明できるなら principle を作る。理論に当てるときは M id を frames に書き、
   frameworks.json のその理論の explains に I id を足す。
   input.md の T ノードの理論(frames.jsonl の行)を frameworks.json に取り込む。既存の理論と同じなら 1 つにまとめ、
   source_ids、origin_status(「原典確認済み(N12)」「サーベイで確認(N12)」)、current_standing、predictions を更新する。
   新しければ次の M id を振り、added_by を "T-node" にする
10. 予測を登録し、判定する。
   (a) 新しい principle には、まだ台帳で確かめていない予測を 1〜3 個書き、その理論の predictions に足し、命題の predicts に pid を書く。
       pid は <M id>.p<n>(その理論の続き番号)、registered_at は "ckpt{k}"、registered_by は "consolidator"、verdict は "untested"。
       予測は、観測する値か系列、向き、期間の形にする
   (b) 登録済みの予測を、input.md の新しい事実で判定し、verdict、support、counter、note を更新する。
       登録より前から台帳にあった事実だけで判定したときは、note に「後付け」と書く
   (c) input.md にある pid つき H の判定を verdict に写し、tests にノードの id を足す。台帳での判定と割れたら mixed にし、両方を note に書く
   (d) 登録した予測の statement は書き換えない。直すなら新しい pid で登録し、古い方の note に新しい pid を書く
   (e) 台帳で判定できず、検索で決まる予測は、pid を付けた H として proposals.jsonl に書く(parent はその理論の T ノード)
11. 説明できない観測を記録する。どの mechanism にも付かない重要な事実を、frameworks.json の anomalies に
    {"fid", "why", "candidates", "status": "open"} で書く。anomalies が空なら、理由を notes.md に書く。
    anomalies は次の節目の束ね直しの材料にする。同じ向きの anomaly が 3 件以上たまったら、より合う理論を探す T を 1 本まで提案してよい
12. 節目ごとの上限: 新しい principle は 3 個まで。1 個ごとに、対立する理論を frameworks.json の rivals に 1 個以上書く。
    対立する理論が frameworks.json に無ければ新しい M id で足す(origin_status は「記憶由来・未確認」、added_by は "consolidator")

## 返却
insights.json、frameworks.json(どちらも全体を書く)、proposals.jsonl(1 行 1 件:
{"op":"add","parent":"<N id か ROOT>","kind":"H|C|Q|D|X|T","question":"...","why":"...","where":"...","entry":"...",
"terms":[...],"expect":"...","prior":0.0〜1.0,"insight_ref":"I4"}。予測を確かめる H には "pid" を、T には "naive_q" と
"frameworks"(理論の名前の配列)を足す)、notes.md。最終メッセージは 5 行以内。
````

`{skill}` は `~/.claude/skills/grove-insight` である。

## 3. 最終組み立ての工程

grove.py が終わったら(`FINISHED`)、次の順に進める。安いモデルが事実を束ね、Fable が論を設計し、Opus が別の目で攻め、検証を回してから Fable が直す。事実を並べ直す工程は 1 回に抑え、「なぜそう言えるのか」「なぜ他の説明ではないのか」「何を前提にしているのか」を出力の欄として持たせる。

```
3a 証拠の束(Terra、枝ごとに並列)       → synthesis/briefs/<枝>.md、synthesis/briefs/index.md
   + 最後の統合(Terra、1 体)            → ledger/insights.json、ledger/frameworks.json の最終版
3b 論の設計(Fable、1 体)               → synthesis/reframe.md(問いの連鎖、論証ステップ、前提の台帳)、synthesis/tests.jsonl
3c 検証(並列)
     前提と対立説明の検証 H、実験 X(grove.py)→ ledger/verdicts.jsonl、nodes/N*/experiment.md
     批判的監査(Opus)                  → synthesis/reframe_audit.md
     abstract_check.py                    → synthesis/abstract_check.md
3d 改訂と骨格(Fable、3b と同じ文脈)     → synthesis/reframe.md(改訂)、synthesis/spine.md
3e 本体の確認と骨格の照合(cite_check.py → V ノード → 骨格の修正)
→ writing.md の工程へ
```

### 3.0 組み立て工程の必須要件

調査の報告書が陥りやすい 3 つの欠点を、組み立ての工程で設ける出力欄で防ぐ。欄が空なら abstract_check.py がエラーで止める。

| 欠点 | 欄 | どこで作り、どこで確かめるか |
|---|---|---|
| 結果が並ぶだけで、一本の筋が無い | **問いの連鎖**: 根の問いを「なぜ」の問いの列に言い換え、各論証ステップがその 1 つに答え、答えが次の問いを生む。**中心の機構**を 1 つ決め、2 つ以上の論証ステップで使い回す | 3b で Fable が作る。3c で Opus が連鎖の切れ目を探す |
| なぜそれを選んだかが無い | 論証ステップごとの **採らなかった説明**: 同じ観測を説明できた対立の説明を最強の形で書き、退けた理由を予測の当たり外れか台帳の事実で書く | 3b で作る。3c で H ノードが対立の説明の側の証拠を探し、Opus が採らなかった説明の方が強くないかを見る |
| 暗黙の前提を検討していない | **前提の台帳**: 論が依存する前提(通説、モデルの仮定、過去の平均への回帰、データの代表性)を A id で列にし、この対象で成り立つかの証拠と、崩れたら何が変わるかを書く | 3b で作る。崩れると結論が変わる前提は、3c で H(文献)か X(実験)で確かめる |

前提の台帳に入りやすい前提の型: 「過去の分布や平均が今後も成り立つ」「過去の似た事例が今回の基準になる」「この指標は測りたい量を代表している」「当事者は過去と同じ規則で動く」「関係は線形で、時間がたっても変わらない」。通説として広く受け入れられている前提ほど、書かれずに論に入る。台帳は書かれていない前提を書き出すためにある。

### 3a. 証拠の束の作成と最終統合

事実を束ねる仕事は判断より作業量の比重が大きいため、Codex の Terra(effort high)に任せる。Fable は束ねられた証拠を読んで論を組み、Opus はその論を攻める。

1. 枝ごとの証拠の束: 根の直下の枝(第 1 層の Q と T)ごとに Terra を 1 体ずつ並列に起動する(`scripts/codex_role.py`、下の雛形 A)。同時起動は 6 体までとする。枝の事実が 150 件を超えるときは、深さ 3 の部分木で分ける
2. 最後の統合: 束が全部返ったら、Terra を 1 体起動し、2 節の統合役の雛形(`ckpt{k}` を `final` に読み替え)で insights.json と frameworks.json の最終版を作らせる。入力は `digest.py <dir> final --all` の input.md ではなく束(`synthesis/briefs/*.md`)と現在の台帳にする
3. 本体が `ledger/` に反映し、`python3 scripts/facts_index.py "$DIR"` で事実の一覧を作る

```bash
cd ~/.claude/skills/grove-insight
python3 scripts/grove.py tree "$DIR" --depth 1          # 根の直下の枝の id を拾う
for B in N1 N2 N3; do                                   # 枝ごとにプロンプトを書いてから
  python3 scripts/codex_role.py "$DIR" brief_$B "$DIR/synthesis/briefs/prompt_$B.md" \
    --model terra --effort high --timeout-min 40 > "$DIR/roles/brief_$B.out" 2>&1 &
done; wait
```

`codex_role.py` は stdin を閉じ、120 秒たっても出力が無ければ停止扱いにする。記録は `roles/<name>/`(prompt.md、events.jsonl、final.txt、trajectory.md)に残る。本体は Bash の `run_in_background` で起動し、完了通知を待つ。

#### 雛形 A: 証拠の束の作成指示

````markdown
あなたは調査の証拠をまとめる役である。判断より、漏れなく正確に束ねることが仕事である。
書き込みは {dir}/synthesis/briefs/{branch}.md の 1 ファイルだけにする。Web 検索をしない。文章は日本語。

## 読むもの
- {dir}/brief.md(根の問い、素朴な問い、機構の仮説)
- 枝 {branch} の部分木: `python3 {skill}/scripts/grove.py tree {dir} --depth 6` の出力のうち {branch} 以下
- 各ノードの答え: {dir}/nodes/<id>/answer.md({branch} 以下の全ノード)
- 事実: {dir}/ledger/facts.jsonl のうち node が {branch} 以下のもの(grep で引く。F id、claim、quote、url、published、checked)
- 枠組み: {dir}/ledger/frameworks.json、{dir}/ledger/frames.jsonl
- 実験: {dir}/nodes/<id>/experiment.md があれば全部

## 書く形(見出しを変えない)
# 証拠の束: {branch} {枝の問い}
## 1. この枝が答えた問いと答え(5 行以内)
## 2. 観測の束
観測を、同じことを言う事実ごとに束ねる。1 束 = 1 行の要約 + F id の列 + 数値(F id つき、claim の値をそのまま) + 一次/二次 + 照合の印。
## 3. 候補の機構
束から言える「X が増えると Y が起きる」の形の命題。支える束、反する束、成り立つ条件。判断が要るものは「候補」と書く
## 4. 食い違いと反対の証拠
同じ量に違う値、同じ事実に違う解釈。両側の F id
## 5. 暗黙に置かれている前提
この枝の答えが、書かずに置いている前提(通説、平均への回帰、過去の事例との比較の妥当性、データの代表性、モデルの仮定)。
前提ごとに、支える事実、疑わせる事実(F id)、崩れたら何が変わるか
## 6. 理論との接点
frameworks.json のどの理論(M id)の予測に、どの束が当たるか外れるか
## 7. 実験の結果(あれば)
何を計算し、何が出たか。前提と限界
## 8. 未解決と行き止まり

規則: 数値は facts.jsonl の claim にある値だけを F id つきで書く。新しい数値を作らない。記憶から事実を足さない。
最終メッセージは 3 行以内(束の数、機構の候補の数、前提の数)。
````

### 3b. 論の設計

この工程がスキルの根幹で、担当は Claude Fable(Agent ツール、`model: "fable"`、バックグラウンド)の 1 体、所要時間は 20〜40 分(推定)である。3d で同じ文脈に改訂を頼むので、エージェントの id を控える。

仕事は束ねられた証拠を一度抽象化して理論の水準で組み直し、根の問いに答える一本の論を設計することである。論は「なぜ」の問いの連鎖で組む。手本は、前の章が出した問いに次の章が答え、中心の機構を章をまたいで使い回す報告書の型である。たとえば「なぜ A が起きたか → なぜ A は続くか → だから何が起きるか」と問いを連鎖させ、一つの機構を 3 つの章で使う。

#### 論の設計役への指示の雛形

````markdown
あなたは調査の論の設計役である。集めた事実の要約を作るのではない。事実の背後にある機構を名指しし、
「なぜそうなるのか」を問いの連鎖で答え、他の説明を退けた理由と、論が依存する前提を明示した、一本の論を設計する。

書き込みは {dir}/synthesis/reframe.md と {dir}/synthesis/tests.jsonl に加え、{dir}/ledger/frameworks.json の
predictions の verdict・support・counter・note と、frameworks の explains だけにする(書き換える前に frameworks.json.bak_pre_reframe に写す)。
facts.jsonl と insights.json は書き換えない。サブエージェントは起動しない。Web 検索をしない。文章は日本語。
計算が要るときは python3 を使ってよい。計算の式と入力の F id を書く。

## 読むもの(この順で)
- {dir}/docs/instructions.md(依頼の原文と、途中の追加の指示)
- {dir}/brief.md(根の問い、素朴な問い、機構の仮説、初期の仮説)
- {dir}/synthesis/briefs/index.md と {dir}/synthesis/briefs/*.md(枝ごとの証拠の束。まずここを全部読む)
- {dir}/ledger/insights.json(インサイトの木)、{dir}/ledger/frameworks.json(理論、予測と判定、anomalies)
- {dir}/synthesis/facts_index.tsv(事実の一覧。列: fid, checked, source_type, domain, origin, published, claim。origin は最初に出した一次資料の URL を正規化したもので、独立した出典系統はこの値の種類で数える(「不明」は合わせて 1 つの出典系統)。grep で引く。全部を読まない)
- 必要なら {dir}/ledger/facts.jsonl(quote と url)、{dir}/nodes/<id>/answer.md、{dir}/nodes/<id>/experiment.md
{思索モードなら: {dir}/ledger/conjectures.json と、elo.py table の順位表}

## T ノードの一覧
{id、naive_q、frameworks を 1 行ずつ}

## 進め方
1. 根の問いを、読者が最初に聞く「なぜ」と「だから何が起きるか」の問いの列(3〜7 問)に言い換える。
   問いの順は依存順にする。前の問いの答えが、次の問いを生むか、次の問いの前提になる
2. 中心の機構を 1 つ決める。2 つ以上の論証ステップで、別々の観測をこの機構で説明する。候補が複数あれば、
   束の事実を最も多く、最も少ない前提で説明するものを選び、選ばなかった候補と理由を 3 節の冒頭に書く
3. 各論証ステップについて、同じ観測を説明できる対立の説明を、最強の形で立てる。予測が分かれる観測を探し、台帳で判定する
4. 論が依存する前提を全部書き出す。とくに、書かなくても通ってしまう前提(通説、平均への回帰、過去の事例が基準になること、
   均衡への収束、データの代表性、モデルの標準的な仮定)を探す。束の 5 節を出発点にする
5. 論証ステップで使う数値を突き合わせる。素朴な問いの「保存則と恒等式」の型(部分の和が全体になる、比率の分子と分母、
   流入と流出と残高の変化)で、論証ステップどうし、論証ステップと thesis の値が矛盾しないか、桁が合うかを python3 で確かめる。
   合わなければ、値の定義、時点、範囲の違いを探す。解けなければ、その論証ステップの反対の観測に書く
6. 崩れると結論が変わる前提と、決着の付いていない対立の説明を、検証の問い(tests.jsonl)にする

## 規則
- 数値は facts_index の F id の claim から取り、F id を付ける。計算した値は式と入力の F id を書き、「本調査の試算」とする。
  理論の典型値(乗数、弾力性など)を台帳の値のように書かない
- 理論の説明には【著者 年】を付け、F id と混ぜない。理論は frameworks.json にあるものを優先する。無い理論を使うなら、
  2 節の表の下に新しい id(既存の最大の続き)で足し、原典【著者 年】と「記憶由来・未確認」を書く
- 各論証ステップは「なぜの問い → 抽象の命題 → 予測される観測 → 台帳での確認と反証 → 採らなかった説明 → 依存する前提 → 具体へ戻る」の順に書く。
  予測を先に書き、その後で台帳を引く。予測を台帳の事実に合わせて書き換えない
- 予測は、その理論を当てた事実以外の観測を言うものにする。当てた事実をなぞるだけの予測は予測ではない
- 台帳での確認は、予測ごとに支える事実の独立した出典系統の数を書く(facts_index の origin 列の値の種類で数える)。
  出典系統が 1 つだけなら「単独の出典系統」と書く。同じ一次資料を引いた記事を何本並べても、確認は強くならない
- 「採らなかった説明」は藁人形にしない。その説明の支持者が書くならこう書く、という最強の形で書き、退けた理由を
  予測の外れか台帳の事実(F id)で書く。退けきれないなら「決着せず」と書き、tests.jsonl に決着の問いを入れる
- 「依存する前提」は A id で書き、8 節の台帳に必ず行がある。前提が 1 つも無い論証ステップは無い。探して書く
- 反対の観測を必ず探す。見つからない論証ステップは、探した場所(語、F id の範囲)を書く
- 一つの理論で説明できない事実を隠さない。4 節に残す
- 理論の名前を消しても推論が変わらない論証ステップは書かない(装飾になる)
- 論証ステップは機構で立てる。依頼の要素の分け方で論証ステップを立てない。依頼の各項目への答えは 7 節の表で示す
- thesis は 1〜2 文。中心の機構を名指しし、数値は 2 個まで。観測と閾値の列挙にしない
- 抽象語(機構、構造、本質、ダイナミクス、パラダイムなど)だけの文を書かない。抽象の文には、名指しした変数か F id を同じ文に置く
- frameworks.json の verdict が contradicted の予測を、supported として扱わない

## reframe.md の形(見出しを変えない)

# 再構築 — {日付 JST}

## 0. 問いの連鎖
根の問い: <依頼の言葉>
| 論証ステップ | なぜの問い | 答え(1 文) | この答えが生む次の問い |
中心の機構: <名前と 1 文の定義。どの論証ステップで使うか>
選ばなかった中心の機構の候補: <候補と、選ばなかった理由>

## 1. 素朴な問いへの答え
### Q0-1. <問い>
3〜5 文。理論の出典【著者 年】つき。台帳の数値は最小限(使うなら F id つき)

## 2. 枠組みの適用表
| 理論(M id)【原典】 | 中心の命題 | 説明する事実(F id の群) | この対象での予測(pid) | 台帳での判定 | 当てはまり |
当てはまりは deep(当てた事実以外の観測も予測し、当たっている)、partial、surface(名前を当てただけ)。
新しく足した理論は、表の下に id、名前、原典【著者 年】、記憶由来・未確認、予測(新しい pid)を書く

## 3. 一本の論
### thesis
1〜2 文

### R1. <抽象の命題>
- なぜの問い: 0 節の表のどの問いに答えるか。前の論証ステップのどの答えから生まれた問いか
- 理論: M id と【著者 年】
- 予測される観測: (i) ... (ii) ...(観測できる値・系列・向き。pid があれば付ける)
- 台帳での確認: 予測ごとに F id と判定と出典系統の数。照合済みの事実は「照合済み」と書く。登録より前からあった事実だけで確かめたものは「後付け」と書く。末尾に、5 の数値の突き合わせの結果(式と F id。合わなかったものはその理由)
- 反対の観測: F id と、それでも論証ステップが成り立つ理由か、狭めた範囲。無ければ探した場所
- 採らなかった説明: 対立の説明(最強の形)と、予測が分かれる観測、退けた理由(F id か pid の判定)。退けきれなければ「決着せず」と検証の問い
- 依存する前提: A id の列と、そのうち崩れると論証ステップが倒れるもの
- 具体へ戻る: 次に見る値と時期。依頼のどの項目の答えになるか
- 元の木との対応: どの I id を説明するか。他の論証ステップと共通の変数

### R2. ...(段は 3〜7 個。0 節の問いの数と合わせる)

### 段どうしの関係
どの論証ステップがどの論証ステップの前提か。中心の機構がどの論証ステップでどう効くか。一つの論証ステップが崩れると何が崩れるか

## 4. 説明できない観測と、その扱い
| F id | なぜどの論証ステップでも説明できないか | 候補の理論 | 扱い(残す / 範囲の外 / 次に確かめる) |

## 5. 元のインサイトの木に無い洞察
3〜5 個。
| # | 洞察 | 導出(どの論証ステップのどの予測から) | 最も近い既存の主張(I id)との違い | 崩れる条件 | 確かめる観測 |

## 6. 理論どうしの対立と、決着を付ける観測
| 対立(M id 対 M id) | どこで予測が分かれるか | 台帳の現状 | 決着を付ける観測 |

## 7. ユーザーの問いへの答え
| 依頼の項目(原文の言葉) | 答える論証ステップ | 答え(1〜2 文) |
依頼のすべての項目を行にする。どの論証ステップも答えない項目は「答える論証ステップ: なし」とし、理由を書く

## 8. 前提の台帳
| A id | 前提 | 通説・標準モデルでの扱い | この対象で成り立つかの証拠(F id、実験) | 崩れたら何が変わるか(どの論証ステップ、結論のどこ) | 判定 | 検証 |
判定は 成り立つ / 条件付き / 疑わしい / 崩れている / 未検証。検証は tests.jsonl の行か、実施済みのノード id。
行は 6 個以上。うち 2 個以上は「通説として広く受け入れられているが、この対象では疑わしい」前提を探して書く

## tests.jsonl の形
崩れると結論が変わる前提、決着の付かない対立の説明、台帳で判定できない予測(未観測、二次資料だけ、期間の外)を最大 14 件。
1 行 1 件、steer の add 形式。kind は H(文献で確かめる)か X(手元の計算・実験で確かめる。思索モードでなくても使ってよい)。
前提の検証には "assumption": "A3"、予測の判定には "pid" を付ける。parent はその理論を受け持った T ノードか、関係する既存のノード(無ければ ROOT)。
{"op":"add","parent":"N12","kind":"H","assumption":"A3",
 "question":"答えの形が分かる 1 文","why":"どの前提(どの段)を確かめるか。崩れたら何が変わるか",
 "where":"答えが埋まっていそうな場所","entry":"入口","terms":["検索語(英日)"],
 "expect":"成り立つ / 崩れる のどちらかが決まる","prior":0.9}
X の行には "data"(使うデータと入手先)と "method"(計算の手順)を足す。

最終メッセージは 6 行以内: thesis、中心の機構、論証ステップの数、前提の数(疑わしい・崩れているの数)、tests の件数、説明できない観測の数。
````

### 3c. 検証と批判的監査

3b が終わったら、本体はまず reframe.md 2 節で足された理論と予測を `ledger/frameworks.json` に写す(`added_by: "reframe"`、`origin_status: "記憶由来・未確認"`、予測は `registered_at: "reframe"`、`registered_by: "reframe"`、`verdict: "untested"`)。そのうえで次の 3 つを並列に始める。

#### (1) 前提と対立説明の検証と実験

tests.jsonl の行を steer で足し、run を再開する。探索は終わっているので、次の順で進める。

1. `{"op":"budget","runs":<今の消化数 + 行数>}` を steer.jsonl に書く。経過が `wall_minutes` に達して終わっていたら `{"op":"wall","minutes":<今の経過 + 30>}` も書く
2. tests.jsonl の行を steer.jsonl に追記する。`assumption` の欄は grove.py が無視するので、検索役への指示は `why` に前提の文を入れて伝える
3. `grove.py run` を SKILL.md 2 節と同じ形で起動し、FINISHED までバックグラウンドのコマンドで待つ

kind X は `config.json` の `experiment_model`(既定は空で、空なら検索役と同じモデル)で動く。計算が重い(数理モデルを解く、シミュレーションを回す)なら、`experiment_model` を `sol`、`experiment_effort` を `high` にする。

予測を確かめる H(`pid` つき)への追記は explorer.md 4 節にある。grove.py はその判定をノードの `verdict` に入れ、`ledger/verdicts.jsonl` に追記する。終わったら、本体が判定を frameworks.json に写す。台帳での判定と異なるものは `mixed` にし、両方を `note` に残す。

```bash
python3 - "$DIR" <<'EOF'
import json, sys
d = sys.argv[1]; p = f"{d}/ledger/frameworks.json"
fw = json.load(open(p, encoding="utf-8"))
preds = {q["pid"]: q for m in fw["frameworks"] for q in m.get("predictions", [])}
for line in open(f"{d}/ledger/verdicts.jsonl", encoding="utf-8"):
    v = json.loads(line); q = preds.get(v["pid"])
    if q is None: print("frameworks.json に無い pid:", v["pid"]); continue
    tests = q.setdefault("tests", [])
    if v["node"] in tests: continue
    tests.append(v["node"])
    if q.get("verdict", "untested") in ("untested", v["verdict"]):
        q["verdict"] = v["verdict"]
    else:
        q["note"] = (q.get("note", "") + f" / {v['node']} は {v['verdict']}、それまでの判定は {q['verdict']}").strip(" /")
        q["verdict"] = "mixed"
json.dump(fw, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
EOF
```

前提の検証(`assumption` つき)は、本体が答えを読み、`synthesis/assumption_results.md` に「A id / ノード / 成り立つ・崩れる・決まらない / 根拠の F id / 1 行」で書く。

#### (2) 批判的監査

作者(Fable)とは別のモデル、別の文脈で、論を反証する立場で監査する。出力先は `synthesis/reframe_audit.md` で、所要時間は検証と並列で 10〜15 分(推定)である。

````markdown
あなたは論の監査役である。別の役(論の設計役)が書いた reframe.md を、反証する立場で読む。
見るのは 3 点である: 一本の筋が通っているか、他の説明を退けた理由が本当に立っているか、書かれていない前提に依存していないか。
書き込みは {dir}/synthesis/reframe_audit.md の 1 ファイルだけにする。reframe.md は書き換えない。
サブエージェントは起動しない。Web 検索をしない。文章は日本語。

## 読むもの
- {dir}/synthesis/reframe.md
- {dir}/ledger/frameworks.json(予測と判定)
- {dir}/synthesis/briefs/*.md(証拠の束)
- {dir}/synthesis/facts_index.tsv(grep で引く)。必要なら {dir}/ledger/facts.jsonl(quote と url)
- {dir}/brief.md、{dir}/docs/instructions.md

## 判定すること
1. 問いの連鎖: 0 節の各論証ステップの答えが、本当に次の問いを生んでいるか。並べ替えても論が変わらない論証ステップ(連鎖していない論証ステップ)はどれか。
   中心の機構が 2 つ以上の論証ステップで効いているか、名前だけ出ているか
2. 採らなかった説明: 論証ステップごとに、退けた説明は最強の形か。退けた理由は F id か予測の判定で立っているか。
   設計役が挙げていない、より強い対立の説明はあるか(理論の名前と、それが予測する観測)
3. 前提: 8 節の台帳に無いが、論証ステップの推論が依存している前提を探す。とくに通説・標準モデルの仮定(平均への回帰、合理的期待、
   均衡への収束、過去の事例の代表性、線形性、定常性)。見つけたら、崩れたら何が変わるかを書く
4. 当てはまりの深さ: 理論が、当てた事実以外の観測を予測しているか。deep / partial / surface。理論の名前を消して推論が変わらないなら装飾
5. 歪み: 「台帳での確認」に挙げた F id の claim を facts_index で読み、本当にその予測を支えるかを確かめる。
   論証ステップの語で facts_index を検索し、拾われていない反対の事実を 3 件まで挙げる。「後付け」の判定が事前の予測の当たりのように書かれていないか
6. 結論の頑健さ: 前提の台帳のうち、1 つ崩れると thesis が変わるものはどれか。それは検証にかかっているか(tests.jsonl)
7. 数値の整合と出典系統: 論証ステップどうし、論証ステップと thesis の数値が、恒等式(部分の和、比率の分子と分母、流入と流出と残高)で矛盾しないか。
   python3 で検算し、桁が合わない箇所と、同じ量に定義や時点の違う値を使った箇所を挙げる。
   予測の支持が単独の出典系統(facts_index の origin が 1 種類)に乗っている論証ステップを挙げる

## reframe_audit.md の形
## 問いの連鎖の判定
| 論証ステップ | 前の論証ステップから問いが生まれているか | 中心の機構が効いているか | 直し方 |
## 段ごとの判定
| 論証ステップ | 当てはまりの深さ | 採らなかった説明は立っているか(より強い対立の説明) | 台帳に無い前提 | 歪み(無視した反対の F id) | 直し方 |
## 足すべき前提
| 前提 | どの論証ステップが依存しているか | 崩れたら何が変わるか | 確かめ方 |
## 理論ごとの判定
| 理論 | 予測の数 | supported / contradicted / mixed / untested | 装飾か |
## 数値の整合と系統
| 論証ステップ | 検算した式と F id | 合うか(合わなければ理由の候補) | 単独の出典系統に乗っている予測 |
## 全体
thesis は一本か。中心の機構はいくつの論証ステップで効いているか。依頼の項目の覆い。最も重い指摘 3 件

最終メッセージは 5 行以内: 連鎖していない論証ステップの数、退けた理由が立っていない論証ステップの数、足すべき前提の数、最も重い指摘 2 件。
````

#### (3) 機械検査

出典系統の数と数値の突き合わせは、この検査の対象外である。監査(2)の 7 と 3e の本体の確認で確かめる。

```bash
python3 scripts/abstract_check.py "$DIR"     # 結果は synthesis/abstract_check.md。エラーがあれば終了コード 1
```

検査する項目は次のとおり。

- (型) 0〜8 節の見出しがあり、R の各論証ステップに 9 行(なぜの問い、理論、予測される観測、台帳での確認、反対の観測、採らなかった説明、依存する前提、具体へ戻る、元の木との対応)がそろっている
- (a) R の各論証ステップに、F id が 1 個以上と M id が 1 個以上ある
- (b) reframe.md の数値が、すべて参照先の F の claim に含まれる
- (c) 理論の引用が、すべて【著者 年】の形で frameworks.json にある
- (d) 予測ごとに、verdict と F id(または「台帳に無い」)がある
- (e) 抽象語を含み、F id も観測の名指しも無い文の割合が 10% を超えたら警告
- (f) 前提: 論証ステップの「依存する前提」の A id がすべて 8 節の台帳にある。台帳が 6 行以上ある。0 節の問いの数と R の論証ステップの数が合う

### 3d. 改訂と骨格の作成

検証、監査、検査が返ったら、本体は 3b と同じ Fable に SendMessage で次を送る(文脈が切れていれば、新しい Fable に reframe.md と下の指示を渡す)。修正は 1 回だけで、骨格もこの 1 体が書く。

````markdown
次を読み、reframe.md を直してから、骨格 {dir}/synthesis/spine.md を書く。
- {dir}/synthesis/reframe_audit.md(批判的監査)
- {dir}/synthesis/abstract_check.md(機械検査)
- {dir}/synthesis/assumption_results.md(前提の検証の結果)と、検証ノードの答え {dir}/nodes/<id>/answer.md、実験 {dir}/nodes/<id>/experiment.md
- frameworks.json の予測の判定(反映済み)

直し方:
- 連鎖していないと判定された論証ステップは、問いを立て直して連鎖に入れるか、論証ステップから外して 4 節か付録に回す
- 退けた理由が立っていない論証ステップは、対立の説明の側の証拠を書き足して判定し直す。決着しなければ「決着せず」と書き、結論をその分だけ弱める
- 監査が足した前提は 8 節に足し、判定を書く。崩れていると分かった前提に依存する論証ステップは、命題を狭めるか結論を直す。thesis が依存していれば thesis を直す
- 装飾と判定された理論は、当てた事実以外の予測を足して当てはめを深くするか、論証ステップから外す
- contradicted になった予測は、論証ステップの命題を狭めて scope に書くか、4 節に移す
- 実験の結果は、使った論証ステップの「台帳での確認」に「本調査の実験(ノード id)」として入れる
- 監査が挙げた数値の不整合は、値の定義、時点、範囲をそろえて直す。そろわなければ、その論証ステップの反対の観測に書き、結論をその分だけ弱める
- 単独の出典系統に乗っている予測の支持は、別の出典系統の事実を探して足すか、その論証ステップの言い切りを弱める
- 検査のエラー(数値、引用、id、型)は全部直す
直した箇所の一覧を reframe.md の末尾に「## 改訂の記録」として書く。

そのあと spine.md を下の形で書く。論拠は reframe.md の論証ステップを、台帳の事実で支えられる主張に下ろしたもので、C1〜Ck と振る。
各論拠に「段: R<j>」を書く(どの論証ステップにも属さないなら「なし(理由)」)。

## 結論(thesis)
1〜2 文。根の問いへの答え。中心の機構を名指しし、数値は 2 個まで
## 問いの連鎖
reframe.md 0 節の表(改訂後)
## 論拠
### C1. 命題
- 段: R<j>
- なぜの問い: この論拠が答える問い
- 推論: どの事実の組から、どの手順でこの命題が出るか(3〜6 文。飛躍があれば飛躍と書く)
- 根拠: F id の列(独立した出典系統 2 つ以上。1 つなら「単独の出典系統」と明記)。関係する I id
- 採らなかった説明と理由: 1〜2 文と F id
- 依存する前提: A id と判定
- 反対の証拠と扱い: F id と、それでも命題が成り立つ理由、または命題を狭めた範囲
- 範囲: 成り立つ条件
- 確度: 高 / 中 / 低
## 論拠どうしの関係
## 依頼の項目 → 論拠
| 依頼の項目(原文の言葉) | 答える論拠 |
## 結論を覆しうるもの
| 前提か対立の説明 | 何が見つかれば崩れるか | 崩れたときの結論(1 文) | 検証の状況 |
前提の台帳の「崩れたら結論が変わる」行と、決着しなかった対立の説明を全部入れる
## 開いた問い

最終メッセージは 5 行以内: thesis、論拠の数、論証ステップの帰結の論拠の数、崩れていた前提の数、決着しなかった対立の数。
````

直した後に abstract_check.py をもう一度回す。エラーが残れば本体が直す(2 回目は戻さない)。最後に本体が frameworks.json を仕上げる。修正で足された理論と予測、素朴な問いの `answer` と `used_in`、理論ごとの `fit` と `fit_reason`(監査の判定を優先する)、台帳での判定(「後付け」は note に残す)を写す。

### 3e. 本体の確認と骨格の照合

本体が `spine.md` を読み、次を確かめる。満たさなければ、本体が直す(Fable に 2 回目は戻さない)。

1. thesis が 1〜2 文で、中心の機構を名指しし、数値が 2 個以下である
2. 問いの連鎖の各問いに、答える論拠がある。論拠の 8 割以上が論証ステップの帰結である
3. 論拠ごとに「採らなかった説明と理由」と「依存する前提」が空でなく、「根拠」に出典系統の数が書かれている
4. 依頼の各項目が「依頼の項目 → 論拠」の表で覆われている
5. 「結論を覆しうるもの」の表の全行に、崩れたときの結論がある

spine.md の 1 行目に決定の記録をコメントで残す。

```markdown
<!-- 本体の確認 {日時 JST}: (1) thesis {字数} 字・数値 {n} 個 (2) 論証ステップの帰結 {k}/{n} 本 (3) 採らなかった説明と前提と出典系統 {可 / 不足の論拠} (4) 依頼の項目 {覆った数}/{全数} (5) 覆しうるもの {崩れたときの結論のある行}/{全行}。 -->
```

骨格の照合は次の手順で行う。

1. 機械的な検査: `python3 scripts/cite_check.py <dir> synthesis/spine.md` で、骨格が使う事実の URL を取得し、`quote` が本文に含まれるかを確かめる(`ok / quote_missing / dead / blocked`)。403 などの `blocked` は反証として扱わない
2. 検索役による照合: `quote_missing` と `blocked` と、論拠の主要な事実(各論拠 2 件)を、V ノードにまとめて照合させる(1 ノードに主張 5〜8 件)。`synthesis/cite_check.json` の `results` から `status` が `quote_missing` / `blocked` の F id を拾う。V ノード(`"parent": "ROOT"`、`"claims": [{"claim_id": "F12", "claim": "...", "url": "...", "where_in_doc": "..."}]`)を steer で add する。V も予算の runs に数える
3. 探索が終わった後の run の再開: (a) `{"op":"budget","runs":<今の消化数 + 足す本数>}` を steer に書く (b) 経過が `wall_minutes` に達して終わっていたら `{"op":"wall","minutes":<今の経過 + 足す分>}` も書く (c) `grove.py run <dir>` を起動する
4. 結果で骨格を直す: `unsupported` の事実に乗った論拠は、別の根拠に差し替えるか、確度を下げるか、外す。照合できなかったものは「未照合」と書いて残す(反証と混ぜない)。論証ステップの「台帳での確認」に使った事実が `unsupported` になったら、reframe.md の該当の論証ステップと frameworks.json の verdict も直す

本体が原文や公的な系列から検算・訂正した値は、`python3 scripts/grove.py add-fact <dir> '<json>'` で事実の台帳に入れる(source_type は「本体の検算」、checked は confirmed)。

## 4. 執筆工程への引き継ぎ

骨格が決まり、照合が済んだら、writing.md の工程に進む。渡すものは次の 6 つである。

| ファイル | 中身 |
|---|---|
| `synthesis/spine.md` | thesis、問いの連鎖、論拠 C1〜Ck(論証ステップ、なぜの問い、根拠の F id、採らなかった説明、前提、反対の証拠、範囲、確度)、依頼の項目の対応表 |
| `synthesis/reframe.md` | 問いの連鎖、素朴な問いへの答え、理論の適用表、一本の論 R1〜Rk、説明できない観測、新しい洞察、理論の対立、前提の台帳 |
| `synthesis/assumption_results.md` | 前提の検証の結果 |
| `ledger/frameworks.json` | 理論の原典と origin_status、予測と verdict(注の theory の出どころ) |
| `ledger/insights.json` | 層と topic の付いた命題 |
| `synthesis/facts_index.tsv` | 事実の一覧(F id、照合の印、出典の種類、公開日、ドメイン、claim) |

## 5. 費用と時間の目安

モデルの分担は次のとおりである。費用は計測していない。実費は `trajectory.py export` の `trajectories/index.tsv`(Codex 側)と、Agent ツールの使用量の表示(Claude 側)をもとに、実行ごとに付録 A に記録する。

| 工程 | 担当 | 時間(壁時計) | 入力の規模(推定) |
|---|---|---|---|
| 節目の統合(2 節) | Terra(high) | 1 回 5〜10 分(探索と並列) | 1 回 10〜30 万トークン |
| 3a 証拠の束 | Terra(high)× 枝の数 | 10〜20 分(並列) | 枝あたり 10〜30 万トークン |
| 3a 最後の統合 | Terra(high) | 10〜20 分 | 20〜40 万トークン |
| 3b 論の設計 | Fable | 20〜40 分 | 束を読むので 15〜30 万トークン |
| 3c 検証 H・X | Luna、X は experiment_model | 10〜30 分(並列) | runs の内数 |
| 3c 批判的監査 | Opus | 10〜15 分(並列) | 15〜25 万トークン |
| 3d 改訂と骨格 | Fable(同じ文脈) | 10〜20 分 | 差分の入力 |
| 4.x 執筆 | Opus(執筆役)、Sonnet、Haiku | 40〜70 分 | writing.md |

Claude の呼び出しは Fable が 2 回(地図を入れて 3 回)、Opus が監査 1 回と執筆である。

## 6. 「軽く」指定時の手順

「軽く」(runs 30 / concurrency 6)では、3a の証拠の束を省き(最後の統合だけを Terra で回す)、3b と 3d を Opus(`model: "opus"`)で回し、3c の検証は前提の検証 3 本までにする。前提の台帳と論証ステップの 9 行は省かない。
