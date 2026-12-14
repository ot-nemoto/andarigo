# もののふ道中

*Warriors on the Road*

もののふたちが毎日それぞれ旅をし、町の口入れ屋の依頼をこなしながら育っていくのを眺めるテキスト RPG です。
毎日の GitHub Actions の実行で 1 日分進め（毎日の実行は Cloudflare の Worker が動かす）、番付・もののふ・絵図はサイト「もののふ道中」で見ます。

## 仕組み

- workflow・スクリプト・ファイルの関係と、各ファイルの使い道は [docs/DATA_FLOW.md](docs/DATA_FLOW.md) の図を参照
- `.state/` 配下のファイルの JSON 構成と項目の意味は [docs/STATE_FORMAT.md](docs/STATE_FORMAT.md) を参照
- セットアップ（Secrets / Variables・R2・Worker）は [docs/SETUP.md](docs/SETUP.md) を参照
- 戦いの決まり（一騎打ちの計算式）は [docs/BATTLE.md](docs/BATTLE.md)、物の怪の強さとお金の流れの決め方は [docs/BALANCE.md](docs/BALANCE.md) を参照
- 記録用のデータ（`.state/`）は Cloudflare R2 に置き、リポジトリにはコミットしない。workflow は R2 から取得して進め、R2 に保存する（[docs/SETUP.md](docs/SETUP.md) の「4. ゲームの状態を R2 に置く」）
- 毎日の実行は、Cloudflare Workers の Cron Trigger（`cloudflare/scheduler`）が毎日 JST 7:17 に `workflow_dispatch` で動かす。GitHub Actions の `schedule` は使わない（公開リポジトリに 60 日動きがないと止まり、開始も遅れるため。[docs/SETUP.md](docs/SETUP.md) の「5. 毎日の実行を動かす Worker」）
- 番付の Gist（GitHub プロフィールに Pin するもの）は #331 でやめた
- 標準ライブラリのみで動く（Python 3.12）。表示幅の計算などは `scripts/common.py` にまとめている

## テスト・リンター・フォーマッター

```sh
python -m unittest discover -s tests   # テスト（標準ライブラリだけで動く）
CRYEPIS_SLOW_TESTS=1 python -m unittest tests.test_worldgen_stages.RegenerationTest   # 遅いテスト（45 秒ほど）
pip install ruff==0.17.4               # リンターとフォーマッター（開発と CI でだけ使う）
ruff check .                           # リンター（--fix で直せるものは直す）
ruff format .                          # フォーマッター（インデントはスペース 2。--check で確かめるだけ）
(cd cloudflare/scheduler && npm test)  # 毎日の実行を動かす Worker のテスト（Node.js。依存はない）
```

- 設定は `pyproject.toml`（Ruff）と `.editorconfig`（エディタ。インデントはスペース 2）
- 遅いテスト（`RegenerationTest`）は、地図の生成（`tools/worldgen/make.py`）を一時ディレクトリの中だけで通しで動かし、コミット済みの `world/map.json`・`world/map-base.svg` と完全に一致するかを確かめる（乱数の種が決まっているので、同じ地図になる）。`tools/worldgen/` を直したときや、`world/map.json` を手で直したときに動かす。ふだんのテストでは飛ばす
- PR を作った・更新したとき（と master への push・毎日の実行のあと）に、サイト公開のワークフロー（`.github/workflows/pages.yml`）が CI としてリンター・フォーマット・テストを確かめる（PR では公開しない）

---

## もののふの冒険（テキスト RPG）

MAP の上でもののふたちが毎日それぞれ動き、町の口入れ屋の依頼をこなしてお金をため、町の道場で技（スキル）を学んで強くなっていく RPG です。
ゴールはなく、成長と、毎日の総当たりの番付を眺める RPG です。レベル・武具・シーズンはありません（戦いと成長の決まりは [docs/BATTLE.md](docs/BATTLE.md)、強さの決め方は [docs/BALANCE.md](docs/BALANCE.md)）。
もののふは名簿（`world/roster.json`）に書いて投入し、あとは眺めるだけです（最大 30 人。登録・引退の操作はありません）。見る場所は次のとおりです。

- **サイト「もののふ道中」**（GitHub Pages。https://ot-nemoto.github.io/warriors-road/ ）: 最初のページは絵図（拡大・移動ができ、右上のボタンで道の上の行動回数と町・霊場の名前を出したり消したりできる。町や霊場の印にマウスを乗せると説明が出る）。ほかに
  番付（毎日の総当たりの番付と、物の怪討伐数・依頼達成（討伐）・依頼達成（配達）・学んだスキルの記録）、もののふの一覧、町の情報（地方ごとのタブ。説明・口入れ屋の規模・道場・店・旅籠・道）、町ごとの口入れ屋の高札（地方ごとのタブ。珍しさで絞り込める）、物の怪の一覧（地方と海域ごとのタブ。街道の地形の割合の円グラフと、生息地・型・能力。地形で絞り込める）、手引き（能力・型・スキル・戦いの決まり・依頼・旅）、調練（型どうしの勝率と、物の怪と戦ったあとの残り HP。`scripts/training.py`）、もののふごとの詳細。
  `scripts/website.py` が状態（R2 から取得した `.state/`）と `world/` から書き出し、`pages.yml` が毎日の実行のあとと、master への push のあとに公開する（書き出したファイルはコミットしない）

サイトのもののふごとの詳細のページ（`heroes/<id>.html`。#378）は、上から次のように並びます（狭い画面では縦に並ぶ）。

- 見出し: 立ち絵（クリックで大きく見る）、二つ名と名前、型・日数・番付・最高の番付、居場所と目的、HP のバー、お金・丸薬（数だけ 💊 を並べ、持てる 3 個までの空きを薄く出す。#380）
- 今日の出来事と、受けている依頼（依頼人の言葉・進み具合・報酬）
- 能力（最大 HP と 8 つの能力の、スキル込みの値ともとの値）と、スキルの 4 つの枠（武器・頭・胴・御守）
- これまでの成績（依頼達成・依頼失敗・倒した物の怪・力尽きた回数・学んだスキル・最後の番付）
- 冒険の記録（直近 30 日。直近 7 日を開き、それより前は「もっと見る」で開く）

画面の左右の端に、前後のもののふへ移る矢印のアイコンのボタンを浮かせて出します（スクロールしてもついてくる。順は一覧と同じで、端は最初・最後につなぐ。名前はマウスを乗せると出る。#388・#394）。

サイトのどのページも、★ を星のアイコンで出し、★ の数で色を変えます（★ 茶・★★ 青・★★★ 紫。`website.page` で本文の ★ をまとめて置き換える。#380・#391）。

毎日の実行のログには、同じ情報を文章で出します（`view.build_text`）。

### もののふを投入する（名簿）

もののふは `world/roster.json` に 1 人 1 行で書きます（#328）。行を足して develop にマージすると、次の毎日の実行で開発のゲームに加わり、その日から進みます。本番には、リリースで master に入れると加わります。

```json
{"id": "h9", "name": "権六", "title": "金剛の", "portrait": "male-29-nezu", "background": "04-wisteria-cuckoo"}
```

| 項目 | 中身 |
|---|---|
| `id` | もののふの ID（`h1`, `h2`, …）。状態のファイル名と乱数の種に使う。8 つの能力の配分も ID で決まる。変えない |
| `name` | 名前（表示幅 8 まで。全角 4 文字） |
| `title` | 二つ名（表示幅 12 まで。なければ空の文字列）。サイトでは「二つ名＋名前」で出す |
| `portrait` | 立ち絵（`assets/img/portraits/` の名前。例: `male-01-matsu`。上半身の絵で、男性 120 種・女性 30 種。#399・#419）。サイトのもののふ一覧と、もののふのページに出す。書かなければ出さない |
| `background` | 背景（`assets/img/backgrounds/` と `assets/img/foregrounds/` の名前。例: `01-pine-crane`）。背景 → 立ち絵 → オブジェクト（手前の草花など）の順に重ねて出す（#399）。書かなければ出さない（`portrait` を書いた行にだけ書ける） |

- 名前・二つ名は、名簿を直せば、次の毎日の実行（とサイトの書き出し）から変わる。名前を変えると、日誌に残る前の名前も今の名前になる（これまでの名前は状態の `members.json`）
- 最大 30 人（`store.MAX_HEROES`）。ID と名前は重ねられない。名簿の誤りはテスト（`tests/test_rpg.py` の `RosterTest`）と毎日の実行が止める
- 引退はない。状態があるもののふの行を名簿から消すと、毎日の実行が止まる（名簿に戻す）
- 立ち絵はもののふごとに違うものにする（名簿の検証が止める）。背景は重なってよい（#374。絵については [assets/img/README.md](assets/img/README.md)）

### 進み方

- **世界は日本（九州〜東北）**（[docs/WORLD.md](docs/WORLD.md)）: 戦国のころの 26 の町。町と町は**陸路**と**航路**（船）でつながり、道ごとに移動にかかる行動回数（＝移動日数）が決まっている。霊場（7 か所）は絵図に載っているが、まだ入れない
- **少しずつ開放する**: いまは**坂東と東海**（江戸・小田原・甲府・長野と、駿府・浜松・清洲・宇治山田）を開放していて、もののふはこの中だけを旅する。ほかの町は絵図に出すが、道は描かず通れない（`map.json` の `open`）
- **場所は町だけ**（野外の場所はない）。道を 1 行動進むごとに、道の地形に合った物の怪に出会ったり、宝箱を見つけたりする
- **能力**: 弓術・守り・武力・武芸・体力・機動・軍略・見切りの 8 つ。もののふを作るときに、合計 400 をランダムに配る（もののふの ID で決まり、変わらない。0 の能力も 100 を超える能力も出る）。最大 HP ＝ 400 ＋ 6.24 × 体力。弓術が 80 以上なら**射手**（遠間から矢を射る）
- **戦い**: 物の怪とは 1 対 1 のリアルタイムの一騎打ち（0.1 秒刻み、90 秒まで。遠間と近間の 2 つの間合い。[docs/BATTLE.md](docs/BATTLE.md)）。HP は戦いのあとも減ったまま。時間切れなら物の怪は逃げる（お金は入らない）
- **物の怪**: 生息地（地方 × 地形。海は海域）ごとに、7 つの型（弓取り・侍大将・剣豪・名将・猛将・忍び・軍師）の物の怪が 1 体ずつ（陸 25 か所・海 3 か所で 196 体）。能力は型の配分を、7 つの型のもののふと戦ったときに残る HP の平均が 80% になる合計（`season.json` の `types` の `monster_total`）にのばしたもの。倒すと 12 文（`monster_reward`）。陸路で出会うのは、道の両端の町がある地方の、道の地形に住む物の怪、航路ではその海域の物の怪
- **スキル**: 町に着くと道場で、500 文（`season.json` の `skills.price`）でスキルを 1 つ学ぶ（1 日 1 回。払っても旅籠代が残るときだけ）。スキルは「能力 +n（+5〜+20）」か「能力 +n%（+5%〜+30%。もとの能力に対する割合）」で、枠（武器・頭・胴・御守）・能力・値はランダム。枠ごとに 1 つまでで、埋まっていれば、能力が多く上がるときだけ付け替える。射手かどうかは、もとの弓術で決まる（スキルでは変わらない）
- **総当たりの番付**: 毎日の冒険のあと、全員がほかの全員と 2 回ずつ（`combat.duel_bouts`）、HP 満タンから一騎打ちをして、勝ち数で番付を決める（冒険の HP には響かない）
- **最初の町はランダム**: 開放した町のうち 3 つ（`starts`。江戸・小田原・長野）から、もののふごとに決める
- 1 日の**行動回数**は毎日同じ（`world/season.json` の `actions_per_day`、今は 3 回）
- 町に着いても HP は回復しない。依頼を持っていないとき、HP が最大 HP の半分を下回っていれば旅籠で休む（1 行動と 20文で全回復。`season.json` の `inn`・`prep.inn_below`）。店で丸薬を 2 個になるまで買う。丸薬は、戦いのあと HP が 3 割を下回っていたら使う（最大 HP の半分回復。持てるのは 3 個まで）
- 口入れ屋の高札は町ごとに枠の数が決まっていて（`map.json` の `quests_per_day`）、依頼は**毎朝の糶**で決まる（#426）。毎朝、町にいて依頼を持たないもののふが高札から 1 つずつ希望を出し（どれを選ぶかは均等）、重なった依頼はくじで決め、外れたもののふは残りから選び直す。**依頼を受けるのは 1 日 1 回**で、受けるのに行動回数は使わない
- 依頼は**討伐**（町の近くの道で、その道に出る物の怪を指定の数だけ倒し、町に戻って報告する。行き 1 ＋ 討伐 1 ＋ 帰り 1 行動。逃げられ続けるとあきらめて失敗）と**配達**（別の町へ届ける。危ない荷を運んでいる間は、道の物の怪の能力が 1.15 倍・1.3 倍になる）。報酬はお金だけ（`quests.json` の `reward`。★ が多いほど多い）
- 依頼が終わってその日の行動回数が余ったら、町の周りを散策する（散策の表 `stroll_events`。強い物の怪（能力 1.3 倍）と宝箱が多い）
- 町に着いてから 7 日たったら、その日は依頼を受けず、となりの町へ旅に出る（`season.json` の `stay_days_max`）
- 道の出来事は、戦闘・宝箱（丸薬かお金。`road_treasure`、散策は `stroll_treasure`）・景色のどれか（`road_events`）
- 力尽きたら依頼は失敗になり、最後に寄った町で目を覚ます（HP 全回復。お金・丸薬・スキルは減らない。その日はもう行動しない）
- 乱数は「日付＋もののふの ID」を種にするので、もののふごとに展開が違う。同じ日に何度実行しても結果は同じで、その日の分を処理済みなら進めない
- workflow が動かなかった日は、次の実行でさかのぼって 1 日ずつ進める（最大 7 日分）
- 1 人のもののふの更新（状態ファイルが読めないなど）が失敗しても、ほかのもののふは進める（失敗があれば workflow は失敗で終わる）
- レベル制のころの状態は、読み込むときに作り直す（名前・居場所・お金・丸薬・日にち・日誌だけを引き継ぎ、能力は配り直す。[docs/STATE_FORMAT.md](docs/STATE_FORMAT.md)）
- 始めるには、R2 などを用意して、名簿にもののふを書く（[docs/SETUP.md](docs/SETUP.md)）。名簿が空なら、毎日の実行は何もしない

### 世界を広げる（world/ の編集）

| ファイル | 中身 |
|---|---|
| `world/season.json` | もののふの能力の合計と最初のお金・丸薬（`hero`）、戦いの係数と番付の回数（`combat`）、型（`types`。能力の配分と物の怪の強さ）、スキル（`skills`）、物の怪のお金、1 日の行動回数・丸薬・旅籠・宝箱・道の出来事など |
| `world/map.json` | 場所（町・霊場）と道、開放した町（`open`）、最初の町の候補（`starts`）、地図の大きさとベースの地図（`layout`）、地方（`areas`）と海域（`seas`） |
| `world/map-base.svg` | ベースの地図（地形の絵） |
| `tools/worldgen/` | 地図づくりのスクリプト。`python tools/worldgen/make.py` で地形・陸路・航路・行動回数を作り直し、`world/map.json` と `world/map-base.svg` を書き出す |
| `world/monsters.json` | 物の怪（名前・型 `type`・住む地形 `terrain`・地方 `area` か海域 `sea`）。生息地ごとに型を 1 体ずつ 7 体。能力は書かない（型で決まる）。出番待ちの大物・主の名前（`drafts`。ゲームには出ない） |
| `world/quests.json` | 口入れ屋の依頼。1 行動あたりの報酬（`reward`）、レアリティ（`ranks`: ★〜★★★ の出やすさ・報酬の倍率）、共通の依頼（`templates`）、討伐の言葉（`hunts`）、配達の荷と危なさ（`deliveries`）、町ごとの依頼（`towns`。今はない） |

- 参照はすべて ID。編集したら `python -m unittest discover -s tests` で確かめる（`tests/test_world.py` がデータの誤りを調べる）
- データに誤りがあると毎日の実行の Test で止まり、その日の冒険は進まない（壊れたデータで進むことはない）
- 場所を消しても、もののふの状態は壊れない（消えた場所にいるもののふは最初の町に戻り、消えた依頼は取り消す）
- 型の配分や戦いの係数を変えたら、`python tools/battle_sim.py --calibrate` で物の怪の `monster_total` を、`--party elite --calibrate`・`--party boss --calibrate` で大物・主の `elite_total`・`boss_total` を測り直す

| ファイル | 役割 |
|---|---|
| `world/` | 世界のデータ（上の表） |
| `scripts/battle.py` | 一騎打ちのリアルタイム戦闘（[docs/BATTLE.md](docs/BATTLE.md)） |
| `scripts/world.py` | `world/` の読み込みと検証、最短経路の計算、物の怪の能力 |
| `scripts/game.py` | 1 日分の進行（依頼・戦い・道場）、総当たりの番付、もののふの状態の読み書き |
| `scripts/training.py` | 調練（型どうしの勝率、物の怪と戦ったあとの残り HP、大物・主に何人かで勝つ割合）。サイトの調練ページと `tools/battle_sim.py` が使う |
| `scripts/mapsvg.py` | 地図の画像（SVG）を描く。ベースの地図（`layout.background`）があれば一番下に敷く。作り方は [docs/BASE_MAP.md](docs/BASE_MAP.md) |
| `scripts/website.py` | GitHub Pages のサイト（絵図・番付・もののふ・町・口入れ屋・物の怪・手引き・調練・もののふの詳細の HTML）を書き出す（冒険は進めない） |
| `scripts/rpg.py` | 名簿のもののふを 1 日分ずつ進めて（名簿に足したもののふは加える）、総当たりの番付を決め、状態を保存する |
| `scripts/view.py` | もののふの見た目（カードやページに出す文章・番付の並べ方）。状態を読むだけで、ファイルも API も触らない。`rpg.py` と `website.py` の両方から使う |
| `scripts/store.py` | 名簿（`world/roster.json`）の読み込みと検証、もののふの状態・口入れ屋の高札（`.state/`）の読み書き。`rpg.py` と `website.py` の両方から使う |
| `world/roster.json` | もののふの名簿（ID・名前・二つ名・立ち絵・背景） |
| `.state/guild.json`（R2） | 町ごとの口入れ屋の高札（日をまたいで残る。受付中・受注中・達成・失敗） |
| `.state/heroes/<id>.json`（R2） | もののふごとの状態・スキル・日誌・番付（形式は [docs/STATE_FORMAT.md](docs/STATE_FORMAT.md)） |
| `.github/workflows/master-adventure.yml` | 毎日 JST 7:17 に rpg.py を動かし、本番の状態を R2 に保存する（`develop-adventure.yml` は開発のゲーム） |
| `cloudflare/scheduler/` | 毎日 JST 7:17 に、本番と開発の毎日の実行を `workflow_dispatch` で動かす Cloudflare の Worker。GitHub のトークンの期限が近いと `token-expiry.yml` を動かす |
| `.github/workflows/token-expiry.yml` | Worker の GitHub のトークンの期限が近いと、作り直す Issue を作る |
| `.github/workflows/update-game-state.yml` | 毎日の実行の本体（R2 から状態を取得し、rpg.py で進め、R2 に保存する） |
| `.github/actions/r2-state` | ゲームの状態を Cloudflare R2 から取得する・R2 に保存する |
| `.github/workflows/pages.yml` | CI（Ruff のリンター・フォーマット、テスト）と、サイトの公開。PR では CI だけ、master への push と毎日の実行のあとは CI が通ったら（CI と公開は同じコミットで行う） website.py でサイトを書き出して GitHub Pages に公開する。公開（deploy-pages）が一時的に失敗したら、30 秒待って 1 回だけやり直す（Settings → Pages の Source は「GitHub Actions」） |

```sh
python scripts/rpg.py --dry-run --actions 4       # 記録せずに今日の分を試す（行動回数を指定。名簿のもののふで）
python scripts/rpg.py --map-grid /tmp/grid.svg    # 座標の目盛りつきの確認用の地図（場所の pos を決めるときに）
python scripts/website.py /tmp/site               # サイトを書き出す（ブラウザで /tmp/site/index.html を開いて確かめる）
python tools/battle_sim.py                        # 型どうしの勝率の表（強さの調整に使う）
python tools/battle_sim.py --monsters             # 型のもののふが、各型の物の怪と戦ったあとの残り HP
python tools/battle_sim.py --calibrate            # 残り HP が平均 80% になる物の怪の monster_total を探す
python tools/battle_sim.py --party elite         # 型のもののふ 2 人が、各型の大物に勝つ割合（主は --party boss で 3 人）
python tools/battle_sim.py --party elite --calibrate   # 勝つ割合が平均 30% になる大物の elite_total を探す
python tools/battle_sim.py --stats 40,60,70,50,60,40,40,40   # 能力を直に書いたもののふと、型ごとの勝率
```
