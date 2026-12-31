"""「初討伐の証」の家紋の SVG を作る（#725。足し方は docs/KAMON.md）。

使い方:
- python tools/kamon.py assets/img/kamon          SVG を書き出す（使わなくなったファイルは消さずに、stale と知らせる）
- python tools/kamon.py assets/img/kamon --check  書き出さずに、図案とファイルが合っているかだけを確かめる
"""

import argparse
import json
import re
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent

# 敵の ID → (モチーフ, 内側の SVG（64×64 の座標）)。外枠・配色・title は render が付ける
MARKS = {
  "den_lord": (
    "双角と盃",
    '<g transform="translate(32 32) scale(0.84) translate(-32 -32)"><path d="M14 28Q14 16 27 11Q19 21 27 28ZM37 28Q45 21 37 11Q50 16 50 28ZM12 31H52Q49 41 35 43V46L42 49V52H22V49L29 46V43Q15 41 12 31Z"/><path d="M32 17L37 23 32 28 27 23Z"/></g>',
  ),
  "kyubi": (
    "狐の面",
    '<path fill-rule="evenodd" d="M15 12L27 21Q32 19 37 21L49 12Q53 31 43 41L32 53 21 41Q11 31 15 12ZM19 28Q22 36 29 36Q26 29 19 28ZM45 28Q38 29 35 36Q42 36 45 28ZM32 42L28.5 44 32 48 35.5 44Z"/>',
  ),
  "yato_no_kami": (
    "角のある蛇の目",
    '<g transform="translate(32 32) scale(0.82) translate(-32 -32)"><path d="M22 22Q12 18 13 8Q18 16 28 18ZM42 22Q52 18 51 8Q46 16 36 18Z"/><path fill-rule="evenodd" d="M9 34Q20 20 32 20Q44 20 55 34Q44 48 32 48Q20 48 9 34ZM32 24A10 10 0 1 0 32 44A10 10 0 1 0 32 24Z"/><path d="M32 25Q36 34 32 43Q28 34 32 25Z"/><path fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" d="M32 48V52M32 52L28 56M32 52L36 56"/></g>',
  ),
  "momiji": (
    "紅葉の一葉",
    '<path transform="translate(32 33.5) scale(0.88)" d="M0 -25L5 -12 15 -18 13 -6 24 -4 13 4 16 14 3 10V20H-3V10L-16 14 -13 4 -24 -4 -13 -6 -15 -18 -5 -12Z"/>',
  ),
  "ryomen_sukuna": (
    "背中合わせの二面",
    '<g transform="translate(32 32) scale(0.84) translate(-32 -32)"><path fill-rule="evenodd" d="M30 11Q15 14 15 26L9 35H16L19 43H25V50L30 53ZM16 24L26 22V29Z"/><g transform="translate(64 0) scale(-1 1)"><path fill-rule="evenodd" d="M30 11Q15 14 15 26L9 35H16L19 43H25V50L30 53ZM16 24L26 22V29Z"/></g></g>',
  ),
  "kuzuryu": (
    "九つの竜鱗",
    '<g transform="translate(32 32) scale(0.91) translate(-32 -32)"><g transform="rotate(0 32 32)"><path fill-rule="evenodd" d="M32 9L37 16 32 23 27 16Z"/></g><g transform="rotate(40 32 32)"><path fill-rule="evenodd" d="M32 9L37 16 32 23 27 16Z"/></g><g transform="rotate(80 32 32)"><path fill-rule="evenodd" d="M32 9L37 16 32 23 27 16Z"/></g><g transform="rotate(120 32 32)"><path fill-rule="evenodd" d="M32 9L37 16 32 23 27 16Z"/></g><g transform="rotate(160 32 32)"><path fill-rule="evenodd" d="M32 9L37 16 32 23 27 16Z"/></g><g transform="rotate(200 32 32)"><path fill-rule="evenodd" d="M32 9L37 16 32 23 27 16Z"/></g><g transform="rotate(240 32 32)"><path fill-rule="evenodd" d="M32 9L37 16 32 23 27 16Z"/></g><g transform="rotate(280 32 32)"><path fill-rule="evenodd" d="M32 9L37 16 32 23 27 16Z"/></g><g transform="rotate(320 32 32)"><path fill-rule="evenodd" d="M32 9L37 16 32 23 27 16Z"/></g><path fill-rule="evenodd" d="M32 23L41 32 32 41 23 32Z"/></g>',
  ),
  "ecchu_kecho": (
    "翼を広げた怪鳥",
    '<g transform="translate(32 32) scale(0.86) translate(-32 -32)"><path d="M32 13L36 19 35 24Q44 14 57 15Q54 20 49 22Q54 23 55 25Q50 29 45 29Q49 31 49 33Q43 37 37 35L39 45 45 52 36 49 32 55 28 49 19 52 25 45 27 35Q21 37 15 33Q15 31 19 29Q14 29 9 25Q10 23 15 22Q10 20 7 15Q20 14 29 24L28 19Z"/></g>',
  ),
  "akiba_sanjakubo": (
    "天狗火",
    '<g transform="translate(32 32) scale(0.91) translate(-32 -32)"><path fill-rule="evenodd" d="M32 10Q42 18 40 29L46 22Q57 49 32 53Q8 49 18 25L23 33Q22 24 32 10ZM32 28Q28 36 25 39Q22 46 32 50Q43 46 39 39Z"/></g>',
  ),
  "tagamaru": (
    "岩屋と金棒",
    '<path fill-rule="evenodd" d="M13 45Q12 27 21 19Q32 9 43 19Q52 27 51 45H43Q44 31 38 25Q32 20 26 25Q20 31 21 45Z"/><path d="M29 27H35L37 43H27ZM30 45H34V52H30Z"/>',
  ),
  "sea_monk": (
    "波間の影",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M17 34V29A15 15 0 0 1 47 29V34Q40 37 32 31Q24 37 17 34ZM22 24L29 26V29L22 27ZM42 24L35 26V29L42 27Z"/><path d="M10 34Q20 42 32 35Q44 42 54 34L52 40Q44 46 32 40Q20 46 12 40ZM16 44Q23 48 32 44Q41 48 48 44Q45 53 32 49Q19 53 16 44"/></g>',
  ),
  "great_eagle": (
    "羽団扇",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M28 42Q12 40 11 29L22 33Q13 26 18 18L28 30Z"/><g transform="translate(64 0) scale(-1 1)"><path fill-rule="evenodd" d="M28 42Q12 40 11 29L22 33Q13 26 18 18L28 30Z"/></g><path fill-rule="evenodd" d="M32 9Q42 17 32 30Q22 17 32 9M29 33H35V54H29Z"/></g>',
  ),
  "rock_golem": (
    "巨人の足跡",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><g transform="rotate(20 32 32)"><path fill-rule="evenodd" d="M22 27Q30 21 40 27Q46 32 39 42Q38 55 28 53Q21 52 24 41Q16 33 22 27"/><circle cx="21" cy="19" r="5"/><circle cx="32" cy="16" r="4"/><circle cx="41" cy="18" r="3.5"/><circle cx="48" cy="24" r="3"/></g></g>',
  ),
  "yeti": (
    "六花",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path transform="rotate(0 32 32)" d="M30 32V23L23 16 26 13 30 17V9H34V17L38 13 41 16 34 23V32Z"/><path transform="rotate(60 32 32)" d="M30 32V23L23 16 26 13 30 17V9H34V17L38 13 41 16 34 23V32Z"/><path transform="rotate(120 32 32)" d="M30 32V23L23 16 26 13 30 17V9H34V17L38 13 41 16 34 23V32Z"/><path transform="rotate(180 32 32)" d="M30 32V23L23 16 26 13 30 17V9H34V17L38 13 41 16 34 23V32Z"/><path transform="rotate(240 32 32)" d="M30 32V23L23 16 26 13 30 17V9H34V17L38 13 41 16 34 23V32Z"/><path transform="rotate(300 32 32)" d="M30 32V23L23 16 26 13 30 17V9H34V17L38 13 41 16 34 23V32Z"/></g>',
  ),
  "domeki": (
    "闇に光る目",
    '<g transform="translate(32 20) scale(1)"><path fill-rule="evenodd" d="M-13 0Q0 -14 13 0Q0 14 -13 0ZM0 -5.5A5.5 5.5 0 1 0 0 5.5A5.5 5.5 0 1 0 0 -5.5Z"/></g><g transform="translate(19 39) scale(0.92)"><path fill-rule="evenodd" d="M-13 0Q0 -14 13 0Q0 14 -13 0ZM0 -5.5A5.5 5.5 0 1 0 0 5.5A5.5 5.5 0 1 0 0 -5.5Z"/></g><g transform="translate(45 39) scale(0.92)"><path fill-rule="evenodd" d="M-13 0Q0 -14 13 0Q0 14 -13 0ZM0 -5.5A5.5 5.5 0 1 0 0 5.5A5.5 5.5 0 1 0 0 -5.5Z"/></g>',
  ),
  "yatsukahagi": (
    "ひと跨ぎの長い脚",
    '<path fill="none" stroke="currentColor" stroke-width="6" stroke-linejoin="round" stroke-linecap="round" d="M32 19L44 31 40 49H48M32 19L18 30 13 45 19 50"/><circle cx="32" cy="14" r="5"/>',
  ),
  "hachimen_daio": (
    "八つの面をもつ兜の輪",
    '<g><path transform="rotate(0 32 32)" d="M32 8L38 19H26Z"/><path transform="rotate(45 32 32)" d="M32 8L38 19H26Z"/><path transform="rotate(90 32 32)" d="M32 8L38 19H26Z"/><path transform="rotate(135 32 32)" d="M32 8L38 19H26Z"/><path transform="rotate(180 32 32)" d="M32 8L38 19H26Z"/><path transform="rotate(225 32 32)" d="M32 8L38 19H26Z"/><path transform="rotate(270 32 32)" d="M32 8L38 19H26Z"/><path transform="rotate(315 32 32)" d="M32 8L38 19H26Z"/><path fill-rule="evenodd" d="M32 19A13 13 0 1 0 32 45A13 13 0 1 0 32 19ZM23 28L31 32 25 35ZM41 28L33 32 39 35ZM27 39H37L32 42Z"/></g>',
  ),
  "januke": (
    "崩れる山と岩",
    '<path d="M10 48L27 14 37 30 31 34 39 40 34 48Z"/><circle cx="46" cy="29" r="4.5"/><circle cx="50" cy="40" r="3.5"/><circle cx="43" cy="46" r="4.5"/>',
  ),
  "hida_sarugami": (
    "猿の面",
    '<path fill-rule="evenodd" d="M32 11Q44 11 48 22A7 7 0 0 1 49 36Q45 52 32 53Q19 52 15 36A7 7 0 0 1 16 22Q20 11 32 11ZM32 25Q26 19 21 24Q17 31 24 37Q20 47 32 48Q44 47 40 37Q47 31 43 24Q38 19 32 25Z"/><circle cx="26.5" cy="30" r="2.6"/><circle cx="37.5" cy="30" r="2.6"/><path d="M26 41H38Q36 46 32 46T26 41Z"/>',
  ),
  "yashagaike_ryu": (
    "水鏡に映る三日月",
    '<path d="M39 10A13 13 0 1 0 46 24A11 11 0 0 1 39 10Z"/><path d="M10 36Q32 30 54 36L51 40Q32 35 13 40ZM15 43Q32 39 49 43L45 47Q32 43 19 47ZM22 50Q32 47 42 50L32 54Z"/>',
  ),
  "nikutsuki_men": (
    "角のある鬼の面",
    '<path fill-rule="evenodd" d="M18 24L12 9 25 17H39L52 9 46 24V36Q44 50 32 54Q20 50 18 36ZM22 26L30 30V33L22 31ZM42 26L34 30V33L42 31ZM24 40H40L37 46 34 42.500 32 46 30 42.500 27 46Z"/>',
  ),
  "chota_mujina": (
    "狢の顔",
    '<path fill-rule="evenodd" d="M14 12Q21 10 25 16Q32 13 39 16Q43 10 50 12Q54 18 49 24Q52 34 45 42Q40 52 32 54Q24 52 19 42Q12 34 15 24Q10 18 14 12ZM22 23Q17 31 22 37Q28 37 29 31Q28 24 22 23ZM42 23Q36 24 35 31Q36 37 42 37Q47 31 42 23ZM32 42Q28 42 28 45Q30 48 32 48Q34 48 36 45Q36 42 32 42Z"/><path d="M25 28A2.500 2.500 0 1 0 25 33A2.500 2.500 0 1 0 25 28ZM39 28A2.500 2.500 0 1 0 39 33A2.500 2.500 0 1 0 39 28Z"/>',
  ),
  "kashima_onamazu": (
    "要石と大鯰",
    '<g transform="translate(32 32) scale(0.84) translate(-32 -32)"><path d="M24 20Q24 9 32 9Q40 9 40 20L37 25H27Z"/><path fill-rule="evenodd" d="M12 40Q14 28 32 28Q50 28 52 40Q48 53 32 53Q16 53 12 40ZM22 34A2.500 2.500 0 1 0 22 39A2.500 2.500 0 1 0 22 34ZM42 34A2.500 2.500 0 1 0 42 39A2.500 2.500 0 1 0 42 34ZM19 43Q32 50 45 43Q32 45 19 43Z"/><path fill="none" stroke="currentColor" stroke-width="2.500" stroke-linecap="round" d="M15 34Q8 31 9 22M49 34Q56 31 55 22M16 47Q10 48 9 53M48 47Q54 48 55 53"/></g>',
  ),
  "akuru_o": (
    "六振りの刃",
    '<g transform="translate(32 32)">'
    + "".join(
      f'<path transform="rotate({d})" d="M-1.500 -7L-3 -9V-11H3V-9L1.500 -7ZM-2.500 -12.500Q-3 -20 2 -24Q3.500 -18 2.500 -12.500Z"/>'
      for d in range(0, 360, 60)
    )
    + '<path d="M0 -5L4.300 -2.500V2.500L0 5 -4.300 2.500V-2.500Z"/></g>',
  ),
  "noto_saruoni": (
    "目を射た筒矢",
    '<path fill-rule="evenodd" d="M27 13L31 21Q46 22 48 35Q46 51 29 52Q12 50 12 35Q13 24 21 21ZM22 32A4 4 0 1 0 22 40A4 4 0 1 0 22 32ZM21 44Q29 48 38 44L36 48H23Z"/><path d="M35 32L49 14 47 10 55 9 55 17 51 16 38 35Z"/>',
  ),
  "yasaburo_baba": (
    "風に乱れる髪と櫛",
    '<path fill="none" stroke="currentColor" stroke-width="4.5" stroke-linecap="round" d="M12 18Q24 9 34 17T53 15M11 28Q23 19 33 27T54 25"/><path d="M14 40Q32 28 50 40V44H47V53H43V44H39.500V53H35.500V44H32V53H28V44H24.500V53H20.500V44H17V53H14Z"/>',
  ),
  "nue": (
    "雷雲",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M17 34A8 8 0 0 1 20 18Q29 4 40 18A9 9 0 0 1 48 34H37L43 23H28L22 34ZM31 27H37L31 38H42L23 54L28 42H21Z"/></g>',
  ),
  "tenryu_serpent": (
    "川を下る蛇",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill="none" stroke="currentColor" stroke-width="7" stroke-linejoin="round" stroke-linecap="round" d="M37 18C15 8 13 34 32 32S50 55 19 47"/><path fill-rule="evenodd" d="M32 11L49 17 51 26 34 24Z M42 17L46 20 41 21Z"/></g>',
  ),
  "giant_centipede": (
    "百足の節",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill="none" stroke="currentColor" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" d="M29 19L22 13M28 25L16 21M28 33H14M28 41L16 45M29 47L23 52"/><g transform="translate(64 0) scale(-1 1)"><path fill="none" stroke="currentColor" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" d="M29 19L22 13M28 25L16 21M28 33H14M28 41L16 45M29 47L23 52"/></g><circle cx="32" cy="20" r="6"/><circle cx="32" cy="34" r="6"/><circle cx="32" cy="47" r="5"/></g>',
  ),
  "ushi_oni": (
    "牛の角と鼻輪",
    '<g transform="translate(32 32) scale(0.96) translate(-32 -32)"><path fill-rule="evenodd" d="M13 16Q9 35 26 33L30 22Q17 26 13 16"/><g transform="translate(64 0) scale(-1 1)"><path fill-rule="evenodd" d="M13 16Q9 35 26 33L30 22Q17 26 13 16"/></g><path fill-rule="evenodd" d="M19 25H45L38 44H26ZM22 29L30 32 29 36 24 34ZM42 29L34 32 35 36 40 34Z"/><path fill="none" stroke="currentColor" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" d="M27 43A6 6 0 1 0 37 43"/></g>',
  ),
  "isonade": (
    "波切りの尾びれ",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M32 28Q23 15 11 19Q13 32 24 34L28 42H32Z"/><g transform="translate(64 0) scale(-1 1)"><path fill-rule="evenodd" d="M32 28Q23 15 11 19Q13 32 24 34L28 42H32Z"/></g><path fill-rule="evenodd" d="M13 40Q24 47 32 44Q40 47 51 40Q44 53 32 50Q20 53 13 40"/></g>',
  ),
  "kainan_hoshi": (
    "波に浮かぶ笠",
    '<g transform="translate(32 32) scale(1.0) translate(-32 -32)"><path fill-rule="evenodd" d="M32 9L55 29Q32 37 9 29ZM18 35Q32 40 46 35L43 42Q32 46 21 42Z"/><path d="M11 45Q21 53 32 46Q43 53 53 45Q48 57 32 53Q16 57 11 45"/></g>',
  ),
  "yahirowani": (
    "鰐の大口",
    '<path d="M8 26Q20 10 54 19L55 26L49 26L45 34L40 26L35 34L30 26L25 34L20 26Z"/><path d="M8 38L15 38L20 32L25 40L30 34.500L35 42L40 36L45 43L51 38Q46 53 28 51Q14 49 8 38Z"/>',
  ),
  "shichinin_bozu": (
    "七つの数珠玉",
    '<circle cx="32" cy="32" r="7"/><circle cx="32.0" cy="15.0" r="6.5"/><circle cx="46.7" cy="23.5" r="6.5"/><circle cx="46.7" cy="40.5" r="6.5"/><circle cx="32.0" cy="49.0" r="6.5"/><circle cx="17.3" cy="40.5" r="6.5"/><circle cx="17.3" cy="23.5" r="6.5"/>',
  ),
  "akuro_o": (
    "王冠と横一文字",
    '<g transform="translate(32 32) scale(0.84) translate(-32 -32)"><path fill-rule="evenodd" d="M11 21L24 27 32 12 40 27 53 21 46 40H18ZM32 26L37 32 32 37 27 32ZM20 44H44L41 50H23Z"/></g>',
  ),
  "yamamoto_gorozaemon": (
    "魔物の木槌",
    '<g transform="translate(32 32) scale(0.96) translate(-32 -32)"><g transform="rotate(38 32 32)"><path fill-rule="evenodd" d="M15 15H49V31H15ZM19 18V28H22V18ZM42 18V28H45V18Z"/><path d="M29 33H35V54H29Z"/></g></g>',
  ),
  "heike_onryo": (
    "蝶と鬼火",
    '<g transform="translate(32 32) scale(0.96) translate(-32 -32)"><path fill-rule="evenodd" d="M30 30Q24 13 12 15Q8 27 18 33Q12 40 19 47Q28 46 30 36ZM19 21Q24 22 25 28Q19 28 19 21Z"/><g transform="translate(64 0) scale(-1 1)"><path fill-rule="evenodd" d="M30 30Q24 13 12 15Q8 27 18 33Q12 40 19 47Q28 46 30 36ZM19 21Q24 22 25 28Q19 28 19 21Z"/></g><path d="M32 38Q32 43 36 47A5.500 5.500 0 1 1 27 47Q31 44 32 38Z"/></g>',
  ),
  "yagyo_san": (
    "首切れ馬の蹄",
    '<g transform="translate(32 32) scale(1) translate(-32 -32)"><path fill-rule="evenodd" d="M32 11Q50 12 50 32Q50 44 43 52L35 48Q41 40 41 32Q41 21 32 21Q23 21 23 32Q23 40 29 48L21 52Q14 44 14 32Q14 12 32 11Z"/><path d="M32 27A5 5 0 1 0 32 37A5 5 0 1 0 32 27Z"/></g>',
  ),
  "yakusa_ikazuchi": (
    "八つの雷",
    '<g transform="translate(32 32) scale(0.84) translate(-32 -32)"><g transform="rotate(0 32 32)"><path d="M34 7L26 17H31L28 25L38 14H33Z"/></g><g transform="rotate(45 32 32)"><path d="M34 7L26 17H31L28 25L38 14H33Z"/></g><g transform="rotate(90 32 32)"><path d="M34 7L26 17H31L28 25L38 14H33Z"/></g><g transform="rotate(135 32 32)"><path d="M34 7L26 17H31L28 25L38 14H33Z"/></g><g transform="rotate(180 32 32)"><path d="M34 7L26 17H31L28 25L38 14H33Z"/></g><g transform="rotate(225 32 32)"><path d="M34 7L26 17H31L28 25L38 14H33Z"/></g><g transform="rotate(270 32 32)"><path d="M34 7L26 17H31L28 25L38 14H33Z"/></g><g transform="rotate(315 32 32)"><path d="M34 7L26 17H31L28 25L38 14H33Z"/></g><path d="M32 26A6 6 0 1 0 32 38A6 6 0 1 0 32 26Z"/></g>',
  ),
  "ura": (
    "鬼ノ城",
    '<g transform="translate(32 32) scale(0.91) translate(-32 -32)"><path fill-rule="evenodd" d="M14 24L32 11 50 24H42L52 34H12L22 24Z M20 38H44V49H36V41H28V49H20Z"/></g>',
  ),
  "inugami_gyobu": (
    "隠れ蓑と木の葉",
    '<g transform="translate(32 32) scale(0.91) translate(-32 -32)"><path fill-rule="evenodd" d="M32 10Q13 11 14 31Q33 32 32 10M36 17Q47 13 51 28Q38 31 36 17M31 28L13 43 23 47 29 39 28 51H36L35 39 41 47 51 43Z"/></g>',
  ),
  "suzuka_oni": (
    "峠の双刀",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M15 15Q13 27 37 44L41 40Z M32 45L45 32 48 35 35 48ZM41 46L46 41 52 47 47 52Z"/><g transform="translate(64 0) scale(-1 1)"><path fill-rule="evenodd" d="M15 15Q13 27 37 44L41 40Z M32 45L45 32 48 35 35 48ZM41 46L46 41 52 47 47 52Z"/></g></g>',
  ),
  "inosasao": (
    "笹と猪牙",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M12 23Q10 48 30 50V41Q19 39 12 23M30 36Q28 18 17 17Q18 31 30 36"/><g transform="translate(64 0) scale(-1 1)"><path fill-rule="evenodd" d="M12 23Q10 48 30 50V41Q19 39 12 23M30 36Q28 18 17 17Q18 31 30 36"/></g><path fill-rule="evenodd" d="M32 9Q40 18 32 29Q24 18 32 9"/></g>',
  ),
  "ibaraki_doji": (
    "鬼の片腕",
    '<g transform="translate(32 32) scale(0.96) translate(-32 -32)"><g transform="rotate(-23 32 32)"><path fill-rule="evenodd" d="M19 33V18L25 24V12L31 20 35 10 38 21 46 16 43 32 51 26Q52 35 39 41V51H23V40ZM24 29L32 36 40 29Z"/></g></g>',
  ),
  "kuma_doji": (
    "熊の掌",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M18 42Q32 15 46 42Q49 53 32 49Q15 53 18 42"/><circle cx="15" cy="29" r="4.5"/><circle cx="25" cy="18" r="5"/><g transform="translate(64 0) scale(-1 1)"><circle cx="15" cy="29" r="4.5"/><circle cx="25" cy="18" r="5"/></g></g>',
  ),
  "rashomon_oni": (
    "羅生門",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M11 17Q32 22 53 17L49 26H15ZM13 30H51V35H45V49H39V35H25V49H19V35H13Z"/></g>',
  ),
  "katsuragi_tsuchigumo": (
    "八脚の蜘蛛",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill="none" stroke="currentColor" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" d="M27 30L20 22V15M25 33L16 30 13 24M25 36L15 39 14 43M28 40L22 45V50"/><g transform="translate(64 0) scale(-1 1)"><path fill="none" stroke="currentColor" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" d="M27 30L20 22V15M25 33L16 30 13 24M25 36L15 39 14 43M28 40L22 45V50"/></g><circle cx="32" cy="22" r="6"/><path fill-rule="evenodd" d="M32 28Q49 36 32 54Q15 36 32 28M32 34L36 39 32 44 28 39Z"/></g>',
  ),
  "hyakki_yako": (
    "夜行の三つ火",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><g transform="translate(7 -1) scale(.77)"><path fill-rule="evenodd" d="M32 11Q31 17 38 24A9 9 0 1 1 22 25Z"/></g><g transform="translate(-3 21) scale(.77)"><path fill-rule="evenodd" d="M32 11Q31 17 38 24A9 9 0 1 1 22 25Z"/></g><g transform="translate(17 21) scale(.77)"><path fill-rule="evenodd" d="M32 11Q31 17 38 24A9 9 0 1 1 22 25Z"/></g></g>',
  ),
  "kurohime_orochi": (
    "月に蛇の目",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M39 11A22 22 0 1 0 53 37A18 18 0 0 1 39 11Z M24 30Q39 14 54 30Q39 46 24 30ZM39 23L36 30 39 37 42 30Z"/></g>',
  ),
  "hachiro_taro": (
    "湖上の竜角",
    '<g transform="translate(32 32) scale(0.96) translate(-32 -32)"><path fill="none" stroke="currentColor" stroke-width="5" stroke-linejoin="round" stroke-linecap="round" d="M29 34L23 24 24 13M23 25L14 22"/><g transform="translate(64 0) scale(-1 1)"><path fill="none" stroke="currentColor" stroke-width="5" stroke-linejoin="round" stroke-linecap="round" d="M29 34L23 24 24 13M23 25L14 22"/></g><path fill-rule="evenodd" d="M11 34Q22 41 32 36Q42 41 53 34L50 41Q41 46 32 41Q23 46 14 41ZM18 46Q26 49 32 46Q38 49 46 46Q32 59 18 46"/></g>',
  ),
  "adachigahara_onibaba": (
    "鬼婆の包丁",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><g transform="rotate(42 32 32)"><path fill-rule="evenodd" d="M24 11H40V37H33V52H26V37Q19 31 24 11M29 15V29L33 15Z"/></g></g>',
  ),
  "orochi_child": (
    "八岐の蛇",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><g transform="rotate(0 32 32)"><path fill-rule="evenodd" d="M29 27V18L25 15 32 9 35 12V27Z"/></g><g transform="rotate(45 32 32)"><path fill-rule="evenodd" d="M29 27V18L25 15 32 9 35 12V27Z"/></g><g transform="rotate(90 32 32)"><path fill-rule="evenodd" d="M29 27V18L25 15 32 9 35 12V27Z"/></g><g transform="rotate(135 32 32)"><path fill-rule="evenodd" d="M29 27V18L25 15 32 9 35 12V27Z"/></g><g transform="rotate(180 32 32)"><path fill-rule="evenodd" d="M29 27V18L25 15 32 9 35 12V27Z"/></g><g transform="rotate(225 32 32)"><path fill-rule="evenodd" d="M29 27V18L25 15 32 9 35 12V27Z"/></g><g transform="rotate(270 32 32)"><path fill-rule="evenodd" d="M29 27V18L25 15 32 9 35 12V27Z"/></g><g transform="rotate(315 32 32)"><path fill-rule="evenodd" d="M29 27V18L25 15 32 9 35 12V27Z"/></g><circle cx="32" cy="32" r="8"/></g>',
  ),
  "mukurikokuri": (
    "蒙古の兜",
    '<path fill-rule="evenodd" d="M14 37Q14 21 28 17L32 8 36 17Q50 21 50 37ZM30 23V31H34V23Z"/><path d="M14 41H23V54Q14 51 14 41ZM50 41H41V54Q50 51 50 41ZM28 41H36L34 52H30Z"/>',
  ),
  "ishidan_no_oni": (
    "石段と角",
    '<path d="M11 50V43H53V50ZM18 39V32H46V39ZM25 28V21H39V28Z"/><path d="M21 21Q20 13 13 10Q13 20 18 25ZM43 21Q44 13 51 10Q51 20 46 25Z"/>',
  ),
  "yagorodon": (
    "三股の槍",
    '<path d="M32 7L37 18 34.5 20V30H41Q43 30 43 27V20L40.5 18 45 10 49.5 18 47 20V28Q47 35 40 35H34.5V56H29.5V35H24Q17 35 17 28V20L14.5 18 19 10 23.5 18 21 20V27Q21 30 23 30H29.5V20L27 18Z"/>',
  ),
  "notsugo": (
    "草鞋",
    '<path fill-rule="evenodd" d="M32 9C43 9 46 19 45 29C44 36 45 41 43 47C41 54 36 56 32 56C28 56 23 54 21 47C19 41 20 36 19 29C18 19 21 9 32 9ZM32 15C26 15 24 21 25 29L31 22V48H33V22L39 29C40 21 38 15 32 15ZM25 35Q25 43 27 47H29V31ZM39 35L35 31V47H37Q39 43 39 35Z"/>',
  ),
  "warai_onna": (
    "笑う口と三日月",
    '<path d="M44 9A14 14 0 1 0 53 25A12 12 0 0 1 44 9Z"/><path fill-rule="evenodd" d="M10 34Q32 42 54 34Q50 56 32 57Q14 56 10 34ZM17 40Q20 50 32 51Q44 50 47 40Q32 46 17 40Z"/>',
  ),
  "hari_onago": (
    "鉤になった髪",
    '<circle cx="32" cy="17" r="7"/><path fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" d="M32 14V48Q32 54 27 53Q23 52 24 47M25 18Q16 26 17 39Q17 45 12 44M39 18Q48 26 47 39Q47 45 52 44"/>',
  ),
  "akuru": (
    "船を飲む大魚",
    '<path fill-rule="evenodd" d="M9 27Q22 11 40 19L55 11 51 28 55 45 40 39Q34 45 24 46L32 34 12 36ZM24 22A2.8 2.8 0 1 0 24.01 22Z"/><path d="M9 41H25L21 48H13ZM16 32V39H18V32Z"/>',
  ),
  "tetsujin": (
    "鉄の兜と面",
    '<path fill-rule="evenodd" d="M13 31Q13 9 32 9Q51 9 51 31V35H13ZM30 13V30H34V13Z"/><path fill-rule="evenodd" d="M16 39H48V46Q43 55 32 56Q21 55 16 46ZM21 43V46H29V43ZM35 43V46H43V43Z"/>',
  ),
  "nurarihyon": (
    "波に浮く玉",
    '<path fill-rule="evenodd" d="M18 39A15 15 0 1 1 46 39Q42 36 39 39Q35.5 42 32 39Q28.5 36 25 39Q21.5 42 18 39ZM25 26V31H29V26ZM35 26V31H39V26Z"/><path fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round" d="M13 46Q17.75 42 22.5 46T32 46T41.5 46T51 46M20 53Q24 49.5 28 53T36 53T44 53"/>',
  ),
  "hokibo": (
    "錫杖と峰",
    '<g transform="translate(32 31) scale(0.78) translate(-32 -32)"><path fill-rule="evenodd" d="M32 4A12 12 0 0 1 35 27.6V46H29V27.6A12 12 0 0 1 32 4ZM32 10A6 6 0 1 0 32 22A6 6 0 0 0 32 10Z"/><circle cx="16" cy="22" r="4"/><circle cx="48" cy="22" r="4"/><path d="M6 58L18 36L27 50H37L46 36L58 58Z"/></g>',
  ),
  "isoonna": (
    "磯女の黒髪",
    '<path d="M32 8Q49 9 48 28Q47 42 54 48Q42 53 39 40Q42 23 32 21Q22 23 25 40Q22 53 10 48Q17 42 16 28Q15 9 32 8Z"/><ellipse cx="32" cy="32" rx="4" ry="6"/><path fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round" d="M25 53Q28.5 49 32 53T39 53"/>',
  ),
  "kihachi": (
    "八の字の鬼角",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M16 17L28 24Q29 42 13 46Q21 37 21 28Z"/><g transform="translate(64 0) scale(-1 1)"><path fill-rule="evenodd" d="M16 17L28 24Q29 42 13 46Q21 37 21 28Z"/></g><circle cx="32" cy="16" r="5"/></g>',
  ),
  "kusenbo": (
    "河童の皿と嘴",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M14 20Q32 14 50 20L44 26H20ZM17 29L29 32 25 37 18 35ZM47 29L35 32 39 37 46 35ZM32 37L47 43 32 51 17 43Z"/></g>',
  ),
  "aso_orochi": (
    "噴煙と火口",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><path fill-rule="evenodd" d="M11 41L24 26H40L53 41H41L32 33 23 41ZM16 45H48L42 51H22Z"/><path fill="none" stroke="currentColor" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" d="M32 20V11M23 20L19 16M41 20L45 16"/></g>',
  ),
  "sake_no_osuke": (
    "跳ね鮭",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><g transform="rotate(-38 32 32)"><path fill-rule="evenodd" d="M9 32Q22 14 41 29L53 21V43L41 35Q22 50 9 32M17 32A2.5 2.5 0 1 0 22 32A2.5 2.5 0 1 0 17 32M28 25V39L33 32Z"/></g></g>',
  ),
  "shibaemon_tanuki": (
    "狸の隈取り",
    '<g transform="translate(32 32) scale(1.04) translate(-32 -32)"><circle cx="18" cy="19" r="6"/><path fill-rule="evenodd" d="M12 36Q17 22 30 32Q28 46 12 36M22 31L18 35 24 36Z"/><g transform="translate(64 0) scale(-1 1)"><circle cx="18" cy="19" r="6"/><path fill-rule="evenodd" d="M12 36Q17 22 30 32Q28 46 12 36M22 31L18 35 24 36Z"/></g><path fill-rule="evenodd" d="M24 43Q32 39 40 43L32 50Z"/></g>',
  ),
}


def render(foe: dict, kind: str) -> str:
  """1 体分の SVG（主 boss は朱の二重丸、大物 elite は藍の一重丸。色は、見る人のライト・ダークで切り替わる）。"""
  boss = kind == "boss"
  light, dark = ("#a43721", "#ff9778") if boss else ("#265a68", "#85cbda")
  rings = [(30, 3.5), (24.8, 2.8)] if boss else [(30, 3.5)]
  frame = "".join(
    f'<circle cx="32" cy="32" r="{r}" fill="none" stroke="currentColor" stroke-width="{w}"/>' for r, w in rings
  )
  svg = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="24" height="24" fill="currentColor">'
    f"<style>svg{{color:{light}}}@media(prefers-color-scheme:dark){{svg{{color:{dark}}}}}</style>"
    f"<title>{escape(foe['name'])}</title>{frame}{MARKS[foe['id']][1]}</svg>"
  )
  ET.fromstring(svg)  # 図案の書き間違い（閉じ忘れなど）は、ここで止める
  return svg


def generate(db: dict) -> dict[str, str]:
  """monsters.json の中身から、{書き出す先の相対パス: SVG}。図案の漏れと、使われない図案があれば止める。"""
  files, ids = {}, set()
  for group, kind in (("bosses", "boss"), ("elites", "elite"), ("drafts", None)):
    for foe in db[group]:
      fid, category = foe["id"], kind or foe["kind"]
      if not re.fullmatch(r"[a-z0-9_]+", fid) or fid in ids or category not in ("boss", "elite"):
        raise SystemExit(f"monsters.json の {group} の {fid!r}: ID か kind が正しくないか、ID が重なっています")
      ids.add(fid)
      if fid in MARKS:
        files[f"{'active' if kind else 'drafts'}/{category}/{fid}.svg"] = render(foe, category)
  if ids != MARKS.keys():
    raise SystemExit(f"missing: {sorted(ids - MARKS.keys())}, unused: {sorted(MARKS.keys() - ids)}")
  return files


def check(files: dict[str, str], root: Path) -> None:
  """root の SVG が files と同じか確かめる。足りない・中身が違う・余っている（stale）ファイルがあれば止める。"""
  existing = {f.relative_to(root).as_posix() for f in root.rglob("*.svg")}
  changed = [n for n, svg in files.items() if n not in existing or (root / n).read_bytes() != svg.encode()]
  if changed or existing - files.keys():
    raise SystemExit(f"missing/changed: {changed}, stale: {sorted(existing - files.keys())}")


def main() -> None:
  parser = argparse.ArgumentParser(description="「初討伐の証」の家紋の SVG を作る")
  parser.add_argument("output", type=Path, help="書き出す先（assets/img/kamon）")
  parser.add_argument("--check", action="store_true", help="書き出さずに、合っているかだけを確かめる")
  args = parser.parse_args()
  files = generate(json.loads((ROOT / "world" / "monsters.json").read_text(encoding="utf-8")))
  if not args.check:
    for name, svg in files.items():
      path = args.output / name
      path.parent.mkdir(parents=True, exist_ok=True)
      path.write_bytes(svg.encode())
  check(files, args.output)
  print(f"{len(files)} SVGs OK")


if __name__ == "__main__":
  main()
