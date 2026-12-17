---
name: research-craft
license: MIT
description: Use this skill when the user requests the following. 新しく資料を作りたい、テーマや企業を調べて理解用資料・説明用資料まで作りたい、または調査と資料化・複数成果物の進行をまとめて進めたいときの総合窓口（親スキル）。依頼内容に応じて配下スキル（ssot-craft / understanding-deck / storyline-craft / explanation-deck / pptx-craft）を自動で振り分け、必要な範囲だけを組み合わせて担当・版・合意内容・変更の影響を管理する。
---
# 依頼された範囲で成果物を組み合わせる

資料作成や調査の依頼を受けたときの **総合窓口（親スキル）**。まず依頼の種類に応じて必要な子スキルだけを振り分け、単発作業なら不要な工程や進行管理を挟まずに直接実行する。複数成果物を扱う場合は、`data.runs`に実際に使った入力と成果物の版を残し、`deliveries`で依頼者へ渡すものを指定し、各成果物と進行表を返す。個別の作業はそれぞれ単独で完結する。

## 最初の振り分け（迷ったらここから決める）

| ユーザーの依頼 | 進め方（使うスキル） |
|---|---|
| 企業やテーマを調べて、事実整理・理解用資料・説明用資料まで一気通貫で作りたい | `research-craft` が進行管理しながら、`ssot-craft` → `understanding-deck` → `storyline-craft` → `explanation-deck` のうち依頼された範囲だけを組み合わせる |
| 調査や事実台帳・ローカルWebだけ作りたい | `ssot-craft` を単独で使う |
| 調査結果や原資料から自分用の理解・抜け漏れ確認資料だけ作りたい | `understanding-deck` を単独で使う |
| 聞き手ごとの説明の筋・反論・口頭練習だけ整えたい | `storyline-craft` を単独で使う |
| 確定原稿や合意済みの主張から、報告・提案・意思決定用のPowerPointだけ作りたい | `explanation-deck` を単独で使う |
| 手元のメモから単発でPowerPointを作りたい、または既存PPTXの部分修正・図表作成・PDF変換・品質検査だけしたい | `pptx-craft` を単独で使う（不要な調査や進行表を挟まない） |

## 記入するファイル

依頼文と素材から自分で[入力例](examples/input.yaml)に沿って`input.yaml`を作る。依頼者にYAMLの手書きを求めない。誰が誰に何をしたかを自然な日本語で書く。[出力のひな形](assets/output.template.yaml)を作業先に複製し、`output.yaml`を埋める。記入後の形は[出力例](examples/output.yaml)で確認する。

[入力の型](references/input.schema.yaml)と[出力の型](references/output.schema.yaml)で`required`は必須欄、`$defs`は繰り返し使う型。`schema_version`は契約の版（新規案件は`'2.0'`、既存案件の保守は`'1.0'`も継続利用できる）。入出力の`schema_version`は必ず一致させる。日付と版は引用符で囲む。同じ文書は`id`を維持し、改訂時には`revision`を更新する。`input_id`と`input_revision`は入力から転記する。出力に独立した本文の版がある場合は出力の版と合わせる。原資料と旧版を保存する。実際の案件では入出力の`example`を`false`にする。作例の検査結果や承認を流用しない。

`access`には公開・社内・限定のいずれかを入れる。機密情報、関係する出典や派生値を許可範囲外に出さない。未取得の値を推測やゼロで埋めない。依頼を特定する必須項目すら分からない場合だけ、[入力不足の例](examples/blocked-input.yaml)のように`data`の代わりに`unresolved`に依頼文と不足欄を記す。このときは入力不足だけを返す。

## 依頼内容を入力にする

`goal`と`scope`を読み、`requested`に今回の納品対象だけを入れる。`review_order`に先行レビュー、`exclude`に対象外、`agreements`に合意済みの文言・作成条件、`extra_research`に追加調査の有無を書く。人が用意した原資料、調査結果、確定原稿も使える。不要な作業を自動で追加しない。

## 返された成果物だけを使って組み合わせる

| 種類 | スキル | どの欄に何を渡すか |
|---|---|---|
| `research` | `ssot-craft` | 調べる対象、範囲、目的、適用パック（`domain_pack`）・オーバーレイ・原資料を渡す。v2.0では最初に`mode: 設計`で`outline.md`を作成して範囲とTierを確認し、`mode: 実査`では設計成果物を`design_ref`で参照する。既存の調査結果は`prior`に、未解決の問いは`gaps`に入れる。資料がある場合のみ同じ項目のページ番号と版を`page_links`に渡す |
| `understanding` | `understanding-deck` | 調査版の`data`を同じ版のまま`evidence`へ渡す。原資料しかない場合は`materials`から始める。PDF・PPTXに加えて閲覧用Web（`understanding/index.html`）で双方向リンクを確認する |
| `story` | `storyline-craft` | 聞き手・目的、本人のメモを`author_note`、調査結果を`evidence`に入れる。理解用資料の完成を本人の賛同とみなさない |
| `explanation` | `explanation-deck` | 聞き手別の説明文の`data`を`story`に、参照した調査版を`evidence`に入れる。確定原稿から直接作るときは`materials`を渡す |
| `slides` | `pptx-craft` | メモでの新規作成、図表単体、部分修正、変換、検査の依頼に使う。専門資料の完成に一律に挟まない |

## 並行作業と修正の判断を記録する

1. `runs`に1回の作業につき一意のIDを振る。受取先を`receiver`、受け入れ条件を`acceptance`、閲覧範囲を`access`に記す。`kind`に作業の種類、`input_id`と`output_id`に文書ID、`input_revision`と`output_revision`に版を記す。`uses`には参照元の実行IDと出力の版を入れる。v2.0で設計ランから実査ランへ進む場合は、実査ランに`design_run_id`を記録して設計ランとの系譜を結ぶ。互いの途中ファイルを読まず、並行作業では渡した時点の版を保つ。
2. 設計ラン完了後は、実査着手前に `outline.md` で構成主体・Tier・分割境界・`scope_decisions` の確認ゲートを通す。確認後に実査と理解用資料を並行して進める。
3. 疑問は`gaps`にある問い、期間、目的、調査済みの範囲、必要資料を使う。追加調査で問いを分割・精緻化・統合・除外した場合は、後継問いの`evolved_from`、`tree_changes`、または`scope_decisions`に系譜を記録する（G6）。新しい根拠がなければ未確認で止める。
4. 説明の検討と資料の試作も並行できる。筋の飛躍は`issues`から`feedback`に渡す。根拠不足と体裁の問題を区別する。本人が選んでいない主張は試作限定とする。
5. 改訂時は実行IDを新しくし、同じ文書のIDは保つ。旧版を参照したままの成果物は`review: 要再確認`とする。改訂パッチを当てた版でも `reconcile.py` と各スキルの機械検査（G1〜G7）を必ず再実行し、古い参照を新しい版番号に書き換えるだけで済ませない。聞き手ごとに確認し、一つの成果物の検査結果を他へ転用しない。
6. `decisions`に要求ごとの維持、変更、保留、対象外と理由を書く。`deliveries`に今回納品する実行IDだけを置き、`next_actions`に未完了の作業と再開条件を示す。受取先、制限、原稿の合意、検査と実際に納品物を開けることを個別に確かめる。項目の不足、承認待ち、指摘の残った版を完了として配布しない。

## 版と要求の検査

案件の直下に進行表の入出力を置き、各実行の `directory` に公開用の `input.yaml` と `output.yaml` を保存する。作業開始時に入力を固定し、完了順で `runs` に記録する。同じ種類と聞き手の中では `r1`、`r2` の順で改訂する。異なる聞き手を `audiences` に列挙し、説明案と資料の各実行に `audience` を記す。依存する実行はすべて `uses` に含める。

追加調査では直前の台帳を `prior` に写し、戻った問いの系譜（原文一致・`refine_question`・`evolved_from`・`scope_decisions` のいずれか）を保持する。未解決でも回答範囲と次の確認先を残す。新版を先に確定した場合は、旧版に依存する資料を「要再確認」に戻す。掲載先だけの更新は調査の同じ実行で行い、調査を再実行した扱いにしない。

初回合意を[基準表](examples/baseline.yaml)として保存する。改訂時は入力の `baseline` と出力の `requirements` に各ファイルを指定する。[改訂表](examples/requirements.yaml)で担当・手順・成果物・受け入れ条件を照合し、維持、変更、保留、対象外、追加の理由と確認資料を記す。確認資料は改訂表からの相対パスで記す。意味の変化は人が確認する。

```sh
uv run --script scripts/check_requirements.py baseline.yaml requirements.yaml
uv run --script scripts/reconcile.py /path/to/project --changed Run1 --check-files
```

## 返す前に検査する

`files`には実際に作成した付属ファイルの形式と場所を記す。付属ファイルがなければ空配列にする。`checks`には検査内容、結果、根拠を記す。検査できなかったものは未実施とする。`remaining`には残った疑問と作業を記す。

依頼された成果物がそろい、必要な検査を通ったら`state: 完了`とする。未解決の問いを正しく記録できれば、それだけで未完成とはしない。確認待ち・入力不足・要修正のときは[未完了の例](examples/blocked.yaml)に従い、`usable`に使える範囲、`resume_when`に再開条件を記す。確定できる中身がなければ`data`を省略できる。

このスキルのディレクトリで、作業先のファイルを指定して検査する。

```sh
uv run --script scripts/validate.py /path/to/input.yaml /path/to/output.yaml
```

生成後は同じコマンドに `--check-files` を付けて付属ファイルを確認する。原文の意味、閲覧権限、本人の承認は個別に確かめる。成果物と検査結果を呼び出し元に返す。送付の許可は別に扱う。
