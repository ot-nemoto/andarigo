# ブラウザのアイコン（#663）

`michi.svg` は、ブラウザのタブに出すアイコンの「道」の字（32×32 の枠の中に、白で置いたもの）。`scripts/website.py` の `favicon` が、これに地の色（本番は朱、開発は藍）と金の縁取りを足して、各ページの `<head>` に埋め込む。このファイル自体は、書き出したサイトにはコピーしない。

## 出どころ

字の形は、Google Fonts の書体 [Zen Antique](https://fonts.google.com/specimen/Zen+Antique)（Copyright 2021 The Zen Antique Project Authors。デザインは Yoshimichi Ohira。SIL Open Font License 1.1）の「道」の字形を、fontTools で SVG の図形に写したもの。書体のファイルそのものはリポジトリに入れない。

## 作り方

1. 書体のファイル（`ZenAntique-Regular.ttf`）から、`道` の字形を `fontTools.pens.svgPathPen.SVGPathPen` で図形にする
2. 字形の外枠の長い辺が 24（32 の枠の上下左右に 4 の余白）になるように縮め、枠の真ん中に置く（y は上下を返す）
3. 金の縁取りの内側に収まるよう、真ん中を中心に 0.86 倍にする（`<g transform>`）

fontTools はアプリの依存に入れない。作り直すときだけ手元で入れる。
