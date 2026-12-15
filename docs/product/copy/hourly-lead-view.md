# Copy: the hourly lead view

Product manager, 2026-10-16, for Platform. This is the page text for the hourly lead view in
English and Japanese. It ships in grid-0.2.0 as the release's second slice, cut to what Platform
builds (Lead, 2026-10-17; see "Wiring" below). Its scope is in
`docs/product/proposals/grid-0.2.0.md`, "Slices", and that proposal's inventory decides which of the studio's functions move here. The copy is
composed in each language, not translated. Every term is in `docs/GLOSSARY.md`; the rows this
view needs land in the same pull request as this file. Platform places the text as given, and
any change to the wording comes back here first.

**What the view is.** Hourly net flow for every area, from the FY2024 estimate (preliminary),
read by the run ids listed under [Unreleased] in `docs/changelog/estimate.md`, and summed to an aggregation unit the reader picks. A time bar and
playback move through FY2024. Net flow below zero is blue.

**What it leaves out**, per the proposal's inventory. Weather, census, land-use, building and
future-population layers; the 3D twin; any measured series; any typed figure. Also the studio's
note that "about N percent" of stations are backed by measurement, because it is a typed figure.
The series-basis words return with `register.md`'s rule (decision 0038), once the Validator's
read-only check passes; until then the card says only whether a station's series is its own,
shared or not available. D-numbers in this file are explained in
the decision list, kept in the private repository pgdt-ops at `docs/product/decision-items.md`.

**Rules the text follows.**
- No figure is typed. Counts that a build computes (for example, the number of municipalities
  shown) are preliminary calculations and are labelled so, or are left out.
- A daily maximum or minimum for an aggregation unit is taken from that unit's own hourly series,
  not by adding its stations' maxima. The legend says which statistic is drawn.
- "Estimated service area" is always qualified as estimated.
- The studio's Chinese words are replaced with the glossary's terms: net flow below zero, cross-area
  comparison, relative to the annual mean, estimated service area, aggregation unit, custom-area
  total and series basis. The panel named those words as a reason to end a meeting on sight.
- Blue means net flow below zero, never reverse flow. Most such substation-hours in the stored estimate
  are hours of total demand below zero: where flow is measured, measured flow reversing, carried into the estimate; elsewhere
  probably carried over from measured substations (not shown); PV is not the main cause (see
  the estimate changelog, "Known issue: hours of negative total demand"). The page
  carries the negative-demand note. At substation level, total demand below zero is most of the
  hours below zero; summed over whole areas it is not, and area-level blue is ordinary reverse
  flow (Validator's fact check on this PR, 2026-10-16). The note therefore speaks of the
  substations and the units that sum them, and no line calls the blue reverse flow.
- Area names follow the glossary's "<name> area" row, in both languages.
- The view carries the validation account's page line word for word ("How to say it on a page"),
  which ends "No hourly or daily accuracy is stated" (decision 0004).
- The estimate is called "the FY2024 estimate (preliminary)", never by a release version: it is
  unreleased (`docs/changelog/estimate.md`, [Unreleased]). No line says "public data only"
  unqualified: Tokyo is calibrated against measurements, and the validation line says so.

## Wiring

The Lead cut this view on 2026-10-17. Every row below stays in this file. A row marked **not wired
until shipped** is not placed on the page; it comes back when its function ships,
from the list in `docs/product/proposals/grid-0.3.0.md`. Row names are unchanged, so the loader's
keys do not move.

| Wired | Not wired until shipped |
|---|---|
| Tab title, Title, Subtitle, Quantity label | Aggregation unit, options: only "Estimated service area" is wired, and with one option no selector is shown. Municipality, prefecture and 500 m cell wait for the crosswalk counts |
| Aggregation unit, heading; Aggregation unit, note, estimated service area | Aggregation unit, note: it describes cell sums, for the later units |
| Legend, colours, scale note and blank | — |
| Daily statistic: heading, the three options (highest net flow, lowest net flow, daily mean; the row keys keep their names) and their three help rows. Shown in daily mode only, with "Daily mean" the default; the caption and the hover name the statistic shown (grid-0.3.0, slice A, [Zetrach-Solution/power-grid-dt-history#332](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/332)) | — |
| Time bar, heading (the hour slider's heading) | Time bar, instruction; Time bar, single day; Time bar, period. The slider has one position and no period drag |
| Day or hour toggle (one hour, or one day's mean); Hourly view, note | Custom-area total: all five rows |
| Playback button, Pause button, Playback speed | — |
| Time series panel: heading, and heading with no area picked; absolute or relative; relative help and its rule; area line basis; relative axis note; relative not meaningful. One line per utility area, seven days around the chosen day, on the register basis (grid-0.3.0, slice D, [Zetrach-Solution/power-grid-dt-history#366](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/366)) | — |
| Search, placeholder, name, code or municipality; Search, no result, name, code or municipality; Search, municipality match, with area (a municipality finds the substations whose register row names it, under one heading per utility area, so a name used in two areas gives two headings, and never outlines, colours or totals the municipality; results show the name and the register code, the code labelled by the register copy's "Column: code" row; [Zetrach-Solution/power-grid-dt-history#388](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/388)); Search, municipality match, more rows (the last line under a heading whose list is capped, with {n} counted from the page's own data at run time, as in the register's count line; grid-0.3.2 S1 ruling); Search, no service area (the search reads the register, so a register station without a polygon is not reported as missing). Hover: unit line, value line, no series | Utility borders, toggle: it needs a geometry step, and comes with the next unit level |
| Negative-demand note; Values notice; Validation line; Source line | Negative-demand note, tail: with one substation per unit nothing is summed. It is wired with the first summing unit. Values notice, display rounding: wired when Platform's three-significant-figure display lands; until then the page shows fixed decimals and the row would be false |
| Status, series not read; Status, needs a standard browser | Search, placeholder and Search, no result: they offer to find a municipality as a place, which this release does not do. Search, placeholder, substation only and Search, no result, substation only: replaced by the name, code or municipality rows ([Zetrach-Solution/power-grid-dt-history#388](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/388)). Search, municipality match: replaced by Search, municipality match, with area, because the same municipality name occurs in more than one utility area |

The wiring follows Platform's build of the cut (2026-10-17).
## English

| Key | EN |
|---|---|
| Tab title | Hourly net flow map |
| Title | Hourly net flow by estimated service area, FY2024 (estimate) |
| Subtitle | Net flow is demand minus behind-the-meter PV, as a substation's meter would see it. Values below zero are shown in blue |
| Quantity label | Net flow (MW) |
| Aggregation unit, heading | Sum to |
| Aggregation unit, options | Estimated service area · Municipality · Prefecture · 500 m cell |
| Aggregation unit, note | Each unit's value is summed hour by hour from the 500 m cells whose centres fall inside it |
| Aggregation unit, note, estimated service area | Each estimated service area shows its substation's hourly estimate. A series shared with another substation is marked in words |
| Legend, colours | Blue: net flow below zero · White: zero · Red: forward flow |
| Legend, scale note | Colour scale capped at the 95th percentile of the values shown |
| Legend, blank | Blank: no series shown, not zero |
| Time bar, heading | FY2024, April to March |
| Time bar, instruction | Drag across the bar to choose a period, or click once for a single day. The map shows the mean of the hourly values over the period |
| Time bar, single day | Single day |
| Time bar, period | {start} to {end} ({n} days) |
| Day or hour toggle | Daily · Hourly |
| Daily statistic, heading | Show each day as |
| Daily statistic, options | Highest net flow (daily maximum) · Lowest net flow (daily minimum) · Daily mean |
| Daily statistic, help: peak forward flow | The hour of the day with the highest net flow, for the size and timing of forward-flow peaks. It is below zero on a day when net flow is below zero in every hour; on such a day, see the lowest net flow, which shows the hour farthest below zero |
| Daily statistic, help: lowest net flow | The hour of the day with the lowest net flow. It can be below zero: in some hours local PV exceeds demand, and at some substations the estimate shows total demand below zero; see the note below |
| Daily statistic, help: daily mean | The day's average, for energy over the day |
| Hourly view, note | Hour {hh}:00 on {date} |
| Playback button | Play |
| Pause button | Pause |
| Playback speed | Speed: slow · normal · fast |
| Custom-area total, button | Draw an area and total it |
| Custom-area total, instruction | Drag on the map to draw an area. The total covers the cells whose centres fall inside it |
| Custom-area total, empty | The area you drew contains no cells with values |
| Custom-area total, result rows | Total · Mean · Median · Minimum / maximum |
| Custom-area total, footnote | Cells are included when their centre falls inside the area. Any outline is totalled the same way |
| Utility borders, toggle | Utility area borders |
| Search, placeholder | Find a substation or municipality |
| Search, no result | No substation or municipality by that name |
| Search, placeholder, substation only | Find a substation |
| Search, no result, substation only | No substation by that name |
| Search, placeholder, name, code or municipality | Find a substation by name, code or municipality |
| Search, no result, name, code or municipality | No substation matches that name, code or municipality |
| Search, municipality match | Substations in {municipality} |
| Search, municipality match, with area | Substations in {municipality} ({area}) |
| Search, municipality match, more rows | {n} more substations; the register lists them all |
| Search, no service area | This substation is in the register, but has no estimated service area on this map |
| Hover, unit line | {unit name} · {aggregation unit} |
| Hover, value line | Net flow {value} MW at {time} |
| Hover, no series | Series not available. The area is left blank, which does not mean zero flow |
| Time series panel, heading | Hourly series for {area name} |
| Time series, absolute or relative | Absolute (MW) · Relative to the annual mean (%) |
| Time series, relative help | Each value divided by the same area's annual mean. Use it for cross-area comparison, so that the largest areas do not dominate. |
| Time series panel, heading, no area picked | Hourly net flow by utility area. |
| Time series, relative axis note | Percent of each utility area's own annual mean over FY2024; 100 is the mean. Seven days around the day chosen on the time bar, centred on it except near either end of FY2024, where the window stays inside the year. |
| Time series, relative not meaningful | Relative to the annual mean is not shown for {area name}: a ratio to its annual mean would not be meaningful. The absolute line is still shown. |
| Time series, relative help, rule | The relative line is not drawn for a utility area whose annual mean is zero or below, or smaller than one tenth of its largest hourly value, above or below zero. |
| Time series, area line basis | Each line adds up, hour by hour, the estimates for the utility area's substations in the register. It is drawn to compare shapes across areas and is not the area total in the consistency check. |
| Negative-demand note | In some hours the estimate shows total demand below zero at some substations. Where a substation's flow is measured, the cause is that measured flow reversing, carried into the estimate; for the other substations the pattern is probably carried over from measured substations, which is not shown. PV is not the main cause. It is counted, not corrected. |
| Negative-demand note, tail | Units that sum those substations include these hours. |
| Status, series not read | The hourly values could not be read. Reload the page to try again |
| Status, needs a standard browser | The hourly values load in a standard browser |
| Values notice | All values are preliminary calculations from the FY2024 estimate (preliminary). They are not published figures. |
| Values notice, display rounding | They are shown to three significant figures; the stored values are not rounded. |
| Validation line | The estimate is calibrated against measurements in the Tokyo area only. The load factor fitted there, scaled by a fixed adjustment for each area's industry and household mix, and a closure factor that makes the summed level match the measured Tokyo total, are carried to every area, so each area's level rests on those two Tokyo constants. Substation locations, which feed the estimate, come for most Tokyo substations from the laboratory's own files, whose origin is still being established, and for many others from a third party's web map whose terms we could not find. Everything else comes from public data, published flow included. Some substations are compared with measurements; most are not yet validated. No hourly or daily accuracy is stated. |
| Levels note | Outside the Tokyo area, levels rest on two constants fitted in Tokyo: the load factor, scaled by a fixed adjustment for each area, and the closure factor on the level. The inputs to that adjustment cannot be rebuilt or checked today, and no date is set to rebuild them. |
| Source line | Source: this project's FY2024 estimate (preliminary) |

JA UI copy (the same items, composed in Japanese with the glossary's terms):

```text
| Tab title | 時間別ネット潮流マップ |
| Title | 推定供給区域別の時間別ネット潮流(2024年度・推計) |
| Subtitle | ネット潮流は、需要から需要家側の太陽光発電を差し引いた値で、配電用変電所(配変)の計量点で見える潮流にあたります。ネット潮流が負の値は青で示します。 |
| Quantity label | ネット潮流(MW) |
| Aggregation unit, heading | 集約単位 |
| Aggregation unit, options | 推定供給区域・市区町村・都道府県・500 mメッシュ |
| Aggregation unit, note | 各単位の値は、中心点がその中にある500 mメッシュの値を時刻ごとに合計したものです。 |
| Aggregation unit, note, estimated service area | 各推定供給区域には、その配変の時間別の推計値を表示します。他の配変と系列を共有している配変では、共有している系列を表示し、その旨を文字で示します。 |
| Legend, colours | 青:ネット潮流が負・白:ゼロ・赤:順潮流 |
| Legend, scale note | 色の上限は、表示中の値の95パーセンタイルです。 |
| Legend, blank | 色なし:系列を表示していない区域です。ゼロではありません。 |
| Time bar, heading | 2024年度(4月〜3月) |
| Time bar, instruction | バーをドラッグして期間を選ぶか、1回クリックして1日を選びます。地図には期間中の毎時の値の平均を表示します。 |
| Time bar, single day | 1日 |
| Time bar, period | {start}〜{end}({n}日間) |
| Day or hour toggle | 日別・時間別 |
| Daily statistic, heading | 1日の代表値 |
| Daily statistic, options | 日最大ネット潮流・日最小ネット潮流・日平均 |
| Daily statistic, help: peak forward flow | その日、ネット潮流が最も大きくなる時刻の値です。順潮流のピークの大きさと時刻の把握に使います。その日のすべての時間帯でネット潮流が負の場合は、この値も負になります。そのような日は、ネット潮流が最も大きく負になる時刻を示す日最小ネット潮流をご覧ください。 |
| Daily statistic, help: lowest net flow | その日、ネット潮流が最も小さくなる時刻の値です。負になることがあります。その配変の太陽光発電が需要を上回る時間帯のほか、推計の総需要が負になる配変もあります。下の注記をご覧ください。 |
| Daily statistic, help: daily mean | その日の平均値です。1日を通したエネルギー量の把握に使います。 |
| Hourly view, note | {date} {hh}時 |
| Playback button | 再生 |
| Pause button | 一時停止 |
| Playback speed | 速度:遅い・標準・速い |
| Custom-area total, button | 範囲を描いて集計 |
| Custom-area total, instruction | 地図上をドラッグして範囲を描きます。中心点が範囲内にあるメッシュを集計します。 |
| Custom-area total, empty | 描いた範囲に、値のあるメッシュがありません。 |
| Custom-area total, result rows | 合計・平均・中央値・最小/最大 |
| Custom-area total, footnote | 中心点が範囲内にあるメッシュを対象にしています。どのような形の範囲でも同じ方法で集計します。 |
| Utility borders, toggle | エリアの境界 |
| Search, placeholder | 配変名・市区町村名で検索 |
| Search, no result | その名前の配変・市区町村は見つかりません。 |
| Search, placeholder, substation only | 配変名で検索 |
| Search, no result, substation only | その名前の配変は見つかりません。 |
| Search, placeholder, name, code or municipality | 配変名・コード・市区町村名で検索 |
| Search, no result, name, code or municipality | その名前・コード・市区町村に当たる配変は見つかりません。 |
| Search, municipality match | {municipality}の配変 |
| Search, municipality match, with area | {municipality}({area})の配変 |
| Search, municipality match, more rows | ほかに{n}件の配変があります。台帳にはすべて載っています。 |
| Search, no service area | この配変は台帳にありますが、この地図には推定供給区域がありません。 |
| Hover, unit line | {unit name}・{aggregation unit} |
| Hover, value line | {time}のネット潮流 {value} MW |
| Hover, no series | 系列なし。この区域は色を付けていません。潮流がゼロという意味ではありません。 |
| Time series panel, heading | {area name}の時間別推移 |
| Time series, absolute or relative | 実量(MW)・年平均比(%) |
| Time series, relative help | 各値を、同じエリアの年平均で割った値です。規模の大きいエリアに引きずられずに、エリア間比較ができます。 |
| Time series panel, heading, no area picked | エリア別の時間別ネット潮流。 |
| Time series, relative axis note | 各エリア自身の2024年度の年平均に対する百分率です。100が年平均です。時間バーで選んだ日を中心とする7日間を表示します。年度の初めと終わりの近くでは、期間を年度内に収めるため、選んだ日が中央になりません。 |
| Time series, relative not meaningful | {area name}は年平均比を表示しません。年平均との比に意味がないためです。実量の線は表示しています。 |
| Time series, relative help, rule | 年平均が0以下のエリアと、年平均が毎時の値の絶対値の最大の10分の1より小さいエリアは、年平均比の線を表示しません。 |
| Time series, area line basis | 各線は、そのエリアの台帳に載る配変の推計値を時刻ごとに合計したものです。エリア間で形を比べるための線で、整合性の確認に示すエリアの合計値ではありません。 |
| Negative-demand note | 一部の配変では、推計の総需要が負になる時間帯があります。潮流の実測がある配変では、実測の潮流が逆向きになり、それが推計に引き継がれたことが原因です。それ以外の配変では、実測のある配変の波形が引き継がれた可能性が高いものの、確認はできていません。太陽光発電は主な原因ではありません。この時間帯は補正せず、そのまま集計しています。 |
| Negative-demand note, tail | これらの配変を合計する単位には、これらの時間帯も含まれます。 |
| Status, series not read | 時間別の値を読み込めませんでした。ページを再読み込みしてください。 |
| Status, needs a standard browser | 時間別の値は、標準的なブラウザで読み込まれます。 |
| Values notice | 値はすべて2024年度の推計による試算値で、公表値ではありません。 |
| Values notice, display rounding | 表示は有効数字3桁で、保存されている値は丸めていません。 |
| Validation line | 推計は東京エリアのみで実測値により標定しています。そこで求めた負荷率(各エリアの産業・世帯構成による固定の補正を掛けたもの)と、合計した水準を東京の実測の合計に合わせる水準整合係数を全エリアに適用しているため、各エリアの水準はこの東京の2つの定数に基づいています。推計に使う配変の位置は、東京エリアの大半の配変では研究室の所有するファイルによるもので、その出所は確認中です。他の多くの配変では、利用条件が見つからない第三者のウェブ地図によるものです。それ以外は公開データ(公開されている潮流を含む)だけで作成しています。実測と照合できた配変は一部で、大半は未検証です。時間別・日別の精度は示していません。 |
| Levels note | 東京エリア以外の水準は、東京で求めた2つの定数に基づいています。各エリアの固定の補正を掛けた負荷率と、水準整合係数です。この補正の入力は、現在は作り直すことも確かめることもできず、作り直す時期も決まっていません。 |
| Source line | 出典:本プロジェクトによる2024年度の推計(試算) |
```

## Open before it ships

- **The 95th-percentile cap** is a build parameter, not a published figure. It stays as text
  ("95th percentile") only if Platform keeps that cap. If the cap changes, the line changes with it.
- **The validation line** is the account's "How to say it on a page" text, first as merged in [Zetrach-Solution/power-grid-dt-history#274](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/274)
  and revised on 2026-10-17 to name the closure factor (grid-0.2.0 audit, S6). When the account
  changes, the line follows it.
- **Prefecture** as an aggregation unit is in the studio but not in the proposal's row for this view
  (estimated service area, municipality, 500 m cell). It is included here because the studio
  already computes it at no extra cost. Drop it if Platform keeps to the three units.
- **Claims:** the view states no accuracy and no figure, so its claims are the validation
  account's. Route: Validator, then Reviewer, then the Lead (D55).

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
