---
name: pptx-craft
license: MIT
description: Use this skill when the user requests the following. 原稿やメモからPowerPointを新規作成する。既存資料の修正、図表や原文の抜粋の作成、PDF変換や検査だけの依頼にも使う。
---
# 指定された範囲のPowerPointや図表を作成・編集する

`data.task`に合わせて、依頼されたファイルと対象ページ、変更点、検査結果を返す。体裁だけの依頼で文意を変えない。

## 記入するファイル

依頼文と素材から自分で[入力例](examples/input.yaml)に沿って`input.yaml`を作る。依頼者にYAMLの手書きを求めない。誰が誰に何をしたかを自然な日本語で書く。[出力のひな形](assets/output.template.yaml)を作業先に複製し、`output.yaml`を埋める。記入後の形は[出力例](examples/output.yaml)で確認する。

[入力の型](references/input.schema.yaml)と[出力の型](references/output.schema.yaml)で`required`は必須欄、`$defs`は繰り返し使う型。`schema_version`は契約の版で、新規案件は`'2.0'`を使う（旧版の`'1.0'`も互換）。日付と版は引用符で囲む。同じ文書は`id`を維持し、改訂時には`revision`を更新する。`input_id`と`input_revision`は入力から転記する。出力に独立した本文の版がある場合は出力の版と合わせる。原資料と旧版を保存する。実際の案件では入出力の`example`を`false`にする。作例の検査結果や承認を流用しない。

`access`には公開・社内・限定のいずれかを入れる。機密情報、関係する出典や派生値を許可範囲外に出さない。未取得の値を推測やゼロで埋めない。依頼を特定する必須項目すら分からない場合だけ、[入力不足の例](examples/blocked-input.yaml)のように`data`の代わりに`unresolved`に依頼文と不足欄を記す。このときは入力不足だけを返す。

## 依頼範囲を決める

`task`は新規、修正、図表、変換、検査のいずれか。`request`に用途と変更範囲、`materials`に元資料や数値を入れる。元ファイルがある場合は版と場所を記す。変更できない文言は`locked_text`、指定されたページ番号は`pages`、図表・変換は`target_format`に出力形式を指定する。

## 作業ごとの埋め方

- 新規作成では`pages`に見出し、誰が何をしたかを示す一文、箇条書き、図の選択理由、出典と留保を書く。指定された雛形、配色、作成モデルを保つ。PowerPointとPDFを作る。
- 修正では変更したページの元番号を維持し、`changes`に何をどう直したかを書く。文が収まらなければ枠、配置、改行を先に直す。文言や構成に影響する場合は修正案を返す。元のファイルは残し、別名でPowerPointとPDFを作る。
- 図表では`values`と`unit`を対にし、`source`に元表と対象箇所を書く。増減はゼロを起点に符号で左右を切り替え、ゼロの棒を描かない。比較する図の縮尺をそろえ、棒の長さには原値を使う。商流図では矢印と取引の当事者を照合する。原文画像では否定・条件・単位も読める範囲を切り出す。架空の原本を作らない。
- 変換では指定した形式のファイルを返す。検査だけなら元ファイルを変更せず、`findings`に該当ページ、原文、問題、証拠、修正案、解決条件を記す。どちらも対象ページの仕様が不要なら`pages: []`とする。

## 品質を確かめる

確定文言、元表、系列、符号、単位、フォント、リンク先を照合する。PDFがあれば画像化し、初版は全ページ、改訂時は変更箇所と前後を確認する。元データ、検査画像、警告の判断は内部記録に残す。

## 作成と修正

[図表の選び方](references/chart-patterns.md)と[品質検査](references/rules-common.md)を参照する。図表では `labels` と `values` を同じ順で指定する。修正、変換、検査では `materials.location` に原本のPPTXを指定する。修正は `replacements` に `page`、`before`、`after` の組を記す。重複するときは対象図形の `shape_id` を添える。一意に特定できる同じ書式の文字列だけを置換する。表や複数書式をまたぐ修正は原本の複製上で個別に編集し、指定外の変更を確認する。旧登録形式の図表は[登録済み資料の手順](references/fact-deck.md)で再現できる。

PDF出力にはLibreOffice、フォントの検査にはNoto Sans JPとpdffontsを使う。ファイル名は出力の `files` に合わせる。

```sh
uv run --script scripts/render.py input.yaml output.yaml
uv run --script scripts/pptx_lint.py slides.pptx --deck-type general --pdf slides.pdf --input input.yaml --output output.yaml
```

## 返す前に検査する

`files`には実際に作成した付属ファイルの形式と場所を記す。付属ファイルがなければ空配列にする。`checks`には検査内容、結果、根拠を記す。検査できなかったものは未実施とする。`remaining`には残った疑問と作業を記す。

依頼された成果物がそろい、必要な検査を通ったら`state: 完了`とする。未解決の問いを正しく記録できれば、それだけで未完成とはしない。確認待ち・入力不足・要修正のときは[未完了の例](examples/blocked.yaml)に従い、`usable`に使える範囲、`resume_when`に再開条件を記す。確定できる中身がなければ`data`を省略できる。

このスキルのディレクトリで、作業先のファイルを指定して検査する。

```sh
uv run --script scripts/validate.py /path/to/input.yaml /path/to/output.yaml
```

生成後は同じコマンドに `--check-files` を付けて付属ファイルを確認する。原文の意味、閲覧権限、本人の承認は個別に確かめる。成果物と検査結果を呼び出し元に返す。送付の許可は別に扱う。
