# Copy: the register page

Product manager, 2026-10-16, for Platform. This is the page text for the substation register and
its consistency check, in English and Japanese. The page shipped in grid-0.2.0; its municipality
column and sources table are grid-0.3.0 candidates. D-numbers below are explained in
the decision list, kept in the private repository pgdt-ops at `docs/product/decision-items.md`. Its scope is the proposal's inventory (`docs/product/proposals/grid-0.2.0.md`): the
register "KEEP, re-sorted", the source registry "KEEP", and the consistency check "KEEP", with
figures read from `docs/key_numbers.json`. Every term is in `docs/GLOSSARY.md`. Its rows for this
page land in the pull request this one is stacked on. Platform places the text as given, and any
change to the wording comes back here first.

**What the page leaves out**, per the inventory:
- the explorer's "measured mean" and "APE" columns, and any value that reads validation truth;
- the service area by voltage pivot;
- typed ranges;
- the register's CSV download. Export comes through data-platform, with stable ids and a licence
  that is the project lead's decision.

**Rules the text follows.**
- Every figure is a `{kn:<key>}` placeholder. The build stops on a missing key. `{shown}` and
  `{matching}` are counts the page fills in the browser as the reader filters; they are
  preliminary calculations, not published figures.
- The consistency line is the same sentence as the grid-0.2.0 card's area line, so the two pages
  say the same thing in the same words.
- Column values are preliminary calculations from the estimate, and the page says so once.
- No column for hours below zero (Lead ruling, 2026-10-16). Most hours of net flow below zero
  in the stored estimate are hours of total demand below zero: where flow is measured, measured flow reversing, carried into the estimate; elsewhere
  probably carried over from measured substations (not shown); PV is not the main cause (see
  the estimate changelog, "Known issue: hours of negative total demand"). Per
  station, the column would mostly measure that defect, so it stays off the register while it
  is counted, not corrected. The page carries
  the negative-demand note, because the means include those hours.
- A per-substation validation tier, as a column and as a filter, on every build (decision 0038, 2026-10-27; the Lead lifted the D54
  interim rule for internal pages on 2026-10-22, [#13](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/13); grid-0.5.2 item 1). It uses the same switch as the panel's
  tier. It was kept off member builds because one filter click would list every station with held-back measurements;
  the record lets members see that designation, never the measured values. Per-area tier
  counts stay on the card's area line; the register adds no tier count of its own.
- The series column says only whether a station's series is its own or shared through a key
  collision. The series-basis words (based on measured flow, and the rest) return under decision
  0038 (Lead, 2026-10-27, on the Validator's recommendation), with the glossary's three values
  unchanged and the existing limit sentence. They stay held back until the Validator's read-only
  check passes: the words come from the method ladder, never from the truth membership, and no
  `ladder.1` series is a held-back measurement. No share such as "about N percent backed by
  measurement" is typed; a share, if one is shown, is a count computed by the build, with its
  denominator, labelled preliminary.
- The estimate is called "the FY2024 estimate (preliminary)", never by a release version, and no
  line says "public data only" unqualified; the validation line, word for word from the account,
  says what is calibrated.
- The out-of-band clause is chosen by the area's membership in `capture_fy2024.outside_10pct`,
  not by its name. Today that is Okinawa alone.
- The shape-error grade is not on this page until the Validator defines it (see "Open").

## English

| Key | EN |
|---|---|
| Tab title | Substation register |
| Title | Distribution substations in the register, with their FY2024 estimate |
| Coverage line | {kn:stations.headline} substations in the register have an estimate |
| Consistency, heading | Does it add up? |
| Consistency, explanation | Each area's estimated total compared, after the estimate is made, with the area's published sales to high- and low-voltage customers over FY2024. That statistic never enters the estimate |
| Hokkaido area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.HOKKAIDO} percent of the area's mean published sales to high- and low-voltage customers over the same year; that statistic never enters the estimate |
| Tohoku area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.TOHOKU} percent of the area's mean published sales to high- and low-voltage customers over the same year; that statistic never enters the estimate |
| Tokyo area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.TEPCO} percent of the area's mean published sales to high- and low-voltage customers over the same year; that statistic never enters the estimate |
| Chubu area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.CHUBU} percent of the area's mean published sales to high- and low-voltage customers over the same year; that statistic never enters the estimate |
| Hokuriku area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.HOKURIKU} percent of the area's mean published sales to high- and low-voltage customers over the same year; that statistic never enters the estimate |
| Kansai area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.KANSAI} percent of the area's mean published sales to high- and low-voltage customers over the same year; that statistic never enters the estimate |
| Chugoku area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.CHUGOKU} percent of the area's mean published sales to high- and low-voltage customers over the same year; that statistic never enters the estimate |
| Shikoku area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.SHIKOKU} percent of the area's mean published sales to high- and low-voltage customers over the same year; that statistic never enters the estimate |
| Kyushu area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.KYUSHU} percent of the area's mean published sales to high- and low-voltage customers over the same year; that statistic never enters the estimate |
| Okinawa area | Over FY2024 (April 2024 to March 2025), the estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, is {kn:capture_fy2024.by_region.OKINAWA} percent of the area's mean published sales to high- and low-voltage customers over the same year, outside the tolerance band of {kn:capture.tolerance_lower_pct} to {kn:capture.tolerance_upper_pct} percent; that statistic never enters the estimate |
| Consistency, closing line | This is a check on area totals, not on any one substation. No hourly or daily accuracy is stated |
| Filter, area | Area: all · <name> area |
| Search, placeholder | Find a substation by name, code or municipality |
| Search, placeholder, short | Search substations |
| Sort, heading | Sort by |
| Sort, options | Area, then mean net flow · Mean net flow · Mean PV · Name |
| Default sort | Area, then mean net flow, largest first |
| Column: substation | Substation |
| Column: code | Code |
| Column: area | Area |
| Column: municipality | Municipality (largest overlap with the estimated service area) |
| Municipality, empty cell | No estimated service area, so no municipality is shown |
| Municipality, rule | Each substation shows the one municipality that overlaps its estimated service area the most, by area. The overlap is estimated on the 500 m grid, not by intersecting the two boundaries: the part of each cell inside the service area is split among municipalities in proportion to the cell's area in each, and the parts are added up over the cells. A tie goes to the lower municipality code. It is a label, not a share: no municipal total is shown |
| Column: mean net flow | Mean net flow, FY2024 (MW) |
| Column: mean PV | Mean PV, FY2024 (MW) |
| Levels note | Outside the Tokyo area, levels rest on two constants fitted in Tokyo: the load factor, scaled by a fixed adjustment for each area, and the closure factor on the level. The inputs to that adjustment cannot be rebuilt or checked today, and no date is set to rebuild them. |
| Column: municipality, short | Municipality |
| Column: mean net flow, short | Mean net flow (MW) |
| Column: mean PV, short | Mean PV (MW) |
| Column: validation tier | Validation tier |
| Validation tier values | Compared with measurements · Checked against the area total · Not yet validated · No validation tier yet |
| Filter, validation tier | Validation tier: all · Compared with measurements · Checked against the area total · Not yet validated · No validation tier yet |
| Validation tier, caveat | Two limits apply: some of the Tokyo area's FY2023 measurements were loaded from a file that has since been lost, and the rule that chose which devices' measurements are held back for checking has not been recovered. |
| Column: series | Series |
| Series values | Own series · Series shared with another substation · Series not available |
| Count line | Showing {shown} of {matching} substations ({kn:stations.headline} in the register have an estimate) |
| Narrow line | Narrow by area or name to see the rest |
| Empty result | No substation matches these filters |
| Negative-demand note | In some hours the estimate shows total demand below zero at some substations. Where a substation's flow is measured, the cause is that measured flow reversing, carried into the estimate; for the other substations the pattern is probably carried over from measured substations, which is not shown. PV is not the main cause. It is counted, not corrected. |
| Negative-demand note, tail | The means on this page include those hours. |
| Values notice | Values are preliminary calculations from the FY2024 estimate (preliminary). They are not published figures. |
| Values notice, display rounding | They are shown to three significant figures; the stored values are not rounded. |
| Sources, heading | Sources |
| Sources, columns | Source · Publisher · What it provides · Terms of use · Date read |
| Sources, terms note | Terms are stated as each publisher gives them. A row links its source and its terms and gives the date read; where a row has no link, no terms link or no date, its own cells say why. The source of one input is not recorded, so no row names it: the table that matches FIT facility names to municipalities. The 500 m population mesh, used only to check mesh codes, comes from e-Stat, but its statistics table is not recorded. |
| Validation line | The estimate is calibrated against measurements in the Tokyo area only. The load factor fitted there, scaled by a fixed adjustment for each area's industry and household mix, and a closure factor that makes the summed level match the measured Tokyo total, are carried to every area, so each area's level rests on those two Tokyo constants. Substation locations, which feed the estimate, come for most Tokyo substations from the laboratory's own files, whose origin is still being established, and for most of the register's substations from a third party's web map whose terms we could not find. Everything else comes from public data, published flow included. Some substations are compared with measurements; most are not yet validated. No hourly or daily accuracy is stated. |
| Source line | Source: this project's FY2024 estimate (preliminary) |

JA UI copy (the same items, composed in Japanese with the glossary's terms):

```text
| Tab title | 配変台帳 |
| Title | 台帳の配電用変電所(配変)と2024年度の推計 |
| Coverage line | 台帳の配変のうち{kn:stations.headline}か所に推計があります。 |
| Consistency, heading | 合計は合っているか |
| Consistency, explanation | 各エリアの推計合計を、推計の後で、そのエリアの2024年度の公表されている高圧・低圧の販売電力量と比べたものです。この統計は推計には使っていません。 |
| Hokkaido area | 北海道エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.HOKKAIDO}%です。この統計は推計には使っていません。 |
| Tohoku area | 東北エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.TOHOKU}%です。この統計は推計には使っていません。 |
| Tokyo area | 東京エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.TEPCO}%です。この統計は推計には使っていません。 |
| Chubu area | 中部エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.CHUBU}%です。この統計は推計には使っていません。 |
| Hokuriku area | 北陸エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.HOKURIKU}%です。この統計は推計には使っていません。 |
| Kansai area | 関西エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.KANSAI}%です。この統計は推計には使っていません。 |
| Chugoku area | 中国エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.CHUGOKU}%です。この統計は推計には使っていません。 |
| Shikoku area | 四国エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.SHIKOKU}%です。この統計は推計には使っていません。 |
| Kyushu area | 九州エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.KYUSHU}%です。この統計は推計には使っていません。 |
| Okinawa area | 沖縄エリア:2024年度(2024年4月〜2025年3月)を通して、推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値は、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均の{kn:capture_fy2024.by_region.OKINAWA}%で、許容帯({kn:capture.tolerance_lower_pct}〜{kn:capture.tolerance_upper_pct}%)の外です。この統計は推計には使っていません。 |
| Consistency, closing line | これはエリア合計の確認であり、個々の配変の確認ではありません。時間別・日別の精度は示していません。 |
| Filter, area | エリア:すべて・〇〇エリア |
| Search, placeholder | 配変名・コード・市区町村名で検索 |
| Search, placeholder, short | 配変を検索 |
| Sort, heading | 並べ替え |
| Sort, options | エリア→年間平均ネット潮流・年間平均ネット潮流・年間平均太陽光発電・名称 |
| Default sort | エリア順、その中で年間平均ネット潮流の大きい順 |
| Column: substation | 配変 |
| Column: code | コード |
| Column: area | エリア |
| Column: municipality | 市区町村(推定供給区域と最も重なる市区町村) |
| Municipality, empty cell | 推定供給区域がないため、市区町村は表示しません |
| Municipality, rule | 各配変には、推定供給区域と面積で最も重なる市区町村を1つ表示します。重なりは、2つの区域を直接重ね合わせるのではなく、500mメッシュ上で推定します。各メッシュのうち推定供給区域に入る部分を、そのメッシュが各市区町村に占める面積の割合で配分し、メッシュごとに足し合わせます。重なりが同じ場合は、市区町村コードの小さい方です。配分ではなく目印であり、市区町村の合計は表示しません。 |
| Column: mean net flow | 年間平均ネット潮流(2024年度、MW) |
| Column: mean PV | 年間平均太陽光発電(2024年度、MW) |
| Levels note | 東京エリア以外の水準は、東京で求めた2つの定数に基づいています。各エリアの固定の補正を掛けた負荷率と、水準整合係数です。この補正の入力は、現在は作り直すことも確かめることもできず、作り直す時期も決まっていません。 |
| Column: municipality, short | 市区町村 |
| Column: mean net flow, short | 平均ネット潮流(MW) |
| Column: mean PV, short | 平均太陽光発電(MW) |
| Column: validation tier | 検証区分 |
| Validation tier values | 実測と照合・エリア合計とのみ照合・未検証・検証区分はまだありません |
| Filter, validation tier | 検証区分:すべて・実測と照合・エリア合計とのみ照合・未検証・検証区分はまだありません |
| Validation tier, caveat | 2つの制約があります。東京エリアの2023年度の実測の一部は、取り込み元のファイルが失われています。また、検証のためにどの機器の実測を取り置くかを選んだ規則は復元できていません。 |
| Column: series | 系列 |
| Series values | 独自の系列・他の配変と系列を共有・系列なし |
| Count line | 条件に合う配変{matching}か所のうち、{shown}か所を表示しています(推計のある台帳の配変は{kn:stations.headline}か所)。 |
| Narrow line | エリアや名称で絞り込むと、残りも表示できます。 |
| Empty result | 条件に合う配変はありません。 |
| Negative-demand note | 一部の配変では、推計の総需要が負になる時間帯があります。潮流の実測がある配変では、実測の潮流が逆向きになり、それが推計に引き継がれたことが原因です。それ以外の配変では、実測のある配変の波形が引き継がれた可能性が高いものの、確認はできていません。太陽光発電は主な原因ではありません。この時間帯は補正せず、そのまま集計しています。 |
| Negative-demand note, tail | このページの平均値には、これらの時間帯も含まれています。 |
| Values notice | 値は2024年度の推計による試算値で、公表値ではありません。 |
| Values notice, display rounding | 表示は有効数字3桁で、保存されている値は丸めていません。 |
| Sources, heading | 出典 |
| Sources, columns | 出典・公表元・内容・利用条件・確認日 |
| Sources, terms note | 利用条件は各公表元の記載のとおりです。各行には出典と利用条件へのリンクと確認日を付けています。リンク、利用条件へのリンク、確認日のいずれかがない行は、その理由を行内に記載しています。次の入力は出典が記録されていないため、どの行にも載せていません:FITの設備名と市区町村の対応表。メッシュコードの確認にだけ使う500mメッシュの人口はe-Statから取得していますが、その統計表は記録されていません。 |
| Validation line | 推計は東京エリアのみで実測値により標定しています。そこで求めた負荷率(各エリアの産業・世帯構成による固定の補正を掛けたもの)と、合計した水準を東京の実測の合計に合わせる水準整合係数を全エリアに適用しているため、各エリアの水準はこの東京の2つの定数に基づいています。推計に使う配変の位置は、東京エリアの大半の配変では研究室の所有するファイルによるもので、その出所は確認中です。台帳の大半の配変では、利用条件が見つからない第三者のウェブ地図によるものです。それ以外は公開データ(公開されている潮流を含む)だけで作成しています。実測と照合できた配変は一部で、大半は未検証です。時間別・日別の精度は示していません。 |
| Source line | 出典:本プロジェクトによる2024年度の推計(試算) |
```

## Open before it ships

- **Shape-error grade.** The proposal gives the register a shape-error grade from the Validator
  in place of the explorer's error columns. Its levels and wording are not defined yet. When they
  are, the column, its glossary row and its claims wording come here first; until then the page
  has no grade column.
- **Terms of use per source.** The flow sources' terms are read (all rights reserved; consent
  needed). The project lead decided on 2026-10-27 to show flow-derived values to members, without
  seeking consent from TEPCO or Kansai (decision 0038 point 3; D52). The column states the terms factually, as the
  data-platform freshness page does; it grants nothing, and it never says the terms allow the showing.
- **Values notice, display rounding: not wired.** It is placed when Platform's three-significant-figure display
  lands. Until then the page shows fixed decimals and the row would be false.
- **Claims:** the consistency lines restate the validation account. Route: Validator, then
  Reviewer, then the Lead (D55).

## grid-0.5.0: the count line when nothing matches, and the Japanese count line

Product manager, 2026-10-20 (JA walk W1, W2).
- **When nothing matches, the count line is not shown.** The empty-result line says it alone. Before, the page read
  "Showing 0 of 0 substations" above "No substation matches these filters".
- **The Japanese count line takes a counter word** (the same counter as the map's headline), so it reads as a sentence rather than a run of labels. It is changed in
  place in the JA block above. The English row does not change.

## grid-0.5.0: the register at 1024 x 768 (item 8)

Added by Platform for the tighter register, with the product manager's agreement; the full headings above stay and become the tooltip on each short heading.
- **Short headings** for the three longest columns: `Column: municipality, short`, `Column: mean net flow, short`, `Column: mean PV, short`. The row's full text is shown on hover.

## grid-0.5.1: what levels outside Tokyo rest on

Product manager, 2026-10-21 ([#212](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/212)), from the client panel's grid-0.5.0 verdict. The "Levels note" row says, where levels
are shown, that outside the Tokyo area they rest on two Tokyo constants, one of them scaled by an adjustment whose
inputs cannot be rebuilt or checked today. It restates the validation account ("What is calibrated, and where") and states no number. It goes on the map beside the
legend, on the station panel and card, and on the register beside the mean columns; the same row, word for word, is in
`hourly-lead-view.md`, `station-card.md` and `register.md`. The rebuild itself is [#203](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/203) (research lane). When the account
changes, the row follows it. Claims route: Validator, then Reviewer, then the Lead.

**grid-0.5.2 ([#227](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/227)).** The row now ends by saying that no date is set to rebuild the adjustment's inputs. The
Researcher has no date (2026-10-22), and [#203](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/203) waits until the project lead chooses to start it, so the clause gives
no reason. The Validator confirmed on 2026-10-22 that `dt/validate/lf_transfer_verdict.py` checks only the end result
of an earlier, unadjusted transfer against the physical band, and nothing about how the adjustment was built, so
"cannot be rebuilt or checked" stands.

## grid-0.5.2: the validation tier in the register (item 1)

Product manager, 2026-10-22, from the client panel's grid-0.5.1 verdict (its first ask) and the Lead's lift of [#13](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/13) for
internal pages the same day.
- **Rows:** a column, its four values, a filter and the caveat line. The values and the caveat are the station card's
  rows, word for word (`station-card.md`, "Validation tier, ..."), in the glossary's terms. Nothing new is claimed.
- **Where:** the caveat line sits above the table, under the levels line; the column sits after the series column; the
  filter sits beside the area filter. Default: all.
- **Basis:** the register basis, the same as the panel's tier. A station with none shows "No validation tier yet" and
  is listed under that filter value; it is never counted as not yet validated.
- **Every build** (decision 0038, 2026-10-27). Members see the column, the filter and the caveat line, as internal-preview builds
  (WITH_TIER=1 on 8765 and 8767) have since grid-0.5.2. The caveat line no longer says it is shown on the internal
  preview only.
- **No tier count.** The count line keeps counting what the filters show, as it does for the area filter; there is no
  separate count per tier.
- **Claims route:** Validator (the rows against the card's, the served tiers against the register basis, and, as the
  Lead asked, a re-check on the build that no tier row rests on NDA data), then Reviewer, then the Lead.
