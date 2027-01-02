#!/usr/bin/env python3
"""サイト（HTML）を書き出す。冒険は進めない（今の状態を見せるだけ）。

ページ:
  index.html          諸国絵図（拡大・移動ができる。町や霊場にマウスを乗せると説明が出る）
  ranking.html        総当たりの番付（1 日 1 回、全員がほかの全員と戦った勝ち数の順。シーズンとトータルの成績も並べる）、依頼達成数・大物と主の討伐数・型ごとと地方ごとの討伐数の番付
  heroes.html         旅をしているもののふの一覧（1 人 1 行の表。順位・居場所・生命・お金と丸薬・能力。列の見出しで並び替えられる）
  towns.html          町の情報（全部の町を地方ごとのタブで切り替える。説明・口入れ屋の規模・道場・指南所・護摩堂・祠・旅籠・店と、町にいる・向かっているもののふ。指南所・護摩堂・祠のない町は「なし」、開放していない町には道場を出さない）
  monsters.html       物の怪（地方・海域ごとのタブ。街道の地形の割合・生息地・型・能力。地形で絞り込める）
  skills.html         スキル（特性・戦法/禁呪・加護の説明と一覧、強さのシミュレーション。skill_power.py）
  training.html       調練（型どうしの勝率と、物の怪と戦ったあとの残り生命。training.py）
  guide.html          手引き（能力・型・戦いの決まり・依頼・旅の説明）
  guild.html          町ごとの口入れ屋の高札（地方ごとのタブ。大物・主が先で、依頼の種類で絞り込める。受けられた依頼は、受けたもののふの顔アイコンと 引受済）
  heroes/<id>.html    もののふごとの詳細（能力・スキル・依頼・成績・冒険の記録）
  cards.json          もののふにカーソルを置くと出す簡易ステータス（{ID: HTML}。HERO_CARD_JS が読む）

データは .state/（もののふの状態・口入れ屋の受けられた依頼）と world/ から読む。
ゲームを進めたあとに pages.yml が書き出して公開する（書き出したファイルはコミットしない）。

使い方:
  python scripts/website.py OUT_DIR [--date YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import copy
import functools
import json
import math
import os
import shutil
import sys
from datetime import UTC, date, datetime
from html import escape
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(__file__))
import battle as B  # noqa: E402
import common  # noqa: E402
import game  # noqa: E402
import mapsvg  # noqa: E402
import season  # noqa: E402
import skill_power  # noqa: E402
import store  # noqa: E402
import training  # noqa: E402
import view  # noqa: E402
import world as W  # noqa: E402

TITLE = common.SITE_TITLE
# ヘッダーに出すタイトルの字の形（#802。書体は読み込まず、輪郭だけを埋め込む。assets/title/README.md）
TITLE_ART = Path(__file__).resolve().parent.parent / "assets" / "title" / "andarigo.svg"
# サイトに表示する版（--version。ワークフローが tools/version.py で決める。手元では dev。#315）
VERSION = "dev"
# ブラウザのアイコン（#663）: 月・丘・道の絵（assets/icon/tsukimichi.svg）に、地の色と金の縁取りを足す。
# 地の色は、本番（master）が朱、開発（develop。版に dev が入る）と手元が藍
ICON_ART = Path(__file__).resolve().parent.parent / "assets" / "icon" / "tsukimichi.svg"
ICON_COLORS = {"production": "#b91c1c", "development": "#1d5fa8"}
ICON_FRAME = "#f2c14e"
PAGES = (  # 遊びのページ（メニューの順）
  ("index.html", "絵図"),
  ("ranking.html", "番付"),
  ("heroes.html", "もののふ"),
  ("towns.html", "町"),
  ("guild.html", "口入れ屋"),
  ("monsters.html", "物の怪"),
)
SPEC_PAGES = (  # 仕様を確かめるページ。メニューでは「仕様」として分ける（#925）
  ("guide.html", "手引き"),
  ("skills.html", "スキル"),
  ("training.html", "調練"),
)

CSS = """
:root{--bg:#f6efdc;--card:#fffaf0;--ink:#3f2f22;--sub:#6b5a48;--line:#d9c9a8;--accent:#7a5530;--hero:#b91c1c;
--minus:#c0262d;color-scheme:light;
--t-plain:#a9c25d;--t-forest:#2f6b3a;--t-jungle:#3f8f4f;--t-desert:#d9b36c;--t-wetland:#4f9a8c;--t-snow:#8fc3e0;
--t-mountain:#8a7462;--t-volcano:#c4553a;--t-sea:#3f74b5;
--plus:#15803d;--over:#8a5cc2;
--c1:#257de0;--c2:#f47230;--c3:#00b894;--c4:#f2a600;--c5:#ee7fac;--c6:#008a17}
@media (prefers-color-scheme:dark){:root{--bg:#1f1a14;--card:#2a231b;--ink:#efe4cf;--sub:#bfae92;--line:#4a3d2c;
--accent:#e0b878;--hero:#f87171;--minus:#f87171;color-scheme:dark;
--t-plain:#b8d16a;--t-forest:#4f9a5c;--t-jungle:#5fb06e;--t-desert:#e3c483;--t-wetland:#62b5a6;--t-snow:#a8d4ee;
--t-mountain:#a68d79;--t-volcano:#e07258;--t-sea:#6a9ad6;
--plus:#6ee08a;--over:#b894ee;
--c1:#338ced;--c2:#e76624;--c3:#00a888;--c4:#d28e05;--c5:#e24d8b;--c6:#0aac23}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.7 'Hiragino Sans','Hiragino Kaku Gothic ProN',
'Noto Sans JP','Yu Gothic',Meiryo,sans-serif}
header{border-bottom:1px solid var(--line);background:var(--card)}
/* 開発のサイトは、本番と間違えないよう藍の地に白い文字（明るい画面でも暗い画面でも同じ。#949） */
header.dev{--card:#1d4e89;--ink:#fff;--sub:#fff;--accent:#ffe2a3;--line:#5f86b5;color:var(--ink);border-color:var(--card)}
header.dev nav.spec span{color:#c9dbf0}
html.sticky-header{scroll-padding-top:var(--site-header-offset)}
.sticky-header body > header{position:sticky;top:0;z-index:10}
.wrap{max-width:1100px;margin:0 auto;padding-inline:16px}
header .wrap{display:flex;flex-wrap:wrap;gap:4px 20px;align-items:center;padding-block:10px}
header h1{font-size:20px;margin:0;max-width:100%}
header h1 a{display:inline-block;color:inherit;text-decoration:none}
.site-title{height:19px;width:auto;max-width:100%;overflow:visible}
.site-version{font-size:12px;font-weight:normal;color:var(--sub)}
nav{display:flex;gap:14px;flex-wrap:wrap}
nav a{color:var(--sub);text-decoration:none;padding:2px 0;border-bottom:2px solid transparent}
nav a.on{color:var(--ink);border-color:var(--accent);font-weight:bold}
nav.spec{margin-left:auto;gap:12px;align-items:center;font-size:14px}
nav.spec span{font-size:12px;line-height:1.6;color:var(--sub);border:1px solid var(--line);border-radius:4px;padding:0 6px}
@media (max-width:600px){nav{gap:2px 12px}nav.spec{margin-left:0;width:100%}}
@media (max-width:360px){nav{gap:2px 8px}nav a{font-size:14px}}
main{padding-block:16px 40px}
h2{font-size:18px;margin:28px 0 8px;border-left:4px solid var(--accent);padding-left:8px}
h3{font-size:16px;margin:0}
a{color:var(--accent)}
.note{color:var(--sub);font-size:13px}
.now{margin:0 0 8px;font-weight:bold}
.now b{font-size:1.15em;white-space:nowrap}
.koku{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:2px;max-width:480px;margin:11px 0 16px;text-align:center}
.koku i{font-style:normal;font-size:13px;line-height:26px;border-radius:3px;background:#f3c98b66}
.koku i.n{background:#5b5f8a55}
.koku i.on{font-size:15px;font-weight:bold;color:#fff;background:var(--on);box-shadow:0 0 0 3px var(--on);--on:#d9691c}
.koku i.n.on{--on:#3f4480}
.koku span{font-size:12px;line-height:1.3;margin-top:3px;color:var(--sub);white-space:nowrap}
.koku span:last-child{justify-self:end}
@media (prefers-color-scheme:dark){.koku i.n.on{--on:#6a71c9}}
.notice{margin:0 0 16px;padding:10px 14px;border:1px solid var(--line);border-radius:6px;background:var(--card)}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin:10px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(300px,100%),1fr));gap:12px}
.grid .card{margin:0}
.por{display:block;position:relative;flex:none;background:center/cover;border:1px solid var(--line);border-radius:6px;overflow:hidden;
  box-shadow:0 1px 2px rgba(0,0,0,.15)}
.por img{display:block;width:100%;height:100%;object-fit:contain;object-position:center bottom}
.por-l{width:176px;height:264px}
.hl-box,.hl-top>div{border:1px solid var(--line);border-radius:8px;background:var(--card)}
.hl-box{overflow-x:auto}
.hl-top{position:sticky;top:0;z-index:4;height:39px;margin-bottom:-39px;background:var(--bg)}
.sticky-header .hl-top{top:calc(var(--site-header-height) - 1px)}
.hl-top>div{overflow:hidden;border-bottom:0;border-radius:8px 8px 0 0}
.hl-top .focus{outline:2px solid var(--accent);outline-offset:-2px}
.hl{min-width:1010px;font-size:14px;font-variant-numeric:tabular-nums;border-collapse:separate;border-spacing:0}
.hl th,.hl td{padding:3px 6px;vertical-align:middle;white-space:nowrap;text-align:right}
.hl th{padding:0;background:var(--card)}
.hl th button{width:100%;height:38px;padding:0 6px;border:0;background:none;color:inherit;font:inherit;text-align:inherit;
  white-space:nowrap;cursor:pointer}
.hl th button:hover{color:var(--ink)}
.hl th[aria-sort] button{color:var(--ink);font-weight:bold}
.hl th[aria-sort] button::after{content:"▼";font-size:9px}
.hl th[aria-sort=ascending] button::after{content:"▲"}
.hl .who{position:sticky;left:0;z-index:1;background:var(--card);text-align:left}
.hl .who div{display:flex;align-items:center;gap:8px}
.hl .name{width:8.2em;font-weight:bold;line-height:1.3;text-decoration:none;white-space:normal}
/* 顔: 幅 176 の立ち絵の 94px 四方（FACE_SIZE）を切り抜く。位置は立ち絵ごと（face。#911） */
.face{display:block;position:relative;flex:none;width:40px;height:40px;border-radius:50%;overflow:hidden;background:var(--line)}
.face[style]{background:var(--fill,var(--line));box-shadow:0 0 0 2.5px var(--rim,transparent)}
.face img{position:absolute;width:187.2%;max-width:none;height:auto}
.hl small{color:var(--sub);font-size:12px}
.hl .loc{padding-inline:6px;line-height:1.3;text-align:left}
.hl .loc small{display:block;line-height:1.2}
.hl .bar{display:block;height:5px;border-radius:3px;background:var(--line);overflow:hidden}
.hl .bar i{display:block;height:100%}
.hl .high{background:var(--plus)}
.hl .mid{background:#d98a1f}
.hl .low{background:var(--minus)}
.hl .st{width:44px}
.hl .st i{display:block;height:3px;border-radius:2px;
  background:linear-gradient(90deg,color-mix(in srgb,var(--accent) 70%,transparent) var(--base,100%),#f0601c 0)}
.hl-opt{display:flex;justify-content:flex-end;margin:-4px 0 10px}
.hl-opt[hidden]{display:none}
.sw{display:inline-flex;align-items:center;gap:8px;padding:4px 0;border:0;background:none;color:var(--ink);font:inherit;font-size:14px;cursor:pointer}
.sw i{position:relative;width:38px;height:22px;border-radius:11px;background:var(--sub)}
.sw i::after{content:"";position:absolute;left:3px;top:3px;width:16px;height:16px;border-radius:50%;background:#fff;transition:left .12s}
.sw[aria-checked="true"] i{background:#e8833a}
.sw[aria-checked="true"] i::after{left:19px}
.hl td.on{background:color-mix(in srgb,var(--accent) 12%,var(--card));font-weight:bold}
.hl tbody tr:hover td{background:color-mix(in srgb,var(--accent) 8%,var(--card))}
@media (max-width:600px){.hl .who div{gap:6px}.hl .name{width:4.6em;font-size:13px}.face{width:34px;height:34px}}
/* 簡易ステータス（hero_card。#947） */
.hc{position:absolute;z-index:50;box-sizing:border-box;width:272px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;
  background:var(--card);box-shadow:0 4px 18px rgba(0,0,0,.28);font-size:12px;line-height:1.35;font-variant-numeric:tabular-nums;pointer-events:none}
.hc[hidden]{display:none}
.hc .face{width:36px;height:36px}
.hc-top{display:flex;align-items:center;gap:10px}
.hc-top>div{flex:1;min-width:0}
.hc-name{font-size:14px;font-weight:bold}
.hc-life{display:flex;align-items:center;gap:8px}
.hc-life small{color:var(--sub);font-weight:normal}
.hc-life .bar{flex:1;height:5px;border-radius:3px;background:var(--line);overflow:hidden}
.hc-life .bar i{display:block;height:100%}
.hc .high{background:var(--plus)}
.hc .mid{background:#d98a1f}
.hc .low{background:var(--minus)}
.hc-stats{display:grid;grid-template-columns:repeat(8,1fr);gap:0 1px;margin:6px 0}
.hc-stats div{display:flex;flex-direction:column;align-items:center;padding:1px 0;border-radius:4px;line-height:1.25}
.hc-stats span{color:var(--sub);font-size:11px}
.hc-stats .best{background:color-mix(in srgb,var(--accent) 24%,transparent)}
.hc .sks{flex-wrap:nowrap;gap:4px;margin-top:4px}
.hc .sk{font-size:10.5px;line-height:1.5}
.hc .sk b,.hc .sk i{padding:0 4px;white-space:nowrap}
#pz{padding:0;border:0;background:none;overflow:visible;max-width:none;max-height:none}
#pz:not([open]){display:none}
#pz::backdrop{background:rgba(0,0,0,.7)}
#pz figure{margin:0;position:relative}
.pz-por{position:relative;width:min(352px,90vw,calc((90vh - 40px)*2/3));aspect-ratio:2/3;background:center/cover;border-radius:8px;
  overflow:hidden;box-shadow:0 4px 16px rgba(0,0,0,.4)}
.pz-por img{display:block;width:100%;height:100%;object-fit:contain;object-position:center bottom}
#pz figcaption{margin-top:8px;color:#fff;text-align:center;font-weight:bold}
.pz-close{position:absolute;top:-12px;right:-12px;width:32px;height:32px;border:1px solid var(--line);border-radius:50%;
  background:var(--card);color:var(--ink);font-size:20px;line-height:1;cursor:pointer}
table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--sub);font-weight:normal;font-size:13px;white-space:nowrap}
.wide-table{min-width:640px;table-layout:fixed}
.items-table{min-width:640px}
.monsters{min-width:820px}
.num{text-align:right;white-space:nowrap}
.nw{white-space:nowrap}
.p-text{display:block;min-width:24em}
.scroll{overflow-x:auto}
#skills .f-row{margin:8px 0}
.sp-row,.sp-axis{display:grid;grid-template-columns:44px minmax(0,1fr) 48px;gap:10px;align-items:center;font-size:14px}
.sp-row{height:26px}
.sp-row:hover{background:color-mix(in srgb,var(--c1) 10%,transparent)}
.sp-row b+div,.sp-axis div{position:relative;height:100%}
.sp-row i{position:absolute;top:0;bottom:0;width:1px;background:var(--line)}
.sp-row i.zero{background:var(--sub)}
.sp-row s{position:absolute;top:11px;height:4px;border-radius:2px;background:var(--c1);opacity:.35}
.sp-row u{position:absolute;top:7px;width:12px;height:12px;margin-left:-6px;border-radius:50%;background:var(--c1);
border:2px solid var(--card)}
.sp-row em{position:absolute;top:6px;left:0;height:14px;border-radius:0 4px 4px 0;background:var(--c1)}
.sp-how{margin:8px 0;font-size:14px}
.sp-how b{margin-right:8px;padding:1px 8px;border-radius:4px;background:var(--line);font-size:12px}
.sp-axis{height:18px;font-size:11px;color:var(--sub)}
.sp-axis span{position:absolute;transform:translateX(-50%)}
.sp-types{min-width:560px;border-collapse:separate;border-spacing:2px;font-size:13px}
.sp-types th,.sp-types td{text-align:center;border:0;padding:3px;white-space:nowrap}
.sp-types td{border-radius:4px}
.sp-types th:first-child{position:sticky;left:0;background:var(--card)}
#sp-dots{display:block;width:100%;height:300px}
#sp-dots text{fill:var(--sub);font-size:11px}
#skills select{font:inherit;font-size:14px;color:var(--ink);background:var(--card);border:1px solid var(--line);border-radius:6px;padding:2px 6px}
#sp-tip{position:fixed;z-index:20;pointer-events:none;background:var(--ink);color:var(--card);padding:4px 10px;border-radius:6px;
font-size:12px;line-height:1.6;white-space:pre}
.badge{display:inline-flex;align-items:center;gap:8px;padding:2px 14px 2px 2px;border:1.5px solid var(--tone);border-radius:999px;
background:color-mix(in srgb,var(--tone) 7%,var(--card));color:var(--tone);font-size:13px;font-weight:bold;white-space:nowrap}
.badge .face{width:32px;height:32px}
.badge a.face{width:28px;height:28px;margin:2px}
.badge .unk{display:grid;place-items:center;background:color-mix(in srgb,var(--tone) 16%,var(--card));font-size:16px;line-height:1}
.taken{--tone:var(--hero)}
.free{--tone:var(--sub)}
.open{--tone:#15803d}
.posts td{vertical-align:middle}
.until{color:var(--sub);font-size:13px}
@media (max-width:600px){
  .posts{display:block;min-width:0}
  .posts tbody{display:block}
  .posts colgroup,.posts tr:first-child{display:none}
  .posts tr[data-f]:not([hidden]){display:grid;grid-template-columns:auto 1fr auto;align-items:center;padding:6px 0;border-bottom:1px solid var(--line)}
  .posts td{padding:2px 4px;border:0}
  .posts td:first-child{grid-column:1/-1}
  .posts td.num{grid-area:2/3}
  .posts td.state{grid-area:2/1}
  .posts td.until{grid-area:2/2;padding-left:6px}
  .posts td.none{visibility:hidden}
}
.filters{display:flex;flex-direction:column;gap:10px}
.f-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.f-label{font-size:13px;color:var(--sub);width:5.5em}
.where{display:flex;flex-wrap:wrap;gap:0 4px}
.where a{font-size:18px;line-height:28px;text-decoration:none}
.info th{width:11em;vertical-align:top;padding-top:6px}
.closed{opacity:.75}
.en{font-weight:normal;font-style:italic;color:var(--sub);font-size:.85em;letter-spacing:.02em}
.tabs{display:flex;flex-wrap:wrap;gap:4px;border-bottom:2px solid var(--line);margin:4px 0 14px}
.tab{font:inherit;font-weight:bold;color:var(--sub);background:none;border:0;border-bottom:3px solid transparent;
padding:6px 12px;margin-bottom:-2px;cursor:pointer}
.tab:hover{color:var(--ink)}
.tab[aria-selected="true"]{color:var(--ink);border-bottom-color:#e8833a}
h2.area{font-size:17px;margin:6px 0 10px;border-left:0;padding-left:0}
h3.sub{font-size:15px;margin:18px 0 0}
.guide th:first-child,.guide td:first-child{width:9em;white-space:nowrap}
@media (max-width:600px){
  .stack,.stack tbody{display:block}
  .stack tr{display:flex;flex-wrap:wrap;gap:2px 9px;padding:8px 0;border-bottom:1px solid var(--line)}
  .stack tr:first-child{display:none}
  .stack td,.stack td:first-child{width:auto;padding:0;border:0;text-align:left}
  .stack td:first-child,.stack td:last-child:not(.num),.long4 td:nth-child(4),.both td:nth-child(2){flex:0 0 100%}
  .stack td:first-child{font-weight:bold}
  .stack td:not(:first-child)::before{margin-right:5px;font-size:12px;color:var(--sub)}
  .stack td:nth-child(2)::before{content:var(--h2,none)}
  .stack td:nth-child(3)::before{content:var(--h3,none)}
  .stack td:nth-child(4)::before{content:var(--h4,none)}
  .stack td:nth-child(5)::before{content:var(--h5,none)}
  .stack td:nth-child(6)::before{content:var(--h6,none)}
  .stack td:nth-child(7)::before{content:var(--h7,none)}
  .stack td:nth-child(8)::before{content:var(--h8,none)}
  .stack td:nth-child(9)::before{content:var(--h9,none)}
  .stack td:nth-child(10)::before{content:var(--h10,none)}
  .stack td:nth-child(11)::before{content:var(--h11,none)}
  .stack td:nth-child(12)::before{content:var(--h12,none)}
  .stack td:nth-child(13)::before{content:var(--h13,none)}
  .guide:not(.stack) th:first-child{width:auto;position:sticky;left:0;background:var(--card)}
  .guide:not(.stack) td{white-space:nowrap}
  .guide:not(.stack) :is(th,td){padding-inline:3px}
}
.card h3+p,.card h3+.scroll{margin-top:8px}
.more{margin-top:10px}
.more summary{cursor:pointer;color:var(--accent);font-size:14px}
.more[open] summary{margin-bottom:4px}
.mx{table-layout:fixed}
.mx th,.mx td{padding:7px 4px;text-align:center}
.mx td{border-left:1px solid var(--card)}
.mx .name,.mx th[scope]{text-align:left;white-space:nowrap}
.mx .over{border-bottom:0;padding-bottom:0}
.mx .self{color:var(--sub)}
.mx .avg{font-weight:bold;border-left:2px solid var(--line)}
.mx .foot>*{border-top:2px solid var(--line);font-weight:bold}
.good{background:color-mix(in srgb,#3f9a58 calc(var(--p)*.55),transparent)}
.bad{background:color-mix(in srgb,#d2543f calc(var(--p)*.55),transparent)}
.tone{padding:1px 8px;border-radius:5px;margin:0 2px}
@media (max-width:600px){
  .mx th,.mx td{padding:6px 0;font-size:12px}
  .mx .head th{font-size:10.5px;letter-spacing:-.5px}
  .mx .head .name{width:41px}
  .mx th[scope]{font-size:11.5px;letter-spacing:-.3px}
}
.icon{text-align:center;white-space:nowrap}
.roads{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px 16px;margin-top:8px}
.road-card summary{cursor:pointer;font-weight:bold;color:var(--accent)}
.road{display:flex;gap:10px;align-items:center}
.road svg{width:64px;height:64px;flex:none}
.road .name{font-weight:bold;font-size:14px}
.road ul{list-style:none;margin:2px 0 0;padding:0;font-size:13px}
.habitat{display:inline-block;padding:0 6px;border:1px solid var(--sub);border-radius:4px;font-size:11px;
font-weight:bold;letter-spacing:.06em;color:var(--sub)}
.tdot{display:inline-block;width:.7em;height:.7em;border-radius:50%;margin-right:5px;vertical-align:-.02em}
h4.sub{font-size:14px;margin:16px 0 4px}
.levels{max-width:420px}
td.icon .tag,.items-table td .tag{margin-left:0}
.pill{display:inline-block;margin:2px 6px 2px 0;padding:1px 10px;border:1.5px solid #f0a868;border-radius:999px;
  background:var(--card);color:var(--ink);text-decoration:none;font-size:13px;white-space:nowrap}
.pill:hover{border-color:#e8833a}
.page-nav{display:flex;margin:4px 0 12px;padding:6px 0;overflow-x:auto;scrollbar-width:none;background:var(--bg)}
.page-nav .pill{flex:none}
.sticky-header .page-nav{position:sticky;top:var(--site-header-height);z-index:5}
svg.tri{display:block;max-width:100%;height:auto;color:var(--ink);margin:6px 0}
.sk{position:relative;display:inline-flex;align-items:stretch;border:1.5px solid #e8833a;border-radius:999px;overflow:hidden;
font-size:13px;line-height:1.6;white-space:nowrap;vertical-align:middle;background:var(--card)}
.sk b{background:#e8833a;color:#fff;padding:0 8px}
.sk s{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.sk i{font-style:normal;font-weight:bold;padding:0 8px;color:var(--ink)}
.sk.art{border-color:#8a5cc2}
.sk.art b{background:#8a5cc2}
.sk.forbidden{border-color:#b02a3c}
.sk.forbidden b{background:#b02a3c}
.sk.bless{border-color:#2f7f6f}
.sk.bless b{background:#2f7f6f}
.odds{margin:12px 0 4px}
.odds .bar{display:flex;gap:2px;height:28px}
.odds .bar i{flex:0 1 0;min-width:2px}
.odds .tips{position:relative;height:36px}
.odds .tips.up{margin-bottom:8px}
.odds .tip{position:absolute;top:0;transform:translateX(-50%);padding:1px 6px;border:1.5px solid;border-radius:6px;background:var(--card);
text-align:center;font-size:10px;line-height:1.4;white-space:nowrap}
.odds .tip b,.odds .tip span{display:block;color:var(--ink)}
.odds .tip b{font-size:12px;line-height:1.3}
.odds .up .tip::after{content:"";position:absolute;left:50%;bottom:-5px;width:7px;height:7px;margin-left:-4px;background:inherit;
border:solid;border-width:0 1.5px 1.5px 0;transform:rotate(45deg)}
.odds svg{display:block;width:100%;height:24px;overflow:visible}
.odds line{stroke:currentColor;stroke-width:1.5}
.odds .fan-s{display:none}
.t1{color:var(--c1)}.t2{color:var(--c2)}.t3{color:var(--c3)}.t4{color:var(--c4)}.t5{color:var(--c5)}.t6{color:var(--c6)}
@media (max-width:820px){.odds .fan-l{display:none}.odds .fan-s{display:block}.odds .tip{padding:1px 4px}}
.c1{background:var(--c1)}.c2{background:var(--c2)}.c3{background:var(--c3)}.c4{background:var(--c4)}.c5{background:var(--c5)}.c6{background:var(--c6)}
.dojo{display:inline-flex;flex-wrap:wrap;gap:4px 6px;align-items:center;vertical-align:middle;margin-right:6px}
.nowrap{white-space:nowrap}
.sks{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center}
.tag{display:inline-block;margin-left:6px;padding:0 6px;border:1px solid #e8833a;border-radius:4px;color:#c2621c;font-size:11px;white-space:nowrap}
.chip{font:inherit;font-size:14px;font-weight:bold;color:var(--ink);background:var(--card);border:1.5px solid #f0a868;
border-radius:999px;padding:4px 14px;cursor:pointer;box-shadow:0 0 0 2px rgba(240,168,104,.15)}
.chip:hover{border-color:#e8833a}
.sk-filter{display:flex;flex-direction:column;gap:8px;margin:14px 0 4px}
.sk-filter .f-label{width:3em}
.sk-filter .chip{padding:2px 12px}
.sk-filter .note{margin:0}
.sk-list tr[hidden]{display:none}
@media (max-width:600px){
  .sk-filter .f-row{display:grid;grid-template-columns:3em repeat(4,1fr);gap:6px}
  .sk-filter .chip:nth-child(6){grid-column:2}
  .sk-filter .chip{padding:2px 0}
}
.chip[aria-pressed="true"]{background:#e8833a;border-color:#e8833a;color:#fff}
.link{font:inherit;background:none;border:0;color:var(--accent);text-decoration:underline;cursor:pointer;margin-left:10px}
pre{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px;overflow-x:auto;
font:13.5px/1.6 ui-monospace,'SFMono-Regular',Menlo,Consolas,'Noto Sans Mono CJK JP',monospace;white-space:pre-wrap}
#map{position:relative;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:#f6efdc;
touch-action:pan-y;cursor:grab}
#map.zoomed{touch-action:none}
#map svg{display:block;width:100%;height:auto;user-select:none}
#map.drag{cursor:grabbing}
.zoom{position:absolute;right:8px;top:8px;display:flex;gap:4px}
.zoom button{width:34px;height:34px;border:1px solid #a08b70;border-radius:6px;background:#fffaf0;color:#3f2f22;
font-size:18px;cursor:pointer}
.zoom button.wide{width:auto;padding:0 10px;font-size:13px}
.zoom button[aria-pressed="true"]{background:#6b4a1f;border-color:#6b4a1f;color:#fffaf0}
/* 印は透明にするだけで残す（点は小さいので、マウスで説明を出す範囲を印の大きさのままにする。#888） */
#map.no-icon .place-icon{opacity:0}#map.no-icon .place-dot{display:inline}
#map.no-cost .road-cost,#map.no-name .place-name{display:none}
.map-legend{display:flex;flex-wrap:wrap;gap:4px 16px;margin:6px 0 0;font-size:13px;color:#3f2f22}
.map-legend span{display:inline-flex;align-items:center;gap:4px;white-space:nowrap}
@media (max-width:480px){.zoom{right:4px;top:4px;gap:3px}.zoom button{width:28px;height:28px;font-size:15px}
.zoom button.wide{padding:0 6px;font-size:12px}}
.hp-head{display:grid;grid-template-columns:auto minmax(0,1fr);gap:20px;align-items:end;margin:16px 0 18px}
.hp-head.no-por{grid-template-columns:minmax(0,1fr)}
.hp-head .por-l{border-radius:10px}
.hp-sub{color:var(--sub);font-size:14px;letter-spacing:.06em}
h2.hp-name{font-size:30px;line-height:1.2;margin:0 0 8px;border:0;padding:0;font-weight:800}
.hp-chips{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 10px}
.hp-chip{display:inline-flex;align-items:center;padding:2px 10px;border-radius:999px;font-size:13px;
  background:var(--card);border:1px solid var(--line);overflow-wrap:anywhere;min-width:0}
.hp-head .hp-chip{white-space:nowrap}
.hp-chip.lv{background:var(--accent);border-color:var(--accent);color:var(--card);font-weight:bold}
.hp-loc{font-size:15px;margin:2px 0 10px}
.hp-meter{display:grid;grid-template-columns:4.5em minmax(0,1fr) auto;gap:8px;align-items:center;font-size:13px;
  margin:4px 0}
.hp-meter .bar{height:10px;border-radius:999px;background:var(--line);overflow:hidden}
.hp-meter .bar i{display:block;height:100%;border-radius:999px;background:linear-gradient(90deg,#3f9a4f,#7cc36b)}
.hp-meter.low .bar i{background:linear-gradient(90deg,#c0262d,#e8833a)}
.hp-meter.prog .bar i{background:linear-gradient(90deg,#b7791f,#f0c060)}
.hp-meter b{font-variant-numeric:tabular-nums}
.hp-facts{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:10px;font-size:14px}
.hp-facts b{font-size:17px;font-variant-numeric:tabular-nums}
.hp-facts>span{display:inline-flex;align-items:center;flex-wrap:wrap;gap:2px 6px}
.potions i{font-style:normal}.potions i.none{opacity:.25;filter:grayscale(1)}
.hp-cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:14px;margin:14px 0}
.hp-stack{display:grid;gap:14px;align-content:start}
.hp-sec{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin:14px 0}
.hp-cols .hp-sec,.hp-stack .hp-sec{margin:0}
.hp-sec h3{font-size:13px;letter-spacing:.1em;color:var(--sub);margin:0 0 10px;font-weight:bold}
.hp-sec h3 small{font-weight:normal;letter-spacing:0;margin-left:6px}
.hp-sec ul{margin:0;padding-left:1.2em}
.hp-sec p{margin:8px 0 0}
.hp-slain{display:grid;gap:6px}
.hp-sec h4.hp-sub{font-size:12px;color:var(--sub);margin:0;font-weight:normal}
.hp-sec h4.hp-sub ~ h4.hp-sub{margin-top:8px}
.hp-tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.hp-tile{padding:8px 6px;border-radius:8px;background:var(--bg);min-width:0}
.hp-tile{text-align:center}
.hp-tile .k{font-size:12px;color:var(--sub)}
.hp-tile .v{font-size:22px;font-weight:800;font-variant-numeric:tabular-nums;line-height:1.3}
.hp-marks{margin-top:14px}
.hp-marks ul{list-style:none;display:flex;flex-wrap:wrap;gap:6px;position:relative;margin:4px 0 0;padding:0}
.hp-marks li{display:flex}
.hp-mark{display:block;width:24px;height:24px;padding:0;border:0;border-radius:50%;background:none;cursor:pointer}
.hp-mark:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.hp-mark img{display:block}
.hp-marks .tip{position:absolute;top:100%;left:0;z-index:1;margin-top:4px;padding:2px 8px;font-size:12px;line-height:1.5;
  background:var(--card);border:1px solid var(--line);border-radius:6px;display:none}
.hp-mark:hover+.tip,.hp-mark:focus+.tip{display:block}
.hp-marks:has(.hp-mark:hover) .hp-mark:not(:hover)+.tip{display:none}
.hp-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:8px 24px}
.hp-meter.stat{grid-template-columns:4em minmax(0,1fr) 4.5em;margin:0}
.hp-meter.stat .bar{display:flex}
.hp-meter.stat .bar i{border-radius:0;background:var(--accent)}
.hp-meter.stat .bar i.up{background:var(--plus)}
.hp-meter.stat .bar i.over{background:var(--over)}
.hp-meter.stat b{text-align:right}
.hp-meter.stat b small{font-weight:normal;color:var(--plus);margin-left:3px;font-size:11px}
.hp-about{font-size:13px;color:var(--sub)}
.hp-skill{display:grid;grid-template-columns:2.6em minmax(0,1fr);align-items:center;gap:8px;margin-top:10px}
.hp-skill-k{font-size:13px;color:var(--sub)}
.hp-slots{display:flex;flex-wrap:wrap;gap:6px}
.hp-slots .hp-slot{flex:1 1 0;min-width:max-content;padding:6px 8px;border-radius:8px;background:var(--bg);display:flex;align-items:center;min-height:32px;box-sizing:border-box}
.hp-slot.empty{color:var(--sub);font-size:13px}
.hp-quest .q{font-weight:bold}
.hp-quest blockquote{margin:6px 0;padding:6px 10px;border-left:3px solid var(--line);color:var(--sub);font-size:14px}
.hp-items{display:flex;flex-wrap:wrap;gap:6px}
.hp-tl{list-style:none;margin:0;padding:0}
.hp-sec .hp-tl{padding:0}
.hp-tl>li{display:grid;grid-template-columns:7.5em minmax(0,1fr);gap:10px;padding:8px 0;border-top:1px solid var(--line)}
.hp-tl>li:first-child{border-top:0}
.hp-tl>li.sep{display:block;padding:10px 0 4px;color:var(--accent);font-weight:bold;font-size:13px;letter-spacing:.06em}
.hp-tl .d{font-variant-numeric:tabular-nums;color:var(--sub);font-size:13px}
.hp-tl .d span{display:inline-block;margin-top:2px;padding:0 6px;border-radius:4px;background:var(--bg);font-size:11px}
.hp-tl ul{font-size:14px}
.hp-more summary{cursor:pointer;color:var(--accent);padding:8px 0;border-top:1px solid var(--line)}
.hn-side{position:fixed;top:50%;transform:translateY(-50%);z-index:5;width:44px;height:44px;border-radius:50%;
  display:flex;align-items:center;justify-content:center;background:var(--card);border:1px solid var(--line);
  box-shadow:0 2px 8px rgba(0,0,0,.2);color:var(--ink);text-decoration:none;line-height:1;opacity:.9}
.hn-side svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:2.5;stroke-linecap:round;stroke-linejoin:round}
.hn-side:hover,.hn-side:focus-visible{opacity:1}
.hn-side.prev{left:8px}.hn-side.next{right:8px}
.hn-side .tip{position:absolute;top:50px;white-space:nowrap;font-size:12px;line-height:1.5;background:var(--card);
  border:1px solid var(--line);border-radius:6px;padding:2px 8px;display:none}
.hn-side.prev .tip{left:0}.hn-side.next .tip{right:0}
.hn-side:hover .tip,.hn-side:focus-visible .tip{display:block}
@media (max-width:1212px){body:has(.hn-side) main.wrap{padding-inline:58px}}
@media (max-width:600px){
  .hp-head{grid-template-columns:1fr;justify-items:center;text-align:center}
  .hp-head .hp-chips,.hp-head .hp-facts{justify-content:center}
  .hp-head .hp-meter{text-align:left;width:100%}
  .hp-tiles{grid-template-columns:repeat(2,minmax(0,1fr))}
  .hn-side{width:34px;height:34px;opacity:.75}.hn-side svg{width:18px;height:18px}.hn-side.prev{left:2px}.hn-side.next{right:2px}
  body:has(.hn-side) main.wrap{padding-inline:38px}
  .hp-tl>li{grid-template-columns:1fr;gap:2px}
}
"""

# 地図の拡大・移動（ホイール・ドラッグ・ボタン）。viewBox を変えるだけ。
# 最初は SVG の viewBox（今の本州・九州・四国のあたり）を見せ、縮小・移動で地図の全体（data-full。北海道・沖縄まで）を見られる（#695）。
# 拡大・縮小は最初の範囲をまたがず、いったんそこで止まる。最初の範囲と縮小しきった地図の上では、ホイールで
# ページをスクロールできる（最初の範囲より縮小するのは「－」「全体」から）。スマホの縦のスワイプでページを
# スクロールできるのは、最初の範囲のときだけ（ほかの倍率では、指のドラッグで地図を動かす）
MAP_JS = """
(()=>{const box=document.getElementById('map'),svg=box.querySelector('svg');if(!svg)return;
const vb=svg.viewBox.baseVal,home=[vb.x,vb.y,vb.width,vb.height],r0=home[3]/home[2];
const full=(svg.dataset.full||home.join(' ')).split(' ').map(Number),wmax=Math.max(full[2],full[3]/r0);let v=home.slice();
const set=()=>{svg.setAttribute('viewBox',v.join(' '));box.classList.toggle('zoomed',v[2]!==home[2]);};
const fit=(p,s,a,b)=>s>=b?a+(b-s)/2:Math.min(a+b-s,Math.max(a,p));
const clamp=()=>{v[2]=Math.min(wmax,Math.max(home[2]/8,v[2]));if(Math.abs(v[2]-home[2])<home[2]*1e-6)v[2]=home[2];v[3]=v[2]*r0;
v[0]=fit(v[0],v[2],full[0],full[2]);v[1]=fit(v[1],v[3],full[1],full[3]);};
const zoom=(k,fx=.5,fy=.5)=>{if((v[2]-home[2])*(v[2]*k-home[2])<0)k=home[2]/v[2];const w=v[2]*k,h=v[3]*k;v[0]+=(v[2]-w)*fx;v[1]+=(v[3]-h)*fy;v[2]=w;v[3]=h;clamp();set();};
box.addEventListener('wheel',e=>{if(e.deltaY>0&&(v[2]>=wmax||v[2]===home[2]))return;e.preventDefault();
const r=svg.getBoundingClientRect();zoom(e.deltaY<0?0.8:1.25,(e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height);},{passive:false});
let drag=null;
box.addEventListener('pointerdown',e=>{if(e.target.closest('a,button'))return;drag=[e.clientX,e.clientY];
box.setPointerCapture(e.pointerId);box.classList.add('drag');});
box.addEventListener('pointermove',e=>{if(!drag)return;const r=svg.getBoundingClientRect();
v[0]-=(e.clientX-drag[0])*v[2]/r.width;v[1]-=(e.clientY-drag[1])*v[3]/r.height;drag=[e.clientX,e.clientY];clamp();set();});
const end=()=>{drag=null;box.classList.remove('drag');};
box.addEventListener('pointerup',end);box.addEventListener('pointercancel',end);
document.getElementById('zin').onclick=()=>zoom(0.7);document.getElementById('zout').onclick=()=>zoom(1/0.7);
document.getElementById('zhome').onclick=()=>{v=home.slice();set();};
document.getElementById('zall').onclick=()=>{v=[0,0,wmax,wmax*r0];clamp();set();};
// 行動回数の札と、町・霊場の名前・印の出し分け（#338。印は点に替わる。#888。押されている＝出ている。状態は覚えない）
for(const[id,cls]of[['tcost','no-cost'],['tname','no-name'],['ticon','no-icon']]){const b=document.getElementById(id);
b.onclick=()=>{const on=b.getAttribute('aria-pressed')!=='true';b.setAttribute('aria-pressed',String(on));box.classList.toggle(cls,!on);};}})();
"""


SITE_HEADER_JS = """
(()=>{
const header=document.querySelector('body > header'),root=document.documentElement;
const pageNav=document.querySelector('.page-nav');  // ページの中の目次（#763）。上の帯のすぐ下に留まる
let offset=0;
const sync=()=>{
  const height=Math.ceil(header.getBoundingClientRect().height),sticky=height*2<=root.clientHeight;
  const nextOffset=sticky?height+8+(pageNav?pageNav.offsetHeight:0):0;
  root.style.setProperty('--site-header-height',height+'px');
  root.style.setProperty('--site-header-offset',nextOffset+'px');
  root.classList.toggle('sticky-header',sticky);
  if(nextOffset>offset&&location.hash){
    let id=location.hash.slice(1);
    try{id=decodeURIComponent(id);}catch(e){}
    const target=document.getElementById(id);
    const heading=target?.querySelector('h1,h2,h3,h4,h5,h6')||target;
    const box=heading?.getBoundingClientRect();
    if(box&&box.bottom>Math.max(0,offset-8)&&box.top<nextOffset){
      window.scrollBy(0,target.getBoundingClientRect().top-nextOffset);
    }
  }
  offset=nextOffset;
};
sync();
window.addEventListener('resize',sync);
if(window.ResizeObserver)new ResizeObserver(sync).observe(header);
})();
"""


def is_dev(version: str) -> bool:
  """開発のサイト（手元で書き出したものも）の版か。アイコンとヘッダーの色を本番と分ける（#663・#949）。"""
  return "dev" in version


def icon_color(version: str) -> str:
  """ブラウザのアイコンの地の色（開発は藍、本番は朱。#663）。"""
  return ICON_COLORS["development" if is_dev(version) else "production"]


@functools.cache
def favicon(version: str) -> str:
  """ブラウザのアイコンの SVG（32×32。角丸の地に月・丘・道の絵、最後に金の縁取りを重ねて丘のふちを隠す。#663）。"""
  text = ICON_ART.read_text(encoding="utf-8")
  art = text[text.index(">") + 1 : text.rindex("</svg>")].strip()
  return (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    f'<rect width="32" height="32" rx="7" fill="{icon_color(version)}"/>'
    f"{art}"
    f'<rect x="2.2" y="2.2" width="27.6" height="27.6" rx="5" fill="none" stroke="{ICON_FRAME}" stroke-width="1.2"/>'
    "</svg>"
  )


def favicon_link(version: str) -> str:
  """ページの <head> に入れるアイコンの指定（SVG を data URI で埋め込む。ファイルは増やさない。#663）。"""
  uri = "data:image/svg+xml," + quote(favicon(version), safe=" =:/")  # 空白などは残して短くする（" は %22 になる）
  return f'<link rel="icon" type="image/svg+xml" href="{uri}">'


@functools.cache
def title_art() -> str:
  """ヘッダーのタイトルの字の SVG（読み上げでは TITLE と読む。#802）。"""
  text = TITLE_ART.read_text(encoding="utf-8").strip()
  return text.replace("<svg ", f'<svg class="site-title" role="img" aria-label="{escape(TITLE)}" ', 1)


def page(title: str, body: str, current: str, depth: int = 0, script: str = "") -> str:
  """ページの HTML（depth はサイトの一番上からの深さ。リンクの先頭に ../ をつける）。"""
  up = "../" * depth

  def links(pages: tuple[tuple[str, str], ...]) -> str:
    return "".join(
      f'<a href="{up}{href}"' + (' class="on"' if href == current else "") + f">{name}</a>" for href, name in pages
    )

  script = SITE_HEADER_JS + script
  if not depth and ('href="heroes/' in body or "data-hero=" in body):
    script += HERO_CARD_JS
  return (
    f'<!doctype html>\n<html lang="ja"><head><meta charset="utf-8">'
    f'<meta name="viewport" content="width=device-width,initial-scale=1">'
    f"<title>{escape(title)} | {TITLE}</title>{favicon_link(VERSION)}<style>{CSS}</style></head><body>"
    f'<header{' class="dev"' if is_dev(VERSION) else ""}><div class="wrap"><h1><a href="{up}index.html">{title_art()}</a></h1><nav>{links(PAGES)}</nav>'
    f'<nav class="spec" aria-label="仕様"><span aria-hidden="true">仕様</span>{links(SPEC_PAGES)}</nav></div></header>'
    f'<main class="wrap">{body}<footer class="site-version">{escape(VERSION)}</footer></main>'
    + (f"<script>{script}</script>" if script else "")
    + "</body></html>\n"
  )


def hero_href(hero_id: str, depth: int = 0) -> str:
  return "../" * depth + f"heroes/{hero_id}.html"


def zoom_link(hero: dict, depth: int, css: str, inner: str, style: str = "") -> str:
  """押すと立ち絵をモーダルで大きく見せるリンク（PORTRAIT_ZOOM_JS。もののふのページの立ち絵と、一覧の顔アイコン。#915）。
  背景があれば、背景の URL も持たせる。JavaScript が動かなければ、幅 352 の立ち絵を開く。"""
  img = "../" * depth + "img"
  bg = hero.get("background")
  layers = f' data-bg="{img}/backgrounds/{escape(bg)}.webp"' if bg else ""
  full = escape(store.full_name(hero))
  return (
    f'<a class="{css}" href="{img}/portraits/{escape(hero["portrait"])}-352.webp"{style}{layers} data-name="{full}"'
    f' aria-label="{full}の立ち絵を大きく見る">{inner}</a>'
  )


def portrait(hero: dict, depth: int = 0) -> str:
  """もののふのページの立ち絵（176×264）を、背景に重ねた HTML
  （名簿に portrait がなければ空。#374）。立ち絵は幅 176 と 352 の 2 枚があり、高解像度の画面には 352 を出す。
  幅 352 の立ち絵へのリンクにし、PORTRAIT_ZOOM_JS がクリックでモーダル（PORTRAIT_ZOOM）に背景と重ねて出す
  （JavaScript が動かなければ、画像を開く。#376）。"""
  name = hero.get("portrait")
  if not name:
    return ""
  up = "../" * depth
  src = f"{up}img/portraits/{escape(name)}"
  bg = hero.get("background")
  bg_url = f"{up}img/backgrounds/{escape(bg)}.webp" if bg else ""
  style = f' style="background-image:url({bg_url})"' if bg else ""
  img = f'<img src="{src}-176.webp" srcset="{src}-176.webp 1x, {src}-352.webp 2x" alt="" width="176" height="264">'
  return zoom_link(hero, depth, "por por-l", img, style)


FACE_SIZE = 94  # 顔アイコンに切り抜く、幅 176 の立ち絵の中の一辺（CSS の .face img の幅 187.2% は 176 / 94）
FACE_RIGHT = 8  # 顔の中央を、丸の中央よりどれだけ右に置くか（全員が右を向いていて、左に後ろ髪があるので、頭全体のつり合いを取る。#913）


@functools.cache
def face_centers() -> dict[str, list[int]]:
  """立ち絵の名前 → 幅 176 の立ち絵の中の、顔の中央 [x, y]（#911）。"""
  return json.loads((store.IMG_DIR / "faces.json").read_text(encoding="utf-8"))


FACE_COLORS = {  # 背景 → 顔アイコンの（丸の中, 縁）の色。縁の色で、いちばん高い能力を見分ける（#937・#939）
  "sakura-torii": ("#f7c4cf", "#e0718a"),
  "snow-village": ("#dbe9f7", "#7fa6d0"),
  "maple-temple": ("#f5b3a0", "#c8141c"),
  "ginkgo-pagoda": ("#fde08a", "#dc9f00"),
  "bamboo-path": ("#cdebb5", "#2f8a3a"),
  "sea-rocks": ("#bdeeea", "#12a3a8"),
  "wisteria-bridge": ("#dcc9f2", "#7d3fc4"),
  "moon-fuji": ("#b9c3ea", "#23318f"),
}


def face(hero: dict, link: bool = True) -> str:
  """もののふの一覧の顔アイコン（立ち絵の顔の所を、顔の中央が丸の中央より少し右に来るように CSS で切り抜く。
  丸の中と縁は、背景ごとの色（FACE_COLORS）。押すと、立ち絵をモーダルで大きく見せる。link でなければ、押せない丸だけ（簡易ステータス）。
  名簿に portrait がなければ、空の丸。#909・#911・#913・#915・#937）。"""
  name = hero.get("portrait")
  if not name:
    return '<span class="face"></span>'
  src = f"img/portraits/{escape(name)}-176.webp"
  x, y = face_centers()[name]
  left, top = FACE_SIZE / 2 + FACE_RIGHT - x, FACE_SIZE / 2 - y
  style = f"left:{left / FACE_SIZE:.1%};top:{top / FACE_SIZE:.1%}"
  img = f'<img src="{src}" alt="" width="176" height="264" loading="lazy" style="{style}">'
  bg = hero.get("background")
  colors = ' style="--fill:{};--rim:{}"'.format(*FACE_COLORS[bg]) if bg else ""
  if not link:
    return f'<span class="face"{colors}>{img}</span>'
  return zoom_link(hero, 0, "face", img, f'{colors} data-hero="{escape(hero["id"])}"')


# 立ち絵を大きく見るモーダル（#376）。立ち絵のあるページにだけ置く
PORTRAIT_ZOOM = (
  '<dialog id="pz" aria-label="立ち絵"><figure><div class="pz-por"><img alt="" width="352" height="528"></div>'
  '<figcaption></figcaption><button type="button" class="pz-close" aria-label="閉じる">×</button></figure></dialog>'
)
PORTRAIT_ZOOM_JS = """
(()=>{const d=document.getElementById('pz');if(!d||!d.showModal)return;
const box=d.querySelector('.pz-por'),img=box.querySelector('img'),cap=d.querySelector('figcaption');
document.addEventListener('click',e=>{const a=e.target.closest('a.por,a.face');
if(!a||e.button||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;e.preventDefault();
img.removeAttribute('src');img.src=a.getAttribute('href');box.style.backgroundImage=a.dataset.bg?'url('+a.dataset.bg+')':'';
cap.textContent=a.dataset.name||'';d.showModal();});
d.addEventListener('click',e=>{if(e.target===d)d.close();});
d.querySelector('.pz-close').addEventListener('click',()=>d.close());})();
"""


def with_zoom(body: str) -> tuple[str, str]:
  """立ち絵か顔アイコンのリンクがあれば、モーダルとその JavaScript を足す（ページの中身, script）。"""
  found = '<a class="por ' in body or '<a class="face"' in body
  return (body + PORTRAIT_ZOOM, PORTRAIT_ZOOM_JS) if found else (body, "")


# もののふにカーソルを置く（かキーボードで選ぶ）と、簡易ステータス（hero_card）を出す（#947）。中身は cards.json を、はじめて要るときに
# 1 度だけ読む（読めなければ何も出さない）。カーソルのない端末では出さない。通り過ぎただけでちらつかないよう、少し待ってから出す。
# 名前などの下に出し、下に入らなければ上に出す。町の記号の title は、ブラウザーの説明と重なるので、出すときに外す（aria-label に残る）
HERO_CARD_JS = """
(()=>{const box=document.createElement('div');box.className='hc';box.hidden=true;box.setAttribute('aria-hidden','true');
document.body.append(box);let cards,now=null,timer=0;
const link=e=>e.target.closest&&e.target.closest('main a[data-hero],main a[href^="heroes/"]');
const hide=()=>{now=null;clearTimeout(timer);box.hidden=true;};
const draw=(a,all)=>{const id=a.dataset.hero||a.getAttribute('href').slice(7).replace(/\\.html$/,'');
if(a!==now||!all[id])return;a.removeAttribute('title');box.innerHTML=all[id];box.hidden=false;
const r=a.getBoundingClientRect(),w=box.offsetWidth,h=box.offsetHeight,W=document.documentElement.clientWidth;
const y=r.bottom+6+h>innerHeight-8&&r.top-h-6>=8?r.top-h-6:r.bottom+6;
box.style.left=scrollX+Math.max(8,Math.min(r.left,W-w-8))+'px';box.style.top=scrollY+y+'px';};
const show=a=>{if(a===now)return;hide();now=a;timer=setTimeout(()=>{
cards=cards||fetch('cards.json').then(r=>r.ok?r.json():{}).catch(()=>({}));cards.then(all=>draw(a,all));},100);};
document.addEventListener('pointerover',e=>{if(e.pointerType==='touch')return;const a=link(e);if(a)show(a);else if(now)hide();});
document.documentElement.addEventListener('pointerleave',hide);
document.addEventListener('focusin',e=>{const a=link(e);if(a&&a.matches(':focus-visible'))show(a);});
document.addEventListener('focusout',hide);document.addEventListener('click',hide);
document.addEventListener('keydown',e=>{if(e.key==='Escape')hide();});})();
"""


# ---- ゲームの時（第 n 日 〜の刻。時刻で書くと、速く進む開発で実際と合わない。#931）---------------------------
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"  # 刻の名前（23 時からの子の刻から、2 時間ずつ）


def koku(n: int) -> str:
  """その日の n 回目（1 から）の行動の刻（1 回目は 7 時からの「辰」。行動の時刻は game.action_time）。"""
  return BRANCHES[(game.action_time(date(2000, 1, 1), n)[1] + 1) // 2 % 12]


def day_text(day: date, start: date | None) -> str:
  """ゲームの日付を「第 12 日」に（start は今のシーズンの 1 日目。シーズンのないゲームと、始まる前の日は日付のまま）。"""
  return f"第 {(day - start).days + 1} 日" if start and day >= start else day.isoformat()


def slots_done(entries: list[tuple[dict, dict]], day: date) -> int:
  """day にいちばん進んだもののふの、行動の数（まだだれも行動していなければ 0）。"""
  return max((s["slots"] for _, s in entries if s.get("last_date") == day.isoformat()), default=0)


KOKU_MARKS = {"辰": "朝", "午": "昼", "酉": "夕", "子": "夜中", "卯": "明け方"}  # 目盛りの下に出す、時間帯の目印


def koku_bar(done: int) -> str:
  """1 日の 12 の刻の目盛り（左が 1 回目の行動の辰、右が 12 回目の卯）。done 回目の刻だけを、濃く大きくする。
  昼（卯〜酉。5〜19 時）はオレンジ、夜（戌〜寅）は紺。時は now_line の文にあるので、読み上げない。#933"""
  names = [koku(n) for n in range(1, len(BRANCHES) + 1)]
  cells = []
  for n, name in enumerate(names, 1):
    css = " ".join(["n"] * (name in "戌亥子丑寅") + ["on"] * (n == done))
    cells.append(f'<i class="{css}">{name}</i>' if css else f"<i>{name}</i>")
  marks = "".join(f"<span>{KOKU_MARKS.get(name, '')}</span>" for name in names)
  return f'<div class="koku" aria-hidden="true">{"".join(cells)}{marks}</div>'


def now_line(text: str, done: int) -> str:
  """見出しの下に出す、いつの状態か（「第 1 シーズン 第 12 日 申の刻」と、刻の目盛り）。done は、その日に済んだ行動の数。
  まだだれも行動していなければ、刻がないので、目盛りも出さない。"""
  if not done:
    return f'<p class="now">{escape(text)}</p>'
  return f'<p class="now">{escape(text)} <b>{koku(done)}の刻</b></p>{koku_bar(done)}'


# ---- 絵図（最初のページ） ------------------------------------------------------------------
def build_map(world: dict) -> str:
  svg = mapsvg.render(
    world, [], legend=False
  )  # 凡例は枠の下に置く（移動・拡大しても動かない）。見出しは出さない（#698）
  body = ["<h2>諸国絵図</h2>"]
  if svg:
    svg = svg[svg.index("<svg") :]
    body.append(
      '<div id="map">' + svg + '<div class="zoom"><button id="zin" title="拡大">＋</button>'
      '<button id="zout" title="縮小">－</button><button id="zhome" class="wide" title="最初の範囲に戻す">戻す</button>'
      '<button id="zall" class="wide" title="北海道・沖縄まで、地図の全体を見せる">全体</button>'
      '<button id="tcost" class="wide" aria-pressed="true" title="道の上の行動回数を出す・消す">行動回数</button>'
      '<button id="tname" class="wide" aria-pressed="true" title="町と霊場の名前を出す・消す">名前</button>'
      '<button id="ticon" class="wide" aria-pressed="true" title="町と霊場の印を出す・点に替える">印</button></div></div>'
      + mapsvg.legend_html()
      + '<p class="note">ホイールやボタンで拡大・縮小、ドラッグで移動できます。縮小すると北海道・沖縄まで見られます（「全体」で地図の全体、「戻す」で最初の範囲）。町や霊場の印にマウスを乗せると説明が出ます。'
      f"道の上の数字は移動にかかる行動回数です（もののふは 1 日に {world['season']['actions_per_day']} 回行動します）。"
      "霊場への山道は点線です。"
      "「行動回数」「名前」のボタンで、道の上の数字と、町・霊場の名前を出したり消したりできます。"
      "「印」のボタンで、町・霊場の印を小さな点（町は茶色の丸、霊場は赤いひし形）に替えられます。</p>"
    )
  else:
    body.append('<p class="note">絵図はまだありません。</p>')
  return page("絵図", "".join(body), "index.html", script=MAP_JS if svg else "")


def page_nav(items: list[tuple[str, str]]) -> str:
  """ページの中の目次（手引き・番付）。items は [(飛び先の id, 見出し)]。
  スクロールしても、上の帯のすぐ下に留まる。入りきらなければ、折り返さずに横に動かす（#763）。"""
  return '<p class="page-nav">' + "".join(f'<a class="pill" href="#{i}">{escape(h)}</a>' for i, h in items) + "</p>"


# ---- 番付 ---------------------------------------------------------------------------
def win_loss(wins: int, losses: int) -> tuple[str, str]:
  """勝敗と勝率（例「12 勝 8 敗」「60%」。1 度も戦っていなければ「—」）。"""
  return (f"{wins} 勝 {losses} 敗", f"{wins / (wins + losses):.0%}") if wins + losses else ("—", "—")


def rank_table(heads: tuple[tuple[str, float], ...], rows: list[tuple]) -> str:
  """番付の表。heads は (見出し, 列の幅（em）)、rows は 1 行ずつの中身（HTML）。「もののふ」の列だけ左に寄せる。"""
  cls = ["" if name == "もののふ" else ' class="num"' for name, _ in heads]
  line = lambda tag, cells: "".join(f"<{tag}{c}>{x}</{tag}>" for c, x in zip(cls, cells, strict=True))  # noqa: E731
  return (
    '<div class="scroll"><table class="wide-table"><colgroup>'
    + "".join(f'<col style="width:{width}em">' for _, width in heads)
    + f"</colgroup><tr>{line('th', [name for name, _ in heads])}</tr>"
    + "".join(f"<tr>{line('td', row)}</tr>" for row in rows)
    + "</table></div>"
  )


def hero_link(hero: dict) -> str:
  return f'<a href="{hero_href(hero["id"])}">{escape(store.full_name(hero))}</a>'


def duel_ranking_table(entries: list[tuple[dict, dict]]) -> str:
  """総当たりの番付の表。シーズンのあるゲームは、シーズン成績の順にシーズンとトータルの成績を並べる（#894）。
  ないゲームは、最後の番付の順に、その日と通算の成績を並べる。"""
  if not entries:
    return '<p class="note">まだもののふがいません。</p>'
  if not any(s["season"] for _, s in entries):
    heads = (("順位", 3.5), ("もののふ", 12), ("勝敗", 8), ("勝率", 4.5), ("通算の勝敗", 10), ("通算の勝率", 5.5))
    rows = []
    for h, s in view.duel_table(entries):
      d = s.get("duel")
      day = win_loss(d["wins"], d["losses"]) if d else ("—", "—")
      rows.append((d["rank"] if d else "—", hero_link(h), *day, *win_loss(*game.total_duels(s))))
    return rank_table(heads, rows)
  heads = (
    *(("順位", 3.5), ("もののふ", 12), ("シーズン成績", 9.5), ("勝率", 4.5)),
    *(("トータル成績", 10), ("勝率", 4.5), ("最後の番付", 13)),
  )
  heroes, rows = {h["id"]: h for h, _ in entries}, []
  for rank, s in season.standings([s for _, s in entries]):
    record, d = s["record"], s.get("duel")
    rows.append(
      (
        rank if d else "—",
        hero_link(heroes[s["id"]]),
        *win_loss(record["duel_wins"], record["duel_losses"]),
        *win_loss(*game.total_duels(s)),
        f"{d['rank']} 位（{d['wins']} 勝 {d['losses']} 敗）" if d else "—",
      )
    )
  return rank_table(heads, rows)


RESULT_HEADS = (  # 終わったシーズンの成績の列（番付のページと、もののふのページで同じ）
  *(("順位", 3.5), ("総当たり", 9.5), ("勝率", 4.5), ("依頼達成", 5.5)),
  *(("物の怪", 4.5), ("大物", 3.5), ("主", 3.5), ("力尽きた", 5.5)),
)


def result_cells(result: dict) -> tuple:
  record = result["record"]
  return (
    result["rank"] or "—",
    *win_loss(record["duel_wins"], record["duel_losses"]),
    *(record[k] for k in ("quests_done", "kills", "elites_won", "bosses_won", "deaths")),
  )


def past_seasons(entries: list[tuple[dict, dict]]) -> str:
  """終わったシーズンの成績（新しい順。開くと、順位の順に全員の表。#894）。まだなければ空。"""
  seasons: dict[int, list] = {}
  for h, s in entries:
    for r in s["seasons"]:
      seasons.setdefault(r["number"], []).append((h, r))
  heads = (RESULT_HEADS[0], ("もののふ", 12), *RESULT_HEADS[1:])
  parts = []
  for number, results in sorted(seasons.items(), reverse=True):
    results.sort(key=lambda x: x[1]["rank"] or len(entries) + 1)
    cells = [(result_cells(r), h) for h, r in results]
    parts.append(
      f'<details class="hp-more"><summary>第 {number} シーズン</summary>'
      + rank_table(heads, [(c[0], hero_link(h), *c[1:]) for c, h in cells])
      + "</details>"
    )
  return "".join(parts)


def build_ranking(world: dict, entries: list[tuple[dict, dict]], today: date, label: str = "") -> str:
  """総当たりの番付（1 日 1 回、全員がほかの全員と戦う）と、記録の番付（今のシーズンの数）、終わったシーズンの成績。
  上に、見出しごとの目次を出す。見出しの段は手引きと同じ（ページの名前 → 項目のカード。#763）。"""
  table = duel_ranking_table(entries)
  sections = [("総当たりの番付", table)]
  for title, rankings in view.RANKINGS:
    sections.append((title, f'<div class="grid">{ranking_cards(entries, rankings)}</div>'))
  by_type, by_place = view.slain_rankings(world, entries)
  cards = ranking_cards(entries, by_type, hide_zero=True)
  sections.append(("型ごとの討伐数", f'<div class="grid">{cards}</div>' if cards else '<p class="note">まだいない</p>'))
  if cards := ranking_cards(entries, by_place, hide_zero=True):
    sections.append(("地方ごとの討伐数", f'<div class="grid">{cards}</div>'))
  if past := past_seasons(entries):
    sections.append(("終わったシーズン", past))
  body = (
    "<h2>番付</h2>"
    + now_line(label or today.isoformat(), slots_done(entries, today))
    + page_nav([(f"r{i}", h) for i, (h, _) in enumerate(sections)])
    + "".join(f'<div class="card" id="r{i}"><h3>{escape(h)}</h3>{inner}</div>' for i, (h, inner) in enumerate(sections))
  )
  return page("番付", body, "ranking.html")


def ranking_cards(entries: list[tuple[dict, dict]], rankings, hide_zero: bool = False) -> str:
  """記録の番付の表（表ごとに上位 RANKING_TOP 人）。hide_zero なら 0 の人は出さず、1 人もいなければ表も出さない（#598）。"""
  cards = []
  for title, key, unit in rankings:
    rows = [(r, h, s) for r, h, s in view.ranked(entries, key) if not hide_zero or key(s) > 0][: view.RANKING_TOP]
    if hide_zero and not rows:
      continue
    lines = "".join(
      f'<tr><td class="num">{r}</td><td><a href="{hero_href(h["id"])}">{escape(store.full_name(h))}</a></td>'
      f'<td class="num">{key(s)}{unit}</td></tr>'
      for r, h, s in rows
    )
    cards.append(
      f'<div><h4 class="sub">{escape(title)}</h4>'
      + (f"<table>{lines}</table>" if lines else '<div class="note">まだいない</div>')
      + "</div>"
    )
  return "".join(cards)


# ---- もののふ ---------------------------------------------------------------------------------
def life_bar(hp: int, hp_max: int) -> str:
  """生命の横棒（一覧と簡易ステータス）。6 割以上は緑、3 割以上は橙、それより下は赤。1 でも残っていれば、棒が見えるだけの幅（2%）を
  付ける（#813）。"""
  rate = hp / hp_max
  color = "high" if rate >= 0.6 else "mid" if rate >= 0.3 else "low"
  return f'<span class="bar"><i class="{color}" style="width:{max(rate, 0.02 if hp else 0):.1%}"></i></span>'


def life_cell(hp: int, hp_max: int) -> str:
  """一覧の生命（横棒と数値）。"""
  return f"<td>{life_bar(hp, hp_max)}{hp}<small>/{hp_max}</small></td>"


def hero_card(world: dict, hero: dict, state: dict) -> str:
  """簡易ステータスの中身（#947）: 顔・名前・生命と、上がった分も入れた 8 つの能力（いちばん高いものを目立たせる）と、スキルのバッジ。
  バッジは特性・戦法/禁呪・加護を 1 段ずつにし、ない種類の段は出さない。"""
  hp, st = state["hero"]["hp"], game.stats(world, state)
  stats = {k: W.half_up(st[k]) for k in view.STAT_SHORT}
  best = max(stats, key=stats.get)
  cells = "".join(
    f"<div{' class="best"' if k == best else ''}><span>{view.STAT_SHORT[k]}</span><b>{v}</b></div>"
    for k, v in stats.items()
  )
  skills = (
    [skill_badge(world, sk) for sk in state["skills"]],
    [tactic_badge(world, t) for t in state["tactics"]],
    [blessing_badge(world, state, b) for b in state["blessings"]],
  )
  return (
    f'<div class="hc-top">{face(hero, link=False)}<div><div class="hc-name">{escape(store.full_name(hero))}</div>'
    f'<div class="hc-life">{life_bar(hp, st["max_hp"])}<b>{hp}<small>/{st["max_hp"]}</small></b></div></div></div>'
    f'<div class="hc-stats">{cells}</div>' + "".join(f'<div class="sks">{"".join(row)}</div>' for row in skills if row)
  )


def stat_parts(world: dict, state: dict) -> dict[str, tuple[int, int]]:
  """8 つの能力の {能力: (もとの値, はじめて討った大物・主とスキルで上がった分)}（サイトでは分けて見せる。#819）。"""
  st = game.stats(world, state)
  return {k: (state["stats"][k], max(0, W.half_up(st[k]) - state["stats"][k])) for k in B.STATS}


def stat_bar(base: int, plus: int, full: int) -> str:
  """能力の棒の中身（もとの分と、上がった分を色で分ける。full でいっぱい。合わせて full を超えたら、棒全体を別の色にする）。"""
  if base + plus > full:
    return '<i class="over" style="width:100.0%"></i>'
  return f'<i style="width:{base / full:.1%}"></i>' + (
    f'<i class="up" style="width:{plus / full:.1%}"></i>' if plus else ""
  )


def season_ranks(entries: list[tuple[dict, dict]]) -> dict[str, int]:
  """もののふの ID → 番付のページの表と同じ順位（シーズンの順位。シーズンのないゲームは最後の番付の順位）。番付がまだなら入れない。"""
  states = [s for _, s in entries]
  if any(s["season"] for s in states):
    return {s["id"]: rank for rank, s in season.standings(states) if s.get("duel")}
  return {s["id"]: s["duel"]["rank"] for s in states if s.get("duel")}


# 一覧の並び替え（#909）。列の見出しを押すと多い順（順位は 1 位から）、もう一度押すと逆の順。「もののふ」でもとの順。
# 値は、そのセルの文字のはじめの数。数のないもの（番付がまだのときの順位）は、どちらの順でも最後。
# 縦はページのスクロールだけにし、表の見出しの写し（.hl-top）を、上の帯のすぐ下に留める。表は横にだけ動くので、写しも横の位置と列の幅を合わせる。
# 写しは見た目だけで、読み上げとキーボードは、もとの見出しを使う（#935）
# 能力と合計（data-base・data-up のセル）は、はじめはもとの値だけ。「特性を含む」を入れると上がった分を足し、並べ直す（#945）
SORT_JS = """
(()=>{const body=document.querySelector('.hl tbody'),heads=[...document.querySelectorAll('.hl th')];if(!body)return;
const first=[...body.rows];let col=0,dir=1;
const val=tr=>parseInt(tr.cells[col].textContent,10);
const draw=()=>{const rows=first.map(tr=>[tr,col?val(tr):0]);
rows.sort(([,a],[,b])=>isNaN(a)||isNaN(b)?isNaN(a)-isNaN(b):(a-b)*dir);
rows.forEach(([tr])=>{[...tr.cells].forEach((c,i)=>c.classList.toggle('on',i>0&&i===col));body.append(tr);});
heads.forEach((h,i)=>{if(i&&i===col)h.setAttribute('aria-sort',dir>0?'ascending':'descending');else h.removeAttribute('aria-sort');});};
heads.forEach((h,i)=>{const b=h.querySelector('button');if(b)b.addEventListener('click',()=>{
if(i&&i===col)dir=-dir;else{col=i;dir=h.dataset.first==='up'?1:-1;}draw();});});
const sw=document.querySelector('.sw');sw.parentElement.hidden=false;
sw.addEventListener('click',()=>{const on=sw.getAttribute('aria-checked')!=='true';sw.setAttribute('aria-checked',String(on));
body.querySelectorAll('[data-up]').forEach(c=>{const base=+c.dataset.base,v=base+(on?+c.dataset.up:0),bar=c.querySelector('i');
c.firstChild.data=v;if(bar){bar.style.width=Math.min(v/bar.dataset.full,1)*100+'%';bar.style.setProperty('--base',base/v*100+'%');}});draw();});
const box=document.querySelector('.hl-box'),table=box.querySelector('.hl'),top=document.createElement('div'),clip=document.createElement('div'),
copy=table.cloneNode(false);copy.append(table.tHead.cloneNode(true));clip.append(copy);top.append(clip);
top.className='hl-top';top.setAttribute('aria-hidden','true');copy.style.tableLayout='fixed';
const marks=[...copy.querySelectorAll('th')];
heads.forEach((h,i)=>{const b=h.querySelector('button'),m=marks[i].querySelector('button');if(!b)return;m.tabIndex=-1;
m.addEventListener('click',()=>b.click());
b.addEventListener('focus',()=>m.classList.toggle('focus',b.matches(':focus-visible')));
b.addEventListener('blur',()=>m.classList.remove('focus'));
new MutationObserver(()=>{const s=h.getAttribute('aria-sort');if(s)marks[i].setAttribute('aria-sort',s);
else marks[i].removeAttribute('aria-sort');fit();}).observe(h,{attributes:true,attributeFilter:['aria-sort']});});
const fit=()=>{copy.style.width=table.offsetWidth+'px';
heads.forEach((h,i)=>{marks[i].style.width=h.getBoundingClientRect().width+'px';});clip.scrollLeft=box.scrollLeft;};
box.addEventListener('scroll',()=>{clip.scrollLeft=box.scrollLeft;});
box.before(top);fit();const seen=new ResizeObserver(fit);[table,...heads].forEach(e=>seen.observe(e));})();
"""


def build_heroes(world: dict, entries: list[tuple[dict, dict]], today: date, label: str = "") -> str:
  """旅をしているもののふの一覧（1 人 1 行の表。顔と名前・シーズンの順位・居場所・生命・お金と丸薬・能力。名前から詳細のページへ。
  能力ははじめはもとの値で、「特性を含む」を入れると、特性とはじめて討った大物・主で上がった分も足す（#945）。
  内訳・スキル・目当て・出来事は詳細のページだけ。#813・#909）。"""
  top = "<h2>もののふたち</h2>" + now_line(label or today.isoformat(), slots_done(entries, today))
  if not entries:
    return page("もののふ", top + '<p class="note">まだもののふがいません。</p>', "heroes.html")
  full, ranks = world["season"]["hero"]["stat_max"], season_ranks(entries)
  rows = []
  for h, s in entries:
    hero, st, parts = s["hero"], game.stats(world, s), stat_parts(world, s)
    stats = [parts[k] for k in view.STAT_SHORT]
    total, total_up = (sum(x) for x in zip(*stats, strict=True))
    to = f"<small>→{escape(world['places'][s['road']['to']]['name'])}</small>" if s["road"] else ""
    rows.append(
      f'<tr><td class="who"><div>{face(h)}<a class="name" href="{hero_href(h["id"])}">{escape(store.full_name(h))}</a></div></td>'
      f"<td>{ranks.get(h['id'], '—')}</td>"
      f'<td class="loc">{escape(world["places"][s["place"]]["name"])}{to}</td>'
      f"{life_cell(hero['hp'], st['max_hp'])}<td>{hero['gold']}</td><td>{hero['potions']}</td>"
      + "".join(
        f'<td class="st" data-base="{v}" data-up="{up}">{v}<i data-full="{full}" style="width:{min(v / full, 1):.0%}"></i></td>'
        for v, up in stats
      )
      + f'<td data-base="{total}" data-up="{total_up}">{total}</td></tr>'
    )
  heads = [("順位", "シーズンの順位" if label else "順位"), None, ("生命", "生命"), ("文", "お金"), ("💊", "丸薬")]
  heads += [(short, B.STAT_NAMES[k]) for k, short in view.STAT_SHORT.items()] + [("計", "能力の合計")]
  cells = ['<th class="who"><button type="button">もののふ</button></th>']
  for head in heads:
    if head is None:
      cells.append('<th class="loc">居場所</th>')
      continue
    text, name = head
    up = ' data-first="up"' if text == "順位" else ""  # 初めに押したとき、小さい順に並べる
    cells.append(f'<th{up}><button type="button" title="{name}" aria-label="{name}">{text}</button></th>')
  table = f'<table class="hl"><thead><tr>{"".join(cells)}</tr></thead><tbody>{"".join(rows)}</tbody></table>'
  switch = (  # JavaScript が出す
    '<div class="hl-opt" hidden><button type="button" class="sw" role="switch" aria-checked="false" '
    'title="特性と、大物・主をはじめて討って上がった分を足す"><i></i>特性を含む</button></div>'
  )
  html, script = with_zoom(f'{top}{switch}<div class="hl-wrap"><div class="hl-box">{table}</div></div>')
  return page("もののふ", html, "heroes.html", script=SORT_JS + script)


# ---- タブと絞り込み（町・物の怪・口入れ屋のページで使う）------------------------------------------
# タブ（1 つずつ切り替える。URL の #タブの ID か、中の要素の ID（町など）で、開くタブを選べる。
# JavaScript がなければタブは出さず、全部の中身を順に見せる）。切り替えると tabchange を送る
TABS_JS = """
(()=>{const bar=document.querySelector('.tabs'),tabs=[...document.querySelectorAll('.tab[data-tab]')],
panels=[...document.querySelectorAll('.tab-panel')];if(!bar||!tabs.length)return;bar.hidden=false;
const show=(id,push)=>{tabs.forEach(t=>{const on=t.dataset.tab===id;t.setAttribute('aria-selected',on?'true':'false');
t.tabIndex=on?0:-1;});panels.forEach(g=>{g.hidden=g.dataset.tab!==id;});
if(push)history.replaceState(null,'',location.pathname+location.search+'#'+id);
document.dispatchEvent(new Event('tabchange'));};
tabs.forEach((t,i)=>{t.addEventListener('click',()=>show(t.dataset.tab,true));
t.addEventListener('keydown',e=>{const d={ArrowRight:1,ArrowLeft:-1}[e.key];if(!d)return;e.preventDefault();
const n=tabs[(i+d+tabs.length)%tabs.length];show(n.dataset.tab,true);n.focus();});});
const fromHash=()=>{let raw=location.hash.slice(1);try{raw=decodeURIComponent(raw);}catch(e){}
const el=raw&&document.getElementById(raw),panel=el&&el.closest('.tab-panel');
show(tabs.some(t=>t.dataset.tab===raw)?raw:panel?panel.dataset.tab:tabs[0].dataset.tab,false);
if(panel&&el!==panel)el.scrollIntoView();};
window.addEventListener('hashchange',fromHash);fromHash();})();
"""

# 絞り込み（珍しさ・地形。複数選べて、何も選ばなければすべて）。表の行（tr[data-f]）を隠し、
# 絞り込んで行のなくなったカード（.board）も隠す（絞り込んでいなければ、空のカードも出す）。
# 合うものがないという文は、今のタブにカードがある（まだ開放されていない、などでない）ときだけ出す
FILTER_JS = """
(()=>{const chips=[...document.querySelectorAll('.chip[data-f]')],none=document.getElementById('f-none'),
clear=document.getElementById('f-clear');if(!chips.length)return;
const apply=()=>{const on=new Set(chips.filter(c=>c.getAttribute('aria-pressed')==='true').map(c=>c.dataset.f));let shown=0;
document.querySelectorAll('.board').forEach(card=>{let n=0;
card.querySelectorAll('tr[data-f]').forEach(tr=>{const ok=!on.size||on.has(tr.dataset.f);tr.hidden=!ok;if(ok)n++;});
card.hidden=on.size>0&&n===0;const panel=card.closest('.tab-panel');if(!card.hidden&&!(panel&&panel.hidden))shown++;});
const vis=[...document.querySelectorAll('.tab-panel')].filter(p=>!p.hidden);
const boards=!vis.length||vis.some(p=>p.querySelector('.board'));none.hidden=!on.size||shown>0||!boards;clear.hidden=!on.size;};
chips.forEach(c=>c.addEventListener('click',()=>{
c.setAttribute('aria-pressed',c.getAttribute('aria-pressed')==='true'?'false':'true');apply();}));
clear.addEventListener('click',()=>{chips.forEach(c=>c.setAttribute('aria-pressed','false'));apply();});
document.addEventListener('tabchange',apply);apply();})();
"""
OTHER_AREA = "_other"  # 地方が決まっていない町のまとまり（地方の ID は _ で始められないので、ぶつからない）


def tab_bar(tabs: list[tuple[str, str]]) -> str:
  """タブの並び（[(ID, 名前)]。最初のタブを選ぶ）。JavaScript が出す（なければ全部の中身を順に見せる）。"""
  buttons = "".join(
    f'<button type="button" class="tab" role="tab" id="tab-{escape(tid)}" aria-controls="panel-{escape(tid)}" '
    f'data-tab="{escape(tid)}" aria-selected="{"true" if i == 0 else "false"}" tabindex="{0 if i == 0 else -1}">'
    f"{escape(name)}</button>"
    for i, (tid, name) in enumerate(tabs)
  )
  return f'<div class="tabs" role="tablist" hidden>{buttons}</div>'


def tab_panel(tid: str, heading: str, inner: str) -> str:
  """タブの中身（heading は見出しの HTML）。"""
  return (
    f'<section class="tab-panel" role="tabpanel" id="panel-{escape(tid)}" aria-labelledby="tab-{escape(tid)}" '
    f'data-tab="{escape(tid)}"><h2 class="area">{heading}</h2>{inner}</section>'
  )


QUEST_KINDS = [
  ("hunt", "討伐"),
  ("deliver", "配達"),
  ("escort", "護衛"),
  ("party", "大物・主"),
]  # 高札の絞り込み（#558 で ★ をやめた）


def chip_filter(label: str, chips: list[tuple[str, str]], empty: str) -> str:
  """絞り込みのボタン（[(値, ボタンの中の HTML)]）と、合うものがないときの文（FILTER_JS で動かす。
  表の行は tr[data-f]、隠す単位のカードは .board）。"""
  buttons = "".join(
    f'<button type="button" class="chip" data-f="{escape(v)}" aria-pressed="false">{inner}</button>'
    for v, inner in chips
  )
  return (
    f'<div class="filters card"><div class="f-row"><span class="f-label">{escape(label)}</span>{buttons}</div>'
    '<div class="note">押して選ぶ（複数選べます。選ばなければすべて）'
    '<button type="button" id="f-clear" class="link" hidden>選択を解除</button></div></div>'
    f'<p id="f-none" class="note" hidden>{escape(empty)}</p>'
  )


def area_groups(world: dict, towns: list[str]) -> list[tuple[str, dict, list[str]]]:
  """町を地方ごとにまとめる: [(地方の ID, 地方, 町)]。陸の地方（開放した町のある地方を先に。同じなら areas の順）、
  海域（seas の順）、その他の順。物の怪のページのタブと同じ並び（陸の地方のあとに海域。#671）。
  海域を地方にもつ町（大島。#669）は、その海域のタブにまとめる。"""
  places, opened = world["places"], set(world["towns"])
  regions = {**world["areas"], **world["seas"]}
  groups = [(aid, a, [t for t in towns if places[t].get("area") == aid]) for aid, a in regions.items()]
  groups.append((OTHER_AREA, {"name": "その他"}, [t for t in towns if places[t].get("area") not in regions]))
  groups = [g for g in groups if g[2]]
  # 安定ソート: 陸の地方（開いた町のある地方が先）→ 海域 → その他
  # 開いた町のある順は、陸の地方の中だけ（海域は seas の順のまま。物の怪のページと同じ）
  groups.sort(
    key=lambda g: (
      g[0] not in world["areas"],
      g[0] == OTHER_AREA,
      g[0] in world["areas"] and not any(t in opened for t in g[2]),
    )
  )
  return groups


def name_html(name: str, en: str | None) -> str:
  """名前に英語名を添える。"""
  return escape(name) + (f' <span class="en">{escape(en)}</span>' if en else "")


# ---- 口入れ屋 -------------------------------------------------------------------------------
def guild_status(
  world: dict,
  e: dict,
  today: date,
  period: int | None = None,
  heroes: dict[str, dict] | None = None,
  start: date | None = None,
) -> tuple[str, str]:
  """高札の依頼の（状態の札, 期限）。today の period 回目の張り出しの高札として見る（省くと、その日の最後の回）。
  札は、アイコンと文字を並べる（#929）。誰かが受けた依頼は、受けたもののふの顔アイコンと「引受済」で、名前の文字は出さない
  （#389・#927）。heroes は id → もののふ。いない人・立ち絵のない人だけなら、アイコンは「？」にする。
  期限は、受付中の依頼を受けられる最後の行動の日と刻（start は day_text のもの。#612・#931）。ほかは「—」（入れ替えや受付に戻る予定は書かない。#929）。"""

  def badge(css: str, text: str, icons: str = "") -> str:
    icons = icons or '<span class="face unk" aria-hidden="true">？</span>'
    return f'<div class="badge {css}">{icons}<span>{text}</span></div>'

  if e["status"] in ("held", "done", "failed"):
    takers = [h for hid in game.holders_of(e) if (h := (heroes or {}).get(hid)) and h.get("portrait")]
    return badge("taken", "引受済", "".join(face(h) for h in takers)), "—"
  last = game.last_open_tick(world, e)
  if last < game.tick(world, today, game.postings_per_day(world) - 1 if period is None else period):
    return badge("free", "受付終了"), "—"
  day, nth = game.tick_date(world, last)  # この回の最後の行動まで受けられる（次の張り出しで、はがす）
  return badge("open", "受付中"), f"{day_text(day, start)} {koku((nth + 1) * game.auction_period(world))}の刻まで"


def build_empty_guild() -> str:
  """初期化したゲームがまだ始まっていないときの、口入れ屋のページ（高札は、始まる朝に張り出す。#893）。"""
  body = '<h2>町の口入れ屋の高札</h2><p class="note">まだ高札はありません。</p>'
  return page("口入れ屋", body, "guild.html")


def build_guild(
  world: dict, entries: list[tuple[dict, dict]], today: date, guild: dict, current: dict | None = None
) -> str:
  """町ごとの口入れ屋の高札（日をまたいで残る。依頼は糶で決まる。#426。張り出しは 1 日 4 回。#612）。地方ごとのタブで、依頼の種類で絞り込める。
  current は season.load() のもの（シーズンのないゲームは None で、日は日付のまま出す）。"""
  start = current["start"] if current else None
  if not guild.get("towns") or any(guild.get("refreshed", {}).get(t, "") < today.isoformat() for t in world["towns"]):
    # まだ誰も進めていない・その日の高札になっていない: その日の朝の高札を見せる（保存はしない）
    guild = copy.deepcopy(guild)
    game.refresh_guild(world, guild, today)
  # 今の高札が、いつの・何回目の張り出しか（いちばん進んだ町の回）。朝の張り出しのあと、まだだれも行動していなければ、
  # もののふの最後の日（today）より先の日になる（#765）
  mark, _, nth = max(guild["refreshed"].values()).partition("#")
  day, period = date.fromisoformat(mark), int(nth or 0)
  places = world["places"]
  heroes = {hero["id"]: hero for hero, _ in entries}

  def card(town: str) -> str:
    p = places[town]
    rows = []
    # 大物・主を先に、あとは高札に並んでいる順。並べ替えるのは見せるときだけで、高札のデータの順は変えない（#389）
    for e in sorted(guild.get("towns", {}).get(town, []), key=lambda e: e.get("type") not in game.PARTY_TYPES):
      # 今の world/ に参照先がない依頼（前の版の物の怪など）は見せない。次の張り出しではがす（game.refresh_guild。#643）
      if not game.quest_ok(world, e, steps=False):
        continue
      notes = ([f"「{escape(e['text'])}」"] if e.get("text") else []) + (
        ["前のもののふが失敗した依頼"] if e.get("returned") else []
      )
      kind = "party" if e.get("type") in game.PARTY_TYPES else e["type"]
      status, until = guild_status(world, e, day, period, heroes, start)
      rows.append(
        f'<tr data-f="{kind}"><td>{escape(game.quest_text(world, e))}'
        + "".join(f'<div class="note">{n}</div>' for n in notes)
        + "</td>"
        f'<td class="num">{e["reward"]["gold"]}文</td>'
        f'<td class="state">{status}</td><td class="until{" none" if until == "—" else ""}">{until}</td></tr>'
      )
    return (
      f'<div class="card board" id="{escape(town)}"><h3>{escape(p.get("emoji", ""))} {name_html(p["name"], p.get("en"))}'
      f'<span class="note">（{escape(p.get("alias", ""))}・{escape(p.get("region", ""))}）</span></h3>'
      '<div class="scroll"><table class="wide-table posts"><colgroup><col>'
      '<col style="width:7em"><col style="width:8.5em"><col style="width:9em"></colgroup><tr><th>依頼</th>'
      '<th class="num">報酬</th><th>状態</th><th>期限</th></tr>' + "".join(rows) + "</table></div></div>"
    )

  groups = area_groups(world, world["towns"])
  body = [
    "<h2>町の口入れ屋の高札</h2>",
    now_line(season.label(current, day) or day.isoformat(), slots_done(entries, day)),
    tab_bar([(aid, a["name"]) for aid, a, _ in groups]),
    chip_filter("種類", [(v, escape(name)) for v, name in QUEST_KINDS], "条件に合う依頼はありません。"),
  ]
  for aid, area, members in groups:
    body.append(tab_panel(aid, name_html(area["name"], area.get("en")), "".join(card(t) for t in members)))
  html, zoom = with_zoom("".join(body))
  return page("口入れ屋", html, "guild.html", script=FILTER_JS + TABS_JS + zoom)


# ---- 町 ---------------------------------------------------------------------------------
WHERE_MARKS = {  # 町にいる・これから着くもののふの記号（並べる順）
  "stay": "👤",  # 滞在
  "hunt": "⚔️",  # 討伐中（普通の討伐・大物）
  "boss": "👹",  # 主の討伐中（霊場への行きも含む）
  "coming": "🚶",  # この町へ向かっている
  "pass": "📦",  # 配達・護衛の通り道（届け先はもっと先の町）
}


def where_rows(world: dict, entries: list[tuple[dict, dict]]) -> dict[str, str]:
  """町ごとの「もののふ」の行（#825）: 1 人 1 つの記号（その人のページへのリンク）を並べる。説明の文は出さず、名前と用事は
  記号に乗せると出る。いる人（滞在 → 討伐中）が先で、道の途中の人を、次に着く町に、着くのが近い順に続ける（1 人は 1 か所に
  だけ出る）。大物・主の討伐は、霊場への行きも、依頼を受けた町に出す。だれもいない町は入れない。"""
  found: dict[str, list] = {}
  order = list(WHERE_MARKS)
  for hero, state in entries:
    road, quest = state["road"], state["quest"]
    kind = quest["type"] if quest else ""
    town = road["to"] if road else state["place"]
    if road:
      mark = "pass" if kind in game.CARRY_TYPES and quest["place"] != town else "coming"
    else:
      mark = "boss" if kind == "boss" else "hunt" if kind in ("hunt", "elite") else "stay"
    # 旅の行き先に着いている人の「（いる町）へ旅」は書かない
    aim = "" if mark == "stay" and quest and quest["place"] == town else view.goal(world, state)
    notes = [x for x in (aim, f"あと {road['left']} 行動で着く" if road else "") if x]
    text = escape(store.full_name(hero) + (f"（{'・'.join(notes)}）" if notes else ""))
    icon = f'<a href="{hero_href(hero["id"])}" title="{text}" aria-label="{text}">{WHERE_MARKS[mark]}</a>'
    found.setdefault(town, []).append(((1, road["left"]) if road else (0, order.index(mark)), icon))
  return {
    t: f'<div class="where">{"".join(icon for _, icon in sorted(people, key=lambda x: x[0]))}</div>'
    for t, people in found.items()
  }


def build_towns(world: dict, entries: list[tuple[dict, dict]] = ()) -> str:
  """町の情報（説明・口入れ屋の規模・道場・指南所・護摩堂・祠・旅籠・店・いるもののふ。#705 で道の行と説明の文をやめた）。全部の町を地方ごとに出す
  （陸の地方（開放した町のある地方が先）→ 海域 → その他。area_groups）。指南所・護摩堂・祠はどの町にも行を出し、ない町は「なし」。
  開放していない町には道場を出さない。"""
  cfg = world["season"]
  places = world["places"]
  opened = set(world["towns"])
  towns = [t for t, p in places.items() if p["type"] == "town"]

  def dojo(town: str) -> str:
    """道場の行: 地方の能力の特性のバッジ（値は、出る値の幅。#748）。もののふのもとの能力の高い 3 つも出る（#682・#776）。"""
    values = cfg["skills"]["values"]
    badge = stat_badge(game.dojo_stat(world, town), f"+{values[0][0]}〜+{values[-1][1]}")
    return f'<span class="dojo">{badge}</span><span class="note nowrap">{cfg["skills"]["price"]:,}文/回</span>'

  def town_tactics(town: str, forbidden: bool) -> list[str]:
    """町で覚える戦法（指南所。#671）か、授かる禁呪（護摩堂。#665）のバッジと条件。"""
    return [
      f'{tactic_badge(world, tid)} <span class="note">'
      f"{escape(cfg['types'][foe['type']]['monster_name'])}：{game.tactic_need(world, tid)}体</span>"
      for tid in game.tactics(world)
      if (foe := game.tactic_foe(world, tid))["town"] == town
      and (game.tactic_label(world, tid) == game.FORBIDDEN) == forbidden
    ]

  def shrine(town: str) -> list[str]:
    """町の祠で受ける加護のバッジと条件（#665）。"""
    need = cfg["blessings"]["kills"]
    return [
      f'{blessing_badge(world, {}, b)} <span class="note">{escape(game.region_name(world, b))}：{need}体</span>'
      for b in game.shrine_blessings(world, town)
    ]

  inn = (
    f'{cfg["inn"]["price"]}文<span class="note">（1 行動で生命が全回復する。足りなければ野宿で、'
    f"最大生命の {cfg['rest_heal_rate']:.0%} 回復）</span>"
  )
  shop = f"💊丸薬 {cfg['potion']['price']}文"
  where = where_rows(world, entries)

  def rows_of(town: str) -> list[tuple[str, str]]:
    slots = game.quests_per_day(world, town)
    marks = " ".join(["📜"] * slots)
    size = f'<span role="img" aria-label="依頼の枠 {slots} 件">{marks}</span>'
    # 指南所・護摩堂・祠は、どの町にも出し、ない町は「なし」（#667・#671）。開いていない町にも出す（道場は出さない。#705）
    return [
      ("口入れ屋の規模", size),
      *([("道場", dojo(town))] if town in opened else []),
      (game.SHINANJO, "<br>".join(town_tactics(town, forbidden=False)) or "なし"),
      (game.GOMADO, "<br>".join(town_tactics(town, forbidden=True)) or "なし"),
      ("祠", "<br>".join(shrine(town)) or "なし"),
      ("旅籠", inn),
      ("店", shop),
      ("もののふ", where.get(town, "なし")),
    ]

  def card(town: str) -> str:
    p, is_open = places[town], town in opened
    return (
      f'<div class="card{"" if is_open else " closed"}" id="{escape(town)}"><h3>{escape(p.get("emoji", ""))} '
      f'{name_html(p["name"], p.get("en"))}<span class="note">（{escape(p.get("alias", ""))}・{escape(p.get("region", ""))}）</span>'
      + ("" if is_open else '<span class="tag">未開放</span>')
      + "</h3>"
      + (f"<p>{escape(p['text'])}</p>" if p.get("text") else "")
      + '<div class="scroll"><table class="info"><colgroup><col style="width:11em"><col></colgroup>'
      + "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows_of(town))
      + "</table></div></div>"
    )

  groups = area_groups(world, towns)
  body = ["<h2>町の情報</h2>", tab_bar([(aid, a["name"]) for aid, a, _ in groups])]
  for aid, area, members in groups:
    body.append(tab_panel(aid, name_html(area["name"], area.get("en")), "".join(card(t) for t in members)))
  return page("町", "".join(body), "towns.html", script=TABS_JS)


# ---- 物の怪 ---------------------------------------------------------------------------
STAT_SHORT_NAMES = tuple(view.STAT_SHORT.values())  # 物の怪の表の能力の列（気・防・武・芸・体・機・略・見）
MONSTER_NOTE = (
  "物の怪の能力は、どの物の怪も同じ合計を、型の条件に合うようにランダムに配ったもの（型のもののふと戦うと、平均で生命が 2 割ほど減る。手引き）。"
  "同じ型でも、物の怪ごとに能力は違う。型の条件と、型の名前の対応は手引き。"
)
FOE_KINDS = {"elite": "大物", "boss": "主"}  # 物の怪の表の、道では出会わない敵（生息地の札・絞り込みの値）
FOE_NOTE = (
  "大物・主は道では出会わず、口入れ屋の高札に出る依頼を 1 人で受けて戦う（挑めるのは、依頼 1 つに 1 回だけ）。"
  "大物は自分の戦法を、主は自分の禁呪を使う（スキルのページの表と同じもの）。"
  "生息地は、大物は依頼の出る町、主は霊場（主の依頼は、霊場の近くの町に出る）。"
  "はじめて討った相手なら、その型の要の能力 2 つが上がる（大物 +{elite_up}・主 +{boss_up}。同じ相手は何度討っても 1 回。スキルのページの戦法/禁呪）。"
)


def terrain_label(terrain: str) -> str:
  """地形の名前に、地形の色の丸を添える（街道の円グラフと同じ色）。"""
  return f'<span class="tdot" style="background:var(--t-{escape(terrain)})"></span>' + escape(
    W.TERRAIN_NAMES.get(terrain, terrain)
  )


def terrain_shares(monsters: dict, pool: list) -> list[tuple[str, float]]:
  """道に出る物の怪（[ID, 重み], ...）から、地形ごとの割合（戦いになったとき、その地形の物の怪が出る割合）。多い順。
  道の地形の割合（map.json）のうち、両端の地方の物の怪が住む地形だけで分け直したもの（#267）。"""
  out: dict[str, float] = {}
  for mid, w in pool:
    out[monsters[mid]["terrain"]] = out.get(monsters[mid]["terrain"], 0) + w
  total = sum(out.values()) or 1
  return sorted(((t, w / total) for t, w in out.items()), key=lambda x: (-x[1], W.TERRAINS.index(x[0])))


def share_text(share: float) -> str:
  """割合の表示（四捨五入で 0% にならないように、1% 未満は「1%未満」）。"""
  return "1%未満" if share < 0.01 else f"{share:.0%}"


def pie_svg(shares: list[tuple[str, float]]) -> str:
  """地形の割合の円グラフ（12 時から時計回り。色は地形の色）。"""
  name = lambda t: W.TERRAIN_NAMES.get(t, t)  # noqa: E731
  if len(shares) == 1:
    t = shares[0][0]
    body = f'<circle r="1" fill="var(--t-{escape(t)})"><title>{escape(name(t))} 100%</title></circle>'
  else:
    body, start = "", 0.0
    for t, share in shares:
      end = start + share
      x0, y0 = math.sin(2 * math.pi * start), -math.cos(2 * math.pi * start)
      x1, y1 = math.sin(2 * math.pi * end), -math.cos(2 * math.pi * end)
      large = 1 if share > 0.5 else 0
      body += (
        f'<path d="M0,0 L{x0:.4f},{y0:.4f} A1,1 0 {large} 1 {x1:.4f},{y1:.4f} Z" fill="var(--t-{escape(t)})" '
        f'stroke="var(--card)" stroke-width="0.03"><title>{escape(name(t))} {share_text(share)}</title></path>'
      )
      start = end
  return f'<svg viewBox="-1.05 -1.05 2.1 2.1" role="img" aria-label="地形の割合">{body}</svg>'


def build_monsters(world: dict) -> str:
  """物の怪の一覧（地方・海域ごとのタブ。生息地は地方 × 地形で、生息地ごとに型の 8 体）。地形で絞り込める。
  地方のタブには、その地方の町につながる開放した街道（地形の割合）と、その地方の物の怪（地形の順、同じ地形なら型の順）を出す。
  物の怪のあとに、その地方の大物（開放した町の口入れ屋に出る）と主（霊場の地方）を出す（生息地は「大物」「主」の札と、町か霊場）。"""
  places, monsters = world["places"], world["monsters"]
  types = world["season"]["types"]
  coef = world["season"]["combat"]["coef"]
  towns = [t for t, p in places.items() if p["type"] == "town"]
  t_order = {t: i for i, t in enumerate(W.TERRAINS)}
  y_order = {t: i for i, t in enumerate(types)}
  place_order = {p: i for i, p in enumerate(places)}
  shown: set[str] = set()  # 表に出した地形（絞り込みのボタンは、表に出したものだけ）

  def ordered(mids: list[str]) -> list[str]:
    return sorted(
      mids, key=lambda m: (t_order.get(monsters[m]["terrain"], 99), y_order.get(monsters[m]["type"], 99), m)
    )

  def monster_row(mid: str) -> str:
    m = monsters[mid]
    s = m["stats"]
    shown.add(m["terrain"])
    kind = types[m["type"]]["monster_name"]
    return (
      f'<tr data-f="{escape(m["terrain"])}"><td>{escape(m["name"])}</td><td>{terrain_label(m["terrain"])}</td>'
      f"<td>{escape(kind)}</td>"
      f'<td class="num">{B.max_hp(s, coef)}</td>'
      + "".join(f'<td class="num">{W.half_up(s[k])}</td>' for k in B.STATS)
      + "</tr>"
    )

  def foe_row(foe: dict) -> str:
    """大物・主の 1 行（生息地は種類の札と、大物は依頼の出る町・主は霊場）。"""
    kind = foe["kind"]
    s = foe["stats"]
    shown.add(kind)
    home = foe.get("dungeon") or foe["town"]
    where = f'<span class="habitat">{FOE_KINDS[kind]}</span> {escape(places[home]["name"])}'
    return (
      f'<tr data-f="{kind}"><td>{escape(foe["name"])}</td><td>{where}</td>'
      f"<td>{escape(types[foe['type']]['monster_name'])}</td>"
      f'<td class="num">{W.half_up(B.max_hp(s, coef) * coef["foe_hp"])}</td>'
      + "".join(f'<td class="num">{W.half_up(s[k])}</td>' for k in B.STATS)
      + "</tr>"
    )

  def monster_table(mids: list[str], foes: list[dict] | None = None) -> str:
    foes = foes or []
    note = escape(MONSTER_NOTE)
    if foes:
      note += escape(
        FOE_NOTE.format(
          elite_up=world["season"]["tactics"]["first_kill"]["elite"],
          boss_up=world["season"]["tactics"]["first_kill"]["boss"],
        )
      )
    return (
      '<div class="card board"><div class="scroll"><table class="wide-table monsters"><colgroup><col style="width:7em">'
      '<col style="width:7.5em"><col style="width:4em"><col style="width:3.5em">'
      + '<col style="width:3em">' * len(B.STATS)
      + '</colgroup><tr><th>名前</th><th>生息地</th><th>型</th><th class="num">生命</th>'
      + "".join(f'<th class="num">{name}</th>' for name in STAT_SHORT_NAMES)
      + "</tr>"
      + "".join(monster_row(mid) for mid in ordered(mids))
      + "".join(foe_row(f) for f in foes)
      + f'</table></div><p class="note">{note}</p></div>'
    )

  def road_item(a: str, b: str) -> str:  # 道 1 本: 地形の割合の円グラフと、名前（行動回数）と、地形ごとの割合
    shares = terrain_shares(monsters, world["road_info"][(a, b)]["monsters"])
    legend = "".join(f"<li>{terrain_label(t)} {share_text(share)}</li>" for t, share in shares)
    return (
      f'<div class="road">{pie_svg(shares)}<div><div class="name">{escape(places[a]["name"])}〜'
      f"{escape(places[b]['name'])}（{world['roads'][(a, b)]}）</div><ul>{legend}</ul></div></div>"
    )

  def road_card(title: str, routes: list[tuple[str, str]]) -> str:
    if not routes:
      return ""
    items = "".join(road_item(a, b) for a, b in routes if world["road_info"][(a, b)]["monsters"])
    if not items:
      return ""
    # 本数が多く、物の怪の表が遠くなるので、折り畳んで最初は閉じておく（#887）
    return f'<details class="card road-card"><summary>{title}の地形の割合</summary><div class="roads">{items}</div></details>'

  def area_panel(aid: str, members: list[str]) -> str:
    routes = [
      (a, b)
      for (a, b), info in world["road_info"].items()
      if place_order[a] < place_order[b] and {a, b} & set(members) and not info.get("sea")  # 航路は海域のタブ（#356）
    ]
    mids = [mid for mid, m in monsters.items() if "sea" not in m and m.get("area") == aid]
    town_order = {t: i for i, t in enumerate(world["towns"])}
    foes = sorted(
      (f for f in [*world["elites"].values(), *world["bosses"].values()] if f.get("area") == aid),
      key=lambda f: (f["kind"] == "boss", town_order.get(f["town"], 99), f["id"]),
    )
    note = (
      ""
      if set(members) & set(world["towns"])
      else '<div class="card"><p class="note">まだ開放されていません。下の物の怪は、この地方を開放すると道に出ます。</p></div>'
      if mids or foes
      else '<div class="card"><p class="note">まだ開放されていません。物の怪は、この地方を開くときに決めます。</p></div>'  # 蝦夷・琉球（#696）
    )
    return note + road_card("街道", routes) + (monster_table(mids, foes) if mids or foes else "")

  def sea_panel(sid: str) -> str:
    routes = [
      (a, b)
      for (a, b), info in world["road_info"].items()
      if info.get("sea") == sid and place_order[a] < place_order[b]
    ]
    mids = [mid for mid, m in monsters.items() if m.get("sea") == sid]
    foes = [f for f in world["elites"].values() if f.get("area") == sid]  # 島の町（大島）の大物（#693）
    note = (
      ""
      if routes
      else '<div class="card"><p class="note">まだ開放されていません。下の物の怪は、航路を開放すると出ます。</p></div>'
    )
    return note + road_card("航路", routes) + (monster_table(mids, foes) if mids or foes else "")

  # 陸の地方だけ（海域は、下で航路と海の物の怪のタブにする。島の町の海域が 2 つ出ないように。#669）
  groups = [g for g in area_groups(world, towns) if g[0] in world["areas"]]
  panels = [tab_panel(aid, name_html(a["name"], a.get("en")), area_panel(aid, members)) for aid, a, members in groups]
  panels += [
    tab_panel(sid, name_html(s["name"], s.get("en")), sea_panel(sid)) for sid, s in world.get("seas", {}).items()
  ]
  chips = [(t, terrain_label(t)) for t in W.TERRAINS if t in shown]  # 表に出した地形だけ
  chips += [(k, f'<span class="habitat">{v}</span>') for k, v in FOE_KINDS.items() if k in shown]  # 大物・主
  body = [
    "<h2>物の怪の情報</h2>",
    '<p class="note">道で戦いになると、道の両端の町がある地方の物の怪のうち、道の地形（下の「街道の地形の割合」）に住む物の怪が出る'
    "（航路では、その海域の物の怪）。型と戦い方は"
    '<a href="guide.html">手引き</a>、型どうしの相性は<a href="training.html">調練</a>。</p>',
    chip_filter("生息地", chips, "条件に合う物の怪はいません。"),
    tab_bar(
      [(aid, a["name"]) for aid, a, _ in groups] + [(sid, s["name"]) for sid, s in world.get("seas", {}).items()]
    ),
    *panels,
  ]
  return page("物の怪", "".join(body), "monsters.html", script=FILTER_JS + TABS_JS)


# ---- 手引き -------------------------------------------------------------------------------
STAT_TEXTS = {  # 能力の説明（戦いの計算は scripts/battle.py と docs/BATTLE.md）
  "spi": "疲れにくくなる。時間がたつと、体力と気力のほかの能力が落ちていくが、気力が高いほど落ち方がゆるい。長い戦いに強い",
  "guard": "攻撃を受け止める（ガード。受けるダメージが {gd_through:.0%} に減る）。受け止めなくても、一撃が軽くなる（{mel_guard_pct:.2f}%×防御）",
  "might": "一撃の重さ（{dmg0:g}＋{dmg:g}×攻め。攻めは武力 {might_pct:.0%}・武芸 {art_pct:.0%}）。相手の攻撃をかわしたときの反撃にも効く",
  "art": "攻撃の間隔が短くなる。相手にかわされにくくなる。一撃の重さにも少し効く",
  "vit": "最大生命（{hp0:g}＋{hp:g}×体力）。体力は疲れても落ちない",
  "mob": "攻撃の間隔が短くなり、近間に入ったとき先に動きやすい。少しかわしやすくなり、かわされたときの反撃が軽くなる",
  "wit": "会心の一撃（{crit_pct:.2f}%×軍略で {crit_mul:g} 倍）。相手のガードを読んで、受け止められるはずの攻撃を {read_mul:g} 倍の読み打ちにする",
  "sight": "攻撃をかわし、反撃する（自分の一撃の {counter:.0%}）",
}


STEP_NAMES = {"go": "行き", "fight": "戦い"}


def steps_text(steps: list) -> str:
  """大物・主の依頼の段取り（例: 行き 1・戦い 1 行動）。行動が "trail" の段取りがあれば
  「行きは霊場への山道の道のりぶん・戦い 1 行動」の形（#686）。"""
  if all(n != "trail" for _, n in steps):
    return "・".join(f"{STEP_NAMES[k]} {n}" for k, n in steps) + " 行動"
  return "・".join(
    f"{STEP_NAMES[k]}は霊場への山道の道のりぶん" if n == "trail" else f"{STEP_NAMES[k]} {n} 行動" for k, n in steps
  )


def trail_text(world: dict) -> str:
  """主ごとの霊場への山道の道のり（例:（富士山 4・秋葉山 4））。主の段取りが山道の道のりで決まるとき（#686）。"""
  places = world["places"]
  parts = [
    f"{places[f['dungeon']]['name']} {n}"
    for f in world["bosses"].values()
    if (n := game.trail_actions(world, f["town"], f["dungeon"])) is not None
  ]
  if not parts or all(n != "trail" for _, n in game.party_cfg(world, "boss")["steps"]):
    return ""
  return f"（{'・'.join(parts)}）"


def guide_table(
  head: tuple[str, ...],
  rows: list[tuple[str, ...]],
  num: int = 0,
  long: int = 0,
  both: bool = False,
  attrs: list[str] | None = None,
) -> str:
  """手引きの表。rows は HTML（エスケープ済み）。num なら、最後の num 列を数の列（右寄せ）にする（#712）。
  long なら、狭い画面でその列（いまは 4 だけ）に 1 行を使う（#919）。both は 2 つを左右に比べる 3 列の表（狭い画面では上下に並べる。#921）。
  attrs は行ごとの tr の属性（絞り込みに使う。#925）。"""
  start = len(head) - num
  # 狭い画面では行を縦に積むので、列の見出しを CSS に渡して、中身の前に出す。2 列の表は 1 列目が見出しになるので要らない
  labels = "".join(f"--h{i}:'{h}';" for i, h in enumerate(head[1:], 2)) if len(head) > 2 else ""
  style = f' style="{labels}"' if labels else ""

  def cell(tag: str, i: int, c: str) -> str:
    return f'<{tag} class="num">{c}</{tag}>' if i >= start else f"<{tag}>{c}</{tag}>"

  return (
    f'<div class="scroll"><table class="guide stack{f" long{long}" if long else ""}{" both" if both else ""}"{style}><tr>'
    + "".join(cell("th", i, h) for i, h in enumerate(head))
    + "</tr>"
    + "".join(
      f"<tr{f' {a}' if a else ''}>" + "".join(cell("td", i, c) for i, c in enumerate(r)) + "</tr>"
      for r, a in zip(rows, attrs or [""] * len(rows), strict=True)
    )
    + "</table></div>"
  )


def html_list(*items: str, tag: str = "ul") -> str:
  """箇条書き（items は HTML）。tag を "ol" にすると番号付き。"""
  return f"<{tag}>" + "".join(f"<li>{x}</li>" for x in items) + f"</{tag}>"


def more(inner: str, label: str = "細かい決まり") -> str:
  """畳んで見せる「細かい決まり」など（手引き・スキル・調練。#921）。大事なことは畳む前に書く。"""
  return f'<details class="more"><summary>{label}</summary>{inner}</details>'


def guide_stats(world: dict) -> str:
  """手引きの「能力」。"""
  cfg = world["season"]
  coef = cfg["combat"]["coef"]
  values = coef | {
    "crit_pct": coef["crit"] * 100,
    "mel_guard_pct": coef["mel_guard"] * 100,
    "might_pct": 1 - coef["art_share"],
    "art_pct": coef["art_share"],
  }
  return (
    f"<p>もののふの能力は 8 つ。旅立つときに、合計 {cfg['hero']['total']} をランダムに配る（もののふごとに決まり、変わらない）。</p>"
    + guide_table(
      ("能力", "効き目"), [(escape(B.STAT_NAMES[k]), escape(STAT_TEXTS[k].format(**values))) for k in B.STATS]
    )
  )


def guide_types(world: dict) -> str:
  """手引きの「型」。"""
  cfg = world["season"]
  types = cfg["types"]
  rule = cfg["type_rule"]

  def key_text(tid: str) -> str:  # 型の条件の列（要の能力）
    return "・".join(B.STAT_NAMES[k] for k in W.key_stats(cfg, tid))

  type_rows = [
    (
      escape(t["name"]),
      escape(t["monster_name"]),
      escape(key_text(tid)),
      escape(t.get("text", "")),
      *(str(t["stats"][k]) for k in B.STATS),  # 配分は能力ごとの列（#712）
      str(sum(t["stats"][k] for k in B.STATS)),
    )
    for tid, t in types.items()
  ]
  return (
    f"<p>能力の配分の {len(types)} つの例。<b>物の怪・大物・主は、どれかの型を持つ</b>。"
    "もののふに型はなく、型の強さを調べるときの見本として、型ごとに名前を付けている。"
    '型どうしの相性は<a href="training.html">調練</a>のページ。</p>'
    + guide_table(
      ("型", "物の怪の型", "要の能力", "戦い方", *(B.STAT_NAMES[k] for k in B.STATS), "合計"),
      type_rows,
      num=len(B.STATS) + 1,
      long=4,
    )
    + more(
      html_list(
        f"能力の合計は、もののふ {cfg['hero']['total']}（1 つの能力は {cfg['hero']['stat_max']} まで。スキルの分は別）・{totals_text(world)}。"
        "合計が同じでも、配分によって手強い型・倒しやすい型が出る",
        f"物の怪の能力は、その型の要の能力 2 つが、どちらも上位 {rule['top']} つに入るように、ランダムに配る（同じ型でも、物の怪ごとに違う）",
        '大物・主の能力は、1 体ずつ決めてある（<a href="monsters.html">物の怪</a>のページ）',
      )
    )
  )


ODDS_ABOVE_MIN = 20  # 吹き出しを帯の真上に出す、いちばん小さい割合（%）。これより狭い段は、下に並べて線でつなぐ
ODDS_STEP = 8  # 下に並べる吹き出しの間隔（帯の幅に対する %。広い画面。狭い画面では、帯の幅いっぱいに並べる）


def skill_odds(world: dict) -> str:
  """特性の値の出る確率: 割合の帯（段ごとに色を分け、幅が確率）に、値の幅と確率の吹き出しを付けて見せる（#748・#757）。"""
  rows = world["season"]["skills"]["values"]
  total = sum(w for *_, w in rows)
  above, below, bars, names, left = [], [], [], [], 0.0
  for i, (low, high, w) in enumerate(rows, 1):
    share = w / total * 100
    name, p = f"+{low}〜+{high}" if low < high else f"+{low}", f"{round(share, 2):g}%"
    (above if share >= ODDS_ABOVE_MIN else below).append((i, name, p, left + share / 2))
    bars.append(f'<i class="c{i}" style="flex-grow:{round(share, 2):g}"></i>')
    names.append(f"{name} が {p}")
    left += share

  def tips(cls: str, items: list) -> str:
    return (
      f'<div class="tips {cls}">'
      + "".join(
        f'<div class="tip t{i}" style="left:{x:g}%"><span>{name}</span><b>{p}</b></div>' for i, name, p, x in items
      )
      + "</div>"
    )

  def fan(cls: str, xs: list[float]) -> str:  # 狭い段: 帯から線を引いて、下に並べた吹き出しにつなぐ
    lines = "".join(
      f'<line class="t{i}" x1="{at:g}%" y1="0" x2="{x:g}%" y2="100%"/>'
      for (i, *_, at), x in zip(below, xs, strict=True)
    )
    put = [(i, name, p, x) for (i, name, p, _), x in zip(below, xs, strict=True)]
    return f'<div class="{cls}"><svg>{lines}</svg>{tips("down", put)}</div>'

  n = len(below)
  even = [(k + 0.5) / n * 100 for k in range(n)]
  right = [100 - ODDS_STEP * (n - k - 0.5) for k in range(n)] if n * ODDS_STEP <= 100 else even
  return (
    f'<div class="odds" role="img" aria-label="特性の値の出る確率: {"、".join(names)}">'
    + (tips("up", above) if above else "")
    + f'<div class="bar">{"".join(bars)}</div>'
    + (fan("fan-l", right) + fan("fan-s", even) if below else "")
    + "</div>"
  )


def skills_traits(world: dict) -> str:
  """スキルのページの「特性」。"""
  cfg = world["season"]
  sk = cfg["skills"]
  return (
    "<p>能力を底上げする。町の道場で学ぶ。</p>"
    + guide_table(
      ("項目", "決まり"),
      [
        ("値段", f"{sk['price']:,}文"),
        ("持てる数", f"{sk['size']} つ（同じ能力が重なってもよい）"),
        (
          "上がる能力",
          f"町のある地方ごとに決まった能力か、自分の得意な能力（もとの能力の高いほうから {cfg['dojo']['top']} つ）。得意な能力のほうが出やすい",
        ),
        ("上がる量", "運しだい（下の図。同じ吹き出しの中の値は、どれも同じ確率）"),
        (
          "埋まっていたら",
          "強くなるときだけ、どれか 1 つと付け替える。同じ能力でより大きく上がるものなら、強さの差が出なくても替える",
        ),
      ],
    )
    + skill_odds(world)
    + more(
      html_list(
        f"学ぶのは、張り出しの回（{game.auction_period(world)} 行動）ごとに 1 回まで。旅籠 1 泊分のお金が残るときだけ。行動回数は使わない",
        f"地方の能力と得意な能力は、1 : {cfg['dojo']['top_weight']} の割合で出る。地方の能力が得意な能力でもあれば、その能力が出やすい",
        f'強くなるかは、<a href="training.html">調練</a>の {len(cfg["types"])} つの型と {game.SWAP_TRIALS} 回ずつ戦わせて、勝つ割合で決める。'
        "今の特性 1 つずつと入れ替えた自分を比べ、いちばん高くなる 1 つと替える（同じなら、上がる量の少ない特性と）",
        "比べるときは、まだ覚えていない目標の戦法も、枠が空いていれば持っているつもりで戦わせる",
        "どれとも替えなければ、学んだ特性は付けずに捨てる",
      )
    )
  )


# 戦法/禁呪の一覧の絞り込み（#925）。同じ段（data-g）のボタンはどれかに合えばよく、段どうしは両方に合う行だけを残す
TACTIC_FILTER_JS = """
(()=>{const box=document.querySelector('.sk-filter');if(!box)return;
const chips=[...box.querySelectorAll('.chip')],rows=[...document.querySelectorAll('.sk-list tr[data-kind]')];
const count=box.querySelector('b'),clear=box.querySelector('.link');
const apply=()=>{const on={kind:[],type:[]};
chips.forEach(c=>{if(c.getAttribute('aria-pressed')==='true')on[c.dataset.g].push(c.dataset.v);});
const any=on.kind.length+on.type.length>0;let n=0;
rows.forEach(r=>{const ok=Object.keys(on).every(g=>!on[g].length||on[g].includes(r.dataset[g]));r.hidden=!ok;if(ok)n++;});
clear.hidden=!any;count.textContent=any?`${n} 件（全 ${rows.length} 件のうち）`:`全 ${n} 件`;};
chips.forEach(c=>c.addEventListener('click',()=>{
c.setAttribute('aria-pressed',c.getAttribute('aria-pressed')==='true'?'false':'true');apply();}));
clear.addEventListener('click',()=>{chips.forEach(c=>c.setAttribute('aria-pressed','false'));apply();});apply();})();
"""


def tactic_filter(groups: list[tuple[str, str, list[tuple[str, str]]]], total: int) -> str:
  """戦法/禁呪の一覧の絞り込みのボタン（TACTIC_FILTER_JS で動かす）。groups は（段の見出し, 行の属性の名, [(値, 名前)]）。"""
  return (
    '<div class="sk-filter">'
    + "".join(
      f'<div class="f-row" role="group" aria-label="{label}"><span class="f-label">{label}</span>'
      + "".join(
        f'<button type="button" class="chip" data-g="{g}" data-v="{escape(v)}" aria-pressed="false">{escape(name)}</button>'
        for v, name in chips
      )
      + "</div>"
      for label, g, chips in groups
    )
    + f'<div class="note"><b role="status">全 {total} 件</b> '
    '<button type="button" class="link" hidden>選択を解除</button></div></div>'
  )


def skills_tactics(world: dict) -> str:
  """スキルのページの「戦法/禁呪」。"""
  cfg = world["season"]
  tac = cfg["tactics"]
  listed = [(tid, t, foe) for tid, t in tac["list"].items() if (foe := game.tactic_foe(world, tid))]
  used = {foe["type"] for _, _, foe in listed}
  return (
    f"<p>能力は上げず、戦い方を変える。大物が 1 つずつ持つ技が<b>戦法</b>、主が 1 つずつ持つ技が<b>{game.FORBIDDEN}</b>で、{game.FORBIDDEN}のほうが強い。</p>"
    + guide_table(
      ("項目", "戦法", game.FORBIDDEN),
      [
        ("覚える場所", f"その大物のいる町の{game.SHINANJO}", f"その主の依頼を貼る町の{game.GOMADO}"),
        ("条件", *(f"同じ型の物の怪を {tac['kills'][k]} 体倒す" for k in ("elite", "boss"))),
        ("持てる数", *(f"{tac['size'][k]} つ" for k in ("elite", "boss"))),
      ],
      both=True,
    )
    + "<p>その大物・主を討っていなくても覚えられる。お金は使わない。埋まっていたら、強くなるときだけ入れ替える。</p>"
    + more(
      html_list(
        "倒した数は、どの地方・海域の物の怪でも数える。大物・主は数えない",
        f"覚えるのは、高札の張り出しの回（{game.auction_period(world)} 行動）ごとに 1 つまで",
        f"<b>目標の戦法</b>は、もののふごとに {tac['size']['elite']} つ。もとの能力だけで調練の型と戦わせ、勝つ割合がいちばん高くなる大物の戦法を 1 つずつ選んで決める（変わらない）",
        "2 つ覚えられるときは、目標の戦法を先に覚える。目標でないものも、枠が空いているか、入れ替えて強くなるなら覚える",
        "入れ替えるかは、特性と同じように、調練の型に勝つ割合で決める",
        f"大物・主をはじめて討つと、その型の要の能力 2 つが上がる（大物 +{tac['first_kill']['elite']}・主 +{tac['first_kill']['boss']}）。"
        "同じ相手は何度討っても 1 回だけ。二つ名は変わらない",
      )
    )
    + "<p><b>効き</b>は、持ち主の能力で決まる（どの能力かは、表の「効き」のとおり）。</p>"
    + tactic_filter(
      [
        ("種類", "kind", [("elite", "戦法"), ("boss", game.FORBIDDEN)]),
        ("型", "type", [(ft, x["monster_name"]) for ft, x in cfg["types"].items() if ft in used]),
      ],
      len(listed),
    )
    + '<div class="sk-list">'
    + guide_table(
      ("戦法/禁呪", "町", "大物・主", "型", "要る数", "効き"),
      [
        (
          tactic_badge(world, tid),
          f'<span class="nowrap">{escape(world["places"][foe["town"]]["name"])}</span>',
          f'<span class="nowrap">{escape(foe["name"])}</span>',
          f'<span class="nowrap">{escape(cfg["types"][foe["type"]]["monster_name"])}</span>',
          f"{game.tactic_need(world, tid)} 体",
          escape(t["text"]),
        )
        for tid, t, foe in listed
      ],
      attrs=[f'data-kind="{game.tactic_kind(world, tid)}" data-type="{escape(foe["type"])}"' for tid, _, foe in listed],
    )
    + "</div>"
  )


def skills_blessings(world: dict) -> str:
  """スキルのページの「加護」。"""
  cfg = world["season"]
  bl = cfg["blessings"]
  # 開いている地方（町のある海域も）と、開いている航路のある海域
  opened = {world["places"][t]["area"] for t in world["towns"]} | {r["sea"] for r in world["road_info"].values()}
  bare = [
    (r["name"], rid in opened) for rid, r in [*world["areas"].items(), *world["seas"].items()] if rid not in bl["list"]
  ]  # 加護のない地方・海域
  return (
    f"<p>戦いの間、{B.BOON_PERIOD:g} 秒ごとに 1 度効く。能力は上げない。地方・海域ごとに 1 つある。</p>"
    + guide_table(
      ("項目", "決まり"),
      [
        ("受ける場所", "その加護の祠のある町（祠は地方・海域ごとに 1 つ）"),
        ("条件", f"その地方・海域の物の怪を {bl['kills']} 体倒す"),
        ("持てる数", f"{bl['size']} つ"),
        (
          "効き",
          f"その地方・海域の道場の能力が、{B.BOON_BASE:g} を超えるぶんだけ強くなる（{B.BOON_BASE:g} 以下なら効かない）",
        ),
        ("埋まっていたら", "強くなるときだけ入れ替える"),
      ],
    )
    + more(
      html_list(
        f"お金は使わない。受けるのは、高札の張り出しの回（{game.auction_period(world)} 行動）ごとに 1 つまで",
        f"戦いの初めから数えて {B.BOON_PERIOD:g} 秒ごとに発動する（回数の上限はない）。「次の一撃」「次に受ける一撃」の効きは、発動のあとの 1 回だけで、重ねて貯めない",
        "入れ替えるかは、特性と同じように、調練の型に勝つ割合で決める。受けなかった加護と、入れ替えて外した加護は、特性・戦法/禁呪・加護が変わるまで試さない",
      )
    )
    + guide_table(
      ("加護", "地方・海域", "道場の能力", "効き", "祠のある町"),
      [
        (
          blessing_badge(world, {}, b),
          f'<span class="nowrap">{escape(game.region_name(world, b))}</span>',
          escape(B.STAT_NAMES[cfg["dojo"]["stats"][b]]),
          escape(x["text"]),
          escape(world["places"][town]["name"] if (town := game.blessing_shrine(world, b)) else "—"),
        )
        for b, x in bl["list"].items()
      ],
      long=4,
    )
    + "".join(
      f'<p class="note">{escape("・".join(names))}{text}</p>'
      for text, names in (
        ("の加護は、その地方・海域を開くときに決める。", [n for n, is_open in bare if not is_open]),
        ("には、加護がない。", [n for n, is_open in bare if is_open]),
      )
      if names
    )
  )


def guide_rules(world: dict) -> str:
  """手引きの「戦いの決まり」。"""
  coef = world["season"]["combat"]["coef"]
  rules = [
    (
      "一騎打ち",
      f"物の怪とは 1 対 1 で戦う。{coef['dt']:g} 秒ごとに両者が同時に動く。"
      f"{coef['time_limit']:g} 秒たっても決着がつかなければ、物の怪は逃げる（倒した数に入らない）",
    ),
    (
      "間合い",
      f"始まって {coef['approach']:g} 秒で近間に入り、斬り合う（矢を射る者はいない）。機動が高いほど、先に斬りやすい",
    ),
    (
      "疲れ",
      f"始まって {coef['fade_start']:g} 秒たつと、体力と気力のほかの能力が少しずつ落ちていく（{coef['fade_min']:.0%} まで）。"
      "気力が高いほど落ち方がゆるい",
    ),
    (
      "大物・主",
      "1 人で挑む（相手の生命は、挑むたびに満タン）。"
      + (f"大物・主の生命は、能力から決まる生命の {coef['foe_hp']:g} 倍。" if coef["foe_hp"] != 1 else "")
      + (f"疲れ方は {coef['party_fade']:g} 倍。" if coef["party_fade"] != 1 else "")
      + f"{coef['party_time_limit']:g} 秒で倒せなければ逃げられる",
    ),
    (
      "近間の攻撃",
      "相手が かわす（反撃）→ ガード → 読み打ち → 命中 の順に決まる。命中したら、軍略で会心の一撃になることがある",
    ),
    ("生命", "戦いのあとも減ったまま。旅籠か野宿で休むか、丸薬を使うと戻る（戦いの中では丸薬を使わない）"),
    (
      "番付の一騎打ち",
      "1 日に 1 回、全員が総当たりで戦って番付を決める。生命が満タンから戦う（冒険の生命には響かない）。時間切れなら、残り生命の割合が多いほうの勝ち",
    ),
  ]
  return guide_table(("決まり", "説明"), rules)


def urgent_text(world: dict) -> str:
  """緊急依頼で討つ数（例: 1〜2）。"""
  low, high = world["season"]["urgent"]["count"]
  return f"{low}〜{high}" if low < high else f"{low}"


def guide_intro(world: dict) -> str:
  """手引きの「はじめに」: どんなゲームか（#921）。"""
  return html_list(
    f"{len(store.load_roster(world))} 人のもののふが、自分で考えて諸国を旅するゲーム。<b>操作はなく、見て楽しむ</b>",
    "町で依頼を受け、物の怪を倒し、お金とスキルを得て強くなる",
    "町を脅かす<b>大物</b>や、地方の<b>主</b>に 1 人で挑む",
    f"毎日の総当たりで番付を決め、{world['season']['season_days']} 日（1 シーズン）の勝ち数で順位を競う",
  )


def guide_day(world: dict) -> str:
  """手引きの「1 日の流れ」。"""
  n = world["season"]["actions_per_day"]
  posts = "・".join(koku(p * game.auction_period(world)) for p in range(1, game.postings_per_day(world)))
  return guide_table(
    ("いつ", "すること"),
    [
      (f"{koku(1)}の刻から{koku(n)}の刻まで、刻ごと", f"もののふが 1 回ずつ行動する（1 日 {n} 回）"),
      (f"1 日の始まりと、{posts}の刻の行動のあと", "町の高札の依頼を貼り替える（張り出し）"),
      ("1 日に 1 回", "全員が総当たりで戦い、番付を決める"),
    ],
  )


def guide_policy(world: dict) -> str:
  """手引きの「行動の決め方」: 1 回の行動の順番と、依頼の選び方（#749・#921）。"""
  cfg = world["season"]
  prep = cfg["prep"]
  rows = [
    (
      "依頼の決め方",
      "行動のたびに、その前に、町にいて依頼を持たない全員が、高札から 1 つずつ希望を出す（糶）。重なった依頼は、くじで決める。外れたら、残りの依頼から選び直す。"
      "町に戻ったら、次の行動から受けられる。その行動で休むもののふは、糶に出ない",
    ),
    (
      "休む",
      f"依頼を持っていないときと、配達・護衛の途中の町で、生命が最大生命の {prep['inn_below']:.0%} を下回っていたら休む。"
      "討伐と、大物・主に向かう途中では休まない",
    ),
    (
      "無理をしない",
      f"生命が最大生命の {prep['hunt_below']:.0%} を下回っていれば、{prep['hunt_count']} 体より多い討伐と、護衛は避ける（ほかに依頼がなければ受ける）",
    ),
    ("覚えたい戦法", "先に目標の戦法。みな覚えたら、枠の空いている戦法/禁呪。倒した数の多い型から集める"),
    (
      "長くいた町",
      f"町に着いてから、高札が {cfg['stay_periods']} 回張り出されたら、依頼を受けず、となりの町へ旅に出る"
      "（その張り出しの回に依頼から帰ってきたばかりなら、旅に出るのは次の回）",
    ),
    (
      "旅の行き先",
      "すぐ覚えられる戦法/禁呪・加護があれば、その町に近づくとなりの町。"
      "受けられる依頼がなくて出る旅では、となりの町のうち、依頼の余り（受付中の依頼の数から、いる人・向かっている人の数を引いたもの）がいちばん多い町。"
      "余りが同じときと、長くいた町を出る旅では、まだ覚えていない目標の戦法の町、"
      "みな覚えていれば、枠の空いている戦法/禁呪の町に近づく。それもなければ、となりの町のどれか",
    ),
    ("散策", "町で依頼を受けず、旅にも出ないときは、町の周りを散策する（出来事の割合は、旅と同じ）"),
    (
      "町に着いたら",
      "依頼の報告 → 丸薬を買う → 道場で特性を学ぶ → 指南所で戦法を覚える・護摩堂で禁呪を授かる → 祠で加護を受ける、の順にする（どれも行動回数は使わない）",
    ),
  ]
  return (
    "<p>行動のたびに、上から順に見て、最初に当てはまることをする。</p>"
    + html_list(
      "<b>道の途中</b>なら、次の町へ進む（生命が減っても引き返さない）",
      f"<b>生命が {prep['inn_below']:.0%} を下回っていたら</b>、町で休む",
      "依頼を持っていなくて、<b>すぐ覚えられる戦法/禁呪・加護がほかの町にあれば</b>、そこへ向かう",
      "<b>依頼を受けて進める</b>。終わったら町へ戻る",
      "<b>受けられる依頼がなければ</b>、となりの町へ旅に出る",
      tag="ol",
    )
    + "<p>依頼は、次の順で選ぶ。</p>"
    + html_list(
      "<b>大物・主</b>の依頼（勝てる見込みに関係なく挑む）",
      "<b>覚えたい戦法/禁呪</b>に、倒した数が足りない型の討伐",
      "<b>お金</b>が、1 行動あたりでいちばん多くもらえる依頼",
      tag="ol",
    )
    + more(guide_table(("場面", "どうなるか"), rows))
  )


def guide_grow(world: dict) -> str:
  """手引きの「強くなり方」: スキルの種類ごとのあらまし（くわしい説明と一覧はスキルのページ。#823・#921）。"""
  cfg = world["season"]
  sk, tac, bl = cfg["skills"], cfg["tactics"], cfg["blessings"]
  return (
    "<p>もとの能力は旅立つときに決まり、変わらない。強くなるのは、<b>スキル</b>を身につけたときと、大物・主をはじめて討ったときだけ。"
    'スキルのくわしい決まりと一覧は<a href="skills.html">スキル</a>のページ。</p>'
    + guide_table(
      ("スキル", "中身", "場所", "条件", "持てる数"),
      [
        ("特性", "能力が上がる", "町の道場", f"{sk['price']:,}文", f"{sk['size']}"),
        (
          "戦法",
          "戦い方が変わる",
          f"大物のいる町の{game.SHINANJO}",
          f"同じ型の物の怪を {tac['kills']['elite']} 体倒す",
          f"{tac['size']['elite']}",
        ),
        (
          game.FORBIDDEN,
          "戦い方が変わる（戦法より強い）",
          f"主の依頼を貼る町の{game.GOMADO}",
          f"同じ型の物の怪を {tac['kills']['boss']} 体倒す",
          f"{tac['size']['boss']}",
        ),
        (
          "加護",
          f"戦いの間、{B.BOON_PERIOD:g} 秒ごとに効く",
          "町の祠",
          f"その地方・海域の物の怪を {bl['kills']} 体倒す",
          f"{bl['size']}",
        ),
      ],
      num=1,
    )
    + f"<p>大物・主を<b>はじめて討つ</b>と、その型の要の能力 2 つが上がる（大物 +{tac['first_kill']['elite']}・主 +{tac['first_kill']['boss']}）。</p>"
  )


def guide_quests(world: dict) -> str:
  """手引きの「依頼」。"""
  cfg = world["season"]
  dangers = "・".join(f"{d['power']:g} 倍" for d in (world.get("deliveries") or {}).get("dangers", []))
  qr = world["quest_reward"]
  return guide_table(
    ("依頼", "すること", "報酬（文）"),
    [
      (
        "討伐",
        "狩り場へ行き、目当ての物の怪を決まった数だけ倒す",
        f"{qr['action'] * game.HUNT_PAY:g} ＋ {qr['kill']:g} × 倒す数",
      ),
      (
        "配達",
        "ほかの町へ荷を運ぶ。危ない荷ほど、道の物の怪が強い",
        f"{qr['action']:g} × 行動回数（距離）× 危なさの倍率",
      ),
      ("護衛", "人をほかの町まで送る。物の怪に出会いやすい", f"{qr['escort']:g} × 行動回数（距離）"),
      (
        "緊急依頼",
        f"旅や散策の途中で急に頼まれる討伐（{urgent_text(world)} 体）。その行動で終わる",
        f"同じ数の討伐の {cfg['urgent']['reward_rate']:.0%}",
      ),
    ],
  ) + more(
    html_list(
      f"討伐は、町から狩り場への移動 {game.HUNT_TRIP} ＋ 討伐 1 行動。目当ての数を倒したら報酬を受け取り、すぐに町へ戻る。逃げられ続けると、あきらめて失敗になる",
      f"危ない荷を運んでいる間は、道の物の怪の能力が上がる（{escape(dangers)}）",
      "護衛の道のりは配達と同じで、隣町より先のこともある",
      f"緊急依頼は、生命が最大生命の {cfg['prep']['hunt_below']:.0%} を下回っていれば見送る。達成・失敗は、討伐と同じく数える",
      "失敗すると、報酬はもらえない。高札の依頼は次の行動の糶の前に、受付中に戻る（大物・主は戻らず、次の張り出しではがす）",
    )
  )


def guide_foes(world: dict) -> str:
  """手引きの「大物と主」: 違いを左右に並べる（#921）。"""
  cfg = world["season"]
  kinds = ("elite", "boss")
  pc = {k: game.party_cfg(world, k) for k in kinds}
  first = cfg["tactics"]["first_kill"]
  return (
    "<p>どちらも 1 人で挑む。挑めるのは 1 つの依頼に 1 回だけで、勝っても負けても、次の張り出しではがす。</p>"
    + guide_table(
      ("項目", "大物", "主"),
      [
        (
          "いつ貼られるか",
          f"張り出しのたびに {pc['elite']['post_chance']:.0%} の割合",
          f"その地方の大物が {pc['boss']['wake_after']} 体討たれ、主が目覚めたとき",
        ),
        ("受付", f"張り出し {cfg['quest_open_days']} 回まで", f"張り出し {pc['boss']['open_days']} 回まで"),
        ("かかる行動", *(steps_text(pc[k]["steps"]) for k in kinds)),
        ("能力の合計", *(f"{cfg['combat']['standards'][k]['total']:g}" for k in kinds)),
        ("使う技", "自分の戦法", f"自分の{game.FORBIDDEN}"),
        ("報酬", *(f"{pc[k]['reward']['gold']}文" for k in kinds)),
        ("はじめて討つと", *(f"要の能力 2 つが +{first[k]}" for k in kinds)),
      ],
      both=True,
    )
    + more(
      html_list(
        "町にいて依頼を持たないもののふは、みな糶の最初のくじで望む。何人もいれば、くじで 1 人に決め、外れた人はほかの依頼を選び直す",
        f"同じ町に大物と主が両方貼られていれば、試しに {game.BID_TRIALS} 回ずつ戦わせて（今の生命と能力で。生命は減らない）、勝つ割合の高いほうを望む",
        "行きの道でも、ほかの道と同じように物の怪に出会う。道で力尽きても、挑んだことになる",
        "戦いは、そのときの生命で挑む（相手の生命は満タン）。終わったら、すぐに町へ戻る",
        "大物は、もう貼られていれば（受けられている間も含む）、重ねて貼らない",
        "主が何体もいる地方では、長く眠っているほうから目覚める",
        *([f"霊場への山道の行動回数{trails}"] if (trails := trail_text(world)) else []),
      )
    )
  )


def guide_travel(world: dict) -> str:
  """手引きの「旅」。"""
  cfg = world["season"]
  potion, prep = cfg["potion"], cfg["prep"]

  names = {"battle": "物の怪", "nothing": "なし", "urgent": "緊急依頼"}
  doing = {"hunt": "討伐・大物・主", "travel": "旅・散策", "deliver": "配達", "escort": "護衛"}

  def share(table_: dict, key: str) -> str:
    return f"{table_.get(key, 0) / sum(table_.values()):.0%}" if table_.get(key) else "—"

  rows = [
    ("お金", "単位は文。依頼の報酬で入り、道場・旅籠・丸薬に使う。物の怪を倒しても入らない"),
    (
      "丸薬",
      f"町で {potion['price']}文。{potion['keep']} つまで持つ。物の怪との戦いのあと、生命が最大生命の {prep['potion_below']:.0%} を下回っていたら 1 つ使い、"
      f"最大生命の {potion['heal_rate']:.0%} 戻る",
    ),
    (
      "旅籠",
      f"{cfg['inn']['price']}文で、1 行動で生命が全回復する。お金が足りなければ野宿で、最大生命の {cfg['rest_heal_rate']:.0%} 戻る",
    ),
    (
      "力尽きた",
      "最後に寄った町で、生命 1 で目を覚ます。お金・スキルは減らない。受けていた依頼は失敗になる。次の行動から、また動く（まず旅籠か野宿で休む）",
    ),
  ]
  return (
    guide_table(("もの・こと", "どうなるか"), rows)
    + "<p>道を 1 行動進むごとに、していること（受けている依頼）に合わせて、次の割合で出来事が起きる。</p>"
    + guide_table(
      ("道中", *names.values()),
      [(what, *(share(cfg["road_events"][k], e) for e in names)) for k, what in doing.items()],
    )
    + more(
      html_list(
        "「物の怪」は、その道に出る 1 体との戦い",
        f"丸薬は、町に着くと、どの町でも {potion['keep']} つになるまで買い足す（旅籠 1 泊分のお金は残す）",
        "丸薬を使っても、行動回数は減らない。戦いの中や、大物・主との戦いでは使わない",
      )
    )
  )


def guide_season(world: dict) -> str:
  """手引きの「シーズン」（#894）。"""
  days = world["season"]["season_days"]
  return (
    f"<p>{days} 日で 1 シーズン。順位は、総当たりの勝ち数で決まる（同じなら、最後の番付が上の人が上）。"
    f"{days} 日目の番付と行動が終わると、次の日の朝に、最初の町から次のシーズンが始まる。</p>"
    + guide_table(
      ("次のシーズンに", "もの"),
      [
        ("引き継ぐ", "お金・丸薬・特性・戦法/禁呪・加護"),
        ("はじめに戻る", "倒した数とそのほかの成績、はじめて討った大物・主の分の能力の伸び、居場所、生命（満タン）"),
      ],
    )
  )


GUIDE_CARDS = (  # 手引きの項目（出す順）と、中身を作る関数。前半は遊びのあらまし、後半は戦いの仕様（#921）
  ("はじめに", guide_intro),
  ("1 日の流れ", guide_day),
  ("行動の決め方", guide_policy),
  ("強くなり方", guide_grow),
  ("依頼", guide_quests),
  ("大物と主", guide_foes),
  ("旅", guide_travel),
  ("シーズン", guide_season),
  ("能力", guide_stats),
  ("型", guide_types),
  ("戦いの決まり", guide_rules),
)


def build_guide(world: dict) -> str:
  """手引き: 遊びのあらまし・依頼・旅・能力・型・戦いの決まりの説明（値は world/ から。細かい決まりは畳む）。"""
  cards = [(title, make(world)) for title, make in GUIDE_CARDS]
  nav = page_nav([(f"g{i}", h) for i, (h, _) in enumerate(cards)])
  body = (
    "<h2>手引き</h2>"
    + nav
    + "".join(f'<div class="card" id="g{i}"><h3>{escape(h)}</h3>{inner}</div>' for i, (h, inner) in enumerate(cards))
  )
  return page("手引き", body, "guide.html")


# ---- スキル ---------------------------------------------------------------------------------
SKILL_KINDS = {"elite": "戦法", "boss": "禁呪", "blessing": "加護"}
SKILL_VIEWS = {"base": "はじめの能力", "now": "今のもののふ"}
SKILL_FIGHTS = {"duel": "一騎打ち", "elite": "大物", "boss": "主"}
# スキルの強さの図。押したボタン（data-k・data-v・data-f）で描き直す。文字は esc を通して入れる
SKILL_JS = """
(()=>{const X=JSON.parse(document.getElementById('sp-data').textContent),$=id=>document.getElementById(id),
esc=t=>String(t).replace(/[&<>"]/g,c=>'&#'+c.charCodeAt(0)+';'),
num=v=>(v<0?'−':'+')+Math.abs(v).toFixed(1),mean=r=>r[on.f].mean,
on={v:Object.keys(X.views)[0],k:'elite',f:'duel'},tip=$('sp-tip');let pick='';
const hint=e=>{const t=e.target.closest&&e.target.closest('[data-tip]');tip.hidden=!t;if(!t)return;
tip.textContent=t.dataset.tip;tip.style.left=Math.max(4,Math.min(e.clientX+12,innerWidth-tip.offsetWidth-8))+'px';
tip.style.top=Math.min(e.clientY+14,innerHeight-tip.offsetHeight-4)+'px';};
addEventListener('pointermove',hint);addEventListener('pointerdown',hint);addEventListener('scroll',()=>{tip.hidden=true;});
const rows=()=>X.views[on.v].skills.filter(r=>r.kind===on.k);
function rank(){const R=rows().sort((a,b)=>mean(b)-mean(a)),V=X.views[on.v],
lo=Math.min(-5,5*Math.floor(Math.min(...R.map(r=>r[on.f].low))/5)),hi=Math.max(20,5*Math.ceil(Math.max(...R.map(r=>r[on.f].high))/5)),
step=hi-lo>30?10:5,at=v=>((v-lo)/(hi-lo)*100).toFixed(2)+'%',ticks=[];
for(let v=Math.ceil(lo/step)*step;v<=hi;v+=step)ticks.push(v);
$('sp-plain').textContent=V.plain[on.f].toFixed(1)+'%';
$('sp-rank').innerHTML=R.map(r=>{const g=r[on.f];return `<div class="sp-row" data-tip="${esc(r.name)}（${esc(r.by)}）\n平均 ${num(g.mean)}\n合う人 ${num(g.high)}・合わない人 ${num(g.low)}\n測った人 ${r.people} 人">`+
`<b>${esc(r.name)}</b><div>${ticks.map(v=>`<i${v?'':' class="zero"'} style="left:${at(v)}"></i>`).join('')}`+
`<s style="left:${at(g.low)};right:calc(100% - ${at(g.high)})"></s><u style="left:${at(g.mean)}"></u></div><span class="num">${num(g.mean)}</span></div>`;}).join('')+
`<div class="sp-axis"><b></b><div>${ticks.map(v=>`<span style="left:${at(v)}">${v>0?'+':v<0?'−':''}${Math.abs(v)}</span>`).join('')}</div></div>`;}
function picks(){const P=X.views[on.v].picks,box=$('sp-picks').closest('section');box.hidden=!P;if(!P)return;
const R=rows().sort((a,b)=>P[b.id]-P[a.id]),all=X.views[on.v].people.length,even=R.reduce((n,r)=>n+P[r.id],0)/R.length,at=v=>(v/all*100).toFixed(2)+'%';
$('sp-even').textContent=even.toFixed(0);
$('sp-picks').innerHTML=R.map(r=>`<div class="sp-row" data-tip="${esc(r.name)}（${esc(r.by)}）\n${all} 人のうち ${P[r.id]} 人"><b>${esc(r.name)}</b>`+
`<div><em style="width:${at(P[r.id])}"></em><i class="zero" style="left:${at(even)}"></i></div><span class="num">${P[r.id]} 人</span></div>`).join('');}
function types(){const R=rows().sort((a,b)=>b.duel.mean-a.duel.mean),T=X.types.filter(t=>R.every(r=>t.id in r.types)),
top=Math.max(12,...R.flatMap(r=>T.map(t=>r.types[t.id])));
$('sp-types').innerHTML='<tr><th></th>'+T.map(t=>`<th>${esc(t.name)}</th>`).join('')+'</tr>'+R.map(r=>`<tr><th scope="row">${esc(r.name)}</th>`+
T.map(t=>{const v=r.types[t.id];return `<td data-tip="${esc(r.name)} → ${esc(t.name)} ${num(v)}" style="background:color-mix(in srgb,var(--c1) ${(Math.max(0,v/top)*55).toFixed(0)}%,transparent)">${num(v)}</td>`;}).join('')+'</tr>').join('');}
function dots(){const r=rows().find(r=>r.id===pick),svg=$('sp-dots'),w=svg.clientWidth||600,P=X.views[on.v].people,
D=r.gains.map((g,i)=>[r.stats[i],g,P[i]]).filter(d=>d[1]!==null),mx=20*Math.ceil(Math.max(100,...D.map(d=>d[0]))/20),
hi=Math.max(20,...D.map(d=>d[1]))+2,lo=Math.min(-6,...D.map(d=>d[1]))-2,x=v=>44+v/mx*(w-60),y=v=>10+(hi-v)/(hi-lo)*250;
let h='';for(let v=Math.ceil(lo/10)*10;v<=hi;v+=10)h+=`<line x1="44" x2="${w-16}" y1="${y(v)}" y2="${y(v)}" stroke="var(${v?'--line':'--sub'})"/><text x="38" y="${y(v)+4}" text-anchor="end">${v>0?'+':v<0?'−':''}${Math.abs(v)}</text>`;
for(let v=0;v<=mx;v+=mx>160?40:20)h+=`<text x="${x(v)}" y="277" text-anchor="middle">${v}</text>`;
h+=`<text x="${w/2+14}" y="294" text-anchor="middle">${esc(r.by)}${r.by.includes('・')?'の平均':''}</text>`;
h+=D.map(d=>`<circle cx="${x(d[0])}" cy="${y(d[1])}" r="5" fill="var(--c1)" stroke="var(--card)" stroke-width="2"/>`).join('')+
D.map(d=>`<circle data-tip="${esc(d[2])}\n${esc(r.by)} ${Math.round(d[0])}\n${num(d[1])}" cx="${x(d[0])}" cy="${y(d[1])}" r="11" fill="transparent"/>`).join('');
svg.setAttribute('viewBox',`0 0 ${w} 300`);svg.innerHTML=h;}
function draw(){document.querySelectorAll('#skills [data-set]').forEach(b=>b.setAttribute('aria-pressed',String(on[b.dataset.set]===b.dataset.to)));
document.querySelectorAll('#skills [data-view]').forEach(e=>{e.hidden=e.dataset.view!==on.v;});
const R=rows();$('sp-body').hidden=!R.length;$('sp-none').hidden=!!R.length;if(!R.length)return;
if(!R.some(r=>r.id===pick))pick=R[0].id;
$('sp-pick').innerHTML=R.map(r=>`<option value="${esc(r.id)}"${r.id===pick?' selected':''}>${esc(r.name)}（${esc(r.by)}）</option>`).join('');
rank();picks();types();dots();}
document.querySelectorAll('#skills [data-set]').forEach(b=>b.addEventListener('click',()=>{on[b.dataset.set]=b.dataset.to;draw();}));
$('sp-pick').addEventListener('change',e=>{pick=e.target.value;dots();});
addEventListener('resize',()=>{if(rows().length)dots();});
$('sp-app').hidden=false;draw();})();
"""


def skill_section(world: dict, views: dict[str, dict], rules: str) -> tuple[str, str]:
  """スキルのページの「スキルの強さ」（HTML と script）。views は skill_power.load の戻り値（1 日 1 回のバッチが測ったもの）、
  rules は今の決まりの印（測ったときと違えば、そう書く）。"""
  known = skill_power.skills(world)
  shown = {v: x for v, x in views.items() if any(sid in known for sid in x["skills"])}
  head = '<h2 id="power">スキルの強さ</h2>'
  if not shown:
    return head + '<section class="card" id="skills"><p>まだ測っていません（1 日 1 回測ります）。</p></section>', ""
  data = {
    "types": [{"id": t, "name": x["name"]} for t, x in world["season"]["types"].items()],
    "views": {
      v: {
        "people": x["people"],
        "plain": x["plain"],
        # 今のもののふは、もう持っているスキルを測らないので、人数は数えられない
        "picks": skill_power.picks(world, x) if v == "base" else None,
        "skills": [
          {
            "id": sid,
            **known[sid],
            "by": "・".join(B.STAT_NAMES[k] for k in skill_power.skill_stats(world, sid)),
            **row,
          }
          for sid, row in x["skills"].items()
          if sid in known
        ],
      }
      for v, x in shown.items()
    },
  }

  def buttons(key: str, label: str, items: dict[str, str]) -> str:
    return (
      f'<div class="f-row"><span class="f-label">{label}</span>'
      + "".join(
        f'<button type="button" class="chip" data-set="{key}" data-to="{k}" aria-pressed="false">{name}</button>'
        for k, name in items.items()
      )
      + "</div>"
    )

  about = {
    "base": "名簿の {n} 人の、もとの能力だけ（特性・はじめて討った分・戦法・加護は入れない）。日によって変わらない基準。",
    "now": "今のもののふ {n} 人（特性・はじめて討った分・覚えている戦法なども込み）。もう持っている人は、そのスキルでは測らない。",
  }
  notes = "".join(
    f'<p class="note" data-view="{v}" hidden>{about[v].format(n=len(x["people"]))}'
    f"{date_time(x['measured'])}に測定。"
    + ("<b>測ったあとに決まりが変わっている（次に測るまで、前の決まりの値）。</b>" if x["rules"] != rules else "")
    + "</p>"
    for v, x in shown.items()
  )
  kinds = {k: f"{name} {sum(x['kind'] == k for x in known.values())}" for k, name in SKILL_KINDS.items()}
  people = max(len(x["people"]) for x in shown.values())
  grown = f"{skill_power.GROWN * world['season']['hero']['total']:g}"
  blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
  how = '<p class="sp-how"><b>こう読む</b>'
  sizes = {
    "戦法": game.tactic_size(world, "elite"),
    "禁呪": game.tactic_size(world, "boss"),
    "加護": game.blessing_size(world),
  }
  html = (
    head + '<section class="card"><h3>何を測ったか</h3>'
    "<p>同じもののふが、スキルを <b>1 つ付けたとき</b>と<b>付けないとき</b>で、同じ相手と何度も戦い、勝つ割合がどれだけ変わるかを比べたもの。"
    "数字は、その差（ポイント）。<b>+7 なら、100 回戦って勝つ数が 7 回増える</b>。0 なら、付けても変わらない。</p>"
    "<p>相手は、一騎打ちが調練の 8 つの型、大物・主はゲームに出る全員。1 日 1 回測り直す。</p>"
    "<details><summary>読むときの注意</summary><ul>"
    "<li>何度も戦わせた平均なので、少し揺れる。一騎打ちの全員の平均は ±1、型ごとの値は ±3、1 人ごとの値は ±5 ほど。戦う数の少ない主は、もっと揺れる。それより小さい差は、同じと見てよい</li>"
    "<li>1 つだけ付けた値。いくつか組み合わせたときの強さは、足し算にはならない</li>"
    f"<li>大物・主には、旅立ったばかりではほとんど勝てないので、能力の合計を {grown} まで伸ばして（育ったつもりで）戦わせる</li>"
    f"<li>「合う人」「合わない人」は、上がり幅の大きいほう・小さいほうから 6 分の 1 ずつ（{people} 人なら {people // skill_power.EDGE} 人）の平均。たまたま高く出た人も入るので、幅は少し広めに出る</li>"
    "</ul></details></section>"
    '<noscript><p class="card">図を見るには JavaScript が要ります。</p></noscript>'
    '<div id="skills"><div id="sp-app" hidden>'
    + buttons("v", "測る人", {v: SKILL_VIEWS[v] for v in shown})
    + notes
    + buttons("k", "スキル", kinds)
    + '<p id="sp-none" class="card" hidden>測れる人がいません。</p><div id="sp-body">'
    f'<section class="card"><h3>どれくらい強いか</h3>{how}点は全員の平均。右にあるほど強い。帯は、左の端が合わない人、右の端が合う人。'
    "平均が低くても、帯が右に長ければ「合う人には強い」スキル。</p>"
    + buttons("f", "相手", SKILL_FIGHTS)
    + '<div id="sp-rank"></div><p class="note">付けないときの勝率は <span id="sp-plain"></span>。</p></section>'
    f'<section class="card"><h3>何人に合うか</h3>{how}棒が長いほど、多くの人に合う。縦の線は、どのスキルも同じだけ選ばれたときの人数（<span id="sp-even"></span> 人）。'
    "線より大きく長ければ、だれもが選びたくなる強いスキル。とても短ければ、出番の少ないスキル。</p>"
    '<div id="sp-picks"></div><p class="note">1 人ずつ、一騎打ちの上がり幅の大きい順に、持てる数だけ選んだとしたときの人数（'
    + "・".join(f"{k} {n} つ" for k, n in sizes.items())
    + "。効かないものは選ばない）。ゲームでは、覚えられる町や倒した物の怪の数でも決まるので、実際に持っている人数とは違う。</p></section>"
    f'<section class="card"><h3>どの型の相手に効くか</h3>{how}横に見て、色の濃いところが得意な相手、薄いところが苦手な相手。</p>'
    '<div class="scroll"><table class="sp-types" id="sp-types"></table></div>'
    '<p class="note">一騎打ちの上がり幅（全員の平均）。</p></section>'
    f'<section class="card"><h3>だれに合うか</h3>{how}点は 1 人。右ほど、スキルの元になる能力が高い人。上ほど、よく効いた人。'
    "点が右上がりに並べば、その能力が高い人ほど効くスキル。平らなら、だれが付けても同じくらいのスキル。</p>"
    '<div class="f-row"><select id="sp-pick" aria-label="スキル"></select></div>'
    '<svg id="sp-dots" role="img" aria-label="もののふごとの、元になる能力と一騎打ちの上がり幅"></svg></section>'
    '</div></div><div id="sp-tip" hidden></div></div>'
    f'<script type="application/json" id="sp-data">{blob}</script>'
  )
  return html, SKILL_JS


def date_time(text: str) -> str:
  """日時（ISO 形式）の表示（例: 12/27 4:19）。"""
  t = datetime.fromisoformat(text)
  return f"{t.month}/{t.day} {t.hour}:{t.minute:02d}"


SKILL_CARDS = (  # スキルのページの説明と一覧（出す順）と、中身を作る関数
  ("特性", skills_traits),
  ("戦法/禁呪", skills_tactics),
  ("加護", skills_blessings),
)


def build_skills(world: dict, views: dict[str, dict] | None = None, rules: str = "") -> str:
  """スキル（#823）: 特性・戦法/禁呪・加護の説明と一覧と、強さのシミュレーション（skill_section）。"""
  power, script = skill_section(world, views or {}, rules)
  body = (
    "<h2>スキル</h2>"
    + page_nav([*((f"s{i}", h) for i, (h, _) in enumerate(SKILL_CARDS)), ("power", "スキルの強さ")])
    + "".join(
      f'<div class="card" id="s{i}"><h3>{escape(h)}</h3>{make(world)}</div>' for i, (h, make) in enumerate(SKILL_CARDS)
    )
    + power
  )
  return page("スキル", body, "skills.html", script=TACTIC_FILTER_JS + script)


# ---- 調練 ------------------------------------------------------------------------------------
def totals_text(world: dict) -> str:
  """敵の能力の合計の文（「物の怪 合計・大物 合計・主 合計」。値は season.json の combat.standards の total）。"""
  return "・".join(f"{escape(std['name'])} {std['total']:g}" for std in world["season"]["combat"]["standards"].values())


TONE_MIN = 0.12  # これより基準に近い値には、色を付けない（色の濃さ 0〜1）


def tone(v: float, mid: float, low: float, high: float) -> str:
  """調練の表のマスの色（class と濃さの属性）。基準 mid より高ければ緑、低ければ赤。low・high だけ離れたら、いちばん濃い（#923）。"""
  p = min(1.0, abs(v - mid) / (high if v > mid else low)) if low > 0 and high > 0 else 0.0
  return "" if p < TONE_MIN else f' class="{"good" if v > mid else "bad"}" style="--p:{p:.0%}"'


def rate(v: float) -> str:
  """調練の割合: 整数の %。0 ではないが 1% に満たなければ <1%。"""
  return "&lt;1%" if 0 < v < 0.01 else f"{v:.0%}"


def versus_table(
  over: str,
  heads: list[str],
  rows: list[tuple[str, list[float]]],
  scale: tuple[float, float, float],
  same: bool = False,
) -> str:
  """調練の色付きの表: 左がもののふの型、上（over）が相手の型、右端が平均。scale は tone の mid・low・high。
  same なら型どうしの表で、同じ型どうしのマスは色を付けず、下の平均の行も出さない（右の平均と裏表なので）。"""
  body = []
  for i, (name, vals) in enumerate(rows):
    cells = "".join(
      f'<td class="self">{rate(v)}</td>' if same and i == j else f"<td{tone(v, *scale)}>{rate(v)}</td>"
      for j, v in enumerate(vals)
    )
    body.append(f'<tr><th scope="row">{name}</th>{cells}<td class="avg">{rate(sum(vals) / len(vals))}</td></tr>')
  if not same:
    means = [sum(col) / len(col) for col in zip(*(vals for _, vals in rows), strict=True)]
    cells = "".join(f"<td>{rate(v)}</td>" for v in means)
    body.append(
      f'<tr class="foot"><th scope="row">平均</th>{cells}<td class="avg">{rate(sum(means) / len(means))}</td></tr>'
    )
  return (
    '<div class="scroll"><table class="mx">'
    f'<tr class="head"><th class="name" rowspan="2">もののふ</th><th class="over" colspan="{len(heads)}">{over}</th>'
    '<th rowspan="2">平均</th></tr>'
    f'<tr class="head">{"".join(f"<th>{h}</th>" for h in heads)}</tr>{"".join(body)}</table></div>'
  )


def build_training(world: dict, report: dict | None) -> str:
  """調練: 型どうしの勝率と、敵（物の怪・大物・主）の強さ（training.py。どの敵も同じ作り方で測る）を、色付きの表で見せる（#923）。"""
  title = "<h2>調練</h2>"
  if report is None:
    return page("調練", title + "<p>調練結果はサイトの公開時に生成されます。</p>", "training.html")
  types = world["season"]["types"]
  name = {t: escape(x["name"]) for t, x in types.items()}  # もののふの型名
  foe_name = {t: escape(x["monster_name"]) for t, x in types.items()}  # 物の怪・大物・主の型名
  good, bad = (f'<span class="tone {c}" style="--p:70%">{w}</span>' for c, w in (("good", "緑"), ("bad", "赤")))

  def combo(text: str) -> str:
    return "＋".join(name.get(x, escape(x)) for x in text.split("+"))

  def card(head: str, text: str, body: str) -> str:
    return f'<section class="card"><h3>{head}</h3><p>{text}</p>{body}</section>'

  def type_card(table: dict) -> str:
    ids = [t for t in types if t in table and t in next(iter(table.values()))]
    rows = [(name[r], [table[r][c] for c in ids]) for r in ids]
    return card(
      "型どうし",
      f"左の型が、上の型に勝つ割合。{good}は得意、{bad}は苦手で、色が濃いほど差が大きい。"
      "平均するとどの型も 5 割ほどで、いちばん強い型はない。",
      versus_table("相手", [name[t] for t in ids], rows, (0.5, 0.25, 0.25), same=True),
    )

  def enemy_card(std: dict) -> str:
    """敵の種類ごとの表。色の基準は、表全体の平均。"""
    table = {ft: row["values"] for ft, row in std["table"].items() if ft in types}
    if not table:
      return ""
    who = escape(std["name"])
    rows = [(combo(c), [vals[c] for vals in table.values()]) for c in next(iter(table.values()))]
    mean = sum(v for _, vals in rows for v in vals) / sum(len(vals) for _, vals in rows)
    if std["measure"] == "hp":
      head, scale = f"{who}と戦う", (mean, 0.15, 0.15)
      text = (
        f"1 人で戦ったあとに残る生命の割合。平均で {mean * 10:.0f} 割ほど残る。{good}は多めに、{bad}は少なめに残る。"
      )
    else:  # 勝つ割合は低いほうに寄るので、高いほうは平均の 3 倍で、低いほうは 0 で、いちばん濃くする
      head, scale = f"{who}に挑む", (mean, mean, mean * 2)
      text = f"1 人で挑んで勝つ割合。{good}は勝ちやすく、{bad}は勝ちにくい。"
    return card(head, text, versus_table(f"{who}の型", [foe_name[ft] for ft in table], rows, scale))

  def how_card(standards: list[dict]) -> str:
    items = [
      "もののふは、型の配分そのままの能力で、スキルなし・生命が満タン",
      f"型どうしは、組み合わせごとに {report['trials']:,} 回。先に並ぶ側は交互",
    ]
    if standards:
      fights = "・".join(f"{escape(s['name'])} {s['per_combo']:,} 回" for s in standards)
      aims = "・".join(
        f"{escape(s['name'])}は{'いちばん勝てる型の勝つ割合' if 'best' in s else '残る生命の平均'}が {s['best'] if 'best' in s else s['target']:.0%}"
        for s in standards
      )
      items += [
        f"敵とは、1 人で、組み合わせごとに戦う（{fights}）。能力の合計は、種類ごとに同じ（{totals_text(world)}）",
        "敵は同じ型でも能力が違うので、物の怪はその型のすべて、大物・主は同じ作り方の見本 "
        f"{training.SAMPLES} 体と戦って、ならす。実際の大物・主は 1 体ずつ能力が決まっているので、見本とは少し違う",
        f"敵の強さの目安: {aims}",
      ]
    return f'<section class="card"><h3>測り方</h3>{more(html_list(*items), "くわしく見る")}</section>'

  saved = report.get("standards")
  standards = [s for s in (saved.values() if isinstance(saved, dict) else ()) if isinstance(s, dict) and "table" in s]
  return page(
    "調練",
    title + "<p>型どうしの相性と、敵の手強さを、くり返し戦わせて調べたもの。"
    "実際のもののふは、型どおりの能力ではなく、スキルも持つので、<b>目安</b>として見る。</p>"
    '<p class="note">型の説明は<a href="guide.html">手引き</a>。'
    '戦法・禁呪・加護の強さは<a href="skills.html#power">スキル</a>のページ。</p>'
    + type_card(report["types"])
    + "".join(enemy_card(s) for s in standards)
    + how_card(standards),
    "training.html",
  )


# ---- もののふの詳細 ---------------------------------------------------------------------------
# もののふのページ（#378）。毎日の実行のログ（view.build_text）と同じ情報を、カードとバーで見せる
JOURNAL_OPEN_DAYS = 7  # 冒険の記録のうち、開いて出す日数（それより前は「もっと見る」で開く）


def hp_meter(label: str, value: int, top: int, cls: str = "") -> str:
  pct = 0 if top <= 0 else max(0, min(100, round(value * 100 / top)))
  return (
    f'<div class="hp-meter {cls}"><span>{label}</span><div class="bar"><i style="width:{pct}%"></i></div>'
    f"<b>{value}/{top}</b></div>"
  )


def hero_head(world: dict, hero: dict, state: dict, label: str = "") -> str:
  """見出し: 立ち絵・二つ名と名前・チップ（シーズンと日。シーズンのないゲームは日数。番付）・居場所・生命・お金。"""
  h, st = state["hero"], game.stats(world, state)
  por = portrait(hero, depth=1)
  d = state.get("duel")
  duel = f"番付 {d['rank']} 位 / {d['of']} 人" if d else "番付 —"
  return (
    ('<div class="hp-head">' if por else '<div class="hp-head no-por">')
    + por
    + "<div>"
    + (f'<div class="hp-sub">{escape(hero["title"])}</div>' if hero.get("title") else "")
    + f'<h2 class="hp-name">{escape(hero["name"])}</h2>'
    + '<div class="hp-chips">'
    + f'<span class="hp-chip">{escape(label) or f"{state['day']}日目"}</span>'
    + f'<span class="hp-chip">{escape(duel)}</span>'
    + "</div>"
    + f'<div class="hp-loc">{escape(view.location(world, state))}</div>'
    + hp_meter("生命", h["hp"], st["max_hp"], "low" if h["hp"] * 3 < st["max_hp"] else "")
    + '<div class="hp-facts">'
    + f'<span title="お金（どの町でも使える）">お金 <b>{h["gold"]}</b>文</span>'
    + potion_marks(world, h["potions"])
    + "</div></div></div>"
  )


def potion_marks(world: dict, held: int) -> str:
  """丸薬（#620）: 持てる数（potion.keep）の分だけ 💊 を並べ、持っていない分は薄くする。数は出さない（#705）。"""
  keep = world["season"]["potion"]["keep"]
  marks = "".join("<i>💊</i>" if i < held else '<i class="none">💊</i>' for i in range(max(keep, held)))
  return f'<span class="potions" role="img" aria-label="丸薬 {held}/{keep}">丸薬 {marks}</span>'


def hero_today(state: dict) -> str:
  """今日の出来事（全部。まだ旅立っていない・何も起きなかった日は、ログと同じ一言）。"""
  last = state["last"]
  if last and last["events"]:
    body = "<ul>" + "".join(f"<li>{escape(e)}</li>" for e in last["events"]) + "</ul>"
  else:
    body = f'<p class="note">{escape(view.today_text(state))}</p>'
  return f'<section class="hp-sec"><h3>今日の出来事</h3>{body}</section>'


def hero_quest(world: dict, state: dict) -> str:
  quest = state["quest"]
  if not quest or quest["type"] == "patrol":
    return '<section class="hp-sec hp-quest"><h3>受けている依頼</h3><p class="note">いまは受けていない</p></section>'
  words = (
    f"<blockquote>「{escape(quest['text'])}」<br>— {escape(world['places'][quest['town']]['name'])}の口入れ屋</blockquote>"
    if quest.get("text")
    else ""
  )
  if quest.get("allies"):
    words += f'<p class="note">ともに挑む: {escape("・".join(quest["allies"]))}</p>'
  return (
    '<section class="hp-sec hp-quest"><h3>受けている依頼</h3>'
    f'<div class="q">{escape(game.quest_text(world, quest))}</div>{words}'
    + hp_meter("進み具合", quest["progress"], quest["count"], "prog")
    + '<div class="hp-chips"><span class="hp-chip">'
    + f"報酬 {quest['reward']['gold']}文</span></div></section>"
  )


def hero_slain(world: dict, state: dict) -> str:
  """討伐の内訳（#570）: 物の怪の型ごとと、地方・海域ごとの数の棒グラフ（棒の長さは、その中で一番多い数に対する割合）。"""
  by_type, by_place = view.slain_breakdown(world, state)
  types, places = world["season"]["types"], world["areas"] | world.get("seas", {})

  def bars(rows: list[tuple[str, int]]) -> str:
    top = max((n for _, n in rows), default=0) or 1
    return "".join(
      f'<div class="hp-meter stat"><span>{escape(label)}</span>'
      f'<div class="bar"><i style="width:{n * 100 / top:.1f}%"></i></div><b>{n}</b></div>'
      for label, n in rows
    )

  body = (
    '<h4 class="hp-sub">物の怪の型</h4>'
    + bars([(types[t]["monster_name"], n) for t, n in by_type])
    + '<h4 class="hp-sub">地方・海域</h4>'
    + (bars([(places[p]["name"], n) for p, n in by_place]) if by_place else '<p class="note">まだない</p>')
  )
  return f'<section class="hp-sec"><h3>討伐の内訳</h3><div class="hp-slain">{body}</div></section>'


STAT_BAR_MAX = 300  # 能力の棒グラフの目盛り（もののふどうしで見比べられるよう固定）


def hero_stats(world: dict, state: dict) -> str:
  """能力の棒グラフ（もとの値と、はじめて討った大物・主とスキルで上がった分を、棒の色と数値で分ける。目盛りは STAT_BAR_MAX。超えたら棒を満杯にして色を変える）。"""
  rows = [
    f'<div class="hp-meter stat"><span>{B.STAT_NAMES[key]}</span>'
    f'<div class="bar">{stat_bar(base, plus, STAT_BAR_MAX)}</div><b>{base}'
    + (f'<small class="up">+{plus}</small>' if plus else "")
    + "</b></div>"
    for key, (base, plus) in stat_parts(world, state).items()
  ]
  return '<section class="hp-sec"><h3>能力</h3><div class="hp-stats">' + "".join(rows) + "</div></section>"


def tactic_badge(world: dict, tid: str) -> str:
  """戦法のバッジ（「戦法 | 鉄壁」。主の戦法は「禁呪 | 結界」で色を変える。説明を title に。#574・#582）。"""
  t = game.tactics(world)[tid]
  label = game.tactic_label(world, tid)
  cls = "sk art forbidden" if label == game.FORBIDDEN else "sk art"
  return f'<span class="{cls}" title="{escape(t["text"])}"><b>{label}</b><s> </s><i>{escape(t["name"])}</i></span>'


def blessing_badge(world: dict, state: dict, bid: str) -> str:
  """加護のバッジ（「加護 | 剛撃」。地方と効きを title に。#660・#684）。"""
  info = game.blessing_info(world, bid)
  title = escape(f"{game.blessing_name(world, bid)}: {info['text']}")
  name = escape(info["name"])
  return f'<span class="sk bless" title="{title}"><b>加護</b><s> </s><i>{name}</i></span>'


def skill_badge(world: dict, skill: dict) -> str:
  """特性のバッジ（例: 「武力 | +5」）。読み上げやコピーでは「武力 +5」になるよう、区切りに空白を入れる。"""
  return stat_badge(skill["stat"], f"+{skill['value']}")


def stat_badge(stat: str, text: str) -> str:
  """能力の名前と値のバッジ。"""
  return f'<span class="sk"><b>{escape(B.STAT_NAMES[stat])}</b><s> </s><i>{escape(text)}</i></span>'


def skill_badges(world: dict, state: dict) -> str:
  """特性のバッジと、戦法/禁呪のバッジと、加護のバッジを並べる（ひとつもなければ「なし」）。"""
  items = (
    [f"<span>{skill_badge(world, sk)}</span>" for sk in state["skills"]]
    + [f"<span>{tactic_badge(world, t)}</span>" for t in state["tactics"]]
    + [f"<span>{blessing_badge(world, state, b)}</span>" for b in state["blessings"]]
  )
  return f'<span class="sks">{"".join(items)}</span>' if items else "なし"


def slot_row(label: str, filled: list[str], size: int) -> str:
  """スキルの枠の 1 行（#710）: 左に名前、右に枠の数だけ箱を横に並べる（埋まった箱 filled と、残りは「空き」）。"""
  empty = '<div class="hp-slot empty">空き</div>'
  return (
    f'<div class="hp-skill"><span class="hp-skill-k">{label}</span><div class="hp-slots">'
    + "".join(f'<div class="hp-slot">{x}</div>' for x in filled)
    + empty * max(0, size - len(filled))
    + "</div></div>"
  )


def hero_skills(world: dict, state: dict) -> str:
  """スキルの枠（#710）: 特性（skills.size。#576）・加護（blessings.size。#660）・戦法・禁呪（tactics.size。#703）を 1 行ずつ、
  枠の数だけ箱を並べ、空きは「空き」。数（n/m）と、覚えるまでの討伐数は出さない（枠を見ればわかる。#705）。
  目標の戦法は出さない（#781）。
  効きの説明は、バッジに乗せたときに出す（title）。"""
  return (
    '<section class="hp-sec"><h3>スキル</h3>'
    + slot_row("特性", [skill_badge(world, sk) for sk in state["skills"]], game.skill_size(world))
    + slot_row("加護", [blessing_badge(world, state, b) for b in state["blessings"]], game.blessing_size(world))
    + "".join(
      slot_row(
        label,
        [tactic_badge(world, t) for t in game.held_tactics(world, state, kind)],
        game.tactic_size(world, kind),
      )
      for kind, label in (("elite", "戦法"), ("boss", game.FORBIDDEN))
    )
    + "</section>"
  )


def hero_marks(world: dict, state: dict) -> str:
  """初討伐の証（#725）: はじめて討った大物・主の家紋（1 種類に 1 つ。主が先）。名前・上がった能力・討伐の回数は、
  乗せるか、選ぶと出る。いまの世界にいないものは出さない。なければ空。絵は tools/kamon.py で作る（docs/KAMON.md）。"""
  groups = []
  for kind, foes, label in (("boss", world["bosses"], "主"), ("elite", world["elites"], "大物")):
    marks = []
    for fid, foe in foes.items():
      if not (n := state["slain"].get(fid)):
        continue
      gains = "　".join(f"{B.STAT_NAMES[k]} +{v}" for k, v in game.first_kill_gain(world, foe, kind).items())
      text = escape(f"{foe['name']}　{gains}　討伐{n}回")
      marks.append(
        f'<li><button type="button" class="hp-mark" aria-label="{text}">'
        f'<img src="../img/kamon/active/{kind}/{fid}.svg" width="24" height="24" alt=""></button>'
        f'<span class="tip" aria-hidden="true">{text}</span></li>'
      )
    if marks:
      groups.append(f'<h4 class="hp-sub">{label} {len(marks)} 種</h4><ul>{"".join(marks)}</ul>')
  return f'<div class="hp-marks"><h3>初討伐の証</h3>{"".join(groups)}</div>' if groups else ""


def hero_results(world: dict, state: dict, start: date | None = None) -> str:
  rec = state["record"]
  tiles = (
    ("依頼達成", rec["quests_done"]),
    ("依頼失敗", rec["quests_failed"]),
    ("倒した物の怪", rec["kills"]),
    ("大物討伐", rec["elites_won"]),
    ("主討伐", rec["bosses_won"]),
    ("力尽きた", rec["deaths"]),
  )
  d = state.get("duel")
  duel = "まだ番付に出ていない"
  if d:
    duel = f"最後の番付: {d['wins']} 勝 {d['losses']} 敗（{day_text(date.fromisoformat(d['date']), start)}）"
  in_season, total = win_loss(rec["duel_wins"], rec["duel_losses"]), win_loss(*game.total_duels(state))
  duels = f"トータル成績: {total[0]}（勝率 {total[1]}）"
  if state["season"]:
    duels = f"シーズン成績: {in_season[0]}（勝率 {in_season[1]}）。{duels}"
  return (
    '<section class="hp-sec"><h3>'
    + ("今のシーズンの成績" if state["season"] else "これまでの成績")
    + '</h3><div class="hp-tiles">'
    + "".join(f'<div class="hp-tile"><div class="v">{v}</div><div class="k">{k}</div></div>' for k, v in tiles)
    + f'</div><p class="note">学んだ特性 {rec["skills_learned"]} 回。{escape(duel)}</p><p class="note">総当たりの{duels}</p>'
    + hero_marks(world, state)
    + "</section>"
  )


def hero_seasons(state: dict) -> str:
  """終わったシーズンの成績（新しい順。#894）。まだなければ空。"""
  if not state["seasons"]:
    return ""
  rows = [(f"第 {r['number']}", *result_cells(r)) for r in reversed(state["seasons"])]
  table = rank_table((("シーズン", 5.5), *RESULT_HEADS), rows)
  return f'<section class="hp-sec"><h3>終わったシーズンの成績</h3>{table}</section>'


def hero_journal(state: dict, start: date | None = None) -> str:
  """冒険の記録（新しい順）。直近 JOURNAL_OPEN_DAYS 日を開き、それより前は「もっと見る」で開く。"""
  journal = state["journal"]
  if not journal:
    return '<section class="hp-sec"><h3>冒険の記録</h3><p class="note">まだない</p></section>'
  shown, folded = [], []
  for i, j in enumerate(journal):
    rows = shown if i < JOURNAL_OPEN_DAYS else folded
    events = "".join(f"<li>{escape(e)}</li>" for e in j["text"].split(" / "))
    rows.append(
      f'<li><div class="d">{day_text(date.fromisoformat(j["date"]), start)}<br><span>{j["actions"]}回 行動</span></div><ul>{events}</ul></li>'
    )
  more = (
    f'<details class="hp-more"><summary>もっと見る（{len(journal) - JOURNAL_OPEN_DAYS} 日分）</summary>'
    f'<ul class="hp-tl">{"".join(folded)}</ul></details>'
    if folded
    else ""
  )
  return (
    f'<section class="hp-sec"><h3>冒険の記録<small class="note">直近 {game.JOURNAL_DAYS} 日</small></h3>'
    f'<ul class="hp-tl">{"".join(shown)}</ul>{more}</section>'
  )


def hero_nav(prev: dict | None, nxt: dict | None) -> str:
  """前後のもののふへの、画面の左右の端に浮かせたボタン（スクロールしてもついてくる。名前はマウスを乗せたときに出す。#388）。"""
  if not prev or not nxt:
    return ""

  def button(cls: str, hero: dict, points: str, word: str) -> str:
    label = escape(f"{word}: {store.full_name(hero)}")
    arrow = f'<svg viewBox="0 0 24 24" aria-hidden="true"><polyline points="{points}"/></svg>'  # 矢印のアイコン（#394）
    return (
      f'<a class="hn-side {cls}" href="{escape(hero["id"])}.html" aria-label="{label}">'
      f'{arrow}<span class="tip" aria-hidden="true">{label}</span></a>'
    )

  # 見出しの nav の CSS が当たらないように、nav 要素ではなく role で示す
  return (
    '<div class="hn" role="navigation" aria-label="前後のもののふ">'
    + button("prev", prev, "15 5 8 12 15 19", "前")
    + button("next", nxt, "9 5 16 12 9 19", "次")
    + "</div>"
  )


def build_hero(
  world: dict,
  hero: dict,
  state: dict,
  prev: dict | None = None,
  nxt: dict | None = None,
  label: str = "",
  start: date | None = None,
) -> str:
  """もののふのページ。prev・nxt は一覧で前後のもののふ（名簿の行。省くとボタンを出さない）。
  label は今の時（「第 1 シーズン 第 12 日 申の刻」）、start は今のシーズンの 1 日目。"""
  body = (
    hero_head(world, hero, state, label)
    + f'<div class="hp-cols">{hero_today(state)}{hero_quest(world, state)}</div>'
    + f'<div class="hp-cols">{hero_stats(world, state)}{hero_skills(world, state)}</div>'
    + f'<div class="hp-cols">{hero_slain(world, state)}</div>'
    + hero_results(world, state, start)
    + hero_seasons(state)
    + hero_journal(state, start)
    + '<p><a href="../heroes.html">もののふの一覧へ戻る</a></p>'
    + hero_nav(prev, nxt)
  )
  html, script = with_zoom(body)
  return page(store.full_name(hero), html, "", depth=1, script=script)


# ---- 書き出し -----------------------------------------------------------------------------
def check_out(out: Path) -> None:
  """書き出す先を消してよいか確かめる（中身を作り直すので、リポジトリやほかのディレクトリを消さないように）。
  消してよいのは、まだないか、空か、前に書き出したサイト（index.html と guild.html がある）だけ。"""
  target, root = out.resolve(), common.ROOT.resolve()
  if (
    target == root
    or target in root.parents
    or (
      root in target.parents
      and target.relative_to(root).parts[0]
      in ("heroes", ".state", "world", "scripts", "tests", "docs", ".github", "tools", "assets")
    )
  ):
    raise SystemExit(
      f"{out} には書き出せません（リポジトリのファイルを消してしまうため。_site などを指定してください）"
    )
  if out.exists() and (
    not out.is_dir() or (any(out.iterdir()) and not ((out / "index.html").is_file() and (out / "guild.html").is_file()))
  ):
    raise SystemExit(
      f"{out} は前に書き出したサイトではないので、消して作り直せません（空のディレクトリか、新しい名前を指定してください）"
    )


# 前の地図のページ（map.html）。絵図を最初のページにしたので（#261）、index.html へ移すだけのページ
MOVED_MAP = (
  '<!doctype html>\n<html lang="ja"><head><meta charset="utf-8">'
  '<meta http-equiv="refresh" content="0;url=index.html"><title>絵図 | ' + TITLE + "</title></head>"
  '<body><p><a href="index.html">絵図</a>へ移りました</p></body></html>\n'
)


def write_site(
  world: dict,
  entries: list[tuple[dict, dict]],
  today: date,
  guild: dict,
  out: Path,
  *,
  training_report: dict | None = None,
  skill_views: dict[str, dict] | None = None,
  skill_rules: str = "",
  starts: date | None = None,
  current: dict | None = None,
) -> list[Path]:
  """サイトを out に書き出す（out の中身は作り直す）。書き出したファイルの一覧を返す。
  starts は、初期化したゲームがまだ始まっていないとき、その始まる日付（どのページの上にも知らせを出し、高札は出さない。#893）。
  current は今のシーズン（season.load() のもの。ページに「第 1 シーズン 第 12 日」を出す。#894）。"""
  check_out(out)
  if out.exists():
    shutil.rmtree(out)
  (out / "heroes").mkdir(parents=True)
  if (
    store.IMG_DIR.is_dir()
  ):  # もののふの絵（立ち絵と背景。#374）と家紋（#725。まだ登場しない大物・主の drafts は出さない）
    shutil.copytree(store.IMG_DIR, out / "img", ignore=shutil.ignore_patterns("*.md", "*.json", "drafts"))
  label, done = season.label(current, today), slots_done(entries, today)
  files = {
    "index.html": build_map(world),
    "map.html": MOVED_MAP,  # 前の地図のページ（ブックマーク・外からのリンク）は、絵図（index.html）へ移す
    "ranking.html": build_ranking(world, entries, today, label),
    "heroes.html": build_heroes(world, entries, today, label),
    "guild.html": build_empty_guild() if starts else build_guild(world, entries, today, guild, current),
    "monsters.html": build_monsters(world),
    "skills.html": build_skills(world, skill_views, skill_rules),
    "guide.html": build_guide(world),
    "training.html": build_training(world, training_report),
    "towns.html": build_towns(world, entries),
    "cards.json": json.dumps(
      {hero["id"]: hero_card(world, hero, state) for hero, state in entries}, ensure_ascii=False
    ),
  }
  now = f"{label} {koku(done)}の刻" if label and done else label
  start = current["start"] if current else None
  for i, (hero, state) in enumerate(entries):  # 前後は一覧と同じ順。端は最初・最後につなぐ（#388）
    others = len(entries) > 1
    prev, nxt = (entries[i - 1][0], entries[(i + 1) % len(entries)][0]) if others else (None, None)
    files[f"heroes/{hero['id']}.html"] = build_hero(world, hero, state, prev, nxt, now, start)
  written = []
  for rel, text in files.items():
    if starts:
      text = text.replace('<main class="wrap">', f'<main class="wrap">{start_notice(starts)}', 1)
    path = out / rel
    path.write_text(text, encoding="utf-8")
    written.append(path)
  return written


def start_notice(starts: date) -> str:
  """初期化したあと、まだ始まっていない間のお知らせ（#893）。"""
  return f'<p class="notice">{starts.isoformat()} の {game.DAY_START_HOUR} 時から始まります。</p>'


def shown_day(entries: list[tuple[dict, dict]], now: date | None = None, current: dict | None = None) -> date:
  """サイトに出す日付: もののふを最後に進めた日（毎日の実行の前に公開されても、日付が先に進んで中身が空にならないように）。
  切り替えたばかりで、まだだれも進んでいなければ、今のシーズンの 1 日目（始まっていれば。#894）。"""
  days = [s["last_date"] for _, s in entries if s.get("last_date")]
  shown = date.fromisoformat(max(days)) if days else datetime.now(UTC).astimezone(common.JST).date()
  return max(shown, current["start"]) if current and now and now >= current["start"] else shown


def main() -> int:
  ap = argparse.ArgumentParser(description="サイトを書き出す")
  ap.add_argument("out", help="書き出す先のディレクトリ（中身は作り直す）")
  ap.add_argument("--date", help="表示する日付（既定はもののふを最後に進めた日。まだ誰も進めていなければ今日の JST）")
  ap.add_argument("--training-cache", type=Path, help="調練結果を再利用するファイル")
  ap.add_argument(
    "--skill-power",
    type=Path,
    help="スキルの強さの結果（skill_power.py が書いたもの。なければ、まだ測っていないと出す）",
  )
  ap.add_argument("--version", default="dev", help="表示する版（例: v0.1.5、v0.1.5-dev。既定は dev）")
  a = ap.parse_args()
  global VERSION
  VERSION = a.version
  out = Path(a.out)
  check_out(out)
  if a.training_cache:
    out_dir = out.resolve()
    # キャッシュへのシンボリックリンク自体が出力先にあっても、書き直しで消える。
    cache_paths = (a.training_cache, *a.training_cache.parents)
    if any(path.resolve().is_relative_to(out_dir) for path in cache_paths):
      ap.error("--training-cache は出力先のディレクトリの外に指定してください")
  world = W.load_world()
  entries = store.current_entries(world)
  report = training.cached_report(world, a.training_cache)
  # 始まったかは、サイトに出す日付ではなく、今のゲームの日付で決める（0〜6 時は前の日付）
  current = season.load()
  # その日の高札がまだなければ、ゲームが張り出すものと同じ高札を見せる（build_guild。#917）
  world = {**world, "seed": season.seed(current)}
  now = date.fromisoformat(a.date) if a.date else season.game_today(datetime.now(UTC), current)
  today = date.fromisoformat(a.date) if a.date else shown_day(entries, now, current)
  guild = store.load_guild()
  game.prune_guild(world, guild)  # もう受けられない依頼は出さない（#714）
  skill_views = skill_power.load(a.skill_power)
  skill_rules = skill_power.rules(world, store.load_roster(world)) if skill_views else ""
  written = write_site(
    world,
    entries,
    today,
    guild,
    out,
    training_report=report,
    skill_views=skill_views,
    skill_rules=skill_rules,
    starts=current["start"] if season.waiting(current, now) else None,
    current=current,
  )
  print(f"{a.out} に {len(written)} ファイルを書き出しました")
  return 0


if __name__ == "__main__":
  sys.exit(main())
