# サイトのタイトルの字（#802）

`andarigo.svg` は、サイトのヘッダーに出すタイトル「Andarigo」の字の形。`scripts/website.py` の `title_art` が、各ページの見出しに埋め込む。色は文字の色（`currentColor`）なので、明るい画面でも暗い画面でも読める。このファイル自体は、書き出したサイトにはコピーしない。

## 出どころ

書体 [IM Fell English SC](https://fonts.google.com/specimen/IM+Fell+English+SC)（Igino Marini、SIL Open Font License 1.1）で組んだ「Andarigo」の輪郭。書体のファイルは、リポジトリにもサイトにも入れていない。

ページが重くならないように、見た目が変わらない範囲で輪郭の点を減らした（約 27 KB → 約 4 KB。1000 で字の大きさ 1 つ分の枠で、ずれは 1.5 まで）。

## 直すとき

枠の下の端を、字の下の線（ベースライン）に合わせてある。これで、ヘッダーのメニューの字と下がそろう。丸い字は枠から少しはみ出すので、`overflow:visible` で出している。
