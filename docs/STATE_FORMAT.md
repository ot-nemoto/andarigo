# .state/ のデータ形式

`.state/` 配下のファイルに、どんなデータがどの JSON 構成で入っているかをまとめます。
どの workflow がいつ書き込むかは [DATA_FLOW.md](DATA_FLOW.md) を参照してください。

| ファイル | 書き込み元 | 中身 |
|---|---|---|
| [`members.json`](#membersjson) | `scripts/rpg.py`（毎日の実行） | 加わったもののふと、これまでの名前 |
| [`guild.json`](#guildjson) | `scripts/rpg.py`（毎日の実行） | 町ごとの口入れ屋の高札（日をまたいで残る。依頼は糶で決まる）と、その日の糶の結果 |
| [`heroes/<id>.json`](#heroesidjson) | `scripts/rpg.py` | もののふごとの状態・スキル・日誌・番付 |

共通の決まり:

- 日付はすべて JST の `YYYY-MM-DD`（文字列）
- インデント（2 スペース）付きの整形済み JSON（UTF-8）で保存する
- リポジトリにはコミットせず、`.state/` の中身を tar.gz にまとめて Cloudflare R2 に置く（[SETUP.md](SETUP.md) の「4. ゲームの状態を R2 に置く」）。
  状態を直すときは R2 の最新を直す（取得して直し、置き換える）
- 以前は最終実行日を `last-run` に書いていた（keepalive のコミット）。今は書かず、どこからも読まない（#325）。前の状態に残っていても使わない
- 以前はもののふの一覧を `heroes.json` に持っていた（登録・引退）。今は名簿（`world/roster.json`）で代え、どこからも読まない（#328）。前の状態に残っていても使わない
- 以前は番付の Gist の ID と URL を `board.json` に持っていた。Gist をやめたので、今は書かず、どこからも読まない（#331）。前の状態に残っていても使わない

---

## members.json

名簿（`world/roster.json`）から加わったもののふの ID と、これまでの名前（最後が今の名前）です。毎日の実行で書き換えます（#328）。

```json
{"heroes": {"h1": ["GOLD HILDR", "千代"], "h26": ["孫市"]}}
```

- ここにあるのに状態のファイル（`heroes/<id>.json`）がないもののふは、作り直さずに失敗にする（取得やマージで消えた。R2 のスナップショットから戻す）。ここにないもののふは、名簿に足したもののふとして状態を作る
- 名前を変えると、日誌（何人かで戦った「A・Bで○○に挑んだ」）に残る前の名前を、読むたびに今の名前にする。置き換えるのは、名前の区切り（行の頭・「・」・空白のあとから「・」「で」の前まで）でまるごと一致するものだけ。前の名前が別のもののふの名前と同じなら置き換えない
- ファイルがなければ（#328 より前の状態）、状態のファイルがあるもののふを加わったものとし、状態の名前を前の名前として記録する

---

## guild.json

町ごとの口入れ屋の高札です。全員で共有し、日をまたいで残ります（依頼は糶で決まります）。毎日の実行で書き換えます（依頼 1 件を 1 行で書きます）。

| 項目 | 内容 |
|---|---|
| `refreshed` | 町の ID → その町の高札を最後に張り出した回 `"日付#回"`（回は 0〜3。6・12・18・0 時。#612。前の形式の日付だけの値は、その日の 0 回目を済ませたものとして読む） |
| `towns` | 町の ID → 貼られている依頼の一覧。依頼の項目はもののふの `quest` と同じで、下の項目が増える |
| `areas` | 地方の ID → `{"elites": その地方で討たれた大物の数（主が目覚めると 0 に戻す）, "woke": 主が最後に目覚めた日}` |
| `auction` | いちばん新しい糶の結果（#610。行動のバッチが行動ごとに書く。`date`・`slot` がこれから進める行動と違えば、糶をやり直す）。`date`（ゲームの日付）・`slot`（その日の何回目の行動の前の糶か。0 から。#612）・`bidders`（糶に出たもののふの ID）・`won`（もののふの ID → 決まった依頼の ID）・`notes`（もののふの ID → 日誌に書く糶の様子）・`parties`（大物・主の依頼の ID → 組の `members`・`names` と、組ができたときに決めた戦いの結果 `battle`）。形が崩れていたら読むときに捨てる |

| 依頼に増える項目 | 内容 |
|---|---|
| `posted` | 貼られた日（失敗して戻ったときは戻った日） |
| `posted_tick` | 貼られた張り出しの回（日付の通し番号 × 4 ＋ その日の回。#612）。この回から `quest_open_days` 回の張り出しの間、受け付ける。ない依頼（#612 より前）は `posted` の日の 0 回目とする |
| `status` | `open`（受付中）/ `held`（受注中）/ `done`（達成。次の張り出しではがして新しい依頼を貼る）/ `failed`（失敗。次の張り出しで受付中に戻す） |
| `holder` | 受けたもののふの ID（受付中は null）。大物・主は組の全員の ID の一覧 |
| `returned` | 前のもののふが失敗して、受付中に戻った依頼なら true |

依頼の ID は「貼られた日付-町の ID-番号」です（大物・主は「貼られた日付-町の ID-`elite`／`boss`」）。6 時より後の張り出しで貼った依頼は、日付のあとに回が入ります（「日付-回-町の ID-番号」。#612）。
大物・主の依頼（`type` が `elite`・`boss`）は、町の枠とは別に貼り、`foe`（`monsters.json` の `elites`・`bosses` の ID）を持ちます。主は `woke`（目覚めた日）と `woke_tick`（目覚めた張り出しの回。受付はこの回から `open_days` 回の張り出しの間で、失敗して戻っても延びない。#612）も持ちます。受けたもののふがその依頼を持っていない（名簿にいない・状態が戻ったなど）受注中の依頼は、実行の最後に失敗にします（次の張り出しで、受付中に戻ります）。
前の形式（`{"taken": {...}}`）や、消した場合は、新しく貼り直します（受注中のもののふは依頼を続けられますが、高札には出なくなります）。
信頼のあったころ（#558〜#588）の依頼は、高札を読むときと朝に貼り替えるときに、報酬 `{"trust": n}` を同じ額の `{"gold": n}` にし（受付中なら、朝に今の式で作り直す）、`rank`（★）は捨てます。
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

もののふごとの状態です（テキスト RPG は [README](../README.md#もののふの冒険テキスト-rpg)）。`scripts/rpg.py` が毎日 1 日分進めて上書きします。
世界の設定（MAP・物の怪・依頼）は `world/` にあり、ここにはもののふの状態だけを持ちます。場所・物の怪は `world/` の ID で参照します。

```json
{
  "id": "h1",
  "name": "アリス",
  "stats": {"spi": 64, "guard": 16, "might": 14, "art": 28, "vit": 28, "mob": 93, "wit": 30, "sight": 127},
  "temper": "seeker",
  "temper_dealt": true,
  "skills": [{"stat": "wit", "kind": "flat", "value": 5}, {"stat": "sight", "kind": "rate", "value": 20}],
  "tactics": ["wall"],
  "day": 130,
  "last_date": "2027-04-09",
  "hero": {"hp": 520, "gold": 172},
  "place": "edo",
  "home_town": "edo",
  "road": null,
  "quest": {"type": "hunt", "name": "鎧猪の討伐", "template": "hunt", "town": "edo", "place": "odawara",
            "report": "edo", "monster": "wild_boar", "count": 2, "progress": 1,
            "steps": [["hunt", 1], ["back", 1]], "away": 1, "cost": 3, "deadline": null, "reward": {"gold": 72}},
  "taken": ["2027-04-09-edo-1"],
  "stay": {"town": "edo", "since": "2027-04-05"},
  "record": {"kills": 152, "quests_done": 48, "quests_failed": 6, "hunts_done": 28, "delivers_done": 20,
             "deaths": 7, "skills_learned": 10, "elites_won": 3, "bosses_won": 1, "duel_wins": 520, "duel_losses": 380},
  "slain": {"wild_boar": 30, "wild_dog": 12, "rock_golem": 2, "nue": 1, "den_lord": 1},
  "duel": {"date": "2027-04-09", "rank": 3, "wins": 40, "losses": 18, "of": 30},
  "best_rank": 1,
  "last": {"date": "2027-04-09", "actions": 3, "events": ["鎧猪を倒した（8秒）", "…"]},
  "journal": [{"date": "2027-04-09", "actions": 3, "text": "鎧猪を倒した（8秒） / …"}]
}
```

| 項目 | 中身 |
|---|---|
| `id` / `name` | もののふの ID と名前（名前は名簿 `world/roster.json` のもの。読むたびに名簿に合わせる） |
| `stats` | もとの 8 つの能力（気力 `spi`・防御 `guard`・武力 `might`・武芸 `art`・体力 `vit`・機動 `mob`・軍略 `wit`・見切 `sight`）。整数で、合計は `world/season.json` の `hero.total`（400）。もののふの ID で決まり（`game.random_stats`）、変わらない。#580 より前の弓術 `bow` は、読み込むときに気力 `spi` として読む |
| `temper` | 気質（`world/season.json` の `tempers` の ID。地元 `local`・行商 `merchant`・腕試し `bold`・求道 `seeker`）。依頼の選び方と町にいる日数が変わる（#559）。毎日の実行で、名簿のもののふの間で人数がそろうように配り（`game.deal_tempers`。#564）、配ったら変えない。気質のない状態・消えた気質は、読み込むときに仮に ID から付け（`game.temper_of`）、配り直す |
| `temper_dealt` | 名簿のもののふの間で気質を配ったか（`true` なら、もう変えない。#564） |
| `skills` | 特性の一覧（`season.json` の `skills.size`（4）まで。同じ特性が重なってもよい。#576）。特性は `{"stat": 能力, "kind": "flat"（+n）か "rate"（もとの能力の +n%）, "value": n}`。#576 より前の枠ごとの形（`{"weapon": …, "head": …, "body": …, "charm": …}`）は、読み込むときに武器・頭・胴・御守の順の一覧にする（空の枠は詰める） |
| `tactics` | 覚えた戦法の ID（覚えた順。`season.json` の `tactics.list`。#574・#578）。読み込むときに、今の world/ にない戦法と重なりを外す。戦法の枠の数は書かず、`slain` の大物・主の種類の数からその場で数える |
| `day` | 進めた日数 |
| `last_date` | 最後に進めた日（ゲームの日付。JST の 6 時に始まる）。この日より前の日付では進めない |
| `slots` | `last_date` の日に済ませた行動の数（0〜`actions_per_day`。同じ日に再実行しても、済んだ行動は進めない。#611）。ない状態（#611 より前）は、`last_date` の日を済ませたものとして読む |
| `turn` | 張り出しの回ごとの目印（`learned` 道場で学んだ・`tactic_learned` 戦法を覚えた・`reported` 依頼を報告した・`strolled` 散策した。値は `true`）。張り出しの回の始めに消す（#612） |
| `rest` | 力尽きたあと、休む残りの行動の数（`fall_rest` から数える） |
| `hero` | 今の生命 `hp`・お金 `gold`（文。どの町でも使える。依頼で入り、道場・旅籠・丸薬に使うと減る。#588・#620）・持っている丸薬の数 `potions`（0〜`potion.keep`。#620）。最大生命や戦いの能力は書かず、`stats` と `skills` からその場で作る（`game.stats`） |
| `place` | 今いる町の ID（道の途中なら出発した町） |
| `home_town` | 最後に寄った町（力尽きたらここで、生命 1 で目を覚ます） |
| `road` | 道を進んでいる途中なら `{"to": 行き先の町, "left": 残りの行動回数}`、町にいれば `null` |
| `quest` | 受けている依頼（なければ `null`）。`type` は `hunt`（討伐）/ `deliver`（配達）/ `patrol`（となりの町への旅。報酬なし）/ `elite`（大物）/ `boss`（主）。`place` が目的地、`report` が報告する町（旅は `null`）、`progress` / `count` が進み具合、`cost` が必要な行動回数、`reward` が報酬 `{"gold": 値}`（お金。`town` は依頼を出した町）。討伐は `steps`（残りの段取り）と `away`（町から何行動離れているか。絵図に描く位置）、配達は `danger`（危なさ。道の物の怪の能力の倍率）と `cargo`（荷）。大物・主は `foe`（相手）、`members`（組の全員の ID）、`allies`（ほかのメンバーの名前）、`battle`（朝に決まった戦いの結果 `{"win", "time", "timeout", "hp": このもののふの戦いのあとの生命}`）、`steps`（`go`・`fight`・`back` の残りの段取り）と `away`。報酬はお金（`reward` が `{"gold": 値}`。#574 より前に受けた依頼の `skill`・`art` は使わない）。はじめて討った相手なら、戦法の枠が 1 つ開く |
| `taken` | この行動の前に受けた依頼の ID（同じ依頼を 2 度受けないために使う。行動ごとに消す。#612） |
| `stay` | 今の町に着いた日 `{"town": 町, "since": 日付, "since_tick": 着いた張り出しの回}`。着いた回から、気質の `stay_days` 回（目指す町の外では `away_days` 回）の張り出しがたったら旅に出る（#612。`since_tick` のない状態は `since` の日の 0 回目とする） |
| `record` | これまでの成績（倒した物の怪・依頼の達成と失敗・討伐と配達ごとの達成・力尽きた回数・道場で学んだ特性の回数 `skills_learned`・大物と主を討った数 `elites_won`・`bosses_won`・総当たりの番付で勝った・負けた回数の通算 `duel_wins`・`duel_losses`（#597 から数える。団体戦の `team_wins`・`team_losses`（#560）は、読み込むときに捨てる）） |
| `slain` | 倒した物の怪と、討った大物・主（`monsters.json` の `monsters`・`elites`・`bosses` の ID → 回数）。物の怪は勝った回数（強い物の怪も同じ ID。逃げられたら数えない）で、#556 より前の討伐は数えていないので、合計は `record.kills` より少ないことがある。物の怪と大物・主の ID は重ならない（world のチェック） |
| `duel` | 最後の総当たりの番付 `{"date", "rank", "wins", "losses", "of"（その日の人数）}`（まだなければ `null`） |
| `best_rank` | これまでの最高の番付の順位（まだなければ `null`） |
| `inbox` | 次に進めるときに、その日の出来事の最初に入れて消すお知らせ（決まりが変わった、など） |
| `last` | 最後に進めた日の結果（`date` は進めた日、`actions` はその日の行動回数、`events` は出来事。最後に総当たりの番付の順位が入る） |
| `journal` | 日誌。新しい順に直近 30 日分（`JOURNAL_DAYS`） |

- workflow が動かなかった日は、次の実行で `last_date` の翌日から 1 日ずつ進めます（最大 7 日分。`CATCH_UP_DAYS`）。
- 読み込むときに、足りない項目は初期値で補います。壊れたスキル・成績の値は外し、`world/` から消えた場所にいれば最初の町に戻し、
  消えた場所・町・物の怪を参照する依頼は取り消します（日誌に知らせを残す）。
- 食料・満腹のあったころ（#599 より前）の状態は、`hero.food`・`hero.full` を捨てます（どれかがあれば、日誌にお知らせを残す）。`hero.potions` がない・壊れている状態は 0 に、`potion.keep` を超えていれば `keep` にします（#620）。大物・主の依頼の `battle.used`（使った丸薬。#594〜#599）も捨てます。
- 町ごとの信頼のあったころ（#558〜#588）の状態は、`trust` の正の整数を合わせて `hero.gold` に足し、`trust` を消します（日誌にお知らせを残す）。受けている依頼の報酬 `{"trust": n}` は同じ額の `{"gold": n}` にし、`rank`（★）は捨てます。`hero.gold` が負や整数でなければ 0 にします。
- 弓術のあったころ（#580 より前）の状態は、能力の `bow` と特性の能力 `bow` を `spi`（気力）に、戦法の連射 `rapid` を不撓 `tenacity` に読み替えます（値はそのまま。`game.bow_era`。日誌にお知らせを残す）。
- 戦法を作り直す前（#584 より前）の状態は、覚えていた戦法を新しい戦法に読み替えます（不撓 `tenacity` → 調息 `focus`、威圧 `awe` → 受太刀 `parry`、先駆け `swift` → 残影 `afterimage`、目くらまし `dazzle` → 看破 `insight`、息吹 `breath` → 猛進 `charge`、返し刃 `riposte` → 連撃 `combo`、鼓舞 `rally` → 結界 `barrier`、采配 `command` → 甘露 `nectar`。不屈・鉄壁はそのまま。`game.rename_tactics`。日誌にお知らせを残す）。連射 `rapid` は不撓を経て調息になります。
- `stats` がない・合計が違う状態（レベル制のころの状態）は、読み込むときに新しい形式で作り直します。引き継ぐのは名前・居場所（開放した町なら）・最後に寄った町・`day`・`last_date`・日誌で、能力は配り直し、生命は満タンにします（レベル・武具・特性・シーズンの記録は捨てる）。次の日の日誌に、決まりが変わったことを書きます。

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
