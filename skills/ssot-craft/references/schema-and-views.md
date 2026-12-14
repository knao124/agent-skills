# SSOT スキーマ仕様 ＆ 機械整合チェック（`render_views.py`）

ここでは台帳から理解用のメモを作る方法と、説明の練習に必要な追加項目を扱う。仮の説明一文から始める場合や調査の問いと結ぶ場合は、[三つの入口と更新方法](iteration.md)を参照する。詳細な口頭試問用の項目は後から補える。

---

## 新規台帳の仕様（meta.schema_version が整数の2）

実行例は同梱の [facts.yaml](../assets/templates/facts.yaml) と [thesis.yaml](../assets/templates/thesis.yaml) を参照する。教材用の値は流用しない。

- `id` は一意で、並べ替えても振り直さない。既存のスライドを示す `slide_id` は任意。指定する場合は一意にする。`legacy_id` は移行元。説明用の `fact_refs` は現行IDだけを参照する。
- `as_of` は情報を評価した基準日で、`updated_at` は編集日。対象期間は見出しか本文にも書く。`locator` は原本のページ、節、表、発言位置など。`fact` と `unverified_claim` には `source_url` を残す。取得できないときは `source_check` に不足内容を明記する。対象資料と該当箇所を特定できない主張は未検証にする。
- `assumption` は仮定を置いた理由を、`judgment` は判断主体と条件を明記する。根拠の参照は `input_refs` に列挙する。
- `calculation` は `formula`、`input_refs`、`number`、`unit` を持つ。例は `{F-A}+{F-B}`。入力にも数値と単位を付ける。四則演算、括弧、累乗 ** のみを使い、単位換算も式に書く。各段階でPythonのroundを使い、`precision` は小数桁数（既定2、0〜12）。表示用の文章と単位の妥当性は人が確認する。丸め前の値が必要な場合は途中の桁を保持する。
- `open_question` は `verification` に確認資料と手順を、`decision_impact` に回答で変わる判断を記す。
- `restricted: true` は理解用の末尾にのみ表示する。通常レコードや説明用の参照から隔離し、外部配布前に自由記述も確認する。
- S1-14 は欠落、参照切れ、循環、再計算の不一致、制限情報への不正な参照で生成を止める。事実の正しさや原文との網羅性は別に照合する。

## 1. 旧形式の `ssot/facts.yaml`（schema_version なし）

一次資料・検証済み事実・外部申告・自社試算・未確認論点を一元管理する。

```yaml
meta:
  project_name: "プロジェクト／案件名"
  as_of: "YYYY-MM-DD"
  primary_sources: "主要な元資料の要約（例：月次実績、提案書、公式統計など）"
  epistemic_legend:
    fact: "検証済み事実（一次資料・決算書・契約原本・公式統計・実測等で確認済）"
    unverified_claim: "外部申告・未検証（先方資料・相手説明・二次情報など原本未突合）"
    estimate: "自社推論・試算（構造診断・仮説・シミュレーション・見込み）"
    open_question: "要確認・未確定（現時点で裏付け不在・DDや追加調査で確認が必要）"

domains:
  - id: overview        # 英数字・アンダースコアの小文字ID（例: overview, financials, ops, risk）
    title: "1. 全体像・背景"
    summary: "この領域の 1〜2 文要約"

facts:
  - id: F-OV-01         # 一意の Fact ID（例: F-<DOMAIN>-01）
    domain: overview    # domains[].id のいずれか
    epistemic: fact     # fact | unverified_claim | estimate | open_question
    label: "短い見出し（10〜30文字目安）"
    value: "結論となる数値・要点（1行で読める粒度）"
    detail: "背景・算式・内訳・前提条件（View①で網羅確認するための詳細）"
    source: "一次出典（資料名・シート名・ページ・統計名など）"
    updated_at: "YYYY-MM-DD"
    # 以下は任意（pptx-craft と連携する場合のみ使用・非PPTX用途では省略可）
    slide_id: "A-01"          # 理解用PPTXのAtomicスライドID（任意）
    chart_pattern: "発散棒"   # pptx-craft references/chart-patterns.md の推奨図表形式
```

- `value`と`core_message`では、最初の一文で市場の伸び縮みや案件判断への影響を伝える。通数が増えて単価が下がる場合は、金額で見た市場の増減を先に示す。根拠が足りなければ、何を判断できないかを書く。
- 「上場同業」「〜倍で評価されている」といった略語や直訳を避け、「国内で上場する競合2社の企業価値は年間EBITDAの7〜9倍」と書く。株価の基準日、算出条件、比較から外した理由は`detail`か補足に移し、主文には判断に必要な意味を残す。

登場主体が複数いる案件では、`value`と`detail`をそれぞれ単独で読んでも「誰が・誰に・何を」が分かるように書く。「2月に追加借入」と省略せず、「A社は2月にB銀行から17億円を追加で借りた」と書く。当事者が不明なら推測で補わず、未確認の点を`open_question`に残す。

### 情報区分（`epistemic`）の使い分け

| `epistemic` | バッジ | 定義 | View②引用時の扱い |
|---|---|---|---|
| `fact` | `【事実】` | 一次資料・原本・実測・公式統計で確認済み | 根拠としてそのまま引用可 |
| `unverified_claim` | `【未検証申告】` | 先方提示資料・口頭説明など原本未突合 | **WARN（`S1-06`）**：説明時は「未検証・確認要」と明示必須 |
| `estimate` | `【推論・試算】` | 構造診断・仮説・改善ブリッジ・将来見込み | 前提・算式を `detail` に明記し、事実と混同しない |
| `open_question` | `【要確認・未確定】` | 現時点で裏付けが欠落している論点・DD確認事項 | **WARN（`S1-07`）**：確認計画・撤退/判断ゲートとセットで扱う |

> **互換性メモ**：既存プロトタイプ等で `seller_claim` や独自区分を `meta.epistemic_legend` に定義した場合も `render_views.py` は読み込める（`seller_claim` 等、`claim` / `unverified` を含む区分は自動的に `S1-06` 警告対象とする）。新規作成時は上記 4 つの標準キーを使う。

---

## 2. `ssot/thesis.yaml`（Thesis 層の正本）

想定聞き手・求める意思決定・ストーリーの骨格（ビート）を管理する。

```yaml
meta:
  deck_title: "他人に説明するためのコアストーリータイトル"
  audience: "想定する聞き手（例：経営会議、投資委員会、顧客役員）"
  decision_asked: "今回の説明で相手に決めてほしいこと（1文）"
  updated_at: "YYYY-MM-DD"
  note: "draft_by_ai は AI 仮置き。口頭試問と第一原理監査を経て owned_by_human へ昇格させる。"

beats:
  - id: B-01
    order: 1
    title: "ビートの見出し（聞き手に残したい論点）"
    status: draft_by_ai   # draft_by_ai | calibrating | owned_by_human
    audience_question: "この順番で聞き手の頭に浮かぶ素朴な疑問"
    core_message: "言い切るコアメッセージ（1〜2文、書き言葉）"
    speaker_cue: "30秒で暗記して口頭で語るためのフック（話し言葉・丸め数字）"
    fact_refs:
      - F-OV-01
    what_we_cut: "View②であえて捨てた情報・後回しにした細部（引き算の明示）"
    anticipated_pushback: "想定ツッコミ → 返し方（根拠 Fact ID つき）"
    # 以下は任意（pptx-craft で既存の資料を引用するときのみ使用・非PPTX用途では省略可）
    slide_refs:               # 過去のスライドの引用元ID
      - S-01
      - A-01
    chart_pattern: "ウォーターフォール"  # このBeatをスライド化する際の推奨図表形式
```

複数の主体が登場する案件では、`core_message`と`speaker_cue`の各文で「誰が・誰に・何を」を明記する。「63%を取得する」とだけ書くと、買い手も取得対象も伝わらない。「当社はB社からA社株式の63%を取得する」のように書く。

### 成熟状態（`status`）の遷移ルール

| `status` | バッジ | 意味 | 遷移条件 |
|---|---|---|---|
| `draft_by_ai` | 🤖 AI仮置き（未腹落ち・要口頭試問） | 初回生成時の暫定案 | 初稿 |
| `calibrating` | 🟡 自分の言葉で突合中（数字・論理を確認待ち） | ユーザー回答を取り込み、SSOT とズレ補正・監査中 | 口頭回答を反映した直後 |
| `owned_by_human` | ✅ 自分の言葉で確定済 | ユーザーが腹落ちし、資料を閉じて自分の言葉で語れる状態 | ユーザーが明示的に腹落ちを確認したときのみ昇格 |

---

## 3. 自動生成される 3 つの View

`python3 scripts/render_views.py --project <project-dir>` で以下を生成する（`--views study,pitch` のように選択も可）：

1. **`views/01_study_guide.md`（View①：理解用）**
   - `facts.yaml` の全 Fact を `domains` ごとに網羅展開し、情報区分別の件数と `open_question` 一覧を先頭に表示する。
   - 「自分が全体像を理解・復習するための倉庫」であり、このまま他人に説明しない。
2. **`views/02_pitch_outline.md`（View②：説明用）**
   - `thesis.yaml` のビート順に、30 秒エレベーターピッチ一覧表・各ビートの詳細・自動引用された裏付け Fact（任意の `slide_id` / `chart_pattern` / `slide_refs` があれば併記）・自分の言葉化進捗（`X / N ビート確定済`）・SSOT 整合チェック結果を出力する。
   - そのまま説明用カンペになり、かつ `pptx-craft` の構成案（ID 引用・再構成・引き算）への入力になる。
3. **`views/03_qa_drill.md`（View③：口頭試問・暗記ドリル）**
   - 前半に「問題編（聞き手の疑問＋想定ツッコミのみ、答えなし）」、後半に「解答・暗記フック編（30 秒フック＋コアメッセージ＋返し＋根拠 Fact）」を分離配置し、資料を閉じたセルフリハーサルに使える。

---

## 4. 層 1 機械検査ルール（`render_views.py`）

`render_views.py` はレンダリング時および `check` サブコマンド実行時に、以下の機械検査を自動実行する。

| コード | 重大度 | 検査内容 | 対処 |
|---|---|---|---|
| `S1-01` | **FAIL** | Fact ID・Domain ID・Beat ID・（任意指定時の）Slide ID の重複 | 一意の ID に修正する（Atomic スライドは 1 Fact = 1 Slide） |
| `S1-02` | **FAIL** | Fact が未定義の `domain` または `epistemic` を参照 | `domains` / `epistemic` 定義と整合させる |
| `S1-03` | **FAIL** | Beat の `fact_refs` が存在しない Fact ID を参照 | `facts.yaml` に追加するか参照 ID を修正する |
| `S1-04` | **FAIL** | 必須フィールド欠落（`meta`, `facts`, `beats`, `label`, `value`, `source`, `core_message`, `speaker_cue` 等） | スキーマに従い必須キーを補完する |
| `S1-05` | **FAIL** | Beat の `status` が規定の 3 値以外 | `draft_by_ai` / `calibrating` / `owned_by_human` のいずれかに修正 |
| `S1-06` | **WARN** | View②の Beat が `unverified_claim`（未検証申告）を引用 | 説明時に「未検証・確認要」と明示する旨を `core_message` / `anticipated_pushback` に織り込む |
| `S1-07` | **WARN** | View②の Beat が `open_question`（要確認・未確定）を引用 | 確認計画・判断ゲートとセットで扱う |
| `S1-08` | **WARN** | `owned_by_human` なのに `speaker_cue` / `what_we_cut` / `anticipated_pushback` が空、または `TBD`/`TODO`/`仮置き`/`要確認` 等の残骸語が `core_message`/`speaker_cue` に残存 | 確定前に自分の言葉へ置き換えるか `calibrating` へ戻す |
| `S1-09` | **WARN** | Beat に `fact_refs` が 1 件も紐付いていない（根拠なき主張） | 根拠 Fact を `facts.yaml` に登録し紐付ける |
| `S1-10` | **WARN** | `epistemic: fact` なのに `source` が空、または `TBD`/`不明`/`未記載` 等のプレースホルダ | 一次出典を明記するか `unverified_claim` / `open_question` へ格下げする |
| `S1-11` | **INFO** | View②で意図的に引用しなかった（引き算した）Fact の一覧 | 漏れではなく意図的な引き算であることを確認する |
| `S1-12` | **INFO** | 自分の言葉化進捗（`owned_by_human` 比率と残りの未確定 Beat 一覧） | 未確定ビートの口頭試問へ進む |
| `S1-13` | WARN | `facts.yaml`の`value`または`thesis.yaml`の`core_message`で、取得・借入・請求・判断などの動作に先立つ主体語を検出できない | 表示されたIDと文を原資料に照らし、動作主・相手・対象を明記する |

社名や役割名と助詞を手掛かりに文ごとに調べる。たとえば「銀行から」は借入先を示すため、借り手の明記には当たらない。固有名詞を認識できない場合や、相手の欠落を見逃す場合がある。`detail`と`speaker_cue`を含め、当事者の関係は人が確認する。

`S1-15` は説明に残る検証事項を警告する。`--views study` では台帳だけで生成できる。`pitch`、`drill` では撤回した説明を省く。関連の問いとその根拠を表示し、未検証の申告や仮定に依存する算出値は `S1-06` で知らせる。`--strict` は警告も失敗にする。口頭での納得や配布可否の自動判定は行わない。

### コマンド一覧

```bash
# 1. 新規プロジェクトのひな形を作成
python3 scripts/render_views.py init <project-dir> --title "〇〇検討プロジェクト"

# 2. 3つのViewを再生成＋整合チェック表示
python3 scripts/render_views.py --project <project-dir>

# 3. 整合チェックのみ実行（FAILがあれば非0終了、--strictでWARNも非0終了）
python3 scripts/render_views.py check --project <project-dir>
python3 scripts/render_views.py check --project <project-dir> --strict

# 4. スクリプト自体の回帰テスト
python3 scripts/render_views.py --selftest
```

## 要約で意味が変わらないか確かめる

原資料、事実の本文、説明用の見出しを順に照合する。対象、期間、集計範囲、確度、基準日を変えない。部門全体の増益を一製品の増益とするには製品別の根拠が要る。調査の委嘱範囲、未公表の結論、別途調べる事項を区別する。旧称と現名称がある場合は変更時点と制度上の違いを確かめ、表記だけで同一視したり二重計上したりしない。
