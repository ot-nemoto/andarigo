"""一騎打ちのリアルタイム戦闘（気力版。#580）。

能力は 8 つ（気力・防御・武力・武芸・体力・機動・軍略・見切）。時間は 0.1 秒刻みで進み、両者はそれぞれ自分の
攻撃間隔で同時に動く。始まって approach 秒で近間に入り、斬り合う（遠間と射手はない）。
時間がたつと、防御・武力・武芸・機動・軍略・見切が落ちる（疲れ）。気力が高いほど落ち方がゆるい（体力と気力は落ちない）。
係数は season.json の combat.coef（DEFAULT_COEF と同じ形）。計算式は docs/BATTLE.md を参照。

もののふは HP を戦いのあとも持ち越すので、始まりの HP を渡せる（渡さなければ最大 HP から）。

大物・主とは fight_party で戦う（#726 から 1 人で挑む。前の形式の 2〜3 人の組は、組の全員で同時に戦う）。
大物・主の HP は foe_hp 倍、疲れ方は party_fade 倍で、何人かで戦うときの大物の狙いは e^(taunt×(防御 + 体力)/100) の重みの抽選で、守りの固いもののふほど狙われやすい（#681）。3 秒（retarget）ごとに引き直す（#693）。

戦法の効き方（ARTS。#566 の技を #574 で戦法に）は、fighter の arts（{効き方: 効き}）で渡す。戦法は season.json の tactics
（主の戦法は禁呪。#582）。効きは持ち主の能力に比例する（#584 は元の大物・主の型の要の能力に合わせた。#683 からの呪縛・鼓舞・影縫・護法と
仁王（#767 で作り直した）は、別の能力で決める）。fighter を作るとき、戦い始めの能力で数に直して fx に持つ。
"""

from __future__ import annotations

import math
import random

STATS = ("spi", "guard", "might", "art", "vit", "mob", "wit", "sight")
STAT_NAMES = {
  "spi": "気力",
  "guard": "防御",
  "might": "武力",
  "art": "武芸",
  "vit": "体力",
  "mob": "機動",
  "wit": "軍略",
  "sight": "見切",
}
FADE = ("guard", "might", "art", "mob", "wit", "sight")  # 疲れで落ちる能力（体力と気力は落ちない）

# 戦法の効き方（#584。元の大物・主の型の要の能力に合わせる。呪縛・鼓舞・影縫・護法・仁王は別の能力）。効き（value）の意味（能力は持ち主の、戦い始めの能力）:
#   undying    不屈   戦いに 1 度、倒れる一撃を value×(体力＋機動)÷2 の割合で耐え、最大 HP の 30% で踏みとどまる
#                     （一撃を受ける前の HP のほうが少なければ、その HP のまま。#771）
#   charge     猛進   一撃が (1 + value×((体力＋機動)÷2 − 40)) 倍（40 より下なら効かない）
#   parry      返刃   相手の一撃をガードしたら、自分の一撃（相手の防御で減る）× value×防御 で斬り返す
#   afterimage 残影   かわしたときの反撃が (1 + value×見切) 倍
#   combo      連撃   一撃が当たったら（ガードされずに）、value×武芸 の割合でもう一撃（同じ重さ。かわされず、ガードもされない）
#   wall       鉄壁   受ける一撃（ガードして通る分・返刃も）が (1 − value×((防御＋見切)÷2 − 40)) 倍（反撃は変わらない）
#   barrier    結界   組の全員が受ける一撃（鉄壁と同じ分）が (1 − value×(防御＋見切)÷2) 倍（禁呪。#683 で、防御・見切を上げるのをやめた）
#   nectar     甘露   組の全員の疲れ方が value×(気力＋体力)÷2 の割合だけゆるく、1 秒ごとに最大 HP の
#                     value÷75×(気力＋体力)÷2 の割合だけ戻る（禁呪）
#   hex        呪縛   相手の武力・武芸が value×(気力＋機動)÷2 の割合だけ下がる（組にも効く。#681。#683 で看破を作り直した）
#   rally      鼓舞   組の全員の一撃が (1 + value×(気力＋機動)÷2) 倍（組にも効く。#681。#683 で調息を作り直した）
#   cover      仁王   受ける一撃（鉄壁と同じ分）が (1 − value×(防御＋体力)÷2 × 減った生命の割合) 倍
#                     （#767。前は、組で狙いのくじの重みを増やす「かばう」。#693）
#   guile      虚実   自分の一撃がかわされる割合が (1 − value×(武芸＋軍略)÷2) 倍（#767）
#   bind       影縫   相手の攻撃間隔が (1 + value×(気力＋機動)÷2) 倍（組にも効く。#767）
#   aegis      護法   戦いの初めに、最大 HP の value×(気力＋機動)÷2 の割合の守りが付き、受けるダメージを先に引き受ける
#                     （反撃の分も。その戦いの間だけ。組にも効く。#767）
#   daze       幻惑   自分の一撃がガードされる割合が (1 − value×(武芸＋軍略)÷2) 倍（#809）
#   grit       反骨   相手の一撃をガードしたら、次の自分の一撃が (1 + value×(防御＋見切)÷2) 倍（重ねて貯めない。#809）
#   bleed      裂傷   一撃が当たったら（ガードされずに）、そのダメージの value×(武芸＋武力)÷2 の割合を、傷として
#                     BLEED_TIME 秒かけて与える（新しい傷は、残りに足して数え直す。#809）
#   swift      空蝉   相手の一撃をかわしたら、自分の次の一撃までの待ちと、その一撃がかわされる割合が
#                     (1 − value×(見切＋機動)÷2) 倍（#809）
#   leech      吸命   自分の一撃で減らした相手の HP の value×(武力＋防御)÷2 の割合だけ、HP が戻る（禁呪。持ち主だけ。#809）
#   dread      威圧   相手の初めの DREAD_HITS 撃（かわしたもの・ガードしたものも数える）が (1 − value×(気力＋見切)÷2) 倍
#                     （反撃は変わらない。組では一番大きいものだけ。#828）
#   blitz      縮地   間合いを value×(機動＋武芸)÷2 秒早く詰め、相手が近間に入る（approach）前から攻める（#828）
#   foxfire    瘴気   一撃が当たる（ガードされずに）たびに、相手の疲れ方が value×(気力＋軍略)÷2 ずつ速くなる
#                     （足し合わせて TIRE_MAX まで。その戦いの間だけ。禁呪。持ち主だけ。#828）
#   discern    看破   自分の一撃がガードされる割合のうち、value×(武芸＋軍略)÷2 の割合が、読み打ちに変わる（#834）
#   torrent    奔流   一撃が続けて当たる（ガードされずに）たびに、次の一撃までの待ちが value×(体力＋機動)÷2 ずつ縮む
#                     （TORRENT_MAX まで。かわされるかガードされると、数え直し。#834）
#   pursuit    追討   相手の HP が減っているほど、一撃が重い（減った割合 × value×(武力＋武芸)÷2。#834）
#   dream      夢幻   一撃が当たる（ガードされずに）と、value×(見切＋機動)÷2 の割合で相手が眠り、次の一撃までの待ちが
#                     DREAM_DELAY 秒のびる（次に攻めるまで、重ねて眠らない。禁呪。持ち主だけ。#834）
#   twin       双腕   一撃がかわされるかガードされると、value×(武力＋武芸)÷2 の割合で、すぐに打ち直す
#                     （TWIN_MAX まで。打ち直しは、かわされず、ガードされない。禁呪。持ち主だけ。#838）
#   mirror     水鏡   相手の一撃（ガードして通る分も）で減った自分の HP の value×(軍略＋気力)÷2 の割合を、相手に返す
#                     （反撃・返刃・裂傷の傷は返さない。返したダメージは、軽くならない。#847）
#   grudge     執念   自分の HP が減っているほど、一撃が重い（減った割合 × value×(気力＋体力)÷2。#847）
#   sunder     破甲   一撃が当たる（ガードされずに）たびに、相手の防御が value×(武力＋防御)÷2 の割合ずつ下がる
#                     （足し合わせて SUNDER_MAX まで。その戦いの間だけ。#847）
#   ambush     不意   自分の初めの AMBUSH_HITS 撃（かわされたもの・ガードされたものも数える）が (1 + value×(武芸＋軍略)÷2) 倍（#847）
#   hydra      九首   攻めるたびに（かわされても、ガードされても）、一撃が value×(体力＋機動)÷2（HYDRA_MAX まで）ずつ重くなる
#                     （HYDRA_HEADS 回ぶんまで。その戦いの間だけ。禁呪。持ち主だけ。#847）
#   morph      化身   相手の一撃を受けると（ガードしたときも）、次に受ける一撃をかわす割合が上がる。残りの割合のうち value×(見切＋機動)÷2 が
#                     回避に変わる（MORPH_MAX まで。かわしても、かわさなくても、1 度で使い切る。#851）
#   quake      地鳴   ガードされた一撃が、ダメージの value×(体力＋武力)÷2 の割合だけ多く通る（ガードで通る分に足す。#851）
#   sixarm     六臂   攻めるたびに数え、SIXARM_EVERY 撃ごとに、一撃が (1 + value×(武芸＋体力)÷2) 倍（#851）
#   soar       飛翔   SOAR_PERIOD 秒ごとに舞い上がり、次の相手の一撃を value×(機動＋見切)÷2 の割合でかわす（SOAR_MAX まで。反撃はしない。
#                     奇策の一撃と双腕の打ち直しは、かわせない。禁呪。持ち主だけ。#851）
#   evileye    凶眼   1 秒ごとに、相手がかわす・ガードする割合が value×(武芸＋軍略)÷2 ずつ下がる（足し合わせて EVILEYE_MAX まで。
#                     その戦いの間だけ。禁呪。持ち主だけ。#851）
#   siege      籠城   相手の一撃をガードするたびに、最大 HP の value×(防御＋体力)÷2 の割合（SIEGE_MAX まで）が戻る（倒れていなければ。#860）
#   frenzy     血風   自分の HP が減っているほど、攻撃が速い（攻撃間隔 ÷ (1 + 減った割合 × value×(体力＋機動)÷2)。#860）
#   omen       妖変   相手のいちばん高い能力（気力・体力を除く。戦い始めの値で決める）が value×(気力＋軍略)÷2 の割合だけ下がる
#                     （OMEN_MAX まで。その戦いの間だけ。組では一番大きいものだけ。#860）
#   wisp       怨火   一撃がかわされるかガードされるたびに、次の一撃が value×(気力＋武力)÷2 ずつ重くなる（WISP_STACK 回ぶんまで。
#                     かわされず、ガードもされずに当たると、数え直し。流水・飛翔で防がれた一撃は、数えも数え直しもしない。#860）
#   dusk       夜陰   相手の初めの DUSK_HITS 撃（かわしたもの・ガードしたものも数える）をかわす割合が上がる。残りの割合のうち
#                     value×(機動＋見切)÷2 が回避に変わる（DUSK_MAX まで。#860）
#   thunder    八雷   THUNDER_PERIOD 秒ごとに雷が落ち、相手に value×(気力＋軍略)÷2 のダメージ（かわされず、ガードされず、軽くならない。
#                     護法の守りは引き受ける。禁呪。持ち主だけ。#860）
#   mimic      写身   相手のいちばん高い能力（気力・体力を除く。戦い始めの値で決める）の value×(軍略＋武芸)÷2 の割合を、自分の同じ能力に足す
#                     （MIMIC_MAX まで。その戦いの間だけ。疲れでほかの能力と同じように落ちる。禁呪。持ち主だけ。#860）
#   jolt       震天   自分の一撃が初めて当たったとき（かわされず、ガードもされない）、相手の次の一撃が value×(武力＋武芸)÷2 秒遅れる
#                     （JOLT_MAX まで。戦いに 1 度。#861）
#   shell      水甲   かわされたときの反撃と、返刃で受けるダメージが value×(防御＋見切)÷2 の割合だけ軽い（SHELL_MAX まで。#861）
#   steps      百段   戦いが 1 秒進むごとに、受ける一撃が value×(気力＋体力)÷2 の割合ずつ軽くなる（足し合わせて STEPS_MAX まで。#861）
#   giant      巨体   受ける一撃のうち、最大 HP の GIANT_LINE を超える分が、value×(防御＋体力)÷2 の割合だけ軽い（GIANT_MAX まで。#861）
#   tangle     髪縛   相手の一撃をかわすかガードするたびに、相手の次の一撃までの待ちが value×(軍略＋機動)÷2 の割合だけのびる
#                     （TANGLE_MAX まで。#861）
#   chill      霜枯   一撃が当たるたびに、相手の攻撃間隔が value×(気力＋体力)÷2 の割合ずつのびていく（足し合わせて CHILL_MAX まで。
#                     その戦いの間だけ。影縫とは掛け合わせる。禁呪。持ち主だけ。#861）
#   mire       足重   相手の機動・見切が value×(気力＋軍略)÷2 の割合だけ下がる（MIRE_MAX まで。その戦いの間だけ。組では一番大きいものだけ。#871）
#   laugh      哄笑   相手の一撃が当たっても、value×(武芸＋軍略)÷2 の割合で、会心にも読み打ちにもならない（LAUGH_MAX まで。#871）
#   ascend     験力   戦いが 1 秒進むごとに、会心の出る割合が value×(気力＋体力)÷2 ずつ上がる（足し合わせて ASCEND_MAX まで。
#                     その戦いの間だけ。禁呪。持ち主だけ。#871）
#   gulp       呑舟   一撃が当たったとき（ガードされず。連撃の 2 撃目は数えない）、相手の残り HP が最大 HP の value×(防御＋見切)÷2 の割合
#                     （GULP_MAX まで）以下なら、そのまま倒す（護法の守りは効かない。不屈なら耐えることがあり、その一撃では倒せない。#872）
#   leaf       葉隠   戦いの中で HP が半分を切ったとき（倒れていなければ）、最大 HP の value×(見切＋機動)÷2 の割合が戻る
#                     （LEAF_MAX まで。戦いに 1 度。半分より少ない HP で始めた戦いでは、また半分を超えるまで効かない。#872）
#   iron       鉄身   ガードして通ってくるダメージ（地鳴で余分に通る分も）と、読み打ちで受けるダメージ（会心でも）が
#                     value×(防御＋見切)÷2 の割合だけ軽い（IRON_MAX まで。#883）
#   bob        浮沈   相手の一撃をかわすかガードしたら、次の自分の一撃で会心の出る割合が value×(武芸＋軍略)÷2 上がる
#                     （BOB_MAX まで。重ねて貯めない。その一撃がかわされても、ガードされても使い切る。
#                     流水・飛翔で避けたときは付かない。#883）
#   hook       逆鉤   一撃が当たったら（倒していなければ）、次の自分の一撃が value×(武芸＋武力)÷2 の割合で、かわされず、ガードもされない
#                     （HOOK_MAX まで。読み打ちの割合は変わらない。連撃の 2 撃目が当たっても 1 回分。#885）
# 禁呪（barrier・nectar）と、組に効く戦法（hex・rally・bind・aegis）は、大物・主との戦いでは組の全員にも効く。持ち主の能力で数に直し、
# 組の中で一番大きい効きだけ（重ならない）。1 対 1 では持ち主にだけ効く（呪縛は相手を弱める）。
ARTS = (
  "undying",
  "charge",
  "parry",
  "afterimage",
  "combo",
  "wall",
  "barrier",
  "nectar",
  "hex",
  "rally",
  "cover",
  "guile",
  "bind",
  "aegis",
  "daze",
  "grit",
  "bleed",
  "swift",
  "leech",
  "dread",
  "blitz",
  "foxfire",
  "discern",
  "torrent",
  "pursuit",
  "dream",
  "twin",
  "mirror",
  "grudge",
  "sunder",
  "ambush",
  "hydra",
  "morph",
  "quake",
  "sixarm",
  "soar",
  "evileye",
  "siege",
  "frenzy",
  "omen",
  "wisp",
  "dusk",
  "thunder",
  "mimic",
  "jolt",
  "shell",
  "steps",
  "giant",
  "tangle",
  "chill",
  "mire",
  "laugh",
  "ascend",
  "gulp",
  "leaf",
  "iron",
  "bob",
  "hook",
)
# 同じ効き方の戦法を 2 つ以上持つときは足し合わせ、この上限で止める（#574）
ART_CAPS = {
  "undying": 0.02,
  "charge": 0.02,
  "parry": 0.01,
  "afterimage": 0.015,
  "combo": 0.008,
  "wall": 0.02,
  "barrier": 0.02,
  "nectar": 0.015,
  "hex": 0.0075,
  "rally": 0.005,
  "cover": 0.015,
  "guile": 0.0075,
  "bind": 0.015,
  "aegis": 0.0025,
  "daze": 0.0125,
  "grit": 0.0225,
  "bleed": 0.00875,
  "swift": 0.02,
  "leech": 0.0125,
  "dread": 0.00875,
  "blitz": 0.05,
  "foxfire": 0.01125,
  "discern": 0.0125,
  "torrent": 0.0125,
  "pursuit": 0.0125,
  "dream": 0.025,
  "twin": 0.0125,
  "mirror": 0.0075,
  "grudge": 0.0175,
  "sunder": 0.0125,
  "ambush": 0.01,
  "hydra": 0.00625,
  "morph": 0.005,
  "quake": 0.015,
  "sixarm": 0.0225,
  "soar": 0.02,
  "evileye": 0.001,
  "siege": 0.002,
  "frenzy": 0.0275,
  "omen": 0.0075,
  "wisp": 0.01,
  "dusk": 0.005,
  "thunder": 2.5,
  "mimic": 0.00875,
  "jolt": 0.075,
  "shell": 0.015,
  "steps": 0.0005,
  "giant": 0.0125,
  "tangle": 0.03,
  "chill": 0.015,
  "mire": 0.0075,
  "laugh": 0.025,
  "ascend": 0.0015,
  "gulp": 0.006,
  "leaf": 0.005,
  "iron": 0.0125,
  "bob": 0.025,
  "hook": 0.0125,
}
# 数に直した効きの上限
GUTS_HP = 0.3  # 不屈で踏みとどまる HP（最大 HP の割合。一撃を受ける前の HP を超えない）
COMBO_MAX = 0.8  # 連撃の割合
WALL_MAX = 0.6  # 鉄壁で軽くなる割合
BARRIER_MAX = 0.5  # 結界で軽くなる割合
TENACITY_MAX = 0.8  # 甘露で疲れ方がゆるくなる割合
NECTAR_REGEN = 75  # 甘露の HP の戻り = 疲れのゆるさの value ÷ 75
HEX_MAX = 0.5  # 呪縛で相手の武力・武芸が下がる割合
RALLY_MAX = 0.5  # 鼓舞で一撃が重くなる割合
COVER_MAX = 0.8  # 仁王で軽くなる割合（生命が尽きる間際の値）
GUILE_MAX = 0.8  # 虚実で、かわされる割合が減る割合
BIND_MAX = 0.6  # 影縫で、相手の攻撃間隔がのびる割合
AEGIS_MAX = 0.3  # 護法の守り（最大 HP の割合）
DAZE_MAX = 0.8  # 幻惑で、ガードされる割合が減る割合
BLEED_TIME = 3.0  # 裂傷の傷がふさがるまでの秒
SWIFT_MAX = 0.8  # 空蝉で、次の一撃までの待ちと、かわされる割合が減る割合
LEECH_MAX = 0.5  # 吸命で戻る割合
DREAD_HITS = 3  # 威圧で軽くなる、相手の初めの一撃の数
DREAD_MAX = 0.8  # 威圧で軽くなる割合
BLITZ_MAX = 3.0  # 縮地で早く詰める秒（approach の 4 秒を超えない）
TIRE_MAX = 3.0  # 瘴気で疲れ方が速くなる分（1 なら 2 倍の速さ）
DISCERN_MAX = 0.8  # 看破で、ガードが読み打ちに変わる割合
TORRENT_MAX = 0.6  # 奔流で、次の一撃までの待ちが縮む割合
DREAM_MAX = 0.8  # 夢幻で、相手が眠る割合
TWIN_MAX = 0.9  # 双腕で、かわされるかガードされた一撃を打ち直す割合
MIRROR_MAX = 0.6  # 水鏡で、受けたダメージを返す割合
SUNDER_MAX = 0.8  # 破甲で、相手の防御が下がる割合（足し合わせた分）
AMBUSH_HITS = 3  # 不意で重くなる、自分の初めの一撃の数
HYDRA_MAX = 0.15  # 九首で、頭 1 つごとに一撃が重くなる割合
HYDRA_HEADS = 9  # 九首で増える頭の数（一撃が重くなる回数）
MORPH_MAX = 0.8  # 化身で、かわせるようになる割合
QUAKE_MAX = 0.6  # 地鳴で、ガードされた一撃が余分に通る割合
SIXARM_EVERY = 3  # 六臂で、重い一撃を出す間（撃の数）
SOAR_PERIOD = 5  # 飛翔で舞い上がる間（秒）
SOAR_MAX = 0.9  # 飛翔で、次の一撃をかわす割合
EVILEYE_MAX = 0.8  # 凶眼で、相手の回避とガードが下がる割合（足し合わせた分）
SIEGE_MAX = 0.15  # 籠城で、1 度のガードで戻る HP（最大 HP の割合）
OMEN_MAX = 0.6  # 妖変で、相手のいちばん高い能力が下がる割合
WISP_STACK = 3  # 怨火で、一撃が重くなる回数（続けてかわされるかガードされた数）
DUSK_HITS = 3  # 夜陰でかわしやすくなる、相手の初めの一撃の数
DUSK_MAX = 0.8  # 夜陰で、かわせるようになる割合
THUNDER_PERIOD = 5  # 八雷で雷が落ちる間（秒）
MIMIC_MAX = 0.8  # 写身で、相手のいちばん高い能力から写し取る割合
JOLT_MAX = 5.0  # 震天で、相手の次の一撃が遅れる秒
SHELL_MAX = 0.8  # 水甲で、反撃が軽くなる割合
STEPS_MAX = 0.6  # 百段で、一撃が軽くなる割合（足し合わせた分）
GIANT_LINE = 0.1  # 巨体で、軽くなり始める一撃の重さ（最大 HP の割合）
GIANT_MAX = 0.9  # 巨体で、GIANT_LINE を超える分が軽くなる割合
TANGLE_MAX = 1.5  # 髪縛で、相手の次の一撃までの待ちがのびる割合
CHILL_MAX = 1.5  # 霜枯で、相手の攻撃間隔がのびる割合（足し合わせた分）
MIRE_MAX = 0.6  # 足重で、相手の機動・見切が下がる割合
LAUGH_MAX = 0.9  # 哄笑で、相手の一撃が会心にも読み打ちにもならない割合
ASCEND_MAX = 0.8  # 験力で、会心の出る割合が上がる分（足し合わせた分）
GULP_MAX = 0.4  # 呑舟で、そのまま倒せる相手の残り HP（最大 HP の割合）
LEAF_LINE = 0.5  # 葉隠が効く HP（最大 HP の割合。これを切ったとき）
LEAF_MAX = 0.4  # 葉隠で戻る HP（最大 HP の割合）
IRON_MAX = 0.9  # 鉄身で、ガードの上から通る分と読み打ちが軽くなる割合
BOB_MAX = 0.9  # 浮沈で、次の一撃の会心の割合が上がる分
HOOK_MAX = 0.9  # 逆鉤で、次の一撃がかわされず、ガードもされない割合
DREAM_DELAY = 2.0  # 夢幻で、相手の攻撃の待ちがのびる秒（眠った相手は、次に攻めるまで、もう眠らない）
LINE = 40  # 猛進・鉄壁が効き始める能力（要の能力の平均）

# 加護の効き方（#684）。戦いの初めから数えて BOON_PERIOD 秒ごとに 1 度発動する（回数の上限なし）。効きは、持ち主の
# 道場の能力（BOON_STATS。戦い始めの能力）が BOON_BASE を超えるぶんに比例する（その能力が特徴のもののふほど、よく効く）。
# x = value × (その能力 − BOON_BASE):
#   power    剛撃     武力 次の一撃（かわされたら、それで消える）が (1 + x) 倍
#   flurry   連閃     武芸 次の一撃のあと、x の割合（1 まで）で、すぐにもう一撃
#   feint    奇策     軍略 次の一撃は x の割合（1 まで）で、かわされず、ガードされず、読み打ちになる
#   adamant  金剛     防御 次に受ける一撃（かわしたもの・反撃は数えない）が (1 − x) 倍（1 まで。1 なら打ち消す）
#   mend     不撓     体力 生命が最大生命の x の割合だけ戻る
#   flow     流水     見切 次に受ける一撃（かわしたもの・奇策の一撃は数えない）を x の割合（1 まで）で受け流し（反撃はしない）、
#                         相手の攻撃の待ちを FLOW_DELAY 秒のばす
#   haste    疾風     機動 攻撃が x ずつ速くなる（攻撃間隔 ÷ (1 + x × 発動した回数)。組の全員に効く）
#   spirit   気合     気力 一撃が x ずつ重くなる（(1 + x × 発動した回数) 倍。組の全員に効く）
# 「次の」効きは、発動のあとに最初に来た 1 回だけに効き、重ねて貯めない。疾風・気合は、その戦いの間、発動のたびに積み重なる（#774）
BOONS = ("power", "flurry", "feint", "adamant", "mend", "flow", "haste", "spirit")
TEAM_BOONS = ("haste", "spirit")  # 大物・主との戦いで組の全員に効く（組の中で一番大きい効きだけ。aura と同じ）
BOON_PERIOD = 5.0  # 加護が発動する間隔（秒）
BOON_STATS = {
  "power": "might",
  "flurry": "art",
  "feint": "wit",
  "adamant": "guard",
  "mend": "vit",
  "flow": "sight",
  "haste": "mob",
  "spirit": "spi",
}
BOON_CAPPED = ("flurry", "feint", "adamant", "flow")  # 割合なので 1 で止める
FLOW_DELAY = 1.0  # 流水で、相手の攻撃の待ちがのびる秒
BOON_BASE = 50.0  # 加護は、道場の能力がこれを超えるぶんに比例して効く（もとの能力の平均。特徴のある人ほど効く）


def resolve_boons(boons: dict, stats: dict) -> dict:
  """加護の効き（{効き方: value}）を、持ち主の能力 stats で数に直す（{効き方: x}。#684）。"""
  out = {}
  for b, v in boons.items():
    x = v * max(0.0, stats[BOON_STATS[b]] - BOON_BASE)
    if x > 0:  # 能力が BOON_BASE 以下なら効かない
      out[b] = min(1.0, x) if b in BOON_CAPPED else x
  return out


def boon_aura(members: list[tuple[dict, dict]]) -> dict:
  """組の全員に効く加護（疾風・気合）。members は組の [(能力, 加護の効き)]。持ち主の能力で数に直し、
  組の中で一番大きい効きだけ（重ならない）。fighter の team に足す形。"""
  return _larger({b: x for b, x in resolve_boons(boons, stats).items() if b in TEAM_BOONS} for stats, boons in members)


def combine(effects: list[tuple[str, float]]) -> dict:
  """戦法の効き（[(効き方, 効き)]）を、効き方ごとに足し合わせる（ART_CAPS で止める）。fighter の arts に渡す形。"""
  out: dict = {}
  for aid, v in effects:
    out[aid] = min(ART_CAPS[aid], out.get(aid, 0) + v)
  return out


def _avg(stats: dict, *keys: str) -> float:
  return sum(stats[k] for k in keys) / len(keys)


def resolve(arts: dict, stats: dict) -> dict:
  """自分だけに効く戦法（arts）を、持ち主の能力 stats で数に直す（{guts, dmg_mul, parry, ctr_mul, combo, wall, cover, guile,
  daze, grit, bleed, swift, leech, dread, blitz, foxfire, discern, torrent, pursuit, dream,
  twin, mirror, grudge, sunder, ambush, hydra, morph, quake, sixarm, soar, evileye,
  siege, frenzy, omen, wisp, dusk, thunder, mimic, jolt, shell, steps, giant, tangle, chill, mire, laugh, ascend,
  gulp, leaf, iron, bob, hook}。効かないものは入れない）。"""
  fx: dict = {}
  if v := arts.get("undying"):
    fx["guts"] = min(1.0, v * _avg(stats, "vit", "mob"))
  if v := arts.get("charge"):
    fx["dmg_mul"] = 1 + v * max(0.0, _avg(stats, "vit", "mob") - LINE)
  if v := arts.get("parry"):
    fx["parry"] = v * stats["guard"]
  if v := arts.get("afterimage"):
    fx["ctr_mul"] = 1 + v * stats["sight"]
  if v := arts.get("combo"):
    fx["combo"] = min(COMBO_MAX, v * stats["art"])
  if v := arts.get("wall"):
    fx["wall"] = min(WALL_MAX, v * max(0.0, _avg(stats, "guard", "sight") - LINE))
  if v := arts.get("cover"):
    fx["cover"] = min(COVER_MAX, v * _avg(stats, "guard", "vit"))
  if v := arts.get("guile"):
    fx["guile"] = min(GUILE_MAX, v * _avg(stats, "art", "wit"))
  if v := arts.get("daze"):
    fx["daze"] = min(DAZE_MAX, v * _avg(stats, "art", "wit"))
  if v := arts.get("grit"):
    fx["grit"] = v * _avg(stats, "guard", "sight")
  if v := arts.get("bleed"):
    fx["bleed"] = v * _avg(stats, "art", "might")
  if v := arts.get("swift"):
    fx["swift"] = min(SWIFT_MAX, v * _avg(stats, "sight", "mob"))
  if v := arts.get("leech"):
    fx["leech"] = min(LEECH_MAX, v * _avg(stats, "might", "guard"))
  if v := arts.get("dread"):
    fx["dread"] = min(DREAD_MAX, v * _avg(stats, "spi", "sight"))
  if v := arts.get("blitz"):
    fx["blitz"] = min(BLITZ_MAX, v * _avg(stats, "mob", "art"))
  if v := arts.get("foxfire"):
    fx["foxfire"] = v * _avg(stats, "spi", "wit")
  if v := arts.get("discern"):
    fx["discern"] = min(DISCERN_MAX, v * _avg(stats, "art", "wit"))
  if v := arts.get("torrent"):
    fx["torrent"] = v * _avg(stats, "vit", "mob")
  if v := arts.get("pursuit"):
    fx["pursuit"] = v * _avg(stats, "might", "art")
  if v := arts.get("dream"):
    fx["dream"] = min(DREAM_MAX, v * _avg(stats, "sight", "mob"))
  if v := arts.get("twin"):
    fx["twin"] = min(TWIN_MAX, v * _avg(stats, "might", "art"))
  if v := arts.get("mirror"):
    fx["mirror"] = min(MIRROR_MAX, v * _avg(stats, "wit", "spi"))
  if v := arts.get("grudge"):
    fx["grudge"] = v * _avg(stats, "spi", "vit")
  if v := arts.get("sunder"):
    fx["sunder"] = v * _avg(stats, "might", "guard")
  if v := arts.get("ambush"):
    fx["ambush"] = v * _avg(stats, "art", "wit")
  if v := arts.get("hydra"):
    fx["hydra"] = min(HYDRA_MAX, v * _avg(stats, "vit", "mob"))
  if v := arts.get("morph"):
    fx["morph"] = min(MORPH_MAX, v * _avg(stats, "sight", "mob"))
  if v := arts.get("quake"):
    fx["quake"] = min(QUAKE_MAX, v * _avg(stats, "vit", "might"))
  if v := arts.get("sixarm"):
    fx["sixarm"] = v * _avg(stats, "art", "vit")
  if v := arts.get("soar"):
    fx["soar"] = min(SOAR_MAX, v * _avg(stats, "mob", "sight"))
  if v := arts.get("evileye"):
    fx["evileye"] = v * _avg(stats, "art", "wit")
  if v := arts.get("siege"):
    fx["siege"] = min(SIEGE_MAX, v * _avg(stats, "guard", "vit"))
  if v := arts.get("frenzy"):
    fx["frenzy"] = v * _avg(stats, "vit", "mob")
  if v := arts.get("omen"):
    fx["omen"] = min(OMEN_MAX, v * _avg(stats, "spi", "wit"))
  if v := arts.get("wisp"):
    fx["wisp"] = v * _avg(stats, "spi", "might")
  if v := arts.get("dusk"):
    fx["dusk"] = min(DUSK_MAX, v * _avg(stats, "mob", "sight"))
  if v := arts.get("thunder"):
    fx["thunder"] = v * _avg(stats, "spi", "wit")
  if v := arts.get("mimic"):
    fx["mimic"] = min(MIMIC_MAX, v * _avg(stats, "wit", "art"))
  if v := arts.get("jolt"):
    fx["jolt"] = min(JOLT_MAX, v * _avg(stats, "might", "art"))
  if v := arts.get("shell"):
    fx["shell"] = min(SHELL_MAX, v * _avg(stats, "guard", "sight"))
  if v := arts.get("steps"):
    fx["steps"] = v * _avg(stats, "spi", "vit")
  if v := arts.get("giant"):
    fx["giant"] = min(GIANT_MAX, v * _avg(stats, "guard", "vit"))
  if v := arts.get("tangle"):
    fx["tangle"] = min(TANGLE_MAX, v * _avg(stats, "wit", "mob"))
  if v := arts.get("chill"):
    fx["chill"] = v * _avg(stats, "spi", "vit")
  if v := arts.get("mire"):
    fx["mire"] = min(MIRE_MAX, v * _avg(stats, "spi", "wit"))
  if v := arts.get("laugh"):
    fx["laugh"] = min(LAUGH_MAX, v * _avg(stats, "art", "wit"))
  if v := arts.get("ascend"):
    fx["ascend"] = v * _avg(stats, "spi", "vit")
  if v := arts.get("gulp"):
    fx["gulp"] = min(GULP_MAX, v * _avg(stats, "guard", "sight"))
  if v := arts.get("leaf"):
    fx["leaf"] = min(LEAF_MAX, v * _avg(stats, "sight", "mob"))
  if v := arts.get("iron"):
    fx["iron"] = min(IRON_MAX, v * _avg(stats, "guard", "sight"))
  if v := arts.get("bob"):
    fx["bob"] = min(BOB_MAX, v * _avg(stats, "art", "wit"))
  if v := arts.get("hook"):
    fx["hook"] = min(HOOK_MAX, v * _avg(stats, "art", "might"))
  return fx


def _aura_of(arts: dict, stats: dict) -> dict:
  """組の全員に効く禁呪と戦法を、持ち主の能力 stats で数に直す（{barrier, tenacity, regen, hex, rally, bind, aegis}）。"""
  out: dict = {}
  if v := arts.get("barrier"):
    out["barrier"] = min(BARRIER_MAX, v * _avg(stats, "guard", "sight"))
  if v := arts.get("nectar"):
    x = _avg(stats, "spi", "vit")
    out["tenacity"] = min(TENACITY_MAX, v * x)
    out["regen"] = v / NECTAR_REGEN * x
  if v := arts.get("hex"):
    out["hex"] = min(HEX_MAX, v * _avg(stats, "spi", "mob"))
  if v := arts.get("rally"):
    out["rally"] = min(RALLY_MAX, v * _avg(stats, "spi", "mob"))
  if v := arts.get("bind"):
    out["bind"] = min(BIND_MAX, v * _avg(stats, "spi", "mob"))
  if v := arts.get("aegis"):
    out["aegis"] = min(AEGIS_MAX, v * _avg(stats, "spi", "mob"))
  return out


def _larger(dicts) -> dict:
  out: dict = {}
  for d in dicts:
    for k, v in d.items():
      out[k] = max(out.get(k, 0), v)
  return out


# 係数（気力版。#580）。season.json の combat.coef も同じキーで書く
DEFAULT_COEF = {
  "hp0": 600,  # HP = 600 + 5.98×体力
  "hp": 5.98,
  "approach": 4.0,  # 4 秒で近間
  "mel_cd0": 2.4,  # 攻撃間隔 = 2.4 − 0.00519×武芸 − 0.00731×機動（下限 0.6 秒）
  "mel_cd": 0.00519,
  "mel_cd_mob": 0.00731,
  "mel_cd_min": 0.6,
  "first_k": 0.00556,  # 近間に入ったときの先制
  "art_share": 0.279,  # 攻め = 武力×(1 − 0.279) + 武芸×0.279
  "dmg0": 90,  # 一撃 = 90 + 2.44×攻め
  "dmg": 2.44,
  "mel_guard": 0.00524,  # 一撃の軽減: ×(1 − 0.524%×相手の防御)（guard_min 倍まで）
  "guard_min": 0.3,
  "crit": 0.00493,  # 会心: 0.493%×軍略で 2 倍
  "crit_mul": 2.0,
  "ev_max": 0.821,  # 回避と反撃
  "ev_tau": 167,
  "ev_mob_w": 0.535,
  "ev_pt": 204,
  "counter": 1.15,
  "ctr_mob": 0.00253,  # 反撃の軽減: ×(1 − 0.253%×自分の機動)（0.2 倍まで）
  "gd_max": 0.87,  # ガードと読み打ち
  "gd_tau": 48.0,
  "gd_pt": 82.7,
  "gd_through": 0.173,
  "read_mul": 1.36,
  "fade_rate": 0.0656,  # 疲れ: 能力の残り = 1 − 6.56%×(経った秒 − 4)×e^(−気力/73.1)（下限 18.5%）
  "fade_tau": 73.1,
  "fade_min": 0.185,
  "fade_start": 4.0,
  "time_limit": 90,
  "party_time_limit": 180,  # 大物・主との戦いの時間切れ（大物・主が逃げる）
  "foe_hp": 1.0,  # 大物・主の HP の倍率
  "taunt": 2.0,  # 大物・主の狙い: e^(taunt×(防御 + 体力)/100) の重みの抽選（0 ならランダム。#586 で 0、#681 で 2）
  "retarget": 3.0,  # 大物・主が狙いのくじを引き直す間隔（秒。#693）
  "party_fade": 1.0,  # 大物・主との戦いの疲れ方の倍率
  "dt": 0.1,
}


def max_hp(stats: dict, coef: dict | None = None) -> int:
  """最大 HP（600 + 5.98×体力 を四捨五入。1 より下にはならない）。"""
  c = coef or DEFAULT_COEF
  return max(1, math.floor(c["hp0"] + c["hp"] * stats["vit"] + 0.5))


def fade(spi: float, t: float, c: dict, k: float = 1.0) -> float:
  """t 秒たったときの能力の残り（疲れ。気力が高いほどゆるい）。k は疲れ方の倍率（大物・主との戦い・甘露）。"""
  return max(c["fade_min"], 1 - c["fade_rate"] * k * max(0.0, t - c["fade_start"]) * math.exp(-spi / c["fade_tau"]))


def aura(members: list[tuple[dict, dict]]) -> dict:
  """組の全員に効く禁呪（結界・甘露）と戦法（呪縛・鼓舞・影縫・護法。#681・#767）。members は組の [(能力, 戦法の効き)]。持ち主の能力で数に直し、
  組の中で一番大きい効きだけ（重ならない）。fighter の team に渡す形。"""
  return _larger(_aura_of(arts, stats) for stats, arts in members)


def fighter(
  stats: dict,
  hp: float | None = None,
  coef: dict | None = None,
  arts: dict | None = None,
  team: dict | None = None,
  boons: dict | None = None,
) -> dict:
  """戦う者。stats は 8 つの能力（STATS）。hp を省くと最大 HP から始める。
  arts は自分の戦法の効き（{効き方: 効き}。combine の戻り値）、team は組の全員に効く禁呪と戦法の効き（aura の戻り値）。
  戦法は stats で数に直して fx に持つ。自分のものと組のものは、大きいほうだけ効く。
  boons は自分の加護の効き（{効き方: value}。#684）。stats で数に直し、team に入っている組の加護（TEAM_BOONS。
  boon_aura の戻り値）と、大きいほうが効く。
  s0 は戦い始めの能力、s は疲れで落ちた今の能力（_refresh で毎 0.1 秒決め直す）。"""
  c = coef or DEFAULT_COEF
  arts = arts or {}
  fx = resolve(arts, stats)
  tm = _larger([_aura_of(arts, stats), team or {}])
  if tm.get("barrier"):  # 結界: 受ける一撃が軽い（鉄壁と掛け合わせる。#683）
    fx["ward"] = tm["barrier"]
  if tm.get("tenacity"):
    fx["tenacity"] = tm["tenacity"]
  if tm.get("regen"):
    fx["regen"] = fx.get("regen", 0) + tm["regen"]
  if tm.get("rally"):  # 鼓舞: 一撃が重い（猛進と掛け合わせる）
    fx["dmg_mul"] = fx.get("dmg_mul", 1) * (1 + tm["rally"])
  if tm.get("hex"):  # 呪縛: 戦いの始めに相手を弱める（fight・fight_party の weak）
    fx["hex"] = tm["hex"]
  if tm.get("bind"):  # 影縫: 戦いの始めに相手を縛る（同じく slow）
    fx["bind"] = tm["bind"]
  if tm.get("aegis"):  # 護法: 戦いの始めに守りが付く（_ready）
    fx["aegis"] = tm["aegis"]
  base = {k: stats[k] for k in STATS}
  top = c["hp0"] + c["hp"] * base["vit"]  # 戦いの中は小数のまま（表示と状態は max_hp で四捨五入した値）
  f = {
    "s0": base,
    "s": dict(base),
    "hp_max": top,
    "hp": top if hp is None else min(hp, top),
    "fx": fx,
    "guts": fx.get("guts", 0),  # 不屈で耐える割合（耐えたら 0。戦いに 1 度）
    "boons": _larger([resolve_boons(boons or {}, stats), {k: v for k, v in (team or {}).items() if k in TEAM_BOONS}]),
  }
  _refresh(f, 0.0, c)
  return f


def _refresh(f: dict, t: float, c: dict, k: float = 1.0) -> None:
  """t 秒たったときの能力（疲れ）と攻撃間隔を決め直す。k は疲れ方の倍率（甘露でゆるく、相手の瘴気で速くなる）。"""
  m = fade(f["s0"]["spi"], t, c, k * (1 - f["fx"].get("tenacity", 0)) * (1 + f.get("tire", 0.0)))
  for key in FADE:
    f["s"][key] = f["s0"][key] * m
  if x := f.get("mimic"):  # 写身: 相手のいちばん高い能力の一部を写し取っている（その戦いの間だけ）
    f["s"][x[0]] += x[1] * m
  if x := f.get("jinx"):  # 相手の妖変で、いちばん高い能力が下がっている（同じく）
    f["s"][x[0]] *= 1 - x[1]
  if w := f.get("weak"):  # 相手の呪縛で、武力・武芸が下がっている（その戦いの間だけ）
    for key in ("might", "art"):
      f["s"][key] *= 1 - w
  if w := f.get("rent"):  # 相手の破甲で、防御が下がっている（同じく）
    f["s"]["guard"] *= 1 - w
  if w := f.get("mired"):  # 相手の足重で、機動・見切が下がっている（同じく）
    for key in ("mob", "sight"):
      f["s"][key] *= 1 - w
  if t > 0 and (x := f["fx"].get("evileye")):  # 凶眼: 1 秒ごとに、相手がかわせず、ガードもできなくなっていく
    f["gaze"] = min(EVILEYE_MAX, x * int(t + 1e-9))
  if (x := f["fx"].get("soar")) and _due(t, SOAR_PERIOD, c):  # 飛翔: 舞い上がって、相手の次の一撃に備える
    f.setdefault("ready", {})["soar"] = x
  if x := f["fx"].get("steps"):  # 百段: 1 秒ごとに、受ける一撃が軽くなっていく
    f["climb"] = min(STEPS_MAX, x * int(t + 1e-9))
  if x := f["fx"].get("ascend"):  # 験力: 1 秒ごとに、会心が出やすくなっていく
    f["gnosis"] = min(ASCEND_MAX, x * int(t + 1e-9))
  s = f["s"]
  itv = max(c["mel_cd_min"], c["mel_cd0"] - c["mel_cd"] * s["art"] - c["mel_cd_mob"] * s["mob"])
  itv *= 1 + f.get("slow", 0.0)  # 相手の影縫で、攻撃間隔がのびている（その戦いの間だけ）
  itv *= 1 + f.get("frost", 0.0)  # 相手の霜枯で、攻撃間隔がのびている（同じく）
  if x := f["fx"].get("frenzy"):  # 血風: 自分が弱っているほど、攻撃が速い
    itv /= 1 + x * min(1.0, max(0.0, 1 - f["hp"] / f["hp_max"]))
  f["itv"] = itv / (1 + f.get("haste", 0.0))  # 疾風で、攻撃が速くなっている（同じく）


def _hurt(f: dict, dmg: float, rng: random.Random) -> float:
  """f が dmg を受ける。護法の守りが残っていれば、先に守りが減る。倒れる一撃でも、不屈が残っていれば、その割合で最大 HP の GUTS_HP で踏みとどまる
  （一撃を受ける前の HP のほうが少なければ、その HP のまま。#771。耐えても耐えなくても、戦いに 1 度）。
  葉隠なら、HP が半分を切ったときに、戦いに 1 度だけ戻る（#872）。
  戻り値は、減った HP（葉隠で戻る前。守りが引き受けた分は数えない）。"""
  if ward := f.get("aegis"):
    f["aegis"] = max(0.0, ward - dmg)
    dmg = max(0.0, dmg - ward)
  before = f["hp"]
  f["hp"] -= dmg
  if f["hp"] <= 0 and f.get("guts"):
    if rng.random() < f["guts"]:
      f["hp"] = min(before, f["hp_max"] * GUTS_HP)
    f["guts"] = 0
  lost = max(0.0, before - max(0.0, f["hp"]))
  half = f["hp_max"] * LEAF_LINE
  if (x := f["fx"].get("leaf")) and not f.get("leafed") and before >= half > f["hp"] > 0:
    f["hp"] += f["hp_max"] * x
    f["leafed"] = True
  return lost


def _tick(f: dict, dt: float, rng: random.Random) -> None:
  """0.1 秒たった: 攻撃の待ちを減らし、甘露があれば HP が戻り、裂傷の傷があれば HP が減る（倒れることもある）。"""
  f["cm"] -= dt
  if (v := f["fx"].get("regen")) and 0 < f["hp"] < f["hp_max"]:
    f["hp"] = min(f["hp_max"], f["hp"] + f["hp_max"] * v * dt)
  if f.get("wound"):  # wound は残りのダメージ、wound_rate は 1 秒ごとの量
    x = min(f["wound"], f["wound_rate"] * dt)
    f["wound"] -= x
    _hurt(f, x, rng)


def _land(me: dict, op: dict, dmg: float, rng: random.Random) -> None:
  """me の一撃が op に dmg を与える。吸命なら、減らした HP の割合だけ me の HP が戻る（護法の守りが引き受けた分は数えない）。
  op の水鏡なら、減った HP の割合だけ me に返す（op が倒れていなければ。返したダメージは、また返らない）。"""
  cut = _hurt(op, dmg, rng)
  if (v := me["fx"].get("leech")) and me["hp"] > 0:
    me["hp"] = min(me["hp_max"], me["hp"] + v * cut)
  if (v := op["fx"].get("mirror")) and op["hp"] > 0 and cut > 0:
    _hurt(me, v * cut, rng)


def _first_wait(me: dict, op: dict, c: dict) -> float:
  """近間に入ったとき（狙いを選び直したときも）の、最初の一撃までの時間（攻撃間隔 × 0〜1。機動の高いほうが早い）。"""
  return me["itv"] * min(1.0, max(0.0, 0.5 - c["first_k"] * (me["s"]["mob"] - op["s"]["mob"])))


def _close_in(me: dict, op: dict, t: float, c: dict) -> None:
  """間合いを詰める: approach 秒（縮地なら、その分だけ早く）たったら近間に入り、最初の一撃までの待ちを決める。
  片方だけが近間に入っている間は、入ったほうだけが攻める（攻められた側は、いつもどおりかわし、ガードし、反撃する）。"""
  if not me.get("near") and t >= c["approach"] - me["fx"].get("blitz", 0.0) - 1e-9:
    me["near"] = True
    me["cm"] = _first_wait(me, op, c)
    if me.get("asleep"):  # 近間に入る前に、縮地の相手の夢幻で眠っていた
      me["cm"] += DREAM_DELAY
    me["cm"] += me.pop("numb", 0.0)  # 近間に入る前に、縮地の相手の震天を受けていた


def _attack(s: dict, c: dict) -> float:
  """攻め（武力と武芸を art_share で合わせたもの）。"""
  return s["might"] * (1 - c["art_share"]) + s["art"] * c["art_share"]


def _shield(f: dict) -> float:
  """f が受ける一撃の倍率（鉄壁・結界と、減った生命に比例する仁王、時とともに軽くなる百段。掛け合わせる。反撃で受ける分には効かない）。"""
  fx = f["fx"]
  k = (1 - fx.get("wall", 0)) * (1 - fx.get("ward", 0))
  if v := fx.get("cover"):
    k *= 1 - v * min(1.0, max(0.0, 1 - f["hp"] / f["hp_max"]))
  return k * (1 - f.get("climb", 0.0))


def _bulk(f: dict, dmg: float) -> float:
  """巨体: f が受ける一撃 dmg のうち、最大 HP の GIANT_LINE を超える分を軽くする（#861）。"""
  line = f["hp_max"] * GIANT_LINE
  return dmg if dmg <= line else line + (dmg - line) * (1 - f["fx"].get("giant", 0))


def _snag(me: dict, op: dict) -> None:
  """髪縛: op にかわされるかガードされた me の、次の一撃までの待ちがのびる（#861）。"""
  if x := op["fx"].get("tangle"):
    me["cm"] *= 1 + x


def _boon(f: dict) -> None:
  """加護が発動する（BOON_PERIOD 秒ごと。#684）。「次の」効きは ready に入れ、_strike で使う。
  疾風・気合は、その戦いの間、積み重なる（#774。_refresh・_strike で使う）。"""
  for b, v in f.get("boons", {}).items():
    if b == "power":
      f.setdefault("ready", {})[b] = 1 + v
    elif b in ("flurry", "feint", "adamant", "flow"):
      f.setdefault("ready", {})[b] = v
    elif b in TEAM_BOONS:
      f[b] = f.get(b, 0.0) + v
    elif b == "mend" and 0 < f["hp"] < f["hp_max"]:
      f["hp"] = min(f["hp_max"], f["hp"] + f["hp_max"] * v)


def _thunder(me: dict, op: dict, rng: random.Random) -> None:
  """禁呪・八雷: me の雷が op に落ちる（THUNDER_PERIOD 秒ごと。#860）。どちらかが倒れていれば、何もしない。"""
  if (x := me["fx"].get("thunder")) and me["hp"] > 0 and op["hp"] > 0:
    _hurt(op, x, rng)


def _due(t: float, period: float, c: dict) -> bool:
  """t 秒（0.1 秒刻み）が、period 秒ごとの時か（0 秒は数えない）。"""
  n = round(t / c["dt"])
  return n > 0 and n % round(period / c["dt"]) == 0


def _strike(me: dict, op: dict, rng: random.Random, c: dict) -> None:
  """me が op を攻める（攻撃の時が来ていれば）。回避 → ガード → 読み打ち → 命中。HP を書き換える。
  戦法（#584）: 猛進・返刃・残影・連撃・鉄壁・結界・仁王・虚実・不屈と、幻惑・反骨・裂傷・空蝉・吸命（#809）、威圧・瘴気（#828）、
  看破・奔流・追討・夢幻（#834）、双腕（#838）、水鏡（_land）・執念・破甲・不意・九首（#847）、化身・地鳴・六臂・飛翔・凶眼（#851）、
  籠城・怨火・夜陰（#860）、震天・水甲・巨体・髪縛・霜枯（#861）、哄笑・験力（#871）、
  呑舟（#872）、鉄身・浮沈（#883）、逆鉤（#885）もここで効かせる。
  加護（#684）: 剛撃・連閃・奇策（自分の次の一撃）と、流水・金剛（相手が次に受ける一撃）、気合（積み重なった重さ）もここで使う。"""
  if me["cm"] > 0 or me["hp"] <= 0:  # 裂傷の傷で倒れたら、もう攻めない
    return
  me["cm"] = me["itv"]
  me.pop("asleep", None)  # 夢幻: 攻めたら、また眠ることがある
  again = me.pop("again", False)  # 双腕: 打ち直しの一撃（かわされず、ガードされない）
  streak = me.pop("streak", 0)  # 奔流: 当たらなければ、ここで途切れる
  ready, oready = me.get("ready", {}), op.get("ready", {})
  power, feint = ready.pop("power", 1.0) * ready.pop("grit", 1.0), ready.pop("feint", 0.0)
  bob = ready.pop("bob", 0.0)  # 浮沈: この一撃は、会心が出やすい
  hook = ready.pop("hook", 0.0)  # 逆鉤: 前の一撃で捕らえた相手は、かわせず、ガードもできない
  if (flurry := ready.pop("flurry", 0.0)) and rng.random() < flurry:  # 連閃: この一撃のあと、すぐにもう一撃
    me["cm"] = 0.0
  s, o = me["s"], op["s"]
  mx, ox = me["fx"], op["fx"]
  ev = c["ev_max"] * (1 - math.exp(-(o["sight"] + c["ev_mob_w"] * o["mob"]) / c["ev_tau"]))
  ev *= math.exp(-s["art"] / c["ev_pt"]) * (1 - mx.get("guile", 0)) * (1 - ready.pop("swift", 0))
  gd0 = c["gd_max"] * (1 - math.exp(-o["guard"] / c["gd_tau"]))
  gd = gd0 * math.exp(-s["wit"] / c["gd_pt"])
  rd = gd0 - gd
  if x := mx.get("discern"):  # 看破: ガードの一部が、読み打ちに変わる
    rd += gd * x
    gd *= 1 - x
  gd *= 1 - mx.get("daze", 0)  # 幻惑: ガードが減った分は、ふつうに当たる（読み打ちは増えない）
  if x := me.get("gaze"):  # 凶眼: 相手がかわせず、ガードもできなくなっていく（減った分は、ふつうに当たる）
    ev *= 1 - x
    gd *= 1 - x
  if x := oready.pop("morph", 0.0):  # 化身: 受けたあとの次の一撃を、かわしやすい
    ev += (1 - ev) * x
    gd, rd = gd * (1 - x), rd * (1 - x)
  if (x := ox.get("dusk")) and me.get("blows", 0) < DUSK_HITS:  # 夜陰: 相手の初めの何撃かを、かわしやすい
    ev += (1 - ev) * x
    gd, rd = gd * (1 - x), rd * (1 - x)
  if again or (hook and rng.random() < hook):
    ev = gd = 0.0
  dmg = (c["dmg0"] + c["dmg"] * _attack(s, c)) * max(c["guard_min"], 1 - c["mel_guard"] * o["guard"])
  dmg *= _shield(op) * mx.get("dmg_mul", 1) * power * (1 + me.get("spirit", 0.0))
  if me.get("cowed"):  # 相手の威圧: 初めの何撃かが軽い（かわされても、ガードされても数える）
    me["cowed"] -= 1
    dmg *= 1 - me["dread"]
  if x := mx.get("pursuit"):  # 追討: 弱った相手ほど、一撃が重い
    dmg *= 1 + x * min(1.0, max(0.0, 1 - op["hp"] / op["hp_max"]))
  if x := mx.get("grudge"):  # 執念: 自分が弱っているほど、一撃が重い
    dmg *= 1 + x * min(1.0, max(0.0, 1 - me["hp"] / me["hp_max"]))
  if (x := mx.get("ambush")) and me.get("blows", 0) < AMBUSH_HITS:  # 不意: 初めの何撃かが重い
    dmg *= 1 + x
  if x := mx.get("hydra"):  # 九首: 攻めるたびに頭が増え、一撃が重い
    dmg *= 1 + x * min(HYDRA_HEADS, me.get("blows", 0))
  if (x := mx.get("sixarm")) and me.get("blows", 0) % SIXARM_EVERY == SIXARM_EVERY - 1:  # 六臂: 何撃かに 1 度、重い
    dmg *= 1 + x
  if x := mx.get("wisp"):  # 怨火: 続けて当て損なうほど、次の一撃が重い
    dmg *= 1 + x * min(WISP_STACK, me.get("missed", 0))
  me["blows"] = me.get("blows", 0) + 1  # この戦いで攻めた数（かわされても、ガードされても数える）
  r = rng.random()
  sure = bool(feint) and rng.random() < feint  # 奇策: かわされず、ガードされず、読み打ち
  if sure:
    r = 1.0
  elif r >= ev and "flow" in oready and rng.random() < oready.pop("flow"):
    me["cm"] += FLOW_DELAY  # 流水: かわされなかった一撃を受け流す（反撃はない）。次の一撃が遅れる
    return
  elif r >= ev and not again and "soar" in oready and rng.random() < oready.pop("soar"):
    return  # 飛翔: 当たるはずの一撃を、舞い上がってかわす（反撃はない）
  if r >= ev and "adamant" in oready:  # 金剛: かわされなかった一撃が軽い（1 なら打ち消す）
    dmg *= 1 - oready.pop("adamant")
  if r < ev:  # かわされて、反撃を受ける（自分の機動で減る。相手の残影で重い）
    back = c["counter"] * (c["dmg0"] + c["dmg"] * _attack(o, c))
    me["missed"] = me.get("missed", 0) + 1
    _hurt(me, back * max(0.2, 1 - c["ctr_mob"] * s["mob"]) * ox.get("ctr_mul", 1) * (1 - mx.get("shell", 0)), rng)
    _snag(me, op)
    if x := ox.get("bob"):  # 浮沈: 次の一撃は、会心が出やすい
      op.setdefault("ready", {})["bob"] = x
    if x := ox.get("swift"):  # 空蝉: かわした側の次の一撃が早まり、かわされにくい
      op["cm"] *= 1 - x
      op.setdefault("ready", {})["swift"] = x
  elif r < ev + gd:  # ガード（相手の返刃なら、斬り返される）
    through = min(1.0, c["gd_through"] + mx.get("quake", 0))  # 地鳴: ガードの上から響く
    _land(me, op, _bulk(op, dmg * through * (1 - ox.get("iron", 0))), rng)  # 鉄身: 構えた守りは、通りにくい
    _snag(me, op)
    me["missed"] = me.get("missed", 0) + 1
    if (x := ox.get("siege")) and op["hp"] > 0:  # 籠城: 受け止めて、立て直す
      op["hp"] = min(op["hp_max"], op["hp"] + op["hp_max"] * x)
    if (x := ox.get("grit")) and op["hp"] > 0:  # 反骨: 次の一撃が重い
      op.setdefault("ready", {})["grit"] = 1 + x
    if (x := ox.get("bob")) and op["hp"] > 0:  # 浮沈: 次の一撃は、会心が出やすい
      op.setdefault("ready", {})["bob"] = x
    if p := ox.get("parry"):
      back = (c["dmg0"] + c["dmg"] * _attack(o, c)) * max(c["guard_min"], 1 - c["mel_guard"] * s["guard"])
      _hurt(me, back * p * _shield(me) * (1 - mx.get("shell", 0)), rng)
  else:
    me["missed"] = 0
    crit, read = rng.random() < c["crit"] * s["wit"] + me.get("gnosis", 0.0) + bob, sure or r < ev + gd + rd
    if (x := ox.get("laugh")) and (crit or read) and rng.random() < x:  # 哄笑: 会心にも読み打ちにもならない
      crit = read = False
    if crit:
      dmg *= c["crit_mul"]
    hit = _bulk(op, dmg * (c["read_mul"] * (1 - ox.get("iron", 0)) if read else 1.0))  # 鉄身: 読み打ちも軽い
    guts = op.get("guts")
    _land(me, op, hit, rng)
    # 呑舟: 弱った相手を、そのまま飲み込む（自分が水鏡で倒れたとき・相手がこの一撃を不屈で耐えたときは、飲み込めない）
    if (x := mx.get("gulp")) and me["hp"] > 0 and op.get("guts") == guts and 0 < op["hp"] <= op["hp_max"] * x:
      op["aegis"] = 0.0
      _hurt(op, op["hp"], rng)
    if x := mx.get("bleed"):  # 裂傷: 当てた傷から、しばらく血が流れる
      op["wound"] = op.get("wound", 0.0) + hit * x
      op["wound_rate"] = op["wound"] / BLEED_TIME
    if x := mx.get("foxfire"):  # 瘴気: 相手が疲れやすくなる
      op["tire"] = min(TIRE_MAX, op.get("tire", 0.0) + x)
    if x := mx.get("sunder"):  # 破甲: 相手の防御が下がる（次の _refresh から効く）
      op["rent"] = min(SUNDER_MAX, op.get("rent", 0.0) + x)
    if x := mx.get("torrent"):  # 奔流: 続けて当てるほど、次の一撃が早い
      me["streak"] = streak + 1
      me["cm"] *= 1 - min(TORRENT_MAX, x * me["streak"])
    if (x := mx.get("dream")) and not op.get("asleep") and rng.random() < x:  # 夢幻: 相手が眠り、次の一撃が遅れる
      op["cm"] += DREAM_DELAY
      op["asleep"] = True
    if (x := mx.get("jolt")) and not me.get("jolted"):  # 震天: 初めて当たった一撃で、相手の次の一撃が遅れる
      if op.get("near"):
        op["cm"] = max(0.0, op["cm"]) + x
      else:  # まだ近間に入っていなければ、入ったときの最初の一撃が遅れる（_close_in）
        op["numb"] = x
      me["jolted"] = True
    if (x := mx.get("hook")) and op["hp"] > 0:  # 逆鉤: 髪の鉤で捕らえる
      me.setdefault("ready", {})["hook"] = x
    if x := mx.get("chill"):  # 霜枯: 相手の攻撃が遅くなっていく（次の _refresh から効く）
      op["frost"] = min(CHILL_MAX, op.get("frost", 0.0) + x)
    if (k := mx.get("combo")) and op["hp"] > 0 and me["hp"] > 0 and rng.random() < k:  # 連撃: もう一撃
      _land(me, op, _bulk(op, dmg), rng)
  if r >= ev and op["hp"] > 0 and (x := ox.get("morph")):  # 化身: 受けたら姿を変え、次の一撃をかわしやすくなる
    op.setdefault("ready", {})["morph"] = x
  # 双腕: かわされるかガードされたら、すぐに打ち直す（連閃でもう一撃が決まっていれば、それに任せる）
  if r < ev + gd and me["cm"] > 0 and (x := mx.get("twin")) and rng.random() < x:
    me["cm"], me["again"] = 0.0, True


def _weaken(f: dict, hex_: float) -> None:
  """呪縛を受けた f の武力・武芸を、その戦いの間だけ hex_ の割合下げる（_refresh で効かせ、戦いの終わりに外す。重ならない）。"""
  if hex_ > 0:
    f["weak"] = hex_
  else:
    f.pop("weak", None)


def _top(f: dict) -> str:
  """f のいちばん高い能力（疲れで落ちる 6 つの中で、戦い始めの値。同じなら FADE の並びで先のもの。妖変・写身で使う）。"""
  return max(FADE, key=lambda k: f["s0"][k])


def _ready(f: dict, foes: list[dict]) -> None:
  """戦いの初めの用意: 攻撃の待ちを 0 にし、相手（foes）の呪縛・影縫（一番大きいものだけ）・妖変・足重と威圧を受け、
  相手の能力を写し取り（写身）、護法の守りを付ける。"""
  f["cm"] = 0.0
  _weaken(f, max((o["fx"].get("hex", 0) for o in foes), default=0))
  f["slow"] = max((o["fx"].get("bind", 0) for o in foes), default=0)
  f["aegis"] = f["fx"].get("aegis", 0) * f["hp_max"]
  top = _top(f)
  x = max((o["fx"].get("omen", 0) for o in foes), default=0)
  f["jinx"] = (top, x) if x else None
  f["mired"] = max((o["fx"].get("mire", 0) for o in foes), default=0)
  if x := f["fx"].get("mimic"):
    o = max(foes, key=lambda o: o["s0"][_top(o)])
    f["mimic"] = (_top(o), x * o["s0"][_top(o)])
  f["near"] = False
  f["dread"] = max((o["fx"].get("dread", 0) for o in foes), default=0)
  f["cowed"] = DREAD_HITS if f["dread"] else 0


def _clear(f: dict) -> None:
  """戦いの終わり: その戦いの間だけの印を外す（次の戦いに持ち越さない）。"""
  for key in (
    "cm",
    "weak",
    "slow",
    "aegis",
    "ready",
    "wound",
    "wound_rate",
    "near",
    "dread",
    "cowed",
    "tire",
    "streak",
    "again",
    "asleep",
    "blows",
    "rent",
    "gaze",
    "jinx",
    "mimic",
    "missed",
    "climb",
    "jolted",
    "numb",
    "frost",
    "mired",
    "gnosis",
    "leafed",
    *TEAM_BOONS,
  ):
    f.pop(key, None)
  f["hp"] = max(0.0, f["hp"])


def fight(a: dict, b: dict, rng: random.Random, coef: dict | None = None) -> dict:
  """a と b（fighter）が戦う。a・b の hp は書き換える（戦いのあとの残り HP）。
  戻り値: {"winner": 0 か 1, "time": 決着の秒, "timeout": 時間切れか}。
  時間切れなら、残り HP の割合が多いほうの勝ち（同じなら抽選）。同じ 0.1 秒の中では a が先に動く。"""
  c = coef or DEFAULT_COEF
  F = [a, b]
  dt = c["dt"]
  t = 0.0

  def done(i: int, timeout: bool = False) -> dict:
    for f in F:
      _clear(f)
    return {"winner": i, "time": round(t, 1), "timeout": timeout}

  for i, f in enumerate(F):
    _ready(f, [F[1 - i]])
  while t < c["time_limit"]:
    for f in F:
      _refresh(f, t, c)
    for i in (0, 1):
      _close_in(F[i], F[1 - i], t, c)
    if _due(t, BOON_PERIOD, c):
      for i in (0, 1):
        _boon(F[i])
    if _due(t, THUNDER_PERIOD, c):
      for i in (0, 1):
        _thunder(F[i], F[1 - i], rng)
        if F[1 - i]["hp"] <= 0:  # 倒れた相手に、かわされて反撃を受けないよう、ここで決着にする
          return done(i)
    for i in (0, 1):
      me, op = F[i], F[1 - i]
      _tick(me, dt, rng)
      if me["near"]:
        _strike(me, op, rng, c)
      if op["hp"] <= 0 and me["hp"] > 0:
        return done(i)
      if me["hp"] <= 0:
        return done(1 - i)
    t += dt

  ra, rb = a["hp"] / a["hp_max"], b["hp"] / b["hp_max"]
  return done(rng.randrange(2) if ra == rb else (0 if ra > rb else 1), timeout=True)


def _aim(party: list[dict], left: list[int], rng: random.Random, c: dict) -> int:
  """大物・主の狙い: 倒れていないもののふ（left の番号）から、e^(taunt×(防御 + 体力)/100) の重みで抽選する。"""
  v = [c["taunt"] * (party[i]["s0"]["guard"] + party[i]["s0"]["vit"]) / 100 for i in left]
  w = [math.exp(x - max(v)) for x in v]  # いちばん大きい重みを 1 にそろえる（大きな能力でもあふれない）
  r = rng.random() * sum(w)
  for i, x in zip(left, w):
    if r < x:
      return i
    r -= x
  return left[-1]


def fight_party(party: list[dict], foe: dict, rng: random.Random, coef: dict | None = None) -> dict:
  """何人か（party。fighter の一覧）が、大物・主（foe）と同時に戦う。HP は書き換える。
  大物・主の HP は foe_hp 倍（満タンから）、全員の疲れ方は party_fade 倍。approach 秒で全員が近間に入る（縮地なら、その人だけ早い）。
  大物は 1 人（狙い）だけを攻める。狙いは e^(taunt×(防御 + 体力)/100) の重みの抽選で決め（taunt 0 ならランダム）、
  retarget 秒ごと（#693）と、狙いが倒れたときに、倒れていない人から引き直す（同じ人に当たることもある）。
  同じ 0.1 秒の中では、party の順に動き、大物が最後に動く。party_time_limit 秒で決着がつかなければ、大物が逃げる（負け）。
  戻り値: {"win": もののふが勝ったか, "time": 決着の秒, "timeout": 時間切れか, "down": 倒れた人数}。"""
  c = coef or DEFAULT_COEF
  dt, k = c["dt"], c["party_fade"]
  foe["hp_max"] *= c["foe_hp"]
  foe["hp"] = foe["hp_max"]
  everyone = [*party, foe]
  _ready(foe, party)  # 組の呪縛・影縫は一番大きいものだけ
  for h in party:
    _ready(h, [foe])
  target = _aim(party, list(range(len(party))), rng, c)
  t, aim_at = 0.0, c["retarget"]

  def done(win: bool, timeout: bool = False) -> dict:
    for f in everyone:
      _clear(f)
    return {"win": win, "time": round(t, 1), "timeout": timeout, "down": sum(f["hp"] <= 0 for f in party)}

  while t < c["party_time_limit"]:
    for f in everyone:
      _refresh(f, t, c, k)
    for h in party:
      _close_in(h, foe, t, c)
    _close_in(foe, party[target], t, c)
    if _due(t, BOON_PERIOD, c):
      for h in party:
        if h["hp"] > 0:
          _boon(h)
      _boon(foe)
    if _due(t, THUNDER_PERIOD, c):
      for h in party:
        _thunder(h, foe, rng)
      _thunder(foe, party[target], rng)
      if foe["hp"] <= 0:
        return done(True)
    for h in party:
      if h["hp"] <= 0:
        continue
      _tick(h, dt, rng)
      if h["near"]:
        _strike(h, foe, rng, c)
      if foe["hp"] <= 0:
        return done(True)
    if party[target]["hp"] <= 0 or t >= aim_at - 1e-9:
      left = [i for i, h in enumerate(party) if h["hp"] > 0]
      if not left:
        return done(False)
      target = _aim(party, left, rng, c)
      while aim_at <= t + 1e-9:  # 次に引き直す時（倒れて引き直したときも、間隔は戦いの初めから数える）
        aim_at += c["retarget"]
    _tick(foe, dt, rng)
    if foe["near"]:
      _strike(foe, party[target], rng, c)
    if foe["hp"] <= 0:  # 反撃か、裂傷の傷で倒れた
      return done(True)
    if all(h["hp"] <= 0 for h in party):
      return done(False)
    t += dt
  return done(False, timeout=True)


def scaled(stats: dict, k: float) -> dict:
  """能力を k 倍したもの（物の怪の能力を、型の配分 × 倍率で作るとき）。"""
  return {key: stats[key] * k for key in STATS}
