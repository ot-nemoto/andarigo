# Andarigo

もののふたちが毎日それぞれ旅をし、町の口入れ屋の依頼をこなしながら育っていくのを眺めるテキスト RPG です。
GitHub Actions の実行（Cloudflare の Worker が時刻ごとに動かす）でゲームを進め、番付・もののふ・絵図はサイト「Andarigo」で見ます。

## 仕組み

- workflow・スクリプト・ファイルの関係と、各ファイルの使い道、実行の時刻は [docs/DATA_FLOW.md](docs/DATA_FLOW.md) を参照
- `.state/` 配下のファイルの JSON 構成と項目の意味は [docs/STATE_FORMAT.md](docs/STATE_FORMAT.md) を参照
- セットアップと運用（Secrets / Variables・R2・Worker・リリース）は [docs/SETUP.md](docs/SETUP.md) を参照
- 戦いの決まり（計算式・型・特性・戦法・番付）は [docs/BATTLE.md](docs/BATTLE.md)、敵の強さ・お金・依頼の値とその理由は [docs/BALANCE.md](docs/BALANCE.md)、地図・町・物の怪の生息地・霊場は [docs/WORLD.md](docs/WORLD.md) を参照
- 記録用のデータ（`.state/`）は Cloudflare R2 に置き、リポジトリにはコミットしない。workflow は R2 から取得して進め、R2 に保存する（[docs/SETUP.md](docs/SETUP.md) の「4. ゲームの状態を R2 に置く」）
- 実行は、Cloudflare Workers の Cron Trigger（`cloudflare/scheduler`）が `workflow_dispatch` で動かす（時刻は [docs/DATA_FLOW.md](docs/DATA_FLOW.md) の「ゲームのバッチ」）。GitHub Actions の `schedule` は使わない（[docs/SETUP.md](docs/SETUP.md) の「5. 毎日の実行を動かす Worker」）
- 標準ライブラリのみで動く（Python 3.12）。表示幅の計算などは `scripts/common.py` にまとめている

## テスト・リンター・フォーマッター

```sh
python -m unittest discover -s tests   # テスト（標準ライブラリだけで動く）
CRYEPIS_SLOW_TESTS=1 python -m unittest discover -s tests   # 遅いテスト（地図の生成のやり直し・強さの調整）も動かす（3 分ほど）
pip install ruff==0.17.4               # リンターとフォーマッター（開発と CI でだけ使う）
ruff check .                           # リンター（--fix で直せるものは直す）
ruff format .                          # フォーマッター（インデントはスペース 2。--check で確かめるだけ）
(cd cloudflare/scheduler && npm test)  # 毎日の実行を動かす Worker のテスト（Node.js。依存はない）
```

- 設定は `pyproject.toml`（Ruff）と `.editorconfig`（エディタ。インデントはスペース 2）
- 遅いテスト（`RegenerationTest`）は、地図の生成（`tools/worldgen/make.py`）を一時ディレクトリの中だけで通しで動かし、コミット済みの `world/map.json`・`world/map-base.svg` と完全に一致するかを確かめる（乱数の種が決まっているので、同じ地図になる）。`tools/worldgen/` を直したときや、`world/map.json` を手で直したときに動かす。ふだんのテストでは飛ばす
- テストの種類と、動かすとき（#875）。新しいテストは、どれを確かめるものかを決めてから書く

  | 種類 | 確かめること | 模擬戦 | 動かすとき |
  |---|---|---|---|
  | 決まり | 計算や手順が仕様どおりか | しない、または数回 | PR のたび（ふだんのテスト） |
  | つなぎ | 保存・順番・二重の実行・通しで壊れないか | 仮の結果に置き換えるか、回数を減らす | PR のたび（ふだんのテスト） |
  | データの検査 | 地図・大物・戦法などの書き間違いがないか | しない | PR のたび（ふだんのテスト） |
  | バランスの確認 | 強さや選ばれ方が狙いどおりか（`BalanceTest`） | 本番の回数 | 戦いの計算・戦法や大物の数値・目標の選び方を変えたとき（遅いテスト）と、リリース PR の CI |

- 遅いテストは、リリース PR（master 宛て）の CI（`balance`）でも必ず動く（#876。失敗したときは [docs/SETUP.md](docs/SETUP.md)）。クラスの名前で選ぶので、遅いテストは `BalanceTest` か `RegenerationTest` という名前のクラスに入れる
- CI のテストは `python tools/run_tests.py` で動かす。遅い順に 10 件を表示し、1 件 15 秒か合計 150 秒を超えたら警告を出す（失敗にはしない）。警告が出たら、テストの中で本番と同じ量の模擬戦をしていないかを見る
- PR を作った・更新したとき（と master への push・毎日の実行のあと）に、サイト公開のワークフロー（`.github/workflows/pages.yml`）が CI としてリンター・フォーマット・テストを確かめる（PR では公開しない。同じリポジトリから master 宛ての PR だけは、プレビュー `pr-<番号>` を出す）

## コメントから Claude に頼む

Issue・PR のコメントに `@claude` と書くと、GitHub Actions の中で Claude Code が動く（`.github/workflows/claude.yml`）。Issue を作るときの本文や、PR のレビューに `@claude` があっても動くので、例として書くときは気をつける。

- 頼み方: Issue に作業の中身を書き、`@claude この Issue を進めて` とコメントする。Claude は調査結果と方針をコメントして止まる。方針でよければ `@claude 承認。進めて` とコメントすると、PR の作成・レビューと対応・CI の確認まで進み、最後に結果をまとめてコメントする。マージは人が行う（結果のまとめが付くまでマージしない）
- PR ができたあとの直しは、その PR に `@claude` を付けたコメントで頼む。前の依頼が終わってから、1 回のコメントにまとめて頼む（依頼はリポジトリ全体で 1 つずつ順に動く。前の依頼の途中に同じ PR へ次を頼むと、前の実行の push で止まる）
- 動かせるのは、リポジトリの持ち主だけ（ほかの人のコメントでは動かない）。`@claude` の前後には半角の空白を入れる（ないと `Check the mention` のステップが失敗する）
- 動かないときは、[Actions の画面](https://github.com/ot-nemoto/andarigo/actions/workflows/claude.yml) でコメントを書いた時刻の実行を見る（Claude 自身のコメントでも灰色（Skipped）の実行が増える）
- トークンの期限が切れたら、Claude Code の入ったターミナルで `claude setup-token` を実行し、出た文字列で [Secrets](https://github.com/ot-nemoto/andarigo/settings/secrets/actions) の `CLAUDE_CODE_OAUTH_TOKEN` を更新する（文字列はチャット・Issue に貼らない）

---

## もののふの冒険（テキスト RPG）

MAP の上でもののふたちが毎日それぞれ動き、町の口入れ屋の依頼をこなして**お金**（文）をため、町の道場で特性を学び、物の怪を倒して戦法を覚えて強くなっていく RPG です。
ゴールはなく、成長と、毎日の総当たりの番付を眺める RPG です。レベル・武具はありません。
30 日を 1 シーズンとして区切り、強さは次のシーズンに引き継ぎます（初期化したゲームから始まる。[docs/SEASON.md](docs/SEASON.md)）。
もののふは名簿（`world/roster.json`）に書いて投入し、あとは眺めるだけです（最大 150 人）。見る場所は次のとおりです。

- **サイト「Andarigo」**（Cloudflare Pages。本番 https://andarigo.pages.dev/ 、開発 https://develop.andarigo.pages.dev/ ）: 最初のページは絵図（拡大・移動ができ、右上のボタンで道の上の行動回数と町・霊場の名前を出したり消したりできる。町や霊場の印にマウスを乗せると説明が出る）。ほかに
  番付（総当たりの番付と、シーズンとトータルの成績、依頼達成数（討伐・配達・護衛）、大物・主の討伐数、物の怪の型ごと・地方と海域ごとの討伐数の番付（数え方は討伐の内訳と同じ。0 体の人と、だれも倒していない地方は出さない）、終わったシーズンの成績）、もののふの一覧（1 人 1 行。列の見出しで並び替えられる）、町の情報（地方ごとのタブ。島の町は海域のタブ。説明・口入れ屋の規模・道場・指南所・護摩堂・祠・旅籠・店と、町にいる・向かっているもののふ。地方のあとに海域のタブ）、町ごとの口入れ屋の高札（地方ごとのタブ。島の町は海域のタブ。依頼の種類で絞り込める）、物の怪の一覧（地方と海域ごとのタブ。街道の地形の割合の円グラフと、生息地・型・能力。地形で絞り込める）、スキル（特性・戦法/禁呪・加護の説明と一覧と、強さのシミュレーション）、手引き（プレイヤー向けの決まり。能力・型・戦いの決まり・依頼・旅）、調練（型どうしの勝率と、物の怪と戦ったあとの残り生命。`scripts/training.py`）、もののふごとの詳細。
  `scripts/website.py` が状態（R2 から取得した `.state/`）と `world/` から書き出し、`pages.yml` が実行のあとと、master への push のあとに公開する（書き出したファイルはコミットしない）

サイトのもののふごとの詳細のページ（`heroes/<id>.html`）は、上から次のように並びます（狭い画面では縦に並ぶ）。

- 見出し: 立ち絵（クリックで大きく見る）、二つ名と名前・シーズンと日・番付、居場所と目的、生命のバー、お金、丸薬（持てる数の分の 💊。持っていない分は薄い）
- 今日の出来事と、受けている依頼（依頼人の言葉・進み具合・報酬）
- 能力（8 つの能力の横の棒グラフ。もとの値と、スキルで上がった分を色で分ける）と、スキル（特性・加護・戦法・禁呪を 1 行ずつ、枠の数だけ箱を横に並べ、空きは「空き」。効きはバッジに乗せると出る）
- 討伐の内訳（物の怪の型ごと・地方と海域ごとの数の棒グラフ。大物・主も、その型と地方に数える）
- 今のシーズンの成績（依頼達成・依頼失敗・倒した物の怪・大物討伐・主討伐・力尽きた回数・学んだ特性・最後の番付・総当たりのシーズン成績とトータル成績）と、初討伐の証（はじめて討った主・大物の家紋。名前・上がった能力・討伐の回数は、乗せるか選ぶと出る）
- 冒険の記録（直近 30 日。直近 7 日を開き、それより前は「もっと見る」で開く）

画面の左右の端に、前後のもののふへ移る矢印のアイコンのボタンを浮かせて出します（スクロールしてもついてくる。順は一覧と同じで、端は最初・最後につなぐ。名前はマウスを乗せると出る）。

実行のログには、同じ情報を文章で出します（`view.build_text`）。

### もののふを投入する（名簿）

もののふは `world/roster.json` に 1 人 1 行で書きます。行を足して develop にマージすると、次の実行で開発のゲームに加わり、その日から進みます。本番には、リリースで master に入れると加わります。

```json
{"id": "h9", "name": "蛍", "portrait": "female-36-hotaru"}
```

| 項目 | 中身 |
|---|---|
| `id` | もののふの ID（`h1`, `h2`, …）。状態のファイル名と乱数の種に使う。8 つの能力の配分（と背景）も ID で決まる。変えない |
| `name` | 名前（表示幅 8 まで。全角 4 文字） |
| `title` | 手で付ける二つ名（書かなくてよい。表示幅 12 まで。二つ名なしなら空の文字列）。書かなければ、もとの能力で決まる二つ名になる（下の「二つ名」）。サイトでは「二つ名＋名前」で出す |
| `portrait` | 立ち絵（`assets/img/portraits/` の名前。例: `female-01-matsu`。上半身の絵で、女性 150 種）。サイトのもののふ一覧と、もののふのページに出す。書かなければ出さない |
| `start` | 最初の町（開放した町の ID。例: `nanao`）。書かなければ、`map.json` の `starts` から ID で決まる。加わるときに 1 度だけ使うので、あとから書いても、もういるもののふは動かない（#855） |

- **二つ名**は、もとの能力（スキルの分は入れない）で決まる（`season.json` の `titles`）。いちばん高い能力が 140 以上なら、その能力の上位の名（例: 軍略 → 今孔明の）。でなければ、いちばん高い能力が 70 以下なら平らな型の名（招き猫の など）。それ以外は、いちばん高い能力の名（同じ値なら能力の順で先のもの）。候補は、スキル（2 文字）と紛れないよう、どれも 3 文字＋「の」。候補の中から、名簿の順に、まだ使われていない名を、もののふごとにばらけて選ぶ（ID と名の組で決まる乱数。#785。使い切ったら、使われた数の少ない名から繰り返す。手で付けた `title` とも重ならないよう、その名は除く）。名簿の後ろに行を足しても、前のもののふの二つ名は変わらない。もとの能力は変わらないので、二つ名も変わらない
- 名前・手で付けた二つ名は、名簿を直せば、次の実行（とサイトの書き出し）から変わる。名前を変えると、日誌に残る前の名前も今の名前になる（これまでの名前は状態の `members.json`）
- 最大 150 人（`store.MAX_HEROES`）。ID と名前は重ねられない。名簿の誤りはテスト（`tests/test_rpg.py` の `RosterTest`）と実行が止める
- 引退はない。状態があるもののふの行を名簿から消すと、実行が止まる（名簿に戻す）
- 立ち絵はもののふごとに違うものにする（名簿の検証が止める。絵については [assets/img/README.md](assets/img/README.md)）
- **背景**は、名簿に書かず、もとの能力でいちばん高いもので決まる（`store.BACKGROUNDS`。気力=桜と鳥居、防御=雪の里、武力=紅葉の御堂、武芸=銀杏と五重塔、体力=竹林、機動=夫婦岩の海、軍略=藤と太鼓橋、見切=月夜の富士。#939）。顔アイコンの色も同じ。いちばん高い能力が同点になることはない（配った値が同点なら 1 だけずらす。`game.untie`）。151 人目（`h151`）からは、いちばん高い人が少ない能力から順に割り当てるので、足していくと 8 つの能力の人数がそろっていく（前からいる人の能力は変わらない）

### 進み方（あらまし）

ここには、あらましだけを書きます。決まりと値は、次の場所にあります（プレイヤー向けの説明は、サイトの「手引き」）。

| 中身 | 書いてある場所 |
|---|---|
| 能力・戦いの計算式・型・特性・戦法・総当たりの番付 | [docs/BATTLE.md](docs/BATTLE.md) |
| 敵の強さ・依頼と糶・大物と主の依頼・お金（道場・旅籠・丸薬）・目標の戦法と町にいる長さの値と、その理由 | [docs/BALANCE.md](docs/BALANCE.md) |
| 地図・町・地方・生息地と物の怪・霊場 | [docs/WORLD.md](docs/WORLD.md) |
| 初討伐の証（大物・主の家紋）の描き方と足し方 | [docs/KAMON.md](docs/KAMON.md) |
| シーズンの切り替え・順位・引き継ぐもの | [docs/SEASON.md](docs/SEASON.md) |
| 張り出し・行動・番付の時刻とバッチ | [docs/DATA_FLOW.md](docs/DATA_FLOW.md) |
| 古い形式の状態の読み替え | [docs/STATE_FORMAT.md](docs/STATE_FORMAT.md) |

- **世界**: 日本（九州〜東北）の 55 の町と 15 の霊場。町と町は陸路と航路でつながり、道ごとに移動にかかる行動回数が決まっている。いまは坂東・東山・東海の 15 町、北陸の 5 町（敦賀・一乗谷・金沢・春日山・七尾）、畿内の 4 町（京都・安土・大坂・今井町）、中国の 5 町（備前福岡・富田・鞆・広島・山口）、四国の 4 町（勝瑞・湯築・岡豊・中村）、九州の 4 町（博多・隈本・豊後府内・鹿児島）と、大海の 4 町（大島・神津島・三宅島・八丈島）、内海の 3 町（洲本・能島・塩飽）、南海の 1 町（種子島）を開放していて、もののふはこの中だけを旅する。霊場は絵図に載っているが、まだ入れない
- **1 日の流れ**: 1 日に 12 回行動し、3 行動ごとに口入れ屋の高札の張り出しがある。行動の前には毎回、依頼を決める**糶**をする。1 日に 1 回、総当たりの番付をする（時刻は [docs/DATA_FLOW.md](docs/DATA_FLOW.md) の「ゲームのバッチ」）
- **能力と戦い**: 能力は 8 つで、もののふの ID で決まる乱数で合計 400 を配る（変わらない）。物の怪とは 1 対 1 のリアルタイムの一騎打ち。大物・主にも 1 人で挑む（相手の生命は、挑むたびに満タン）。生命は戦いのあとも減ったまま
- **依頼**: 町にいて依頼を持たないもののふが、糶で高札の依頼（討伐・配達・護衛）を 1 つずつ受ける（選び方は [docs/BALANCE.md](docs/BALANCE.md) の「依頼の選び方」）。旅や散策の途中で、その場で終わる**緊急依頼**（小さな討伐）を頼まれることもある。報酬はお金（文）。大物・主の依頼も 1 人で受ける（望んだ人が何人もいれば、くじで 1 人）
- **成長**: 町の道場でお金を払って**特性**（能力の底上げ）を学ぶ（張り出しの回ごとに 1 回）。大物・主をはじめて討つと、その型の要の能力が上がる。大物・主と同じ型の物の怪を決まった数だけ倒すと、その大物の町の指南所で**戦法**を覚え、主の町の護摩堂で**禁呪**を授かる（その大物・主を討っていなくてもよい。張り出しの回ごとに 1 つ）。地方・海域の物の怪を決まった数だけ倒すと、その祠のある町で**加護**を受ける
- **旅と散策**: 町に着いてから、決まった数（全員同じ）の張り出しがたったら、依頼を受けずにとなりの町へ旅に出る。その行動の糶に出ていない・旅を次の回にするときは、町の周りを散策する。受けられる依頼がなければ、となりの町のうち、依頼の余っている町へ旅に出る
- **目標の戦法**: もののふごとに、もとの能力だけで調練の型と戦わせて、いちばん勝てる大物の戦法を 4 つ選ぶ（変わらない）。それを覚えられる町を目指して旅をする。特性・戦法/禁呪・加護の入れ替えは、だれでも調練の型に勝つ割合で決める
- **生命**: 旅籠・野宿・丸薬で戻す。力尽きたら依頼は失敗になり、最後に寄った町から生命 1 で続ける（お金・特性・戦法は減らない。[docs/BALANCE.md](docs/BALANCE.md) の「生命の戻し方」）
- 乱数は「日付＋もののふの ID」を種にするので、もののふごとに展開が違う。同じ日に何度実行しても結果は同じで、済んだ行動は進めない
- 実行されなかった回や日は、次の実行でまとめて進める（最大 7 日分。[docs/DATA_FLOW.md](docs/DATA_FLOW.md) の「バッチが抜けた・遅れたとき」）
- 1 人のもののふの更新（状態ファイルが読めないなど）が失敗しても、ほかのもののふは進める（失敗があれば workflow は失敗で終わる）
- 古い形式の状態は、読み込むときに今の形式に読み替える（[docs/STATE_FORMAT.md](docs/STATE_FORMAT.md)）
- 始めるには、R2 などを用意して、名簿にもののふを書く（[docs/SETUP.md](docs/SETUP.md)）。名簿が空なら、実行しても何もしない

### 世界を広げる（world/ の編集）

| ファイル | 中身 |
|---|---|
| `world/season.json` | もののふの能力の合計（`hero`）、もとの能力で決まる二つ名の候補（`titles`）、戦いの係数と番付の回数、敵の強さの基準、大物・主の依頼の出し方と報酬（`combat`）、型（`types`。能力の配分と物の怪の強さ。物の怪の型の名前 `monster_name` も）と型の条件（`type_rule`。物の怪の能力の作り方と、大物・主の能力の確かめに使う）、特性（`skills`。持てる数 `size`）と道場で学べる特性の能力（`dojo`。地方ごとの能力と、もとの能力の高いものが出る重み）、戦法（`tactics`。大物・主ごとに 1 つ）、町にいる長さ（`stay_periods`）、1 日の行動回数・旅籠・道の出来事など |
| `world/map.json` | 場所（町・霊場）と道、開放した町（`open`）、最初の町の候補（`starts`）、地図の大きさとベースの地図（`layout`）、地方（`areas`）と海域（`seas`） |
| `world/map-base.svg` | ベースの地図（地形の絵） |
| `tools/worldgen/` | 地図づくりのスクリプト。`python tools/worldgen/make.py` で地形・陸路・航路・行動回数を作り直し、`world/map.json` と `world/map-base.svg` を書き出す |
| `world/monsters.json` | 物の怪（名前・型 `type`・住む地形 `terrain`・地方 `area` か海域 `sea`）。生息地ごとに型を 1 体ずつ 8 体。能力は書かない（型で決まる）。大物（`elites`。町ごとに 1 体）と主（`bosses`。霊場の地方ごとに 1 体）。大物・主の能力は、1 体ずつ `stats` に固定で書く（合計と型の条件に合わなければ、読み込みで止まる）。まだ使っていない大物・主の名前（`drafts`。ゲームには出ない）。大物・主・`drafts` を足したら、「初討伐の証」の家紋も足す（[docs/KAMON.md](docs/KAMON.md)） |
| `world/quests.json` | 口入れ屋の依頼。報酬のお金（`reward`: 1 行動あたり `action`・討伐の 1 体あたり `kill`・護衛の 1 行動あたり `escort`）、共通の依頼（`templates`）、討伐の言葉（`hunts`）、配達の荷と危なさ（`deliveries`）、護衛で送る人と頼み方（`escorts`）、町ごとの依頼（`towns`。今はない） |

- 参照はすべて ID。編集したら `python -m unittest discover -s tests` で確かめる（`tests/test_world.py` がデータの誤りを調べる）
- データに誤りがあると毎日の実行の `rpg.py`（読み込むときの `world.py` の検証）で止まり、その日の冒険は進まない（壊れたデータで進むことはない）
- 場所を消しても、もののふの状態は壊れない（消えた場所にいるもののふは最初の町に戻り、消えた依頼は取り消す）
- 型の配分・型の条件や戦いの係数を変えたら、`python tools/battle_sim.py --enemy monster`（`elite`・`boss`）で、物の怪・大物・主の手強さを測り直す（物の怪は、全体の平均が目安から大きくずれたら、`combat.standards` の `total` を直す。大物・主は強さを合わせない）

| ファイル | 役割 |
|---|---|
| `world/` | 世界のデータ（上の表） |
| `scripts/battle.py` | 一騎打ちのリアルタイム戦闘（[docs/BATTLE.md](docs/BATTLE.md)） |
| `scripts/world.py` | `world/` の読み込みと検証、最短経路の計算、物の怪の能力 |
| `scripts/game.py` | 1 日分の進行（依頼・戦い・道場）、総当たりの番付、もののふの状態の読み書き |
| `scripts/training.py` | 調練（型どうしの勝率、物の怪と戦ったあとの残り生命、大物・主に 1 人で勝つ割合）。サイトの調練ページと `tools/battle_sim.py` が使う |
| `scripts/skill_power.py` | スキル（戦法・禁呪・加護）の強さの測定。1 日 1 回のバッチと `tools/battle_sim.py --skills` が使い、結果をサイトのスキルのページに出す |
| `scripts/mapsvg.py` | 地図の画像（SVG）を描く。ベースの地図（`layout.background`）があれば一番下に敷く。作り方は [docs/BASE_MAP.md](docs/BASE_MAP.md) |
| `scripts/website.py` | サイト（絵図・番付・もののふ・町・口入れ屋・物の怪・スキル・手引き・調練・もののふの詳細の HTML）を書き出す（冒険は進めない） |
| `scripts/rpg.py` | 名簿のもののふを 1 日分ずつ進めて（名簿に足したもののふは加える）、総当たりの番付をして、状態を保存する（`--batch` で高札の張り出し・行動（糶を含む）・番付を別々に動かせる） |
| `scripts/season.py` | シーズンの状態（`.state/season.json`）・切り替えと、ゲームの初期化（*Reset game* が動かす。[docs/SETUP.md](docs/SETUP.md)） |
| `scripts/view.py` | もののふの見た目（カードやページに出す文章・番付の並べ方）。状態を読むだけで、ファイルも API も触らない。`rpg.py` と `website.py` の両方から使う |
| `scripts/store.py` | 名簿（`world/roster.json`）の読み込みと検証、もののふの状態・口入れ屋の高札（`.state/`）の読み書き。`rpg.py` と `website.py` の両方から使う |
| `world/roster.json` | もののふの名簿（ID・名前・立ち絵・背景。手で付ける二つ名） |
| `.state/guild.json`（R2） | 町ごとの口入れ屋の高札（日をまたいで残る。受付中・受注中・達成・失敗） |
| `.state/heroes/<id>.json`（R2） | もののふごとの状態・スキル・日誌・番付（形式は [docs/STATE_FORMAT.md](docs/STATE_FORMAT.md)） |
| `.github/workflows/reset-game.yml` | 手で動かし、選んだブランチのゲームを初期化する（season.py。[docs/SETUP.md](docs/SETUP.md)） |
| `.github/workflows/adventure.yml` | rpg.py を動かし、起動したブランチ（develop・master）のゲームを進めて状態を R2 に保存する。Worker が、本番は master、開発は develop で、バッチごとに動かす |
| `.github/workflows/skill-power.yml` | skill_power.py を動かし、起動したブランチのスキルの強さを測って、結果を R2 に置く（毎日 4:17。ゲームは進めない） |
| `cloudflare/scheduler/` | 本番と開発の毎日の実行を `workflow_dispatch` で動かす Cloudflare の Worker（Cron ごとに動かすバッチを決める）。GitHub のトークンの期限が近いと `token-expiry.yml` を動かす |
| `.github/workflows/deploy-scheduler.yml` | develop に `cloudflare/scheduler/` の変更が入ると、Worker をテストしてデプロイする |
| `.github/workflows/token-expiry.yml` | Worker の GitHub のトークンの期限が近いと、作り直す Issue を作る |
| `.github/workflows/update-game-state.yml` | 毎日の実行の本体（R2 から状態を取得し、rpg.py で進め、R2 に保存する） |
| `.github/actions/r2-state` | ゲームの状態を Cloudflare R2 から取得する・R2 に保存する |
| `.github/actions/restore-state` | 取得した状態（アーティファクト）で `.state/` を置き換える（毎日の実行とサイトの書き出しで使う） |
| `.github/workflows/pages.yml` | CI（Ruff のリンター・フォーマット、テスト）と、サイトの公開。master・develop への push と、毎日の実行（開発の張り出しのバッチのあとは除く）のあとに、CI が通ったら website.py でサイトを書き出して Cloudflare Pages に公開する。同じリポジトリから master への PR は、プレビュー `pr-<番号>` を出す。流れは [docs/DATA_FLOW.md](docs/DATA_FLOW.md) |
| `.github/dependabot.yml` | GitHub Actions の版を上げる PR を、月 1 回 Dependabot に出させる（[docs/SETUP.md](docs/SETUP.md)） |
| `.github/workflows/claude.yml` | Issue・PR のコメントの `@claude` で Claude Code を動かす（持ち主のコメントだけ。依頼は 1 つずつ順に動く。Secret `CLAUDE_CODE_OAUTH_TOKEN` を使う）。使い方は上の「コメントから Claude に頼む」 |

```sh
python scripts/rpg.py --dry-run --actions 4       # 記録せずに今日の分を試す（行動回数を指定。名簿のもののふで）
python scripts/rpg.py --map-grid /tmp/grid.svg    # 座標の目盛りつきの確認用の地図（場所の pos を決めるときに）
python scripts/website.py /tmp/site               # サイトを書き出す（ブラウザで /tmp/site/index.html を開いて確かめる）
python tools/battle_sim.py                        # 型どうしの勝率の表（強さの調整に使う）
python tools/battle_sim.py --enemy monster      # 型のもののふ（の組み合わせ）が、各型の敵に挑んだときの値（elite・boss も）
python tools/battle_sim.py --calibrate monster -j 4  # 目安ちょうどになる、敵の一律の能力の合計を探す（elite・boss も。大物・主は参考）
python tools/battle_sim.py --skills -j 4        # 戦法・禁呪・加護を 1 つずつ付けたときの、勝率の上がり幅
python tools/battle_sim.py --stats 40,60,70,50,60,40,40,40   # 能力を直に書いたもののふと、型ごとの勝率
```
