---
name: explanation-deck
license: MIT
description: Use this skill when the user requests the following. 他の人に説明するためのPowerPointを構成し、作成・改訂する。報告、提案、意思決定を求める場面で使う。確定原稿から直接開始できる。
---
# 聞き手に伝える主張を、確定した文言と根拠に沿って資料化する

先に`data.pages`を埋めて構成を示す。聞き手別のPowerPoint、PDF、ページごとの主張と出典、修正点を返す。

## 記入するファイル

依頼文と素材から自分で[入力例](examples/input.yaml)に沿って`input.yaml`を作る。依頼者にYAMLの手書きを求めない。誰が誰に何をしたかを自然な日本語で書く。[出力のひな形](assets/output.template.yaml)を作業先に複製し、`output.yaml`を埋める。記入後の形は[出力例](examples/output.yaml)で確認する。

[入力の型](references/input.schema.yaml)と[出力の型](references/output.schema.yaml)で`required`は必須欄、`$defs`は繰り返し使う型。`schema_version`は契約の版で、新規案件は`'2.0'`を使う（旧版の`'1.0'`も互換）。日付と版は引用符で囲む。同じ文書は`id`を維持し、改訂時には`revision`を更新する。`input_id`と`input_revision`は入力から転記する。出力に独立した本文の版がある場合は出力の版と合わせる。原資料と旧版を保存する。実際の案件では入出力の`example`を`false`にする。作例の検査結果や承認を流用しない。

`access`には公開・社内・限定のいずれかを入れる。機密情報、関係する出典や派生値を許可範囲外に出さない。未取得の値を推測やゼロで埋めない。依頼を特定する必須項目すら分からない場合だけ、[入力不足の例](examples/blocked-input.yaml)のように`data`の代わりに`unresolved`に依頼文と不足欄を記す。このときは入力不足だけを返す。

## 説明の範囲を定める

入力に`audience`、`purpose`、`stage`を記す。説明文が整理済みなら`story`に入れ、参照する根拠の版を`evidence`とそろえる。直接渡された原稿なら`materials`を使い、出力の`data.story`に主張・採否・根拠・説明順を起こす。閲覧範囲を確かめる。既に確定した原稿の再承認は求めない。

## ページごとに埋める

1. `order`に沿って`claim_ids`を対応させる。撤回・保留は外す。検討中の論点は構成案か試作だけに置く。本編は採用の根拠を確認する。伝えたいことを1枚に一つだけ`message`として書く。
2. `role`で表紙・導入・主張・反論・判断・補足を選ぶ。必要に応じて1ページ目に`role: 表紙`（案件名・基準日・聞き手・要約、このときは`claim_ids`不要）を置ける。初出の用語や指標は先に定義する。判断を求める依頼に限り、決める範囲、選択肢、見送る条件を入れる。
3. 誰が何をしたかが分かる`title`と`bullets`を書く。`visual`に図の形式と選択理由、`citations`に原典を記す。原文や図を再利用する際も対象・期間・定義・閲覧範囲を照合する。`limits`の内容は同じページの`caveats`に残す。
4. ページ別の構成案を先に示す。事前確認の指定があれば、指定箇所の確定を待つ。見出しは`approved_titles`と照合する。聞き手が初めて読んでも意味が変わらないかを確かめ、必要なら話者用の`speaker_note`に背景を書く。
5. 根拠の不足や原稿との矛盾は`issues`にページ、原文、問題、確認した証拠、修正案、解決条件を記す。出荷数しか分からないのに「販売が増えた」とあれば、そのページは試作にとどめる。確定文言を改変しない。

## 配布候補の確認

初見の人には資料だけを渡し、何が伝わったか確かめる。根拠の照合は別に行う。本文、補足、ノート、リンク、埋め込みデータにも閲覧範囲を超える内容を残さない。

本編と試作ではPowerPointを作成し、PDFに変換する。図表の値、合意済みの文言、フォント、はみ出し、重なりを点検する。初版は全ページ、改訂は変更ページと前後を画像で確かめる。構成案だけなら資料の生成前に完了できる。

## 説明の目的に合う構成を選ぶ

[意思決定](references/decision-deck.md)と[報告](references/report.md)から該当する方を選び、[図表](references/chart-patterns.md)と[品質検査](references/rules-common.md)を確認する。原稿だけで始めて図の参照があるときは、原稿に含まれる出典と値から `data.evidence` を出力に作る。出典が分からなければ、図や参照を削らず確認を依頼する。

本編では、合意済みのページ配列全体を入力の `approved_pages` に保管する。見出し、本文、留保、系列、順序を含める。図の表示値は `visual.display_values` に系列順で書き、事実の `value` と照合する。確定原稿がある場合は再承認を求めない。変更が必要なら差分を示し、承認記録を上書きしない。抜粋は[原典目録](examples/catalog.yaml)の `physical` と `crop` で照合する。版が紙面にない場合は `sha256` に照合済みPDFのハッシュを指定する。

PDF出力にはLibreOffice、フォントの検査にはNoto Sans JPとpdffontsを使う。ファイル名は出力の `files` に合わせる。

```sh
uv run --script scripts/render.py input.yaml output.yaml
uv run --script scripts/pptx_lint.py explanation.pptx --deck-type explanation --pdf explanation.pdf --input input.yaml --output output.yaml
```

## 返す前に検査する

`files`には実際に作成した付属ファイルの形式と場所を記す。付属ファイルがなければ空配列にする。`checks`には検査内容、結果、根拠を記す。検査できなかったものは未実施とする。`remaining`には残った疑問と作業を記す。

依頼された成果物がそろい、必要な検査を通ったら`state: 完了`とする。未解決の問いを正しく記録できれば、それだけで未完成とはしない。確認待ち・入力不足・要修正のときは[未完了の例](examples/blocked.yaml)に従い、`usable`に使える範囲、`resume_when`に再開条件を記す。確定できる中身がなければ`data`を省略できる。

このスキルのディレクトリで、作業先のファイルを指定して検査する。

```sh
uv run --script scripts/validate.py /path/to/input.yaml /path/to/output.yaml
```

生成後は同じコマンドに `--check-files` を付けて付属ファイルを確認する。原文の意味、閲覧権限、本人の承認は個別に確かめる。成果物と検査結果を呼び出し元に返す。送付の許可は別に扱う。
