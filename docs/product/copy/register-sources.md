# Copy: the register's sources table

Product manager, 2026-10-18, for Platform (grid-0.3.0 slice B; Platform's design,
`PGDT_state/platform/grid-0.3.0_slice_B_design.md`). One row per source that the register's
values rest on: its substations and their names, the estimate's public inputs behind the mean net
flow and mean PV, the boundaries behind the municipality column, and the statistic behind the
consistency line, and the basemap the map is drawn on, with the place names drawn above it. The table's heading, column headings and terms note are in
`docs/product/copy/register.md` ("Sources" rows). Every term is in `docs/GLOSSARY.md`. Platform
places the rows as given and stops the build on a missing row; any change to the wording comes
back here first.

**Rules the rows follow.**
- **Terms as the publisher states them.** A row summarises the publisher's own terms page and
  links to it. It interprets nothing and grants nothing. Where a publisher names no licence, the
  row says so.
- **Date read** is the date the product manager read the terms page by hand. A publisher can
  change its terms without notice.
- **The link** sits in the Source cell: the dataset or disclosure page first, then the terms page.
- **No count is typed.** Where the page would need one, it reads it from `docs/key_numbers.json`.
- **Publisher names** are given in English as the glossary has them, with the Japanese name in the
  JA block.
- **Listing a source does not make the page public.** Signed-in members see it (decision 0038); the
  open release pages keep decision 0030's scope.
- **Every source is listed, public or not** (Lead, 2026-10-18). A source that is not public, or
  whose terms were not found, is named by what it is and what it provides, with no contents,
  names or links. Hiding a source would make the table false.

## The utilities (one row each)

Each utility's site provides two things the register uses: its published hourly flow records
(power-flow actuals) for its equipment, which the estimate reads, and the substation list
(available-capacity or expected-flow tables) from which the register's substations, names and
capacities are built. Both are on the same company site, under the same site-wide terms.

| Source | Publisher | What it provides | Terms of use | Date read |
|---|---|---|---|---|
| [Flow records](https://www.hepco.co.jp/network/con_service/public_document/bid_info.html) · [terms](https://www.hepco.co.jp/network/using/legal.html) | Hokkaido Electric Power Network | Hourly flow records; the substation list | No licence named; all rights reserved. Copying, modification, transmission and distribution need the company's prior consent. Past flows may be revised | 2026-10-16 |
| [Flow records](https://nw.tohoku-epco.co.jp/consignment/system/demand/) · [terms](https://nw.tohoku-epco.co.jp/leagal/) | Tohoku Electric Power Network | Hourly flow records; the substation list | No licence named; reuse needs the company's prior consent. Past data may be revised without notice | 2026-10-16 |
| [Flow records](https://www.tepco.co.jp/pg/consignment/system/) · [terms](https://www.tepco.co.jp/legal/) | TEPCO Power Grid | Hourly flow records; the substation list; the primary voltage of its substations, from its system diagrams and its actual-results system diagram | No licence named; reuse, as is or modified, needs prior written consent | 2026-10-16 |
| [Flow records](https://powergrid.chuden.co.jp/goannai/hatsuden_kouri/takuso_kyokyu/rule/) · [grid map](https://gridmap.powergrid.chuden.co.jp/) · [terms](https://powergrid.chuden.co.jp/siteinfo/) | Chubu Electric Power Grid | Hourly flow records; the substation list; coordinates for most of its substations, from its grid map | No licence named; use beyond private use, including derived works, needs permission | 2026-10-16 |
| [Flow records](https://www.rikuden.co.jp/nw_notification/U_154seiyaku.html) · [terms](https://www.rikuden.co.jp/nw_info/termofuse.html) | Hokuriku Electric Power Transmission & Distribution | Hourly flow records; the substation list | No licence named; copying, modification and other reuse need permission, except private copying and quotation under copyright law. The company asks to be told before its site is linked | 2026-10-16 |
| [Flow records](https://www.kansai-td.co.jp/consignment/disclosure/distribution-equipment/index.html) · [terms](https://www.kansai-td.co.jp/siteinfo/index.html) | Kansai Transmission and Distribution | Hourly flow records; the substation list | No licence named; reuse only under a licence obtained beforehand, which may be refused. With a licence, the company's copyright notice must be shown unchanged | 2026-10-16 |
| [Flow records](https://www.energia.co.jp/nw/service/retailer/keitou/access/) · [terms](https://www.energia.co.jp/nw/guide/) | Chugoku Electric Power Transmission & Distribution | Hourly flow records; the substation list | No licence named; copying and distribution need the company's prior consent | 2026-10-16 |
| [Flow records](https://www.yonden.co.jp/nw/line_access/data.html) · [terms](https://www.yonden.co.jp/nw/terms/) | Shikoku Electric Power Transmission & Distribution | Hourly flow records; the substation list | No licence named; copying, adaptation and other reuse need the company's prior consent | 2026-10-16 |
| [Flow records](https://www.kyuden.co.jp/td/service/wheeling/disclosure.html) · [terms](https://www.kyuden.co.jp/td/sitepolicy/rule.html) | Kyushu Electric Power Transmission and Distribution | Hourly flow records; the substation list | No licence named; copying, quotation and reposting need prior permission. Mechanical collection of published data, such as scraping, needs prior approval | 2026-10-16 |
| [Flow records](https://www.okiden.co.jp/business-support/service/juyo-and-sohaiden/index.html) · [terms](https://www.okiden.co.jp/guideline/) | Okinawa Electric Power | Hourly flow records; the substation list | No licence named; copying, transmission, distribution and modification need the company's prior consent. Past data may be revised without notice | 2026-10-16 |

## Government and other public sources

| Source | Publisher | What it provides | Terms of use | Date read |
|---|---|---|---|---|
| [2020 Population Census, 1 km mesh](https://www.e-stat.go.jp/) (e-Stat statistics T001140 and T001198) · [terms](https://www.e-stat.go.jp/terms-of-use) | Statistics Bureau of Japan, through e-Stat | Population and detached houses per 1 km mesh: inputs of the estimate and of the residential PV placement | e-Stat terms of use: free use, commercial use included. Name the source, and say when the data was edited or processed; do not present the result as made by the government. Compatible with CC BY 4.0. Numeric data and simple tables are not copyrighted | 2026-10-18 |
| [Economic Census for Business Activity, 1 km mesh](https://www.e-stat.go.jp/) (e-Stat statistics T000918) · [terms](https://www.e-stat.go.jp/terms-of-use) | Statistics Bureau of Japan, through e-Stat | Establishments and employees per 1 km mesh: an input of the estimate | As the row above | 2026-10-18 |
| [FIT per-facility records](https://www.fit-portal.go.jp/publicinfo) · [terms](https://www.fit-portal.go.jp/Terms) | Agency for Natural Resources and Energy (ANRE), Renewable Energy Electronic Application site | Certified commercial PV, per facility: the commercial part of the PV estimate | Government of Japan Standard Terms of Use, version 2.0, compatible with CC BY 4.0. Name the source and say the data was processed; do not imply endorsement | 2026-10-16 |
| [FIT certified capacity by municipality](https://www.fit-portal.go.jp/PublicInfoSummary) · [terms](https://www.fit-portal.go.jp/Terms) | Agency for Natural Resources and Energy (ANRE) | Certified residential PV by municipality: the residential part of the PV estimate. Also PV capacity by size band for each utility area at the end of September 2024, summed from Table B, which sets the visible share of PV | As the row above, where the table is taken from this site. The site the stored table was taken from is not recorded. The source file of the September 2024 table by utility area is not kept, so that table cannot be rebuilt from the project's files | 2026-10-16 |
| [MSM numerical weather data](http://database.rish.kyoto-u.ac.jp/arch/jmadata/) · [database notice](http://database.rish.kyoto-u.ac.jp/) | Japan Meteorological Agency, distributed through the Japan Meteorological Business Support Center; archive kept by Kyoto University's Research Institute for Sustainable Humanosphere | Hourly weather, including solar radiation: the regional PV output curve | The archive states that it provides the data for education and research institutions, and that anyone who needs the data often for business should buy it from the Japan Meteorological Business Support Center. These terms are on the archive's own page, linked as the source. The database's top page, the second link, adds a notice asking that publications and products using the data cite the database; as it asks, this page cites it: "These data were collected and distributed by Research Institute for Sustainable Humanosphere, Kyoto University (http://database.rish.kyoto-u.ac.jp/index-e.html)." | 2026-10-18 |
| [Administrative boundaries (N03)](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-2024.html) · [terms](https://nlftp.mlit.go.jp/ksj/other/agreement.html) | Ministry of Land, Infrastructure, Transport and Tourism (MLIT), National Land Numerical Information | Municipality polygons: the municipality column, the placement of residential PV, and Japan's land area, which the estimated service areas are clipped to | Open data, CC BY 4.0, as the dataset page marks it. Name the source and say the data was processed; do not present the result as made by the government | 2026-10-16 |
| [Land use subdivision mesh (L03-b), FY2016](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-L03-b.html) · [terms](https://nlftp.mlit.go.jp/ksj/other/agreement.html) | Ministry of Land, Infrastructure, Transport and Tourism (MLIT), National Land Numerical Information | Land use per 100 m mesh: features of the 500 m grid, and a layer of the national atlas. Not an input of the estimate | The dataset page marks the FY2016 data as open data under the applicable terms, and names no CC BY licence for that year. The terms page applies the Public Data License, version 1.0: name the source, say when the data was edited or processed, and do not present the result as made by the government | 2026-11-01 |
| [1 km mesh future population, 2024 release](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-mesh1000r6.html) · [terms](https://nlftp.mlit.go.jp/ksj/other/agreement.html) | Ministry of Land, Infrastructure, Transport and Tourism (MLIT), National Land Numerical Information | Projected population per 1 km mesh, every five years from 2025 to 2070, based on the 2020 census: a layer of the national atlas. Not an input of the estimate | Open data, CC BY 4.0, as the dataset page marks it. Name the source and say the data was processed; do not present the result as made by the government | 2026-11-01 |
| [Location reference information, oaza and chome level](https://nlftp.mlit.go.jp/isj/) · [terms](https://nlftp.mlit.go.jp/isj/agreement.html) | Ministry of Land, Infrastructure, Transport and Tourism (MLIT) | Place coordinates, to locate commercial PV facilities | Free to use. When it or a work made from it is reposted or quoted, name the source as the publisher gives it, with the year, the file name and who processed it where possible. Not for surveying or certification | 2026-10-18 |
| Area supply-and-demand records, curtailment column only | Each utility, on its own site | Published PV curtailment, subtracted from PV. These records are otherwise kept out of the estimate; the curtailment column is the one documented exception | Each utility's site terms, as in its row above; not read separately for these pages | — |
| [Electricity trading report](https://www.egc.meti.go.jp/info/business/report/results.html) | Electricity and Gas Market Surveillance Commission (METI) | Sales to high- and low-voltage customers by area: the consistency line only. It never enters the estimate | No terms page is linked from the dataset page. The page footer reads "Copyright Ministry of Economy, Trade and Industry. All Rights Reserved." | 2026-10-18 |
| [OpenStreetMap](https://www.openstreetmap.org/copyright) · [OpenStreetMap Foundation Terms of Use](https://osmfoundation.org/wiki/Terms_of_Use) | OpenStreetMap contributors | Substation locations and place-name lookups, for some substations, and the basemap's data (see the Protomaps row) | Open Database License (ODbL): credit OpenStreetMap and its contributors and say the data is under the ODbL; an adapted database may be shared only under the same licence. The first link, the copyright page, states the data licence (ODbL) and how to credit it, and links the OpenStreetMap Foundation's API, tile and Nominatim (place-name search) usage policies, which govern use of its services. The Foundation's own Terms of Use are the second link | 2026-10-18 |
| [Protomaps basemaps](https://docs.protomaps.com/basemaps/downloads) · [licence](https://github.com/protomaps/basemaps/blob/main/LICENSE.md) | Protomaps | The tile schema and build of the basemap file, made from OpenStreetMap data, and the basemap's style. The file is kept on this site's own server; the colours are this project's | The downloads page distributes the basemap as an Open Database License Produced Work and requires OpenStreetMap attribution. The code is under the BSD 3-Clause License, the style's visual design under CC0, and the schema is adapted from the Tilezen project. The pages read do not require a Protomaps credit; the map shows one, as Protomaps' own example does | 2026-11-14 |
| [GSI Tiles, pale map](https://maps.gsi.go.jp/development/ichiran.html) · [terms](https://www.gsi.go.jp/kikakuchousei/kikakuchousei40182.html) | Geospatial Information Authority of Japan (GSI) | The basemap of a build that has no basemap file, which the viewer's browser loads from GSI's tile server, with the VMAP0 shoreline at small scales. The served map does not draw it | GSI content terms of use, which apply the Public Data License, version 1.0 (PDL 1.0). Name the source as "GSI" or "GSI Tiles", and link the tile list page when the tiles are loaded live; loading them live needs no application. Say so when content is edited, and do not present it as made by GSI. Small-scale tiles also need the VMAP0 shoreline credit | 2026-11-11 |
| [GSI optimal vector tiles](https://github.com/gsi-cyberjapan/optimal_bvmap) · [terms](https://www.gsi.go.jp/kikakuchousei/kikakuchousei40182.html) | Geospatial Information Authority of Japan (GSI) | The place names drawn above the estimated service areas, an optional layer that the viewer's browser loads from GSI's server; data as of 1 July 2026 | GSI content terms of use, as the row above. Name the source as GSI asks, "GSI optimal vector tiles". GSI publishes the tiles as a trial: they are not a basic survey product, GSI accepts no liability for loss from their use, and their address and content may change | 2026-11-11 |
| [Noto Sans JP glyph files](https://github.com/gsi-cyberjapan/optimal_bvmap/tree/main/glyphs) · [licence](https://github.com/notofonts/noto-cjk/blob/main/Sans/LICENSE) | The Noto fonts project; the glyph files as packaged in GSI's optimal_bvmap repository | Some of the place names' characters, from glyph files this site serves; the browser draws the rest. Both are in the site's own typeface | GSI's repository names no licence for the glyph files. The typeface, Noto Sans JP, is published under the SIL Open Font License, version 1.1 | 2026-11-11 |
| Internal substation list (not public) | Internal source files whose provenance is still being established | Coordinates, for most TEPCO substations | Not a public source; no terms apply | — |
| A third party's published web map, not named or linked here because no terms were found | A third party | Coordinates, for most of the register's substations, and line routes | No terms found | — |

JA UI copy (the Japanese cells, composed with the glossary's terms; link text in brackets):

```text
Utilities, What it provides: 潮流実績(時間別);配変の一覧
Hokkaido, Source: [潮流実績]・[利用条件]
Hokkaido, Publisher: 北海道電力ネットワーク
Hokkaido, Terms: ライセンスの明示なし。著作権は同社等に帰属し、複製・改変・送信・頒布等には事前の同意が必要です。過去の潮流は遡って修正されることがあります。
Tohoku, Source: [潮流実績]・[利用条件]
Tohoku, Publisher: 東北電力ネットワーク
Tohoku, Terms: ライセンスの明示なし。利用には事前の同意が必要です。過去のデータは予告なく修正されることがあります。
TEPCO, Source: [潮流実績]・[利用条件]
TEPCO, Publisher: 東京電力パワーグリッド
TEPCO, What it provides: 潮流実績(時間別);配変の一覧;同社の系統構成図と実績系統図による配変の一次電圧
TEPCO, Terms: ライセンスの明示なし。そのまま又は改変して利用するには、事前の書面による同意が必要です。
Chubu, Source: [潮流実績]・[系統マップ]・[利用条件]
Chubu, Publisher: 中部電力パワーグリッド
Chubu, What it provides: 潮流実績(時間別);配変の一覧;同社の系統マップによる、大半の配変の座標
Chubu, Terms: ライセンスの明示なし。私的利用を超える利用(派生物の作成を含む)には許諾が必要です。
Hokuriku, Source: [潮流実績]・[利用条件]
Hokuriku, Publisher: 北陸電力送配電
Hokuriku, Terms: ライセンスの明示なし。複製・改変・転用等には許諾が必要です(私的複製と著作権法上の引用を除く)。同社サイトへのリンクの前に連絡を求めています。
Kansai, Source: [潮流実績]・[利用条件]
Kansai, Publisher: 関西電力送配電
Kansai, Terms: ライセンスの明示なし。事前に得た許諾の範囲でのみ利用でき、許諾されない場合があります。許諾を得た場合は、同社の著作権表示を改変せずに表示します。
Chugoku, Source: [潮流実績]・[利用条件]
Chugoku, Publisher: 中国電力ネットワーク
Chugoku, Terms: ライセンスの明示なし。複製・頒布には事前の同意が必要です。
Shikoku, Source: [潮流実績]・[利用条件]
Shikoku, Publisher: 四国電力送配電
Shikoku, Terms: ライセンスの明示なし。複製・改編・転用等には事前の同意が必要です。
Kyushu, Source: [潮流実績]・[利用条件]
Kyushu, Publisher: 九州電力送配電
Kyushu, Terms: ライセンスの明示なし。複製・引用・転載には事前の許可が必要です。スクレイピング等による公開データの機械的な収集には事前の承認が必要です。
Okinawa, Source: [潮流実績]・[利用条件]
Okinawa, Publisher: 沖縄電力
Okinawa, Terms: ライセンスの明示なし。複製・送信・頒布・改変には事前の同意が必要です。過去のデータは予告なく修正されることがあります。
Census, Source: [2020年国勢調査 1kmメッシュ]・[利用規約]
Census, Publisher: 総務省統計局(e-Stat)
Census, What it provides: 1kmメッシュ別の人口と一戸建て住宅数(推計と住宅用太陽光の配置に使用)
Census, Terms: e-Stat利用規約。商用を含め自由に利用できます。出典を記載し、編集・加工した場合はその旨を記載します。国が作成したかのように公表しないこと。CC BY 4.0と互換。数値データや簡単な表は著作権の対象外です。
Economic census, Source: [経済センサス‐活動調査 1kmメッシュ]・[利用規約]
Economic census, Publisher: 総務省統計局(e-Stat)
Economic census, What it provides: 1kmメッシュ別の事業所数と従業者数(推計に使用)
Economic census, Terms: 上の行と同じ
FIT per facility, Source: [事業計画認定情報 公表用]・[ご利用上の注意]
FIT per facility, Publisher: 資源エネルギー庁 再生可能エネルギー電子申請サイト
FIT per facility, What it provides: 設備ごとの事業用太陽光の認定容量(太陽光推計の事業用部分)
FIT per facility, Terms: 政府標準利用規約 第2.0版(CC BY 4.0と互換)。出典と加工した旨を記載し、国が保証しているかのように示さないこと。
FIT by municipality, Source: [市町村別認定・導入量]・[ご利用上の注意]
FIT by municipality, Publisher: 資源エネルギー庁
FIT by municipality, What it provides: 市区町村別の住宅用太陽光の認定容量(太陽光推計の住宅用部分)。あわせて、B表をエリアごとに合計した2024年9月末時点の出力区分別の太陽光の容量(太陽光の可見率に使用)
FIT by municipality, Terms: このサイトから取得した場合は上の行と同じ。保存している表の取得元サイトは記録されていません。2024年9月末時点のエリア別の表は元のファイルを保存していないため、本プロジェクトのファイルからは作り直せません。
MSM, Source: [MSM数値予報データ]・[データベースの注意事項]
MSM, Publisher: 気象庁(気象業務支援センター経由、京都大学生存圏研究所のアーカイブ)
MSM, What it provides: 日射量を含む時間別の気象データ(地域の太陽光出力曲線に使用)
MSM, Terms: アーカイブは教育研究機関向けに提供しているとし、企業活動等で頻繁に必要な場合は気象業務支援センターから購入するよう求めています。この条件は出典のリンク先であるアーカイブ自身のページに記載されています。2つ目のリンクのデータベースのトップページには注意事項があり、出版物やプロダクトにデータを利用する場合は所定の文章を引用するよう求めています。これに従い、このページでは次のとおり引用します。「これらのデータは京都大学生存圏研究所が運営する生存圏データベースによって収集・配布されたものです（http://database.rish.kyoto-u.ac.jp）。」
N03, Source: [国土数値情報 行政区域(N03)]・[利用規約]
N03, Publisher: 国土交通省 国土数値情報
N03, What it provides: 市区町村の区域(市区町村の列、住宅用太陽光の配置、推定供給区域を切り取る日本の陸地の範囲に使用)
N03, Terms: オープンデータ(CC BY 4.0、データのページの表示のとおり)。出典と加工した旨を記載し、国が作成したかのように公表しないこと。
L03-b, Source: [国土数値情報 土地利用細分メッシュ(L03-b)平成28年度]・[利用規約]
L03-b, Publisher: 国土交通省 国土数値情報
L03-b, What it provides: 100mメッシュごとの土地利用(500mグリッドの特徴量と全国アトラスの図層に使用。推計には使っていません)
L03-b, Terms: データのページでは、平成28年度のデータは適用する利用規約に基づくオープンデータと表示されており、この年度についてCC BYは示されていません。利用規約は公共データ利用規約(第1.0版)を適用しています。出典を記載し、編集・加工した場合はその旨を記載し、国が作成したかのように公表しないこと。
Future population, Source: [国土数値情報 1kmメッシュ別将来推計人口(R6国政局推計)]・[利用規約]
Future population, Publisher: 国土交通省 国土数値情報
Future population, What it provides: 1kmメッシュごとの将来推計人口(令和2年国勢調査に基づく2025年から2070年までの5年ごと。全国アトラスの図層に使用。推計には使っていません)
Future population, Terms: オープンデータ(CC BY 4.0、データのページの表示のとおり)。出典と加工した旨を記載し、国が作成したかのように公表しないこと。
ISJ, Source: [位置参照情報(大字・町丁目レベル)]・[利用約款]
ISJ, Publisher: 国土交通省
ISJ, What it provides: 地点の座標(事業用太陽光の設備の位置づけに使用)
ISJ, Terms: 無償で利用できます。転載・引用する場合は公表元の示す出典を記載し、できる限り整備年・ファイル名・加工者も併記します。測量や証明には使えません。
Curtailment, Source: エリア需給実績(出力抑制の列のみ)
Curtailment, Publisher: 各電力会社
Curtailment, What it provides: 公表されている太陽光の出力抑制量(太陽光から差し引く)。この記録はほかには推計に使っておらず、出力抑制量の列だけが文書で定めた例外です。
Curtailment, Terms: 上の各電力会社の行と同じサイト規約。これらのページについては個別に確認していません。
EGC, Source: [電力取引の状況]
EGC, Publisher: 電力・ガス取引監視等委員会(経済産業省)
EGC, What it provides: エリア別の高圧・低圧の販売電力量(整合性の確認にのみ使用。推計には使っていません)
EGC, Terms: データのページから利用規約へのリンクはありません。ページ末尾の表示は「Copyright Ministry of Economy, Trade and Industry. All Rights Reserved.」です。
OSM, Source: [OpenStreetMap]・[OpenStreetMap財団の利用規約]
OSM, Publisher: OpenStreetMapの貢献者
OSM, What it provides: 一部の配変の位置と地名の検索、および背景地図のデータ(Protomapsの行を参照)
OSM, Terms: Open Database License(ODbL)。OpenStreetMapとその貢献者を表示し、ODbLで提供されている旨を示します。改変したデータベースは同じライセンスでのみ共有できます。1つ目のリンクの著作権のページには、データのライセンス(ODbL)と表示の方法が記載され、OpenStreetMap財団のAPI・タイル・Nominatim(地名検索)の利用ポリシーへのリンクがあります。これらの利用ポリシーは同財団のサービスの利用に適用されます。同財団の利用規約は2つ目のリンクです。
Protomaps, Source: [Protomaps basemaps]・[ライセンス]
Protomaps, Publisher: Protomaps
Protomaps, What it provides: OpenStreetMapのデータから背景地図のファイルを作るタイルの形式と作成、および背景地図のスタイル。ファイルはこのサイトのサーバに置き、配色は本プロジェクトのものです。
Protomaps, Terms: ダウンロードのページでは、背景地図をOpen Database Licenseの派生成果物(Produced Work)として配布しており、OpenStreetMapの表示を求めています。コードはBSD 3条項ライセンス、スタイルの見た目のデザインはCC0で、タイルの形式はTilezenプロジェクトを基にしています。確認したページではProtomapsの表示は求められていませんが、Protomaps自身の例にならい地図に表示しています。
GSI pale map tiles, Source: [地理院タイル 淡色地図]・[利用規約]
GSI pale map tiles, Publisher: 国土地理院
GSI pale map tiles, What it provides: 背景地図のファイルを持たないビルドで描く背景地図(閲覧者のブラウザが国土地理院のタイルサーバから読み込みます。小縮尺ではVMAP0の海岸線を含みます)。現在提供している地図では描いていません
GSI pale map tiles, Terms: 国土地理院コンテンツ利用規約(公共データ利用規約 第1.0版を適用)。出典として「国土地理院」または「地理院タイル」等と記載し、リアルタイムで読み込む場合は地理院タイル一覧ページへのリンクを付けます。リアルタイムの読み込みには申請は不要です。編集・加工した場合はその旨を記載し、国土地理院が作成したかのように公表しないこと。小縮尺のタイルにはVMAP0の海岸線の出典も記載します。
GSI vector tiles, Source: [国土地理院最適化ベクトルタイル]・[利用規約]
GSI vector tiles, Publisher: 国土地理院
GSI vector tiles, What it provides: 推定供給区域の上に示す地名(任意の表示で、閲覧者のブラウザが国土地理院のサーバから読み込みます。2026年7月1日時点のデータ)
GSI vector tiles, Terms: 上の行と同じ国土地理院コンテンツ利用規約。出典は国土地理院の求めるとおり「国土地理院最適化ベクトルタイル」と記載します。国土地理院は試験公開としており、基本測量成果ではなく、利用による損失について責任を負いません。URLや内容は変わることがあります。
Noto Sans JP glyphs, Source: [Noto Sans JPのグリフファイル]・[ライセンス]
Noto Sans JP glyphs, Publisher: Notoフォントのプロジェクト(国土地理院のoptimal_bvmapリポジトリに収録されたグリフファイル)
Noto Sans JP glyphs, What it provides: 地名の文字の一部(本サイトのサーバから配信するグリフファイル)。残りの文字はブラウザが描きます。どちらもこのサイトの書体です。
Noto Sans JP glyphs, Terms: 国土地理院のリポジトリにはグリフファイルのライセンスの明示がありません。字体のNoto Sans JPはSIL Open Font License 第1.1版で公開されています。
Lab list, Source: 内部の配変リスト(非公開)
Lab list, Publisher: 非公開の内部ファイル(出所を確認中)
Lab list, What it provides: 東京エリアの大半の配変の座標
Lab list, Terms: 公開された情報源ではないため、適用される利用条件はありません
Third-party map, Source: 第三者が公開しているウェブ地図(利用条件が見つからないため、名称とリンクは載せていません)
Third-party map, Publisher: 第三者
Third-party map, What it provides: 台帳の大半の配変の座標と線路の経路
Third-party map, Terms: 利用条件は見つかりませんでした
```

## Data vintage of the FIT sources

The one place where the FIT sources' own dates are written. They are facts of the files we hold, not published
figures (Lead ruling, 2026-10-19), from the Validator's note `PGDT_state/validator/fit_vintage_2026-10-19.md`. The grid
page's source line fills its placeholders from these entries, the way it fills `{read}` from the Date read cell. When the
ingest records these dates, this section is the one place that changes.

Written as a list, not a table: the register build reads exactly two tables from this file.

- `fit_city_month`: September 2025. FIT certified capacity by municipality: the data month of the stored table.
- `fit_regional_month`: September 2024. FIT PV capacity by size band for each utility area: the month whose end the
  stored table gives, the table the visible share of PV rests on.
- `fit_facility_saved`: 9 June 2026. FIT per-facility records: the date ANRE last saved the file (the file's own
  property, not a printed "as of").
- `fit_facility_retrieved`: 10 July 2026. FIT per-facility records: the date the project downloaded the file.

The retrieval dates of the municipality table and of the table by utility area are not recorded, so they have no
entry.

JA UI copy (the same values, in Japanese date form):

```text
fit_city_month: 2025年9月
fit_regional_month: 2024年9月
fit_facility_saved: 2026年6月9日
fit_facility_retrieved: 2026年7月10日
```

## Sources of the data products that are not register sources

Written as a list, not a table: the register build reads exactly two tables from this file, and these sources are not
in the register. The data catalogue names each with its own facts (`dbt/catalogue_facts.yml`).

- JEPX day-ahead spot market summary, from the Japan Electric Power Exchange (JEPX), https://www.jepx.jp/: the price of
  each price area per 30-minute slot, as published, in pgdt_pub's area prices (#2082). Terms: the site's conditions,
  read 2026-10-27 and linked from the top page. Copyright is JEPX's; use is permitted with the source stated, "Source:
  Japan Electric Power Exchange (JEPX)"; no warranty is given. Deep links other than to the top page are refused, so
  only https://www.jepx.jp/ is linked.
