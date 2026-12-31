# .state/ のデータ形式

`.state/` 配下のファイルに、どんなデータがどの JSON 構成で入っているかをまとめます。
どの workflow がいつ書き込むかは [DATA_FLOW.md](DATA_FLOW.md) を参照してください。

| ファイル | 書き込み元 | 中身 |
|---|---|---|
| [`members.json`](#membersjson) | `scripts/rpg.py`（実行のたび） | 加わったもののふと、これまでの名前 |
| [`guild.json`](#guildjson) | `scripts/rpg.py`（実行のたび） | 町ごとの口入れ屋の高札（日をまたいで残る。依頼は糶で決まる）と、いちばん新しい糶の結果 |
| [`season.json`](#seasonjson) | `scripts/season.py`（初期化）・`scripts/rpg.py`（切り替え） | 何シーズン目かと、その 1 日目 |
| [`heroes/<id>.json`](#heroesidjson) | `scripts/rpg.py` | もののふごとの状態・スキル・日誌・番付 |

共通の決まり:

- 日付はすべて JST の `YYYY-MM-DD`（文字列）
- インデント（2 スペース）付きの整形済み JSON（UTF-8）で保存する
- リポジトリにはコミットせず、`.state/` の中身を tar.gz にまとめて Cloudflare R2 に置く（[SETUP.md](SETUP.md) の「4. ゲームの状態を R2 に置く」）。
  状態を直すときは R2 の最新を直す（取得して直し、置き換える）
- ここにないファイル（`last-run`・`heroes.json`・`board.json` など）が残っていても、どこからも読まない

---

## members.json

名簿（`world/roster.json`）から加わったもののふの ID と、これまでの名前（最後が今の名前）です。実行のたびに書き換えます。

```json
{"heroes": {"h1": ["GOLD HILDR", "千代"], "h26": ["孫市"]}}
```

- ここにあるのに状態のファイル（`heroes/<id>.json`）がないもののふは、作り直さずに失敗にする（取得やマージで消えた。R2 のスナップショットから戻す）。ここにないもののふは、名簿に足したもののふとして状態を作る
- 名前を変えると、日誌（何人かで戦った「A・Bで○○に挑んだ」）に残る前の名前を、読むたびに今の名前にする。置き換えるのは、名前の区切り（行の頭・「・」・空白のあとから「・」「で」の前まで）でまるごと一致するものだけ。前の名前が別のもののふの名前と同じなら置き換えない
- ファイルがなければ（名簿より前の状態）、状態のファイルがあるもののふを加わったものとし、状態の名前を前の名前として記録する

---

## season.json

シーズンの番号と、その 1 日目のゲームの日付です（#893）。ゲームを初期化すると作られ、シーズンが切り替わるたびに書き換えます（[SEASON.md](SEASON.md)）。

```json
{"number": 1, "start": "2027-01-10"}
```

- 今日が `start` より前なら、どのバッチもゲームを進めません
- 初期化したことのないゲームにはありません（ないまま進みます）。壊れていれば、実行を止めます

---

## guild.json

町ごとの口入れ屋の高札です。全員で共有し、日をまたいで残ります（依頼は糶で決まります）。実行のたびに書き換えます（依頼 1 件を 1 行で書きます）。

| 項目 | 内容 |
|---|---|
| `refreshed` | 町の ID → その町の高札を最後に張り出した回 `"日付#回"`（回は 0〜3。6・12・18・0 時。前の形式の日付だけの値は、その日の 0 回目を済ませたものとして読む） |
| `towns` | 町の ID → 貼られている依頼の一覧。依頼の項目はもののふの `quest` と同じで、下の項目が増える |
| `areas` | 地方の ID → `{"elites": その地方で討たれた大物の数（主が目覚めると 0 に戻す）, "woke": 主が最後に目覚めた日, "bosses": {主の ID: その主が最後に目覚めた日}}`。`bosses` は #828 から（主が何体もいる地方で、いちばん長く眠っているものを選ぶ。前の形式にはなく、なければまだ目覚めていないものとする） |
| `auction` | いちばん新しい糶の結果（行動のバッチが行動ごとに書く。`date`・`slot` がこれから進める行動と違えば、糶をやり直す）。`date`（ゲームの日付）・`slot`（その日の何回目の行動の前の糶か。0 から）・`bidders`（糶に出たもののふの ID）・`won`（もののふの ID → 決まった依頼の ID）・`notes`（もののふの ID → 日誌に書く糶の様子）・`trips`（依頼が決まらなかったもののふの ID → 旅の行き先の町の ID。#806）・`parties`（大物・主の依頼の ID → 受ける人の `members`・`names`。#726 から 1 人。前は組の全員。#606 より前は、組ができたときに決めた戦いの結果 `battle` も持っていた）。形が崩れていたら読むときに捨てる |

| 依頼に増える項目 | 内容 |
|---|---|
| `posted` | 貼られた日（失敗して戻ったときは戻った日） |
| `posted_tick` | 貼られた張り出しの回（日付の通し番号 × 4 ＋ その日の回）。この回から `quest_open_days` 回（キーの名前は days だが、張り出しの回の数）の張り出しの間、受け付ける。ない依頼（前の形式）は `posted` の日の 0 回目とする |
| `status` | `open`（受付中）/ `held`（受注中）/ `done`（達成。大物・主は、負けたときも。#842。次の張り出しではがして新しい依頼を貼る）/ `failed`（失敗。次の行動の糶の前に受付中に戻す。#806） |
| `holder` | 受けたもののふの ID（受付中は null）。大物・主は ID の一覧（#726 から 1 人。前の形式の組は全員） |
| `returned` | 前のもののふが失敗して、受付中に戻った依頼なら true |

依頼の ID は「貼られた日付-町の ID-番号」です（大物・主は「貼られた日付-町の ID-`elite`／`boss`」）。6 時より後の張り出しで貼った依頼は、日付のあとに回が入ります（「日付-回-町の ID-番号」）。
大物・主の依頼（`type` が `elite`・`boss`）は、町の枠とは別に貼り、`foe`（`monsters.json` の `elites`・`bosses` の ID）を持ちます。主は `woke`（目覚めた日）と `woke_tick`（目覚めた張り出しの回。受付はこの回から `open_days` 回の張り出しの間で、受付中に戻っても延びない）も持ちます。受けたもののふがその依頼を持っていない（名簿にいない・状態が戻ったなど）受注中の依頼は、実行の最後に失敗にします（次の行動の糶の前に、受付中に戻ります）。
前の形式（`{"taken": {...}}`）や、消した場合は、新しく貼り直します（受注中のもののふは依頼を続けられますが、高札には出なくなります）。
レベル制のころ（master の v0.6.0）の依頼の `rank`（★）は、高札を読むときと張り出しのときに捨てます（受付中の依頼の報酬は、張り出しのときに今の式で作り直す）。
シーズン・大物・主のあったころの項目（`season`・`elite_kills`・`awake`・`levels`）は、読むときに捨てます。何人かで受ける依頼（`party` が 2 以上）は、今の決まりにないので、はがします。

```json
{
 "refreshed": {"edo":"2026-12-03#1"},
 "towns": {
 "edo": [
  {"type":"deliver","place":"kofu","report":"kofu",…,"id":"2026-12-01-edo-1","posted":"2026-12-01","posted_tick":2959804,"status":"held","holder":"h2","returned":false},
  {"type":"hunt","place":"odawara","report":"edo",…,"id":"2026-12-03-1-edo-0","posted":"2026-12-03","posted_tick":2959813,"status":"open","holder":null,"returned":false}
 ]
 }
}
```

---

## `heroes/<id>.json`

もののふごとの状態です（テキスト RPG は [README](../README.md#もののふの冒険テキスト-rpg)）。`scripts/rpg.py` が行動を進めるたびに上書きします。
世界の設定（MAP・物の怪・依頼）は `world/` にあり、ここにはもののふの状態だけを持ちます。場所・物の怪は `world/` の ID で参照します。

```json
{
  "id": "h1",
  "name": "アリス",
  "stats": {"spi": 64, "guard": 16, "might": 14, "art": 28, "vit": 28, "mob": 93, "wit": 30, "sight": 127},
  "skills": [{"stat": "wit", "kind": "flat", "value": 5}, {"stat": "sight", "kind": "flat", "value": 12}],
  "tactics": ["wall"],
  "goals": ["afterimage", "aegis", "wall", "undying"],
  "day": 130,
  "last_date": "2027-04-09",
  "slots": 5,
  "turn": {"learned": true},
  "hero": {"hp": 520, "gold": 172, "potions": 2},
  "place": "edo",
  "home_town": "edo",
  "road": null,
  "quest": {"type": "hunt", "name": "鎧猪の討伐", "template": "hunt", "town": "edo", "place": "odawara",
            "report": "edo", "monster": "wild_boar", "count": 2, "progress": 1,
            "steps": [["hunt", 1]], "away": 1, "cost": 2, "deadline": null, "reward": {"gold": 72}},
  "taken": ["2027-04-09-1-edo-1"],
  "stay": {"town": "edo", "since": "2027-04-05", "since_tick": 2960304},
  "record": {"kills": 152, "quests_done": 48, "quests_failed": 6, "hunts_done": 28, "delivers_done": 14, "escorts_done": 6,
             "deaths": 7, "skills_learned": 10, "elites_won": 3, "bosses_won": 1, "duel_wins": 520, "duel_losses": 380},
  "slain": {"wild_boar": 30, "wild_dog": 12, "rock_golem": 2, "nue": 1, "den_lord": 1},
  "duel": {"date": "2027-04-08", "rank": 3, "wins": 20, "losses": 9, "of": 30},
  "season": 2,
  "seasons": [{"number": 1, "start": "2027-03-01", "end": "2027-03-30", "rank": 5, "of": 30,
               "record": {"kills": 410, "…": 0}, "slain": {"wild_boar": 60}}],
  "last": {"date": "2027-04-09", "actions": 5, "events": ["鎧猪を倒した（8秒）", "…"]},
  "journal": [{"date": "2027-04-09", "actions": 5, "text": "鎧猪を倒した（8秒） / …"},
              {"date": "2027-04-08", "actions": 12, "text": "… / 総当たりの番付: 3 位（20 勝 9 敗）"}]
}
```

| 項目 | 中身 |
|---|---|
| `id` / `name` | もののふの ID と名前（名前は名簿 `world/roster.json` のもの。読むたびに名簿に合わせる） |
| `stats` | もとの 8 つの能力（気力 `spi`・防御 `guard`・武力 `might`・武芸 `art`・体力 `vit`・機動 `mob`・軍略 `wit`・見切 `sight`）。整数で、合計は `world/season.json` の `hero.total`（400）。もののふの ID で決まり（`game.random_stats`）、変わらない |
| `skills` | 特性の一覧（`season.json` の `skills.size`（4）まで。同じ特性が重なってもよい）。特性は `{"stat": 能力, "kind": "flat", "value": n}`（能力 +n）。前の形式の `"kind": "rate"`（もとの能力の +n%。#748 でなくした）は、読み込むときに `flat` に直す |
| `tactics` | 覚えた戦法の ID（覚えた順。`season.json` の `tactics.list`）。読み込むときに、作り直した戦法を読み替え（看破 `insight` → 呪縛 `hex`、調息 `focus` → 鼓舞 `rally`。#683。`game.RENAMED_TACTICS`）、今の world/ にない戦法と重なりを外す。戦法/禁呪の枠の数（戦法 4・禁呪 2。#703）は `season.json` の `tactics.size` で、状態には書かない。#703 より前に枠の数を超えて覚えていた分も外さない |
| `tactic_declined` | 枠が埋まっていて、入れ替えても強くならず覚えなかった戦法/禁呪と、入れ替えて外した戦法/禁呪（`{戦法: そのときの特性・戦法/禁呪・加護の印}`。#703）。形は `blessing_declined` と同じ。なければ `{}` |
| `goals` | 目標の戦法の ID（選んだ順に 4 つ。`game.choose_goals`。#776）。もとの能力だけで決まるので、1 度だけ決める。`null` は、まだ決めていない（#776 より前の状態と、名簿に加わったばかりのもののふ）。毎日の実行が、1 回に 5 人まで決める（`rpg.GOALS_PER_RUN`）。今の world/ で選べない戦法が入っていたり、数が足りなければ、読み込むときに `null` に戻す |
| `blessings` | 持っている加護（地方・海域の ID。`season.json` の `blessings.list`。`blessings.size`（2）まで。#660）。読み込むときに、今の world/ にない加護と重なりと、枠を超えた分を外す。#660 より前の状態にはなく、空にする |
| `blessing_declined` | 枠が埋まっていて、入れ替えても強くならず受けなかった加護と、入れ替えて外した加護（`{加護: そのときの特性・戦法/禁呪・加護の印（JSON の文字列）}`）。どれかが変わるまでは、その加護を試さない（調練を何度も回さないため）。印の頭に `4:` を付ける（`game.MARK_HEAD`。比べ方を変えたら進める。#684・#771・#776）。頭の違う印（前の比べ方のもの）は読み込むときに外す。なければ `{}` |
| `day` | 今のシーズンで進めた日数 |
| `last_date` | 最後に進めた日（ゲームの日付。JST の 6 時に始まる）。この日より前の日付では進めない |
| `slots` | `last_date` の日に済ませた行動の数（0〜`actions_per_day`。同じ日に再実行しても、済んだ行動は進めない）。ない状態（前の形式）は、`last_date` の日を済ませたものとして読む |
| `turn` | 張り出しの回ごとの目印（`learned` 道場で学んだ・`tactic_learned` 戦法/禁呪を覚えた・`blessed` 加護を受けた（受けなかったときも）・`reported` 依頼を報告した・`strolled` 散策した。値は `true`）。張り出しの回の始めに消す |
| `hero` | 今の生命 `hp`・お金 `gold`（文。どの町でも使える。依頼で入り、道場・旅籠・丸薬に使うと減る）・持っている丸薬の数 `potions`（0〜`potion.keep`）。最大生命や戦いの能力は書かず、`stats` と `skills` からその場で作る（`game.stats`） |
| `place` | 今いる町の ID（道の途中なら出発した町） |
| `home_town` | 最後に寄った町（力尽きたらここで、生命 1 で目を覚ます） |
| `road` | 道を進んでいる途中なら `{"to": 行き先の町, "left": 残りの行動回数}`、町にいれば `null` |
| `quest` | 受けている依頼（なければ `null`）。`type` は `hunt`（討伐）/ `deliver`（配達）/ `escort`（護衛。送る人は `who`。#761）/ `patrol`（となりの町への旅。報酬なし）/ `elite`（大物）/ `boss`（主）。`place` が目的地、`report` が報告する町（旅は `null`）、`progress` / `count` が進み具合、`cost` が必要な行動回数、`reward` が報酬 `{"gold": 値}`（お金。`town` は依頼を出した町）。討伐は `steps`（残りの段取り）と `away`（町から何行動離れているか。絵図に描く位置）、`giveup`（逃げられ続けてあきらめた。`progress` は `count` になるが、失敗になる）、`credited`（目当ての数を倒して達成にした。報酬と記録は受け取り済み。#732 より前に倒して帰り道にいた討伐にはなく、町に戻ったときに達成にする）、配達は `danger`（危なさ。道の物の怪の能力の倍率）と `cargo`（荷）。大物・主は `foe`（相手）、`members`（受けた人の ID の一覧。#726 から 1 人で、前の形式の 2〜3 人の組も読み込んで最後まで進める）、`allies`（ほかのメンバーの名前。1 人なら空）、`battle`（「戦い」の行動の前に決まった戦いの結果 `{"win", "time", "timeout", "hp": このもののふの戦いのあとの生命, "allies": 一緒に戦った人の名前}`。決まるまではない。#606 より前に受けた依頼は、組ができた糶で決まった結果を持ち、`allies` はない）、`credited`（勝って討った扱いにした。報酬などは受け取り済みで、帰り道で力尽きても失敗にしない。#606）、`steps`（`go`・`fight`・`back` の残りの段取り）と `away`。報酬はお金（`reward` が `{"gold": 値}`。#574 より前に受けた依頼の `skill`・`art` は使わない）。はじめて討った相手なら、その型の要の能力が上がる（#703。`slain` から数えるので、状態には書かない） |
| `taken` | この行動で受けた依頼の ID（同じ依頼を 2 度受けないために使う。行動ごとに消す） |
| `stay` | 今の町に着いた日 `{"town": 町, "since": 日付, "since_tick": 着いた張り出しの回}`。着いた回から、`season.json` の `stay_periods` 回（全員同じ）の張り出しがたったら旅に出る（`since_tick` のない状態は `since` の日の 0 回目とする） |
| `record` | 今のシーズンの成績（シーズンのないゲームでは、はじめからの通算。倒した物の怪・依頼の達成と失敗・討伐・配達・護衛ごとの達成・力尽きた回数・道場で学んだ特性の回数 `skills_learned`・大物と主を討った数 `elites_won`・`bosses_won`・総当たりの番付で勝った・負けた回数 `duel_wins`・`duel_losses`（シーズンのないゲームでは 2026-12-19 から数える）） |
| `slain` | 今のシーズンに倒した物の怪と、討った大物・主（`monsters.json` の `monsters`・`elites`・`bosses` の ID → 回数）。物の怪は勝った回数（強い物の怪も同じ ID。逃げられたら数えない）で、2026-12-16 より前の討伐は数えていないので、合計は `record.kills` より少ないことがある。物の怪と大物・主の ID は重ならない（world のチェック） |
| `duel` | 最後の総当たりの番付 `{"date", "rank", "wins", "losses", "of"（その日の人数）}`（まだなければ `null`） |
| `season` | 何シーズン目の状態か（#894。シーズンのないゲームでは `null`） |
| `seasons` | 終わったシーズンの成績（古い順。消さない）。`number` 番号、`start`・`end` 1 日目と最後の日、`rank` 順位（切り替えのときに読めなかったら `null`）、`of` その人数、`record`・`slain` そのシーズンの成績と討伐数（形は上と同じ）。番号や日付の壊れた行は、読み込むときに外す |
| `inbox` | 次に進めるときに、その日の出来事の最初に入れて消すお知らせ（決まりが変わった、など） |
| `last` | 最後に進めた日の結果（`date` は進めた日、`actions` はその日に済ませた行動の数、`events` は出来事。番付のあとに、総当たりの番付の順位が入る） |
| `journal` | 日誌。新しい順に直近 30 日分（`JOURNAL_DAYS`） |

- workflow が動かなかった日の進め方は、[DATA_FLOW.md](DATA_FLOW.md) の「バッチが抜けた・遅れたとき」に書きます（`last_date`・`slots` から、残りの行動を決めます）。
- 読み込むときに、足りない項目は初期値で補います。壊れたスキル・成績の値は外し、`world/` から消えた場所にいれば最初の町に戻し、
  消えた場所・町・物の怪を参照する依頼は取り消します（日誌に知らせを残す）。
- 力尽きたあとの休みの残り `rest`（#611）は、読み込むときに捨てます（休みは #842 でなくした）。`quest` の `steps` に残る帰り道（`back`）は歩かず、次の行動で町に戻って終わります
- 最高の番付の順位 `best_rank` は、読み込むときに捨てます（#894 でやめた）
- 気質のあったころの `temper`・`temper_dealt`（#559・#564）は、読み込むときに捨てます（気質は #680 でやめた）。
- `hero.potions` がない・壊れている状態は 0 に、`potion.keep` を超えていれば `keep` にします（#620）。`hero.gold` が負や整数でなければ 0 にします。
- `stats` がない・合計が違う状態（レベル制のころの状態。本番（master）の v0.6.0 の状態は、次のリリースのあと初めて読むときにここを通る）は、読み込むときに新しい形式で作り直します。引き継ぐのは名前・居場所（開放した町なら）・最後に寄った町・`day`・`last_date`・日誌で、能力は配り直し、生命は満タンにします（レベル・武具・特性・シーズンの記録は捨てる）。次の日の日誌に、決まりが変わったことを書きます。

---

## 読み方の例

```python
import json

with open(".state/heroes/h1.json", encoding="utf-8") as f:
  state = json.load(f)
hero = state["hero"]
print(f"{state['day']}日目 生命 {hero['hp']} 番付 {(state['duel'] or {}).get('rank', '-')} 位")
print("お金:", hero.get("gold", 0), "文")
print("能力:", state["stats"])
print("戦法:", state.get("tactics", []))
print("特性:", state["skills"])
```
