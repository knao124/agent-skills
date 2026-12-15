---
name: understanding-deck
license: MIT
description: Use this skill when the user requests the following. 自分で調査結果を理解したり、調査の抜けを確かめたりするためのPowerPointを作る。原資料だけでも、既存の調査台帳からでも始められる。
---
# 事実と残る疑問を、自分で確かめられる資料にする

`data.pages`を先に埋める。ツリー目次付きPowerPoint・PDF・ページ別Markdownと`data.gaps`の疑問を返す。

## 記入するファイル

依頼文と素材から自分で[入力例](examples/input.yaml)に沿って`input.yaml`を作る。依頼者にYAMLの手書きを求めない。誰が誰に何をしたかを自然な日本語で書く。[出力のひな形](assets/output.template.yaml)を作業先に複製し、`output.yaml`を埋める。記入後の形は[出力例](examples/output.yaml)で確認する。

[入力の型](references/input.schema.yaml)と[出力の型](references/output.schema.yaml)で`required`は必須欄、`$defs`は繰り返し使う型。`schema_version`は契約の版。日付と版は引用符で囲む。同じ文書は`id`を維持し、改訂時には`revision`を更新する。`input_id`と`input_revision`は入力から転記する。出力に独立した本文の版がある場合は出力の版と合わせる。原資料と旧版を保存する。実際の案件では入出力の`example`を`false`にする。作例の検査結果や承認を流用しない。

`access`には公開・社内・限定のいずれかを入れる。機密情報、関係する出典や派生値を許可範囲外に出さない。未取得の値を推測やゼロで埋めない。依頼を特定する必須項目すら分からない場合だけ、[入力不足の例](examples/blocked-input.yaml)のように`data`の代わりに`unresolved`に依頼文と不足欄を記す。このときは入力不足だけを返す。

## 読者と掲載対象を決める

`reader`、`scope`、`stage`を依頼から決める。`scope: 全件`では作成前の全項目を照合対象にする。`stage`は構成案・試作・本編から選ぶ。整理された調査結果は`evidence`へ入れる。原資料やメモだけなら`materials`に入れ、[原資料で始める例](examples/raw-input.yaml)と[整理後の例](examples/raw-output.yaml)のように出力の`data.evidence`へ分類、出典、事実、疑問を整理する。伝聞は未検証とする。依頼文に値が書かれていても、原本がなければ依頼文の記載とその計算に限って確かめ、原本未照合と表示する。

## 構成案から出力を埋める

1. 原文が必要な箇所を先に点検し、必ず載せる原文のIDを`important_sources`に記す。定義、否定、例外、監査上の留保、矛盾する記載を優先する。原本がなければ画像を作らず、`omit_reason`に理由を残す。必須の抜粋を載せられない場合は要修正とする。
2. `pages`に掲載順で`page`、`title`、伝える一文の`message`、`bullets`、図の種類と選択理由の`visual`、`caveats`を書く。誰が何をしたかを明示する。見出しは`approved_titles`と照合する。全ページの構成を先に示し、事前確認を求められた箇所は回答後に反映する。
3. 冒頭と各分類の入口に`role: 目次`を置く。`branch_id`で現在地を示し、`links`に本文と同じ項目名と実ページを記す。未回答の分類も残す。全体の答えと重要な反証から個々の事実に進む。
4. 原則1枚1事実とする。`question_ids`と`fact_ids`に元の問いと記録を結ぶ。時系列や同じ定義の値は一つの比較図にまとめ、`visual.series`に値の順でIDを記す。図にスクリーンショットを添える際は`source_id`と`excerpt`に資料と抜粋範囲を記録し、原本から切り出す。要点版で省く記録には`omissions`に理由と原典を残す。
5. 左上は「1.03 企業概要 › 役員の経歴・異動（1/5）› 社長の経歴・就任」の形式。`position`は同じ主分類の本文内で数え、目次と他分類からの参照は除く。疑問も分母に含める。右上の`badge`は事実か未検証。問いの確認状況は目次に別に示す。
6. 未解決の問いは`role: 疑問`、`badge: 未検証`とし、`gaps`に問い、期間、確認目的、調べた範囲、不足資料を返す。推奨や判断は加えない。過年度の比率で直近の用途別内訳を埋めない。

## 企業分析に適用する場合

顧客と商流、連結損益と資金、同期間の事業別売上・費用・利益、連結調整から個別事業へ進む。通期PLは3期比較表、共通尺度の前年差2枚、実額の棒と率の折れ線の推移を使う。上期の費用構成は100％積み上げ棒、部門別の利益増減はウォーターフォールを基本にする。比較不能や訂正前の数値を明記する。

## 画面と原典を照合する

目次リンク、しおり、各項目と掲載ページ、位置、抜粋の版と可読性、数値と単位を照合する。全件版は集約前の記録から照合する。各ページの記録を、そのページの問いの直接根拠・参考・反証のいずれかに必ず結ぶ。未回答の問いも読む順に含める。独立した読み手に資料だけで分かったことと疑問を説明してもらい、その後に原典と照合する。

本編と試作ではPowerPointを作成し、PDFに変換する。図表の値、合意済みの文言、フォント、はみ出し、重なりを点検する。初版は全ページ、改訂は変更ページと前後を画像で確かめる。構成案だけなら資料の生成前に完了できる。

## 目次、損益と原文の扱い

[図表の選び方](references/chart-patterns.md)、[検査項目](references/rules-common.md)、[損益と原文の記入方法](references/financial.md)を使う。旧形式の登録済みJSONには[事実整理資料の手順](references/fact-deck.md)を使える。

構成案では `data.pages` に本文だけを置き、`uv run --script scripts/paginate.py input.yaml draft.yaml output.yaml` で目次を14項目ずつに分ける。任意の `data.related` には分類IDごとに他分類の本文番号を配列で指定する。番号は目次を挿入する前の1始まり。完成後にページ番号や現在地を変えない。

本編では、合意済みのページ配列全体を入力の `approved_pages` に保管する。見出し、本文、留保、系列、順序を含める。図の表示値は `visual.display_values` に系列順で書き、事実の `value` と照合する。確定原稿がある場合は再承認を求めない。変更が必要なら差分を示し、承認記録を上書きしない。抜粋は[原典目録](examples/catalog.yaml)の `physical` と `crop` で照合する。版が紙面にない場合は `sha256` に照合済みPDFのハッシュを指定する。

PDF出力にはLibreOffice、フォントの検査にはNoto Sans JPとpdffontsを使う。ファイル名は出力の `files` に合わせる。

```sh
uv run --script scripts/render.py input.yaml output.yaml
uv run --script scripts/pptx_lint.py understanding.pptx --deck-type understanding --pdf understanding.pdf --input input.yaml --output output.yaml
```

## 返す前に検査する

`files`には実際に作成した付属ファイルの形式と場所を記す。付属ファイルがなければ空配列にする。`checks`には検査内容、結果、根拠を記す。検査できなかったものは未実施とする。`remaining`には残った疑問と作業を記す。

依頼された成果物がそろい、必要な検査を通ったら`state: 完了`とする。未解決の問いを正しく記録できれば、それだけで未完成とはしない。確認待ち・入力不足・要修正のときは[未完了の例](examples/blocked.yaml)に従い、`usable`に使える範囲、`resume_when`に再開条件を記す。確定できる中身がなければ`data`を省略できる。

このスキルのディレクトリで、作業先のファイルを指定して検査する。

```sh
uv run --script scripts/validate.py /path/to/input.yaml /path/to/output.yaml
```

生成後は同じコマンドに `--check-files` を付けて付属ファイルを確認する。原文の意味、閲覧権限、本人の承認は個別に確かめる。成果物と検査結果を呼び出し元に返す。送付の許可は別に扱う。
