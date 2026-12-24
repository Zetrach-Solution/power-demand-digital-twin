# Copy: the grid workbench's shell, Overview and caveat

Product manager, 2026-10-22, for the Product Designer's information architecture and the Product Engineer's `web/`
(grid-0.6.0; Lead direction `PGDT_state/lead/direction_grid-0.6.0_ui_2026-10-22.md`; brief
`PGDT_state/pm/grid_web_brief.md` section 2). It holds the module names, the Overview's task cards,
the top bar's labels, and the caveat that replaces the internal-preview banner (footer, About, run label). The new terms (overview,
module, task card, analysis, duration curve, supply-demand balance, investment analysis) are in `docs/GLOSSARY.md`
first.

**What this file reuses rather than repeats.** The navigation entries for the register, the validation account and
About keep their rows in `shell.md` (`Shell, navigation, register`, `Shell, navigation, validation account`,
`Shell, navigation, about`), as do the navigation's own label (`Shell, navigation, label`) and the language switch.
`Shell, navigation, map` and `Shell, navigation, PV grid` belong to the grid-0.5.x shell and retire when grid-0.6.0
ships; the workbench uses the module rows below. The opening-finding rows and the first-screen check line stay in
`grid-web.md`.

**Rules the text follows.**
- No figure is typed. `{run}` is the label of the estimate run in the shared store, filled by the build or the API,
  never from config, and shown on internal builds only.
- **The caveat does not say "not a published figure".** In the glossary a published figure is the project's own
  figure with a key in `docs/key_numbers.json`, so the phrase would deny the project's own headline. The caveat says
  what the values are not in the glossary's other terms: not measurements, and not figures published by the utilities
  (the glossary's "published (by a utility)").
- The caveat does not say "public data only" (rule in `shell.md`); the validation line and the account say what the
  estimate is built from.
- **The caveat restates the validation account** ("Published flow": where a utility publishes the hourly flow of a
  transformer or line, the estimate uses it, in every area). It does not deny that some values rest on measured flow,
  and it holds for a series at each of the three series bases (Validator, 2026-10-22). PV is estimated everywhere.
- A task card names a task and the module that does it. It states no result and no figure. There is a card only for a
  task the release can do; a card whose function is not built yet is not shown.
- "Reverse-flow hours" is written as hours with net flow below zero, the glossary's term, and only among the counted
  substations (glossary row in [Zetrach-Solution/power-grid-dt-history#787](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/787)), because per substation those hours include the negative-demand defect. For a
  substation outside the counted set the analysis refuses and says why (Validator, 2026-10-22).
- The orientation strip's `{date}` values are the sources' checked and built dates, from the build, one pair per source group.
- **Navigation by task** ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) point 5, `docs/design/spec-navigation-by-task.md`). The rail has five entries: Overview,
  Headroom map, Net-flow analysis, Data and Documentation, each a glossary term. An entry is drawn only when its page has
  content. The tabs reuse rows that already have a home: Data's register tab is `Shell, navigation, register`, and
  Documentation's About tab is `Shell, navigation, about` (`shell.md`). The accuracy panel by area is Monitoring's
  Validation tab, "Monitoring, tab, validation"; `Shell, navigation, validation account` names the full validation account
  once that is published, and the glossary keeps the two apart. "Documentation, validation pending" is shown only after a
  redirect from the old validation route: it says that the full account is not published yet and points to the
  Validation tab, so it is true beside that tab (Validator, 2026-11-10), and it makes no claim about what is checked. Documentation's tabs are, in this order, About, Method and Sources and terms, and `/docs` opens on About
  (Designer, [#306](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/306), 2026-11-11). Data's tabs are Register and Download.
- **The Overview runs from overview to functions to disclosure** (the project lead's feedback of 2026-11-11, [#306](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/306);
  [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 19). Under the function cards there are two groups of links, each a chip that opens the tab that holds it.
  No chip is drawn for a tab without content. The groups reuse rows that already have a home, so a page and the link to
  it never read differently:
  - **"Navigation, data"** heads the first group, with `Shell, navigation, register` and "Data, tab, download";
  - **`About, heading`** (`shell.md`) heads the second, with `Shell, navigation, about`, "Documentation, tab, method"
    and "Documentation, tab, sources and terms".
- **The About tab** draws `shell.md`'s member rows: what this is (the member text), sources, method, basemap and
  borders, and how to use. It does not draw the data console rows, which describe the data team's own site, or the
  glossary rows, since no glossary page exists yet.
- **The third-party notices link** sits in the Sources and terms tab, beside the map's basemap credit and the
  tile-source note, since a licence notice is a terms-and-credits line (Designer, confirmed 2026-11-14). "Documentation,
  sources and terms, notices link" is a plain link to the page's THIRD_PARTY_NOTICES.txt ([Zetrach-Solution/power-grid-dt-history#1422](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1422)), which holds the
  licence text of each open-source package bundled in the page; it opens in the same tab. It is not furniture and is
  not on the map or in the rail. It names software only; the data's sources and terms are the tab's table.
- "Layer, no time axis" goes on a layer that is a single snapshot, such as certified PV capacity; `{date}` is the
  source's as-of date.

## Modules

| Key | EN |
|---|---|
| Navigation, overview | Overview |
| Navigation, headroom map | Headroom map |
| Navigation, net-flow analysis | Net-flow analysis |
| Navigation, data | Data |
| Navigation, documentation | Documentation |
| Data, tab, download | Download |
| Documentation, tab, method | Method |
| Documentation, tab, sources and terms | Sources and terms |
| Documentation, sources and terms, heading | The sources of the register, the estimate and the map's layers |
| Documentation, sources and terms, scope | Not every source is public, and not every source's terms of use were found. Each row says which. |
| Documentation, sources and terms, notices link | Licences of the open-source software in these pages |
| Documentation, validation pending | The full validation account is not published yet. The Validation tab shows the comparison with measurements, by area. |

JA UI copy:

```text
| Navigation, overview | 概要 |
| Navigation, headroom map | 接続余地マップ |
| Navigation, net-flow analysis | ネット潮流の分析 |
| Navigation, data | データ |
| Navigation, documentation | 資料 |
| Data, tab, download | ダウンロード |
| Documentation, tab, method | 推計方法 |
| Documentation, tab, sources and terms | 出典と利用条件 |
| Documentation, sources and terms, heading | 台帳、推計、地図の図層のもとになっている出典 |
| Documentation, sources and terms, scope | すべての出典が公開されているわけではなく、すべての出典の利用条件が見つかっているわけでもありません。どちらに当たるかは各行に記載しています。 |
| Documentation, sources and terms, notices link | このページで使っているオープンソースソフトウェアのライセンス |
| Documentation, validation pending | 検証の説明の全体はまだ公開していません。「検証」タブには、エリア別の実測との照合を示しています。 |
```

## Top bar

"Top bar, estimate release" is internal-only, like the run label: a member build shows no estimate version and no
run id, so its top bar has the period only (Lead's rulings, 2026-10-23).

| Key | EN |
|---|---|
| Top bar, period | Period |
| Top bar, estimate release | Estimate release |

JA UI copy:

```text
| Top bar, period | 期間 |
| Top bar, estimate release | 推計のリリース |
```

## Overview

- **Overview C, one sentence and four task cards** (the project lead's pick, [Zetrach-Solution/power-grid-dt-history#1370](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1370) comment 6849509637). "Overview, sentence"
  says what the site holds. `{stations}` is `stations.headline` and `{regions}` is `regions` from `docs/key_numbers.json`,
  never typed, and the sentence says "an estimate under development", as every member surface does. The four cards are
  buyer jobs, not a copy of the rail: "Overview card, headroom" opens `/map?layer=headroom`, "Overview card, below
  zero" opens `/map?layer=net`, "Overview card, stations" opens `/data/stations` and "Overview card, data files" opens
  `/data/download`. "Overview, heading", "Overview, intro", "Orientation, purpose", "Overview card, one substation"
  and "Overview card, compare series" retire when the Product Engineer's overview C ships: the live overview reads them
  until then, and a substation's series and the comparison move to the inspector.
- **One form for the build date** (pre-rehearsal walk, [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799), 2026-11-10). "Orientation, built" uses the same words in each
  language as the strip's "Finding, as of" and the card's "Card, estimate built" do, and `{date}` is the same
  long date in the page's language (2026-11-08 ruling on the strip), never an ISO date.

| Key | EN |
|---|---|
| Overview, heading | What you can do here |
| Overview, intro | Each card opens the part of the site that does it. |
| Orientation, purpose | Hourly estimates of net flow, total demand and PV for distribution substations across Japan's ten utility areas. |
| Orientation, checked | Checked {date} |
| Orientation, built | Estimate built {date} |
| Overview card, headroom | Screen each substation's indicative headroom for added load and added generation |
| Overview card, below zero | Among the counted substations, find those where net flow falls below zero, and at which hours |
| Overview card, one substation | See a substation's FY{fy} hourly series |
| Overview card, compare series | Compare net flow, PV and total demand for substations or an area |
| Overview, sentence | Indicative headroom and hourly estimates of net flow, PV and total demand for {stations} distribution substations in {regions} utility areas, FY{fy}, built from public data. An estimate under development. |
| Overview card, stations | Look up substations in the list, mark a size, and download the rows |
| Overview card, data files | Download the data files, one row per file, each with its build date and checksum |

JA UI copy:

```text
| Overview, heading | このサイトでできること |
| Overview, intro | カードを選ぶと、その機能のページが開きます。 |
| Orientation, purpose | 全国10エリアの配電用変電所について、時間別のネット潮流・総需要・太陽光発電を推計しています。 |
| Orientation, checked | 確認日 {date} |
| Orientation, built | 推計の作成日:{date} |
| Overview card, headroom | 配変ごとに、需要や発電を追加するときの接続余地の目安を見る |
| Overview card, below zero | 集計対象の配変のうち、ネット潮流が負になる配変とその時刻を探す |
| Overview card, one substation | 配変ごとに、{fy}年度の時間別の推移を見る |
| Overview card, compare series | 配変やエリアについて、ネット潮流・太陽光発電・総需要を並べて比べる |
| Overview, sentence | {regions}エリアの配変{stations}か所について、{fy}年度の時間別のネット潮流・太陽光発電・総需要の推計と、接続余地の目安を、公開データから作っています。開発中の推計です。 |
| Overview card, stations | 配変の一覧で探し、規模の印をつけて、その行をダウンロードする |
| Overview card, data files | 提供ファイルの一覧から、ファイルをダウンロードする(作成日とチェックサムつき) |
```

## Layers

| Key | EN |
|---|---|
| Layer, no time axis | This layer has no time axis: values as of {date}. |

JA UI copy:

```text
| Layer, no time axis | このレイヤーには時間軸がありません。{date}時点の値です。 |
```

## The caveat (replaces the internal-preview banner)

| Key | EN |
|---|---|
| Footer, caveat | Estimates by this project, built on the utilities' published flow where there is one, apart from the measurements held back for checking. PV, and everything the utilities do not publish, is estimated. |
| About, the estimate, caveat | Every value on these pages comes from this project's estimate for FY{fy}, hour by hour, for each distribution substation. Where a utility publishes the hourly flow of a transformer or line, the estimate uses it, in every area; the devices held back for checking are kept out. PV, and everything the utilities do not publish, is estimated. What has been compared with measurements, and what has not, is in the validation account. |
| Footer, line | This project's estimates for FY{fy}. |
| Footer, method link | How the estimates are made |
| Run label | Estimate {run}, FY{fy}, hourly. Built on the utilities' published flow where there is one, apart from the measurements held back for checking; PV and the rest are estimated. |

JA UI copy:

```text
| Footer, caveat | 本プロジェクトの推計値です。電力会社が潮流を公開している箇所では、検証のために取り置いている実測を除いてそれを用い、太陽光発電をはじめ、公開されていないものは推計しています。 |
| About, the estimate, caveat | これらのページの値はすべて、本プロジェクトによる{fy}年度の配変ごと・時間ごとの推計から来ています。電力会社が変圧器や送配電線の時間別の潮流を公開している箇所では、すべてのエリアで推計にそれを用いています。ただし、検証のために取り置いている機器は除いています。太陽光発電をはじめ、公開されていないものは推計しています。何を実測と照合し、何を照合していないかは、検証の説明に示しています。 |
| Footer, line | 本プロジェクトによる{fy}年度の推計値です。 |
| Footer, method link | 推計の作り方 |
| Run label | 推計{run}、{fy}年度、時間別。電力会社が公開した潮流がある箇所では、検証のために取り置いている実測を除いてそれを用い、太陽光発電などは推計しています。 |
```

## Method page

The Method tab of Documentation (`docs/design/spec-method-page.md`), sections 2, 4 and 6. Section 7 and the
share-of-hours sentence of section 4 ("Method, statistic, share of hours", the Validator's wording, 2026-11-07) are
the Validator's; sections 9 and 10 are not drawn.

- **Section 1 reuses the card's caveat line.** The screening sentence is `headroom.md`'s "Headroom, caveat, member,
  lead", so the page and the card read one source. There is no separate "Method, screening sentence" row.
- **No figure is typed.** The share of hours is `headroom.share_of_hours` in `docs/key_numbers.json`, filled as
  `{share}` into "Method, statistic, share of hours" exactly as into "Legend, headroom statistic": the bare number,
  with the percent sign and "at least" in the copy, so the page and the legend read the same.
- **The worked line is in words, not numbers.** The spec allows placeholders for capacity, flow and value. Filled from
  a substation's record they would show a station value on a page the public tier also reads, and filled by hand they
  would be typed figures. So the line states which way an export moves each side, which is the point a reader
  misses, and states no value.
- The rows use the glossary's terms: operating capacity, load headroom, reverse-flow headroom, estimated net flow,
  extra-high voltage and hyperscale data centre. Two of these rows are added to `docs/GLOSSARY.md` in the same
  change as the copy that uses them.
- **Section 9, licence and use, is not drawn.** No licence for internal and commercial use, and no named sign-off on
  the method, has been decided. The section gets rows when the project lead decides them.
- **Section 10, contact, is not drawn yet** (Reviewer, [Zetrach-Solution/power-grid-dt-history#1188](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1188)). No contact route exists, so a sentence pointing
  to one would point at nothing. When the route is decided the section gets its heading and one row, naming no
  organisation or person unless the project lead decides otherwise (Lead, 2026-11-07); it is not a form and collects no
  personal data.

| Key | EN |
|---|---|
| Method, formula, heading | How the value is formed |
| Method, formula | For each hour of FY{fy}, the headroom for added load is the substation's operating capacity less its estimated net flow, and the reverse-flow headroom, for added generation, is the operating capacity plus the estimated net flow, since net flow below zero is export. The operating capacity is the register's figure in MVA, read as MW. No allowance or adjustment factor is applied. |
| Method, formula, worked line | In an hour when the substation exports, its estimated net flow is below zero. Its headroom for added generation is then smaller than the operating capacity, and its headroom for added load is larger, because a new load would offset the export. |
| Method, statistic, heading | From the hours to one value |
| Method, statistic, share of hours | The value on the map is the headroom reached or exceeded in at least {share}% of the hours of FY{fy}, so it is the room the substation had in most hours, not in its best hour. The card also gives the median headroom, the number of hours shown as 0, and the lowest hour. |
| Method, statistic, sides | Each substation has two values, one for each side: headroom for added load, and reverse-flow headroom for added generation. The map shows one side at a time, chosen under "Headroom for". |
| Method, statistic, floor | In an hour when the estimated flow takes the headroom below zero, the headroom for that hour is shown as 0, and the card counts those hours. For added load that is a flow above the operating capacity; for added generation it is an export larger than the operating capacity. |
| Method, statistic, whole year | Every value is formed from all the hours of FY{fy}, never from part of the year. A substation that cannot be given one, for example because it has no operating capacity or no estimated series of its own, has no value, and its card says why. Headroom for added load is shown only where a published flow set the substation's level. |
| Method, use, heading | What it can screen |
| Method, data centre sentence | The value screens what connects to a distribution substation's feeders: small loads, loads at the edge of the network, and battery charging. A hyperscale data centre connects at extra-high voltage, to the network that feeds the distribution substations rather than to their feeders, so this value cannot screen it. |

JA UI copy:

```text
| Method, formula, heading | 値の求め方 |
| Method, formula | {fy}年度の各時間について、需要の余地は配変の運用容量から推計したネット潮流を引いた値、逆潮流の余地(発電の追加の余地)は運用容量に推計したネット潮流を足した値です。ネット潮流が負の値は逆潮流を表します。運用容量は台帳のMVAの値をMWとして扱っています。裕度や補正の係数は掛けていません。 |
| Method, formula, worked line | 配変が逆潮流になっている時間は、推計したネット潮流が負になります。このとき発電の追加の余地は運用容量より小さく、需要の追加の余地は運用容量より大きくなります。新たな需要が逆潮流を打ち消すためです。 |
| Method, statistic, heading | 時間ごとの値から一つの値へ |
| Method, statistic, share of hours | 地図に示す値は、{fy}年度の時間の{share}%以上で確保される余地です。最も余地が大きい時間の値ではなく、多くの時間で確保できた余地を表します。カードには、余地の中央値、0として示した時間数、推計で最も小さい時間の値も示します。 |
| Method, statistic, sides | 配変ごとに、需要の余地と、発電の追加に対する逆潮流の余地の2つの値があります。地図には「余地の対象」で選んだ一方を示します。 |
| Method, statistic, floor | 推計潮流によって余地が負になる時間は、その時間の余地を0として示し、その時間数をカードに示します。需要の追加では潮流が運用容量を上回る時間、発電の追加では逆潮流が運用容量を上回る時間がこれにあたります。 |
| Method, statistic, whole year | どの値も{fy}年度のすべての時間から求めており、一部の期間だけから求めた値はありません。運用容量がない、自前の推計系列がないなどの理由で値を求められない配変には値を示さず、理由をカードに示します。需要の余地は、公開された潮流で水準が決まっている配変にだけ示します。 |
| Method, use, heading | この値で確かめられること |
| Method, data centre sentence | この値で目安を確かめられるのは、配電用変電所から出る配電線に接続するものです。小規模な需要、系統の末端の需要、蓄電池の充電がこれにあたります。ハイパースケールのデータセンターは、配電線ではなく、配電用変電所に送電する上位の特別高圧の系統に接続するため、この値では確かめられません。 |
```

## Method page, trust

Section 7 of `docs/design/spec-method-page.md`. **The Validator's words** (draft of 2026-11-08,
`PGDT_state/validator/method_trust_rows_draft_2026-11-08.md`); the PM set them in this file's form.

- **Every figure is a key-numbers row**, filled as a slot and never typed: `{headline}` is `stations.headline`;
  `{compared}`, `{areaTotal}`, `{notValidated}` and `{noTier}` are `tiers.register.total.T1`, `.T2`, `.T3` and `.none`;
  `{within}` is `capture_fy2024.within_10pct`; `{areas}` is `regions`; `{lower}` and `{upper}` are
  `capture.tolerance_lower_pct` and `capture.tolerance_upper_pct`. The four tier counts are on the register basis and
  sum to the headline. A row whose slot is not published is not drawn.
- **Per-area figures are in the accuracy panel's own rows** ("Method page, accuracy by area" below), each with its own n
  and the calibration-area mark.
- **No hourly or daily claim for one substation** (decision 0004 point 3), said in words; no comparison with the
  utilities' available capacity, said as not claimed.
- No row names a station, shows a held-back measurement, or ranks areas or substations.
- The JA uses the glossary's terms: calibration area, not yet validated, compared with measurements, checked
  against the area total, validation tier, available capacity, load factor and closure factor, and the footer's
  wording for measurements held back for checking.

| Key | EN |
|---|---|
| Method, trust, heading | How far it can be trusted |
| Method, trust, tiers | Of the {headline} substations in the register, {compared} are compared with their own measurement, {areaTotal} are checked only against their area's total, and {notValidated} are not yet validated. {noTier} have no validation tier yet. |
| Method, trust, calibration area | Nearly all of the substations compared with their own measurement are in the Tokyo area, where the estimate was calibrated, so for them the comparison is not independent of the calibration. Elsewhere the estimate uses no measurement that it is checked against, but its levels there rest on two constants fitted in Tokyo, the load factor and the closure factor. |
| Method, trust, area totals | After the estimate is made, each area's total for the year is compared with the published statistic for that area's distribution demand. {within} of {areas} areas are within the band of {lower} to {upper} percent of it. The comparison is made for every area and bears on the area's total, not on any one substation. The tiers above count a substation as checked against the area total only in the areas where that comparison is the validation on record for its substations. The statistic is never an input to the estimate. |
| Method, trust, not claimed | No claim is made yet about how close the estimate is for one substation in one hour or one day. Those scores are computed, but they have not been approved for claims. Nor is any claim made about agreement with the utilities' own published available capacity. |
| Method, trust, held back | Measurements held back for checking are never shown, and no substation whose measurement is held back is named. |

JA UI copy:

```text
| Method, trust, heading | どこまで信頼できるか |
| Method, trust, tiers | 台帳の{headline}か所の配変のうち、{compared}か所は自身の実測と照合し、{areaTotal}か所はエリア合計とのみ照合しています。{notValidated}か所は未検証で、{noTier}か所にはまだ検証区分がありません。 |
| Method, trust, calibration area | 自身の実測と照合している配変のほとんどは、標定区域である東京エリアにあります。そのため、これらの配変の照合は標定から独立していません。ほかのエリアでは、照合に使う実測を推計に使っていませんが、そこでの推計の水準は、東京で求めた2つの定数(負荷率と水準整合係数)に基づいています。 |
| Method, trust, area totals | 推計を作った後で、各エリアの年間の合計を、そのエリアの配電需要について公表されている統計と比べています。{areas}エリアのうち{within}エリアは、その統計の{lower}%から{upper}%の範囲にあります。この比較はすべてのエリアで行っており、確かめているのはエリアの合計で、個々の配変ではありません。上の区分で「エリア合計とのみ照合」とするのは、この比較が配変の検証として記録されているエリアの配変だけです。この統計を推計に使うことはありません。 |
| Method, trust, not claimed | 一つの配変の1時間、または1日について、推計がどれだけ近いかは、まだ主張していません。その採点は計算していますが、主張に使うことは承認されていません。電力会社が公表している空容量との一致についても、主張していません。 |
| Method, trust, held back | 検証のために取り置いている実測は表示せず、実測を取り置いている配変の名前も示しません。 |
```

## Method page, accuracy by area

The area-level accuracy panel ([Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 18). **The claims are the Validator's** (`PGDT_state/validator/accuracy_panel_claims_2026-11-10.md`):
the four sentences on what each block covers and on the unit are theirs, and the PM set the rest in the same words.
The row names say "covers" for what the Validator calls the basis, because "basis" is a risk word in
`dt/core/disclosure_rules.py`; the text is unaffected.

- **Every figure is a key-numbers row, filled as a slot and never typed.** For the area in a cell: `{n}`, `{r}` and `{cvrmse}` are
  `validation_panel.whole_station.<AREA>` or `validation_panel.partial.<AREA>` (`n`, `r_median`, `cv_rmse_median`); `{median}`,
  `{min}`, `{max}` and `{months}` are `validation_panel.monthly_ratio.<AREA>` (`median`, `min`, `max`, `n_months`); `{threshold}` is
  `validation_panel.min_for_median`; `{ratio}` is `capture_fy2024.by_region.<AREA>`; `{lower}` and `{upper}` are
  `capture.tolerance_lower_pct` and `capture.tolerance_upper_pct`. In the header, `{n}`, `{m}` and `{nTokyo}` are computed in code
  from the published per-area rows (the sum of the whole-station `n`, the number of areas where it is above 0, and TEPCO's `n`);
  `{nPartial}` is the sum of the partial `n`. Neither sum is added to the other or to anything else. A cell whose slot is not
  published is not drawn.
- **Each block is a definition list** (`docs/design/spec-accuracy-panel.md`): its covers row first, then each "Accuracy, label, ..."
  row as a term with its figure as the value, so the figures never read as a sentence. The whole-station and partial blocks show
  substations compared (`{n}`), median `{r}` and median `{cvrmse}`; the monthly-ratio block its `{median}` and its range ("Accuracy,
  value, range"); the area-total block the capture (`{ratio}`) and the band ("Accuracy, value, band"). The labels use the metric
  names of `canonical.metric_catalog` (waveform correlation r, CV-RMSE, distribution capture) and the glossary's "tolerance band".
  A block with no figure says why; it is not hidden.
- **Which row a cell shows** comes from the key, never from a list typed in the page: "Accuracy, no station-level truth" where
  `validation_panel.station_level_truth.<AREA>` is false; "Accuracy, no whole-station comparison" where the whole-station `n` is 0;
  "Accuracy, count only" where `n` is above 0 and below `{threshold}`; the labelled values otherwise. In the partial block,
  "Accuracy, no partial comparison" where the area has station-level truth and no partial `n`. "Accuracy, small count" is
  drawn in bold beside a whole-station or partial `n` that is at or above `{threshold}` and below `validation_panel.small_count_below`
  (the Validator's ruling of 2026-11-10; a Platform key row next to `min_for_median`), plain and bold, with no colour
  that grades. The line is drawn only from that row; until it is published, the line is not drawn. "Accuracy, calibration area" is
  drawn where `validation_panel.calibration_area.<AREA>` is true, and that area's figures are never set beside another area's as
  like with like.
- **The panel is on Monitoring's Validation tab** (`docs/design/spec-accuracy-panel.md`, [Zetrach-Solution/power-grid-dt-history#1250](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1250);
  `docs/design/spec-monitoring.md`, [#318](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/318)), labelled "Monitoring, tab, validation". Each block has its own covers row, the area total's included.
- **Partial figures have their own block,** heading and basis. They are never on the same axis, table or colour scale as the
  whole-station ones.
- **No verdict word** (accurate, precise, reliable, good, poor, validated for a number of substations, verified, passes), no
  ranking, no sort by figure, no colour that grades a value, no pooled national figure, no station name or single station's score,
  no release name and no run id. "Method, trust, not claimed" stands for the hourly and daily claim.
- **The year's area total is shown outside the band in words, not in colour:** "Accuracy, area total, outside the band" is drawn
  where `{ratio}` is outside `{lower}` to `{upper}`.
- The JA uses the glossary's terms: compared with measurements, checked against the area total, calibration area, ground truth,
  partial truth and tolerance band. "Capture" has no JA term, so the JA names what is compared instead.

| Key | EN |
|---|---|
| Accuracy, heading | Comparison with measurements, by area |
| Accuracy, scope | FY2024, every hour; an estimate under development. |
| Accuracy, header, whole-station | Compared with their own measurement over the year: {n} register substations in {m} areas, {nTokyo} of them in the Tokyo area. |
| Accuracy, header, partial | Compared with a measurement of part of their flow: {nPartial} register substations, not added to the count above. |
| Accuracy, whole-station, heading | Whole-station comparison |
| Accuracy, whole-station, covers | Register substations compared with their own measurement over the year. |
| Accuracy, partial, heading | Partial comparison |
| Accuracy, partial, covers | Register substations whose measurement covers only part of their flow. For these substations the figures are not comparable with the whole-station ones. |
| Accuracy, monthly ratio, heading | Monthly ratio to the area statistic |
| Accuracy, monthly ratio, covers | Every substation the estimate covers (the basis of the area capture), not the register basis. The ratio is of the estimate to the published statistic for the area's distribution demand (high and low voltage). |
| Accuracy, unit | CV-RMSE is the root-mean-square error in percent of the mean. |
| Accuracy, label, comparisons | Substations compared |
| Accuracy, label, median r | Median waveform correlation r |
| Accuracy, label, median CV-RMSE | Median CV-RMSE (%) |
| Accuracy, count only | {n} comparisons: fewer than {threshold}, so no median is shown. |
| Accuracy, count only_one | {n} comparison: fewer than {threshold}, so no median is shown. |
| Accuracy, label, monthly ratio median | Median monthly ratio |
| Accuracy, label, range | Range over {months} months |
| Accuracy, label, range_one | Range over {months} month |
| Accuracy, value, range | {min} to {max} |
| Accuracy, no station-level truth | No station-level truth for this area. |
| Accuracy, no whole-station comparison | No comparison with a whole station's measurement in this area. |
| Accuracy, no partial comparison | No comparison with a measurement of part of a station's flow in this area. |
| Accuracy, small count | Only {n} comparisons |
| Accuracy, small count_one | Only {n} comparison |
| Accuracy, calibration area | Calibration area: calibrated against measurements, not a blind estimate. The comparison here is not independent of the calibration. |
| Accuracy, area total, heading | The year's area total against the area statistic |
| Accuracy, area total, covers | Every substation the estimate covers in the area, summed over FY2024, against the published statistic for the area's distribution demand (high and low voltage). The statistic is never an input to the estimate. |
| Accuracy, label, capture | Distribution capture, FY2024 (%) |
| Accuracy, label, band | Tolerance band (%) |
| Accuracy, value, band | {lower} to {upper} |
| Accuracy, area total, outside the band | Outside the band of {lower} to {upper}%. |

JA UI copy:

```text
| Accuracy, heading | エリア別の実測との照合 |
| Accuracy, scope | 2024年度・全時間。開発中の推計です。 |
| Accuracy, header, whole-station | 自身の実測と年間を通じて照合した台帳の配変:{m}エリアの{n}か所(うち東京エリア{nTokyo}か所)。 |
| Accuracy, header, partial | 流れの一部だけを測った実測と照合した台帳の配変:{nPartial}か所。上の数には加えていません。 |
| Accuracy, whole-station, heading | 配変全体での照合 |
| Accuracy, whole-station, covers | 自身の実測と年間を通じて照合した、台帳の配変です。 |
| Accuracy, partial, heading | 部分的な照合 |
| Accuracy, partial, covers | 実測が流れの一部だけを測っている、台帳の配変です。これらの配変の値は、配変全体での照合の値とは比べられません。 |
| Accuracy, monthly ratio, heading | エリアの統計に対する月ごとの比 |
| Accuracy, monthly ratio, covers | 推計が対象とするすべての配変で、エリア合計の比較と同じ基準です。台帳の基準ではありません。比は、推計と、そのエリアの配電需要(高圧・低圧)について公表されている統計との比です。 |
| Accuracy, unit | CV-RMSEは、二乗平均平方根誤差を平均に対する百分率で表したものです。 |
| Accuracy, label, comparisons | 照合した配変の数 |
| Accuracy, label, median r | 波形相関 rの中央値 |
| Accuracy, label, median CV-RMSE | CV-RMSEの中央値(%) |
| Accuracy, count only | 照合{n}件:{threshold}件未満のため、中央値は示しません。 |
| Accuracy, label, monthly ratio median | 月ごとの比の中央値 |
| Accuracy, label, range | {months}か月の範囲 |
| Accuracy, value, range | {min}〜{max} |
| Accuracy, no station-level truth | このエリアには、配変ごとの真値がありません。 |
| Accuracy, no whole-station comparison | このエリアには、配変全体の実測との照合がありません。 |
| Accuracy, no partial comparison | このエリアには、流れの一部だけを測った実測との照合がありません。 |
| Accuracy, small count | 照合は{n}件のみ |
| Accuracy, calibration area | 標定区域:実測で標定済み。盲検の推計ではありません。ここでの照合は標定から独立していません。 |
| Accuracy, area total, heading | エリアの統計に対する年間のエリア合計 |
| Accuracy, area total, covers | 推計が対象とするエリア内のすべての配変の2024年度の合計を、そのエリアの配電需要(高圧・低圧)について公表されている統計と比べたものです。この統計を推計に使うことはありません。 |
| Accuracy, label, capture | 2024年度の配電捕捉(%) |
| Accuracy, label, band | 許容帯(%) |
| Accuracy, value, band | {lower}〜{upper} |
| Accuracy, area total, outside the band | 許容帯({lower}%〜{upper}%)の外です。 |
```

## Method page, inputs, criteria, freshness and PDF

Sections 3, 5 and 8 of `docs/design/spec-method-page.md`, and the PDF's two rows. Section 7 (trust) is the
Validator's and has no rows here.

- **Section 3 names the inputs and points to the source list. It does not restate the list.** The spec asks for
  each input's source, as-of date and licence, read from the build's provenance record. A member response carries no
  provenance block (`dt/api/disclose.py`), and the per-source dates and terms already live in `register-sources.md`.
  So the rows say what each input is, and "Method, inputs, sources" points to the Sources and terms tab. That row is
  drawn only once the tab has content. `{built}` is the build date, as in "Card, estimate built".
- **Section 5 is two lists, one row per item, never collapsed.** The items follow the caveat's own words ("Headroom,
  caveat, member" in `headroom.md`) and the glossary's terms, including the new rows for fault level and connection
  queue.
- **Section 8 shows the build date, not a release.** The spec names the release version. A member build shows no
  estimate version and no run id (Lead's rulings, 2026-10-23), so the page gives the build date and says that it moves
  with each rebuild. An internal build may add the run label (`Run label`), as elsewhere.
- **The PDF's footer carries the build date, not a release, for the same reason.** The file name pattern is the
  build's, not copy. Its first page opens with section 1, so the screening sentence is on it.
- **The map's colours have their own section** (the Designer's legend-compaction ruling, 2026-11-18). Its heading
  is "Method, map colours, heading"; its body is "Legend, finer near zero" in `workbench-controls.md`, unchanged,
  so the sentence has one row wherever it is shown. The legend's "How to read this map" link leads to the section's
  anchor, and the page draws the section only where the heading is served. The heading starts with "How", as the
  page's other headings do, and has no full stop.

| Key | EN |
|---|---|
| Method, inputs, heading | What it is built from |
| Method, inputs, capacity | Operating capacity: each substation's filed operating capacity, from the register. |
| Method, inputs, net flow | Estimated net flow: this project's estimate of FY{fy}, hour by hour, for each substation, built {built}. |
| Method, inputs, map | The map: the basemap and borders credited in the map's corner. |
| Method, inputs, sources | Every recorded source, with the date it was read and its terms of use, is listed under "Sources and terms", which also names any input whose source is not recorded. |
| Method, criteria, heading | What it checks, and what it does not |
| Method, criteria, included, heading | Included |
| Method, criteria, included, transformer | The thermal limit of the substation's transformers, at the substation |
| Method, criteria, excluded, heading | Not included |
| Method, criteria, excluded, lines | The thermal limits of lines |
| Method, criteria, excluded, feeder | Anything at feeder level |
| Method, criteria, excluded, voltage | Voltage |
| Method, criteria, excluded, protection | Protection |
| Method, criteria, excluded, fault level | Fault level |
| Method, criteria, excluded, N-1 | Loss of a circuit (N-1) |
| Method, criteria, excluded, upstream | Limits upstream of the substation |
| Method, criteria, excluded, queue | Capacity already reserved in the utility's connection queue |
| Method, freshness, heading | How current it is |
| Method, freshness | The values are for FY{fy}, from the estimate built {built}. Each rebuild changes this date, so a value copied from an earlier build can differ from today's. |
| Method, map colours, heading | How to read the map's colours |
| Method, PDF, download | Download as PDF |
| Method, PDF, footer | Indicative headroom: how it is made · estimate built {built} · page {page} of {pages} |

JA UI copy:

```text
| Method, inputs, heading | 使っているデータ |
| Method, inputs, capacity | 運用容量:台帳に記録した各配変の運用容量です。 |
| Method, inputs, net flow | 推計したネット潮流:本プロジェクトによる{fy}年度の配変ごと・時間ごとの推計です({built}作成)。 |
| Method, inputs, map | 地図:地図の隅に出典を示している背景地図と境界です。 |
| Method, inputs, sources | 記録のあるすべての出典を、読み込んだ日と利用条件とともに「出典と利用条件」に一覧しています。出典が記録されていない入力も、そこに記載しています。 |
| Method, criteria, heading | 確かめていること、確かめていないこと |
| Method, criteria, included, heading | 含むもの |
| Method, criteria, included, transformer | 配変の変圧器の熱容量(配変の地点で) |
| Method, criteria, excluded, heading | 含まないもの |
| Method, criteria, excluded, lines | 線路の熱容量 |
| Method, criteria, excluded, feeder | 配電線単位の制約 |
| Method, criteria, excluded, voltage | 電圧 |
| Method, criteria, excluded, protection | 保護 |
| Method, criteria, excluded, fault level | 短絡容量 |
| Method, criteria, excluded, N-1 | 1回線故障(N-1) |
| Method, criteria, excluded, upstream | 上位系統の制約 |
| Method, criteria, excluded, queue | 電力会社への接続の申込みですでに確保されている容量 |
| Method, freshness, heading | データの鮮度 |
| Method, freshness | 値は{fy}年度のもので、{built}に作成した推計から来ています。作り直すたびにこの日付が変わるため、以前に写した値が今の値と異なることがあります。 |
| Method, map colours, heading | 地図の色の読み方 |
| Method, PDF, download | PDFでダウンロード |
| Method, PDF, footer | 接続余地の目安の推計方法・{built}作成の推計・{page}/{pages}ページ |
```

## Station series export, file

The text of the member file of estimated hourly series (requirement `docs/product/proposals/station-level-export.md`,
design note [Zetrach-Solution/power-grid-dt-history#1191](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1191), with the Validator's parts as agreed there on 2026-11-08). The route reads these rows; nothing in
the file is typed.

- **The file says "estimated" wherever it names a value** (Validator, [Zetrach-Solution/power-grid-dt-history#1191](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1191) point 2). It carries estimated net flow,
  estimated total demand and estimated PV, in the glossary's terms, and no measured value. The column names are fixed
  in code, in English and the same in both languages, so a member's script reads either file: `station_key`,
  `hour_jst`, `estimated_net_mw`, `estimated_total_demand_mw`, `estimated_pv_mw`, then `basis`. The names live in
  this row and in `dt/api/series_export.py`; a change to one is a change to the other in the same PR.
- **The basis marker is the only designation column, and it is a code** (Lead's decision B on [Zetrach-Solution/power-grid-dt-history#1205](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1205)). The validation
  tier and the held-back designation, which [Zetrach-Solution/power-grid-dt-history#1191](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1191) rule 5 allows, follow once a member-safe read model carries them,
  with their rows then. `basis` holds the stored English code, the same in both languages and the same as in the
  headroom file, so a script reads either file; the columns row gives its two values and what they mean in the
  reader's language, in the words of `headroom.md`'s basis marker rows.
- **Every substation marked "Model estimate" is explained once, in the header** (Validator, [Zetrach-Solution/power-grid-dt-history#1191](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1191) point 4). Its net
  series is exported as the card draws it; the sentence says what its level rests on, in the words of the method
  page's calibration-area row.
- **An hour with no value is an empty cell, never a zero, and the header counts them for each variable** (Validator,
  [Zetrach-Solution/power-grid-dt-history#1191](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1191) point 5).
- **Counts are on the register basis, from the request and the file.** `{stations}`, `{rows}`, `{count}`,
  `{no_series}`, `{net}`, `{demand}` and `{pv}` are counted by the route; `{built}` is the build date. A substation is
  left out only when it has no series of its own: one with no operating capacity filed is exported like any other
  (the project lead, 2026-11-13).
- **The footer is one line** (redesign brief S4, 2026-11-09): "Footer, line" and "Footer, method link", which opens the
  Method page. The longer "Footer, caveat" is no longer in the footer; what it adds (published flows used where there
  are any, measurements held back for checking, PV and the rest estimated) is said on the Method page, in "Method,
  trust, held back" and the inputs section, and in About. "Footer, caveat" stays for the places that still read it.
  **The method link is drawn wherever the line is** (the Validator's condition, 2026-11-10): the line alone is enough
  only because the link reaches what it leaves out. It does not say "public data" (the rule near the top of this file, and `shell.md`'s).
- **The caveat is the workbench's "Footer, caveat"**, shown as it is. The terms line is the default of the
  requirement until the project lead decides the licence; it is the more restrictive reading and can be reversed.

| Key | EN |
|---|---|
| Series export, title | Estimated hourly values for FY2024, for each distribution substation, from an estimate under development built {built}. They are estimates, not measurements. |
| Series export, columns | One row for each substation and hour. station_key is the substation's key in the register, and hour_jst is the start of the hour in Japan time. estimated_net_mw is the estimated net flow, estimated_total_demand_mw the estimated total demand and estimated_pv_mw the estimated PV output, all in MW. basis is the substation's basis marker, written as a code in every language: "built on a published flow", or "model estimate" (see below); it is empty where none is recorded. |
| Series export, sign | A net flow above zero is forward flow, power flowing down through the substation to its customers. A net flow below zero includes reverse flow, where local PV exceeds local demand. |
| Series export, empty hours | An hour with no value is an empty cell, never a zero. Empty cells in this file: net flow {net}, total demand {demand}, PV {pv}. |
| Series export, model estimate | Substations marked "Model estimate" have no published flow to set their level. Their level rests on their equipment capacity and on two constants fitted in Tokyo, the load factor and the closure factor. Read their values as a model's, not as an estimate built on a published flow. |
| Series export, counts | Substations in this file: {stations}. Rows: {rows}. |
| Series export, left out | Left out of the request: {count}. With no series of their own: {no_series}. |
| Series export, terms | For the member's own use. Not to be redistributed. |

JA UI copy:

```text
| Series export, title | 2024年度の配電用変電所ごとの時間別の推計値です({built}作成の開発中の推計による)。実測値ではありません。 |
| Series export, columns | 1行が1つの配変の1時間です。station_keyは台帳での配変のキー、hour_jstはその時間の開始時刻(日本時間)です。estimated_net_mwは推計したネット潮流、estimated_total_demand_mwは推計した総需要、estimated_pv_mwは推計した太陽光発電の出力で、単位はいずれもMWです。basisは配変の根拠の区分で、どの言語でも英語の符号で書きます。"built on a published flow"は「公開された潮流に基づく」、"model estimate"は「モデルによる推計」(下記参照)を表し、記録がない場合は空欄です。 |
| Series export, sign | ネット潮流が正の値は順潮流で、配変を通って需要家へ向かう潮流です。ネット潮流が負の値には、地域の太陽光発電が地域の需要を上回る場合の逆潮流が含まれます。 |
| Series export, empty hours | 値のない時間は空欄とし、0とはしません。このファイルの空欄の数:ネット潮流{net}、総需要{demand}、太陽光発電{pv}。 |
| Series export, model estimate | 「モデルによる推計」と示した配変には、水準を決める公開された潮流がありません。その水準は、配変の設備容量と、東京で求めた2つの定数(負荷率と水準整合係数)に基づいています。その値は、公開された潮流に基づく推計ではなく、モデルの値として読んでください。 |
| Series export, counts | このファイルの配変の数:{stations}。行数:{rows}。 |
| Series export, left out | 求められたうち含めなかった配変:{count}。独自の系列がない:{no_series}。 |
| Series export, terms | 会員ご自身の利用に限ります。再配布はできません。 |
```

## Export file

The text of the file the substation export writes (`spec-station-grid.md`, Export point 6; [Zetrach-Solution/power-grid-dt-history#1190](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1190)). The route reads
these rows; nothing in the file is typed. Every file opens with this header block, or carries it in a sidecar where
Platform chooses one, the same for every file.

- **The header names the build date, the filters in force, the units, the caveat and the terms line**, in that order,
  and no run id, estimate version, release, tier note or basis marker (spec, acceptance E4). `{built}` is the build
  date, `{filters}` the filter chips as the grid shows them, joined as a list in the file's language, and `{share}` the
  share of hours from `docs/key_numbers.json`.
- **The list content** opens with "Export file, list, title", "Export file, filters" (or ", none"), "Export file, list,
  units", `headroom.md`'s "Headroom, caveat, member" and "Series export, terms". **The series content** opens with
  "Series export, title", "Export file, filters" (or ", none"), the rest of the "Series export" rows and "Series
  export, terms", so a file of one substation or one area from the card and a file from the list read the same.
- **"Export file, counts"** is the substations in the file, counted by the route.

| Key | EN |
|---|---|
| Export file, list, title | The substation list as shown, from an estimate under development built {built}. Headroom values are indicative estimates, not measurements. |
| Export file, filters | Filters in force: {filters}. |
| Export file, filters, none | Filters in force: none. |
| Export file, list, units | Operating capacity is each substation's filed value, in MVA read as MW. Each headroom value is the headroom reached or exceeded in at least {share}% of FY2024 hours, in MW. A substation with no headroom value has an empty cell, never a zero. |
| Export file, counts | Substations in this file: {stations}. |

JA UI copy:

```text
| Export file, list, title | 配変一覧の表示どおりの内容です({built}作成の開発中の推計による)。接続余地の目安の値は推計で、実測値ではありません。 |
| Export file, filters | 適用した絞り込み:{filters}。 |
| Export file, filters, none | 適用した絞り込み:なし。 |
| Export file, list, units | 運用容量は台帳に記録した各配変の値で、MVAの値をMWとして読んでいます。接続余地の目安の値は、いずれも2024年度の時間の{share}%以上で確保される余地(MW)です。接続余地の目安の値がない配変は空欄とし、0とはしません。 |
| Export file, counts | このファイルの配変の数:{stations}。 |
```

## Data files

The Data page lists the data files, one row per regularly published file (the project lead's pick B, [Zetrach-Solution/power-grid-dt-history#1370](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1370) comment
6849509637). Platform serves one entry per file: its scope, grain code, period, size, build and checksum. A new file is
a new row, not a new screen.

- **The member word is "data file" (glossary).** "Catalogue" stays off member pages, because the glossary and the
  internal data-platform page use it for the table catalogue.
- **Stored files only** (Lead, 2026-11-13). The page lists the files Platform stores, each with a real checksum and
  size: the register's hourly net flow, PV and total demand, and, once the lens merges, the same three by
  municipality and by prefecture. The two per-request exports (the substation list and the headroom file) are not
  here; they stay as the download buttons on their own pages.
- **Every column comes from the file's stable id**, which is variable, grain and covers, all served as codes; the
  words are copy. "What it holds" is keyed by the variable, "Covers" by the covers code, and "One row per" by the
  grain and covers together, because a lens file's grain (`area_hourly`) is the same for a municipality and a
  prefecture. A code with no row shows no words, and the file's row still shows. The keys carry the codes, so each
  column is one lookup.
- **"Period" is served as two dates** (`periodStart`, `periodEnd`). A period from 1 April to 31 March reads "Data files, period,
  fiscal year", with `{year}` the year of `periodStart`; any other reads "Data files, period, dates", with `{start}` and
  `{end}` as long dates in the page's language, as the build date is. Nothing is typed.
- **The build date is shown once**, above the list, as "Finding, as of" ("Estimate built {date}"), because the route
  serves `builtAt` once for the whole list. There is no per-row built column.
  "Built" is the build date.
- The terms line is `workbench.md`'s "Series export, terms", shown as it is.
- **The files carry no caveat or date of their own** (Validator, [Zetrach-Solution/power-grid-dt-history#1393](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1393)). They are served as raw bytes with no
  header, so the intro says the page's caveat and build date apply to every file.
- **"Covers" names the set, not a promise of completeness** (Validator, [Zetrach-Solution/power-grid-dt-history#1393](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1393)). Some register substations are
  empty on the published run, and the lens has units with no value or an incomplete value.

| Key | EN |
|---|---|
| Data files, heading | Data files |
| Data files, intro | One row per file. The caveat and the build date on this page apply to every file. |
| Data files, column, file | File |
| Data files, column, holds | What it holds |
| Data files, column, scope | Covers |
| Data files, column, row | One row per |
| Data files, column, period | Period |
| Data files, column, size | Size |
| Data files, column, checksum | Checksum (SHA-256) |
| Data files, download | Download {file} |
| Data files, none | No data files are provided yet. |
| Data files, period, fiscal year | FY{year} |
| Data files, period, dates | {start} to {end} |
| Data files, holds, net | Estimated net flow (MW) |
| Data files, holds, pv | Estimated PV (MW) |
| Data files, holds, demand | Estimated total demand (MW) |
| Data files, covers, register | Substations in the register |
| Data files, covers, municipality | Municipalities |
| Data files, covers, prefecture | Prefectures |
| Data files, row, station_hourly.register | Substation × hour |
| Data files, row, area_hourly.municipality | Municipality × hour |
| Data files, row, area_hourly.prefecture | Prefecture × hour |

JA UI copy:

```text
| Data files, heading | 提供ファイル |
| Data files, intro | 1ファイルにつき1行です。このページの注意書きと作成日は、すべてのファイルに当てはまります。 |
| Data files, column, file | ファイル |
| Data files, column, holds | 内容 |
| Data files, column, scope | 対象 |
| Data files, column, row | 1行の単位 |
| Data files, column, period | 期間 |
| Data files, column, size | サイズ |
| Data files, column, checksum | チェックサム(SHA-256) |
| Data files, download | {file}をダウンロード |
| Data files, none | 提供しているファイルはまだありません。 |
| Data files, period, fiscal year | {year}年度 |
| Data files, period, dates | {start}~{end} |
| Data files, holds, net | 推計のネット潮流(MW) |
| Data files, holds, pv | 推計の太陽光発電(MW) |
| Data files, holds, demand | 推計の総需要(MW) |
| Data files, covers, register | 台帳の配変 |
| Data files, covers, municipality | 市区町村 |
| Data files, covers, prefecture | 都道府県 |
| Data files, row, station_hourly.register | 配変×時間 |
| Data files, row, area_hourly.municipality | 市区町村×時間 |
| Data files, row, area_hourly.prefecture | 都道府県×時間 |
```

## Datasets

The Data page v3 lists the published datasets, one row each (`PGDT_state/design/data_platform_v3_2026-11-24/proposal.md`,
[#351](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/351)). A dataset's definition is its dbt source entry in `dbt/models/published/`; its `meta.dataset.copy` names the two rows
below, `<copy>, title` and `<copy>, summary`, so the Japanese title stays in this file (the language rule). The words are the
approved mock's, for the product manager to confirm.

- **The title names what the values are, in the glossary's terms**: net flow, PV, total demand, indicative headroom, register.
- **The summary is one line** that says what one value is, with no figure: the row's columns carry the unit, grain, period,
  areas and size, all counted from the file.
- A dataset that is not published has no rows here.
- **The page's own rows** (`Datasets, ...`) are the approved mock's words for the table, its four groups, the search, the chips and
  the format switch. The mock's version column and its per-area menu have no rows: slice 1 shows neither. A count, period, size
  or area number on a row is the route's, counted from the file, never typed here.
- **Data has two tabs, Download (`/data`, "Data, tab, download") and Register (`/data/stations`, `Shell, navigation, register`)**,
  so the station grid is one press away from the datasets. Where the `Datasets, ...` rows are not served, `/data` opens the grid; where
  the catalogue is not served, "Datasets, unavailable" stands with a link to the grid, so the page is never blank or a dead end.
- **"Datasets, packaging, zip, phone" replaces the download button on a phone** for a file packed as a ZIP: the hourly CSV files run to
  a few hundred megabytes, which a phone's browser holds in memory while it saves them. The Parquet files stay one press away.

| Key | EN |
|---|---|
| Dataset, estimated net flow, title | Estimated net flow by substation |
| Dataset, estimated net flow, summary | For each substation and hour: demand less the PV behind it |
| Dataset, estimated PV, title | Estimated PV by substation |
| Dataset, estimated PV, summary | Hourly output of the PV in each substation's service area |
| Dataset, estimated total demand, title | Estimated total demand by substation |
| Dataset, estimated total demand, summary | Hourly demand: net flow with the PV added back |
| Dataset, indicative headroom, title | Indicative headroom |
| Dataset, indicative headroom, summary | A screening bound on thermal capacity, from each substation's operating capacity and estimated net flow |
| Dataset, station register, title | Substation register |
| Dataset, station register, summary | Each substation's name, area, municipality, operating capacity and primary voltage |
| Datasets, count | {n} datasets |
| Datasets, search | Find a dataset: name, column or description |
| Datasets, group, all | All |
| Datasets, group, estimate | Estimates |
| Datasets, group, estimate, line | Values PGDT estimates from public data |
| Datasets, group, measured | Measured |
| Datasets, group, measured, line | Values the utilities and others publish, under their published names |
| Datasets, group, register and grid | Register and grid |
| Datasets, group, register and grid, line | Substations, their service areas and how they connect |
| Datasets, group, mesh | Mesh |
| Datasets, group, mesh, line | Official statistics by JIS grid square |
| Datasets, column, dataset | Dataset |
| Datasets, column, unit | Unit |
| Datasets, column, grain | Grain |
| Datasets, column, period | Period |
| Datasets, column, areas | Areas |
| Datasets, column, size | Size |
| Datasets, column, download | Download |
| Datasets, format | Format |
| Datasets, grain, substation-hour | Substation × hour |
| Datasets, grain, substation-year | Substation × fiscal year |
| Datasets, grain, substation | Substation |
| Datasets, period, fiscal year | FY{year} |
| Datasets, period, as of | As of {date} |
| Datasets, areas | {n} areas |
| Datasets, download, whole year | Whole year |
| Datasets, download, all rows | All rows |
| Datasets, download, name | Download {dataset}: {format}, {size} |
| Datasets, download, name, labelled | {label}: download {dataset}, {format}, {size} |
| Datasets, packaging, zip | ZIP, a CSV per area |
| Datasets, packaging, zip, phone | Too large for a phone: download it on a computer |
| Datasets, result | {shown} of {total} datasets |
| Datasets, no match | No dataset matches "{text}". |
| Datasets, clear search | Clear search |
| Datasets, unavailable | The datasets cannot be downloaded right now. Try again later. |
| Datasets, download, failed | The file could not be downloaded. Try again. |

JA UI copy:

```text
| Dataset, estimated net flow, title | 配変別 推計ネット潮流 |
| Dataset, estimated net flow, summary | 配変ごと1時間ごとの、需要から太陽光発電を差し引いた値 |
| Dataset, estimated PV, title | 配変別 推計太陽光発電 |
| Dataset, estimated PV, summary | 配変の区域にある太陽光発電の、1時間ごとの発電量 |
| Dataset, estimated total demand, title | 配変別 推計総需要 |
| Dataset, estimated total demand, summary | ネット潮流に太陽光発電を足し戻した、1時間ごとの需要 |
| Dataset, indicative headroom, title | 接続余地の目安 |
| Dataset, indicative headroom, summary | 配変の運用容量と推計ネット潮流から求めた、熱容量の目安 |
| Dataset, station register, title | 配変台帳 |
| Dataset, station register, summary | 配変ごとの名前・エリア・市区町村・運用容量・一次電圧 |
| Datasets, count | {n} のデータセット |
| Datasets, search | データセットを探す(名前・列・説明) |
| Datasets, group, all | すべて |
| Datasets, group, estimate | 推計 |
| Datasets, group, estimate, line | 公開データから PGDT が推計した値 |
| Datasets, group, measured | 実測 |
| Datasets, group, measured, line | 電力会社などが公開した値を、公開の名前のまま |
| Datasets, group, register and grid | 台帳と系統 |
| Datasets, group, register and grid, line | 配変とその区域、つながり |
| Datasets, group, mesh | メッシュ |
| Datasets, group, mesh, line | JIS の地域メッシュごとの公的統計 |
| Datasets, column, dataset | データセット |
| Datasets, column, unit | 単位 |
| Datasets, column, grain | 粒度 |
| Datasets, column, period | 期間 |
| Datasets, column, areas | エリア |
| Datasets, column, size | 大きさ |
| Datasets, column, download | ダウンロード |
| Datasets, format | 形式 |
| Datasets, grain, substation-hour | 配変 × 1時間 |
| Datasets, grain, substation-year | 配変 × 年度 |
| Datasets, grain, substation | 配変 |
| Datasets, period, fiscal year | {year}年度 |
| Datasets, period, as of | {date}時点 |
| Datasets, areas | {n}エリア |
| Datasets, download, whole year | 年度全体 |
| Datasets, download, all rows | 全件 |
| Datasets, download, name | {dataset}をダウンロード({format}、{size}) |
| Datasets, download, name, labelled | {label}:{dataset}をダウンロード({format}、{size}) |
| Datasets, packaging, zip | ZIP(エリア別 CSV) |
| Datasets, packaging, zip, phone | スマートフォンには大きすぎます。パソコンでダウンロードしてください |
| Datasets, result | {total} 件中 {shown} 件 |
| Datasets, no match | 「{text}」に合うデータセットはありません。 |
| Datasets, clear search | 検索を消す |
| Datasets, unavailable | 現在、データセットをダウンロードできません。時間をおいてお試しください。 |
| Datasets, download, failed | ファイルをダウンロードできませんでした。もう一度お試しください。 |
```

## Monitoring

The Monitoring entry and its four views (`docs/design/spec-monitoring.md`, [#318](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/318)), keyed to the spec's slots. The
names and what a member sees are the PM's ruling of 2026-11-17; the accuracy rows (the grid's columns and states,
the band words) are the Validator's to rule.

- **What a member sees.** The Data freshness view shows the sources table and the checks count only. The build
  history, the row counts against expected, the list of checks and the lineage strip are drawn on the data team's
  console, never in the member build, so they have no rows here. Member text says "checks", never "contract".
- **The as-of strip reuses rows.** "Orientation, built" ("Estimate built {date}") and the shell's period line; no
  new row, and no release tag, run id or scorer.
- **"Current" is a fact about our own fetch**: a source is current when it was last fetched within its expected
  update interval. It says nothing about what the utility has published, which stays in its own column on the
  freshness page (`freshness.md`), so the two are never merged into one verdict.
- **The freshness table keeps freshness.md's two columns** (the Designer, 2026-11-17). Our side (source, last
  fetched, period covered, expected update, status) and, beside it, "Monitoring, freshness, published" with
  freshness.md's rows, word for word, so the shell carries them. The status reads our side only; the utility's
  column never feeds it. Square brackets mark the link to the utility's page, as in freshness.md.
- **The status words are for pipeline health only**: the two tiles and the freshness table. No accuracy cell, state
  or band takes them. The states are words with one neutral shape, and none reads as better than another.
- **One word set, in legend order** (the Designer, 2026-11-17): Normal, Not applicable, Warning, Critical, Unknown,
  each with its own shape. Unknown never reads as Normal and never shares Not applicable's mark.
- **The four states** (the Validator, 2026-11-17) come from one rule in code, in this order: calibration area,
  then no station-level truth, then compared with measurements (whole-station n above 0), then partial comparisons
  only. "Checked against the area total only" is not a state, because every area has the area total. The Tokyo
  row's state carries the existing "Accuracy, calibration area" sentence beside it, with no new row. Where an area
  has no station-level truth, its two count cells read "Monitoring, grid, no station truth" in words, never 0 or a
  dash, because 0 would read as compared with none matched.
- **The band words** say whether the year's capture is inside the tolerance band, the key's own band, never typed;
  they grade nothing and take no good or bad colour. An area outside it carries "Monitoring, band, outside, note",
  the words the Okinawa area line already uses, but only where `validation_panel.calibration_area` is false: in the
  Tokyo area the area statistics are part of the calibration, so the note's first sentence would be untrue there
  (the Validator, [Zetrach-Solution/power-grid-dt-history#1514](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1514)).
- **The checks tile counts publication integrity only** (the Validator and the Designer, [Zetrach-Solution/power-grid-dt-history#1511](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1511)): the figures shown
  equal the recorded ones, and the files and counts are as built. No accuracy or validation check is counted, so
  the count has no "passed" beside the coverage grid, and its tooltip says it does not speak to accuracy.
- **Counts** `{n}` and `{N}` are served, never typed. The tiles have no `_one` rows: `{N}` is never 1 here.
- **How to read reuses rows.** Its body has three blocks, in this order, and only their headings and one definition
  are new:
  1. "Method, trust, heading", then the Method page's five trust rows ("Method, trust, tiers", "Method, trust,
     calibration area", "Method, trust, area totals", "Method, trust, not claimed", "Method, trust, held back"), with
     their slots filled from the key as on the Method page.
  2. "Monitoring, how to read, grid", then a definition list of the grid's five columns (each column's label row as
     the term, its tooltip row as the definition), then "Accuracy, unit" and "Accuracy, calibration area".
  3. "Monitoring, how to read, pipeline", then "Monitoring, how to read, current" and the checks tile's tooltip
     ("Monitoring, tile, checks, tooltip").
  No figure is typed in it, and the status words are not drawn in it: it is text, so it carries no status mark.
- **A failed read is said, never drawn as nothing** ([#2080](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2080)): where the comparisons could not be read, Status and
  Validation show "Monitoring, could not read" as an alert in place of the grid or the cards; while they are still
  being read, the same place shows the grid's shape. How to read is text only and shows neither.

| Key | EN |
|---|---|
| Monitoring, tab, status | Status |
| Monitoring, tab, validation | Validation |
| Monitoring, tab, freshness | Data freshness |
| Monitoring, tab, how to read | How to read |
| Monitoring, tile, freshness | Data freshness |
| Monitoring, tile, freshness, count | {n} of {N} sources current |
| Monitoring, tile, checks | Checks on the integrity of publication |
| Monitoring, tile, checks, count | {n} of {N} |
| Monitoring, tile, checks, tooltip | Checks that the figures shown equal the recorded ones and that the files and counts are as built. They do not speak to how close the estimates are to measurements. |
| Monitoring, grid, area | Area |
| Monitoring, grid, area, tooltip | The ten utility areas, always listed north to south. |
| Monitoring, grid, state | Comparison |
| Monitoring, grid, state, tooltip | How this area's estimate is compared with measurements, or why it cannot be. |
| Monitoring, grid, whole-station | Whole-station comparisons |
| Monitoring, grid, whole-station, tooltip | Register substations compared with their own measurement over the year. |
| Monitoring, grid, partial | Partial comparisons |
| Monitoring, grid, partial, tooltip | Register substations whose measurement covers only part of their flow; not added to the whole-station count and not comparable with it. |
| Monitoring, grid, months | Months compared |
| Monitoring, grid, months, tooltip | Months of FY2024 with a monthly ratio of the area's estimate to the published statistic for the area's distribution demand (high and low voltage). Not the same stations as the two count columns: every station the estimate covers, not the register basis. |
| Monitoring, grid, no station truth | No station-level truth |
| Monitoring, state, compared | Compared with measurements |
| Monitoring, state, calibration | Calibration area |
| Monitoring, state, no station truth | No station-level truth |
| Monitoring, state, partial only | Partial comparisons only |
| Monitoring, status, ok | Normal |
| Monitoring, status, neutral | Not applicable |
| Monitoring, status, warn | Warning |
| Monitoring, status, critical | Critical |
| Monitoring, status, unknown | Unknown |
| Monitoring, freshness, source | Source |
| Monitoring, freshness, fetched | Last fetched |
| Monitoring, freshness, period | Period covered |
| Monitoring, freshness, cadence | Expected update |
| Monitoring, freshness, status | Status |
| Monitoring, freshness, published | Published by the utility (checked by hand) |
| Monitoring, freshness, published, status | Published |
| Monitoring, freshness, published, detail | Listed on [the utility's page], checked {date} |
| Monitoring, freshness, not published, status | Not published yet |
| Monitoring, freshness, not published, detail | [The utility's page] lists up to FY{fy}, checked {date} |
| Monitoring, freshness, no record | No record of the utility's page |
| Monitoring, band, inside | Inside the tolerance band |
| Monitoring, band, outside | Outside the tolerance band |
| Monitoring, band, outside, note | The area statistic never enters the estimate. No hourly or daily accuracy is stated. |
| Monitoring, read more | How to read this page |
| Monitoring, could not read | The comparisons with measurements could not be read. Reload the page to try again. |
| Monitoring, how to read, grid | Reading the comparison grid |
| Monitoring, how to read, pipeline | Data freshness and checks |
| Monitoring, how to read, current | A source is current when it was last fetched within its expected update interval. That is a fact about our own fetch: what the utility has published since is shown in its own column of the freshness table, and never changes the status. |

JA UI copy:

```text
| Monitoring, tab, status | 状況 |
| Monitoring, tab, validation | 検証 |
| Monitoring, tab, freshness | データの鮮度 |
| Monitoring, tab, how to read | 読み方 |
| Monitoring, tile, freshness | データの鮮度 |
| Monitoring, tile, freshness, count | {N}件中{n}件が最新 |
| Monitoring, tile, checks | 公表の整合性の検査 |
| Monitoring, tile, checks, count | {N}件中{n}件 |
| Monitoring, tile, checks, tooltip | 表示する数値が記録した値と一致し、ファイルと件数が作成したとおりであることの検査です。推計が実測にどれだけ近いかを示すものではありません。 |
| Monitoring, grid, area | エリア |
| Monitoring, grid, area, tooltip | 10のエリアを、常に北から南の順に並べています。 |
| Monitoring, grid, state | 照合の種類 |
| Monitoring, grid, state, tooltip | このエリアの推計を実測とどう照合しているか、または照合できない理由です。 |
| Monitoring, grid, whole-station | 配変全体での照合 |
| Monitoring, grid, whole-station, tooltip | 自身の実測と年間を通じて照合した、台帳の配変です。 |
| Monitoring, grid, partial | 部分的な照合 |
| Monitoring, grid, partial, tooltip | 実測が流れの一部だけを測っている、台帳の配変です。配変全体での照合の数には加えず、その値とも比べられません。 |
| Monitoring, grid, months | 照合した月数 |
| Monitoring, grid, months, tooltip | 2024年度のうち、エリアの推計と、そのエリアの配電需要(高圧・低圧)について公表されている統計との月ごとの比がある月の数です。2つの件数の列とは配変が異なり、台帳の基準ではなく、推計が対象とするすべての配変です。 |
| Monitoring, grid, no station truth | 配変ごとの真値なし |
| Monitoring, state, compared | 実測と照合 |
| Monitoring, state, calibration | 標定区域 |
| Monitoring, state, no station truth | 配変ごとの真値なし |
| Monitoring, state, partial only | 部分的な照合のみ |
| Monitoring, status, ok | 正常 |
| Monitoring, status, neutral | 対象外 |
| Monitoring, status, warn | 注意 |
| Monitoring, status, critical | 異常 |
| Monitoring, status, unknown | 不明 |
| Monitoring, freshness, source | 出典 |
| Monitoring, freshness, fetched | 最終取得日 |
| Monitoring, freshness, period | 対象期間 |
| Monitoring, freshness, cadence | 想定の更新間隔 |
| Monitoring, freshness, status | 状況 |
| Monitoring, freshness, published | 電力会社の公開状況(手作業で確認) |
| Monitoring, freshness, published, status | 公開済み |
| Monitoring, freshness, published, detail | [電力会社のページ]に掲載({date}に確認) |
| Monitoring, freshness, not published, status | 未公開 |
| Monitoring, freshness, not published, detail | [電力会社のページ]の掲載は{fy}年度まで({date}に確認) |
| Monitoring, freshness, no record | 電力会社のページの記録がありません |
| Monitoring, band, inside | 許容帯の内側 |
| Monitoring, band, outside | 許容帯の外側 |
| Monitoring, band, outside, note | この統計は推計には使っていません。時間別・日別の精度は示していません。 |
| Monitoring, read more | このページの読み方 |
| Monitoring, could not read | 測定値との比較を読み込めませんでした。ページを再読み込みしてください。 |
| Monitoring, how to read, grid | 照合の表の見方 |
| Monitoring, how to read, pipeline | データの鮮度と検査 |
| Monitoring, how to read, current | 想定の更新間隔のうちに最後に取得したデータ源を「最新」としています。これは当プロジェクト側の取得についての事実です。電力会社がその後に公開したものは、鮮度の表の別の列に示し、状況には影響しません。 |
```

## Monitoring, check-result text

The words a producer writes into a check-result row (`measured` and `detail` of `metadata.check_result`, served by
`GET /v1/checks`), in the page's language ([#352](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/352), proposal section 6, item 3). A producer writes its text in English
and in one place: `dt/publish/check_result.py` for the freshness rows, `db/pub/restore_check.py` for the restore steps.
The page shows that text through these rows, so a Japanese page never shows a producer's English sentence where a row
gives its words.

- **The English row is the producer's text, verbatim.** It is the pattern the page reads the served text against, as
  a message id is in gettext: the PM words the Japanese row and never rewords the English one. A change to a
  producer's text changes its row here in the same pull request; `tests/unit/test_check_producers.py` fails on a
  producer text with no row and on a row no producer writes.
- **Keys.** `Monitoring, check text, <check_id>, <field>`, then the shape's own name where one check writes more than
  one text in that field. The freshness detail rows end in the producer's outcome code (0 to 4, `FRESHNESS_WORDS`),
  which the row does not carry beside its text.
- **Placeholders** stand for a figure the producer filled in: digits, with commas between groups (`1,234`). The value
  goes into the Japanese row as served; nothing is computed, rounded or typed. Any other value in that place is not a
  figure, so the row does not apply.
- **A missing figure has a row of its own.** Where the producer has no figure to write, it writes another text, and
  that text has its row: the freshness producer's `measured` text names a year with no record (no loaded year, no
  published year, or neither) in words, never as a placeholder.
- **Where no row applies,** the served text is shown as served. That holds for a text these rows do not cover, such as a
  command's error output when the restore check stops on a failed command, and for any producer added later until its
  rows are here.
- **Status words are not here.** The state of a row is `Monitoring, status, *`; these rows carry only the producer's
  sentence, so they grade nothing.

| Key | EN |
|---|---|
| Monitoring, check text, freshness.loaded_vs_published, measured | loaded through FY{loaded}, published through FY{published} |
| Monitoring, check text, freshness.loaded_vs_published, measured, no loaded | no loaded year on record, published through FY{published} |
| Monitoring, check text, freshness.loaded_vs_published, measured, no published | loaded through FY{loaded}, no published year on record |
| Monitoring, check text, freshness.loaded_vs_published, measured, neither | no loaded year and no published year on record |
| Monitoring, check text, freshness.loaded_vs_published, detail, 0 | no honest comparison exists (a record is missing) |
| Monitoring, check text, freshness.loaded_vs_published, detail, 1 | loaded and published agree |
| Monitoring, check text, freshness.loaded_vs_published, detail, 2 | the utility has published a year the project has not loaded yet |
| Monitoring, check text, freshness.loaded_vs_published, detail, 3 | the latest loaded year is not whole, or two or more published years are not loaded |
| Monitoring, check text, freshness.loaded_vs_published, detail, 4 | there is no whole FY2024 flow, which the estimate is of |
| Monitoring, check text, restore.dump, detail | dumped {bytes} bytes |
| Monitoring, check text, restore.restored, detail | roles created and dump restored |
| Monitoring, check text, restore.migrations_and_privileges, detail | same migrations, same table privileges |
| Monitoring, check text, restore.key_numbers, detail, compared | {published} published, {stored} stored; missing {missing}, differing {differing}, extra {extra} |
| Monitoring, check text, restore.key_numbers, detail, empty | pub.key_number is empty: not compared |
| Monitoring, check text, restore.stopped, detail, no container | the throwaway container did not come up |
| Monitoring, check text, restore.stopped, detail, migrations | the restored copy records other migrations than the source |
| Monitoring, check text, restore.stopped, detail, privileges | the restored copy grants the pub roles other table privileges than the source |

JA UI copy:

```text
| Monitoring, check text, freshness.loaded_vs_published, measured | 取込は{loaded}年度まで、公開は{published}年度まで |
| Monitoring, check text, freshness.loaded_vs_published, measured, no loaded | 取込の年度は記録がなく、公開は{published}年度まで |
| Monitoring, check text, freshness.loaded_vs_published, measured, no published | 取込は{loaded}年度まで、公開の年度は記録がありません |
| Monitoring, check text, freshness.loaded_vs_published, measured, neither | 取込の年度も公開の年度も、記録がありません |
| Monitoring, check text, freshness.loaded_vs_published, detail, 0 | 記録が欠けているため、取込と公開を比べられません |
| Monitoring, check text, freshness.loaded_vs_published, detail, 1 | 取込と公開の年度が一致しています |
| Monitoring, check text, freshness.loaded_vs_published, detail, 2 | 電力会社が公開した年度のうち、まだ取り込んでいない年度が1つあります |
| Monitoring, check text, freshness.loaded_vs_published, detail, 3 | 取り込んだ最新の年度が1年分そろっていないか、公開済みの年度のうち2つ以上をまだ取り込んでいません |
| Monitoring, check text, freshness.loaded_vs_published, detail, 4 | 推計の対象である2024年度の潮流が、1年分そろっていません |
| Monitoring, check text, restore.dump, detail | {bytes}バイトのダンプを作成しました |
| Monitoring, check text, restore.restored, detail | ロールを作成し、ダンプを復元しました |
| Monitoring, check text, restore.migrations_and_privileges, detail | マイグレーションとテーブルの権限は、元のデータベースと同じです |
| Monitoring, check text, restore.key_numbers, detail, compared | 公表値{published}件、データベースの値{stored}件。不足{missing}件、不一致{differing}件、余分{extra}件 |
| Monitoring, check text, restore.key_numbers, detail, empty | pub.key_number が空のため、比べていません |
| Monitoring, check text, restore.stopped, detail, no container | 使い捨てのコンテナが起動しませんでした |
| Monitoring, check text, restore.stopped, detail, migrations | 復元したコピーに記録されたマイグレーションが、元のデータベースと異なります |
| Monitoring, check text, restore.stopped, detail, privileges | 復元したコピーで pub のロールに与えたテーブルの権限が、元のデータベースと異なります |
```

## Inspector frame

The rows of the inspector's one frame (`docs/design/spec-inspector-structure.md`, [#319](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/319), the Designer's Draft
[Zetrach-Solution/power-grid-dt-history#1515](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1515)), keyed to its slots. The frame reuses every row that already says the same thing, so only the new ones are
below.

- **Reused, not repeated.**
  - The key figures' labels are the scope bar's ("Scope bar, cell, net flow", "…, PV", "…, total demand",
    "…, headroom"), because the spec says they are the scope bar's own figures. The headroom cell's count is
    "Scope bar, headroom count" and its singular; its statistic is "Legend, headroom statistic".
  - The Profile tab's Day and Week are "Chart, day control" and "Window, week"; only Year is new.
  - Data's rows: "Card label, capacity", "Card label, lowest hour", "Panel, details, municipality" and the basis
    markers ("Basis marker, published flow" and "…, model estimate"); the related units are the "Card, nearby"
    rows; the municipality's lens line is the "Scope bar, municipality" family.
  - The footer is "Card, estimate built" ("Estimate built {built}").
- **Each Profile block names its basis at station scope** (decision 0039): "Inspector, profile, block label", with
  `{series}` the block's series label and `{basis}` the basis marker's own words ("Basis marker, published flow" or
  "Basis marker, model estimate"), so the chart and the chip never word it differently.
- **"Inspector, hourly caveat"** ends the Profile tab and the Data tab, above the footer. The same words sit inside
  "Card label, lowest hour" and "Status bar, claim"; this is the first row that holds them alone.
- **The capacity row in Headroom** is "Card label, capacity" with two lines under it: "Inspector, headroom, capacity
  source", where `{field}` is the register field the capacity is read from, and "Inspector, headroom, capacity as of",
  where `{date}` is the register's own date. Both are served, never typed.
- **"Window, week" stays the Week segment.** The time-window rows of [Zetrach-Solution/power-grid-dt-history#1517](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1517) ("Window, label" and the rest) are a
  separate control; the Profile segments set it but keep their own labels.
- **The label line** names the scope type and its parent; at Japan it is "All utility areas", the glossary term (the
  Designer's walk of [Zetrach-Solution/power-grid-dt-history#1534](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1534)). The name under it is the scope's name, not a row.
- **"Inspector, tab, empty"** stands alone only where no reason row exists. Where one does, the tab shows that row
  instead: a substation with no series shows "Scope bar, station, no series" in Profile (it says only that there are no figures; the cause is stated once, in the not-counted chip's reason row), and a substation with no
  value shows the headroom card's reason row in Headroom.
- **Method** has one short row per series and one for headroom. Each says what the figure is, what it rests on and
  its limit, and is followed by the existing "Footer, method link". `{share}` is the served statistic, never typed.
  The substation rows are station scope only. For an area, a municipality or Japan the tab shows "Inspector,
  method, sums" and "Inspector, method, headroom, sums" in their place, because there each figure is a sum and a
  basis sentence about one substation would not describe it (the Validator, 2026-11-17). The net-flow page has no
  Method tab ([#349](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/349), slice 3): its series rows are behind the time dock's info button, beside the variable the dock
  draws, and the net flow row points to the basis in the panel's properties.
- **The caveat line under the key figures** reuses "Headroom, caveat, member, lead" and its link "Claim reference"
  (`headroom.md`), with no new row. It wraps to two lines and is never truncated.
- **Net flow below zero**, never export or reverse flow (glossary): the net flow row says when it is below zero in
  the words of the existing caveat.
- **The tab labels** are short nouns. In JA the Headroom tab drops the glossary's "indicative" word, which the
  cell's own label keeps. Only the headroom page has tabs: the net-flow page's panel holds the selection only, with
  no tab row ([#349](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/349), slice 3), so the Profile tab's row is gone.
  The What-if tab is drawn only for an account whose token names one organisation; its rows are `headroom.md`'s
  "What-if" section.

| Key | EN |
|---|---|
| Inspector, label, Japan | All utility areas |
| Inspector, label, utility area | Utility area · Japan |
| Inspector, label, municipality | Municipality · {area} |
| Inspector, label, substation | Substation · {municipality} |
| Inspector, tab, headroom | Headroom |
| Inspector, tab, data | Data |
| Inspector, tab, method | Method |
| Inspector, tab, whatif | What-if |
| Inspector, tab, empty | Nothing to show in this tab at this scope. |
| Inspector, range, year | Year |
| Inspector, profile, block label | {series} · {basis} |
| Inspector, hourly caveat | Hourly values are not validated. |
| Inspector, headroom, capacity source | From the register's {field} |
| Inspector, headroom, capacity as of | Register as of {date} |
| Inspector, data, built on | Built on |
| Inspector, data, area | Utility area |
| Inspector, data, children, areas | Areas |
| Inspector, data, children, municipalities | Municipalities |
| Inspector, data, children, substations | Substations |
| Inspector, method, net flow | Net flow is the substation's estimated hourly flow: total demand less PV. It is below zero in an hour when the estimated PV is larger than the estimated demand. Where the utility publishes the substation's flow, the estimate is built on that flow, in some cases on its shape with the level estimated; where it does not, the estimate is a model's. "Built on", under Properties, says which. Hourly values are not validated. |
| Inspector, method, PV | PV is a model estimate for every substation, hour by hour, from public data. Hourly values are not validated. |
| Inspector, method, total demand | Total demand is the load the substation serves before PV offsets it: net flow plus PV, estimated hour by hour. Hourly values are not validated. |
| Inspector, method, sums | For an area, a municipality or Japan, each figure is the sum over the counted substations at the hour; the count shown with each figure says how many. Some of them are built on a published flow and some are model estimates. |
| Inspector, method, headroom, sums | Headroom is not added up across substations; the figure shows how many have a value. |
| Inspector, method, headroom | Indicative headroom is the room reached or exceeded in at least {share}% of FY{fy} hours, from the substation's operating capacity and its estimated net flow. A screening value on thermal capacity only: not a utility's available capacity or a connection study. |

JA UI copy:

```text
| Inspector, label, Japan | 全エリア |
| Inspector, label, utility area | エリア・全国 |
| Inspector, label, municipality | 市区町村・{area} |
| Inspector, label, substation | 配変・{municipality} |
| Inspector, tab, headroom | 接続余地 |
| Inspector, tab, data | データ |
| Inspector, tab, method | 推計方法 |
| Inspector, tab, whatif | 試算 |
| Inspector, tab, empty | この範囲では、このタブに示すものはありません。 |
| Inspector, range, year | 年 |
| Inspector, profile, block label | {series}・{basis} |
| Inspector, hourly caveat | 時間別の値は検証していません。 |
| Inspector, headroom, capacity source | 台帳の{field}による |
| Inspector, headroom, capacity as of | 台帳:{date}時点 |
| Inspector, data, built on | 推計の元 |
| Inspector, data, area | エリア |
| Inspector, data, children, areas | エリア |
| Inspector, data, children, municipalities | 市区町村 |
| Inspector, data, children, substations | 配変 |
| Inspector, method, net flow | ネット潮流は、配変の時間ごとの推計の流れで、総需要から太陽光発電を引いたものです。推計した太陽光発電が推計した需要より大きい時間には、0より小さくなります。電力会社が配変の潮流を公表している場合は、その潮流に基づいて推計しており、波形は実測で水準は推計のものもあります。公表していない場合はモデル推計です。どれに当たるかは、属性の「推計の元」で分かります。時間別の値は検証していません。 |
| Inspector, method, PV | 太陽光発電は、すべての配変について、公開データから時間ごとに推計したモデル推計値です。時間別の値は検証していません。 |
| Inspector, method, total demand | 総需要は、太陽光発電で打ち消される前に配変が供給する需要で、ネット潮流に太陽光発電を足したものを時間ごとに推計しています。時間別の値は検証していません。 |
| Inspector, method, sums | エリア・市区町村・全国では、各値はその時刻の集計対象の配変の合計です。何か所かは各値に添えて示しています。そのうち、公表された潮流に基づくものとモデル推計のものがあります。 |
| Inspector, method, headroom, sums | 接続余地は配変をまたいで足し合わせません。値がある配変の数を示しています。 |
| Inspector, method, headroom | 接続余地の目安は、配変の運用容量と推計ネット潮流から求めた、{fy}年度の時間の{share}%以上で確保される余地です。熱容量だけを見たスクリーニング用の値で、電力会社の空容量でも接続検討の結果でもありません。 |
```

## Screening

The rows of the screen control (`docs/design/spec-screening.md`, [#317](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/317), the Designer's [Zetrach-Solution/power-grid-dt-history#1516](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1516)), keyed to its slots.
The Validator rules the rows that carry a claim.

- **A screen is a line the member draws.** No row names a share of capacity, and none uses the words the spec
  forbids ("unusual" and the rest). A substation that satisfies the screen is "within the screen", with no verdict
  word; the value words of the banned list are not used, in EN or JA
  (the Lead, 2026-11-17). The spec's two modes are worded "All conditions" and "Any condition", and its annual
  statistics "largest" and "smallest hourly value in the estimate".
- **Reused, not repeated.** The four quantities are the scope bar's cell labels ("Scope bar, cell, net flow" and the
  rest). A headroom condition uses "Legend, headroom statistic" for its statistic in the popover (the condition line uses its condition-only form, without the unit, which the line already states), the existing side rows, and
  "Headroom, caveat, member, lead" with "Claim reference" beside the tag, as the card words them.
- **The condition line** is composed from "Screen, condition" (or "…, between"), with `{statistic}` the "…, in
  condition" form of the statistic, so the tag names the hour only for "at the selected hour". `{unit}` is "MW", or
  "Screen, unit, hours" for the hours-above count. Two or three conditions join with "Screen, condition, joined,
  all" or "…, any". The first condition uses these rows; each later one, the `{next}` of a joined row, uses its ", next" row, which
  starts in lower case in EN ("estimated", "indicative headroom"; the JA rows are the same text, since JA has no
  case). The headroom ", next" rows name the quantity themselves, so they take no `{quantity}` in EN; `{quantity}`
  for a flow is its "Variable, …, in text" row. `{side}` is always mid-line, in the first condition as in a later
  one, so it is "Screen, side, reverse flow, in condition" or "Screen, side, load, in condition", the headroom card's
  side rows in lower case (headroom.md keeps its own rows for the card and the legend). The whole line, joined forms included, is closed as a sentence by "Screen, condition, sentence"
  (EN "{condition}.", and its JA row), so the code never adds punctuation, and "Screen, not validated" follows
  it on the same line for every statistic, after a space in EN and with nothing between in JA. "Largest hourly value in
  the estimate" is never shortened to one word for a maximum. A headroom condition uses "Screen, condition,
  headroom" (or "…, between"): no "Estimated", because headroom is a screening value, not an estimate of flow;
  `{statistic}` is "Screen, statistic, headroom, in condition", `{side}` the side in view, and the card's caveat follows (the
  Validator, 2026-11-17). The hour appears only through "at {hour}"; a whole-year statistic never names one.
- **When a condition has no values** (the route refused or answered with none, or, for an hourly condition, the
  run has no frame for its quantity), the tag shows "Screen, tag, no
  values" in place of the count, never "0 of 0"; the map is left as it is with no screen (the Designer's walk of
  [Zetrach-Solution/power-grid-dt-history#1551](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1551)). It carries no figure and no status word.
- **The tag's counts** `{n}` and `{w}` are counted in code from the served values. `{w}` is the decided stations:
  with one condition, the stations with a value for its statistic; under "Any condition", also a station that is
  within one condition on a value though another condition has none. It is never the register's headline unless every station is
  decided. The stations not decided are counted in the legend ("Screen, legend, not decided", `{k}`), never in the
  tag, and `{w}` + `{k}` = `{total}`, the scope's own register count, counted in code. A station not decided is not
  "no value": under "Any condition" it can have a value for one condition. If a member-facing word for `{w}` is ever
  needed, it is "decided", the legend's word, never a new one (the Validator, 2026-11-17).
- **`{w}` is not the scope bar's counted `{m}`.** `{m}` is the stations the sums use; a station can have a value
  without being counted, so at an hour `{w}` for one net-flow condition is at least `{m}` and can be larger (the Validator,
  2026-11-17). The two are never swapped, set beside each other as like with like, or named with each other's word.
- **"Percentile of its own hours"** is over the station's own FY2024 hours; `{p}` is the member's whole number.
  The EN line says "percentile {p}" so no ordinal suffix is needed for 1, 2 or 3.
- **The export header** repeats the condition, the two counts and the not-decided count, with the words estimates and
  not validated, at the head of the file; the rows are in register-key order with no score column.
- **No default value.** "Screen, value" is a field label, never a value.
- **An invalid field says what to type**, under itself: "Screen, value, invalid" for a value (and the second value of
  "between"), and the statistic's own ", invalid" row for its number. Full-width digits count as digits.

| Key | EN |
|---|---|
| Screen, button | Screen |
| Screen, title | Screen substations by a condition |
| Screen, statistic, hour | at the selected hour |
| Screen, statistic, hour, in condition | at {hour} |
| Screen, statistic, largest | largest hourly value in the estimate |
| Screen, statistic, smallest | smallest hourly value in the estimate |
| Screen, statistic, percentile | percentile of its own hours |
| Screen, statistic, percentile, field | Percentile (1 to 99) |
| Screen, statistic, percentile, in condition | percentile {p} of its own hours |
| Screen, statistic, percentile, invalid | Type a whole number from 1 to 99. |
| Screen, statistic, hours above | hours above a value |
| Screen, statistic, hours above, field | Value the hours are above (MW) |
| Screen, statistic, hours above, in condition | hours above {x} MW in FY{fy} |
| Screen, statistic, hours above, invalid | Type a number in MW, up to 1,000,000 either way, with at most six decimals. |
| Screen, statistic, headroom, in condition | reached or exceeded in at least {share}% of FY{fy} hours |
| Screen, side, reverse flow, in condition | added generation (reverse flow) |
| Screen, side, load, in condition | added load |
| Screen, operator, above | above |
| Screen, operator, below | below |
| Screen, operator, between | between |
| Screen, operator, at least | at least |
| Screen, operator, at most | at most |
| Screen, value | Value |
| Screen, value, second | and |
| Screen, value, invalid | Type a number, such as 120 or −40. |
| Screen, add | Add condition |
| Screen, remove | Remove this condition |
| Screen, mode, all | All conditions |
| Screen, mode, any | Any condition |
| Screen, show only within | Show only the substations within the screen |
| Screen, tag | {n} of {w} substations with a value are within the screen |
| Screen, tag_one | {n} of {w} substation with a value is within the screen |
| Screen, tag, in scope | {n} of {w} substations with a value in {scope} are within the screen |
| Screen, tag, in scope_one | {n} of {w} substation with a value in {scope} is within the screen |
| Screen, tag, no values | No values are available for this condition, so nothing is screened. |
| Screen, condition | Estimated {quantity}, {statistic}, {operator} {value} {unit} |
| Screen, condition, between | Estimated {quantity}, {statistic}, between {low} and {high} {unit} |
| Screen, condition, headroom | {quantity}, {statistic}, {side}, {operator} {value} MW |
| Screen, condition, headroom, between | {quantity}, {statistic}, {side}, between {low} and {high} MW |
| Screen, condition, next | estimated {quantity}, {statistic}, {operator} {value} {unit} |
| Screen, condition, between, next | estimated {quantity}, {statistic}, between {low} and {high} {unit} |
| Screen, condition, headroom, next | indicative headroom, {statistic}, {side}, {operator} {value} MW |
| Screen, condition, headroom, between, next | indicative headroom, {statistic}, {side}, between {low} and {high} MW |
| Screen, condition, joined, all | {first}; and {next} |
| Screen, condition, joined, any | {first}; or {next} |
| Screen, unit, hours | hours |
| Screen, condition, sentence | {condition}. |
| Screen, not validated | Hourly values are not validated. |
| Screen, close | Remove the screen |
| Screen, legend, not decided | Not decided, a value is missing: {k} of {total} substations |
| Screen, export | Export the substations within the screen |
| Screen, export, header | {condition}. {n} of {w} substations with a value are within it; {k} are not decided because a value is missing. Estimates, hourly values not validated. |

JA UI copy:

```text
| Screen, button | スクリーニングを設定 |
| Screen, title | 条件で配変を見る |
| Screen, statistic, hour | 選択した時刻の値 |
| Screen, statistic, hour, in condition | {hour}の値 |
| Screen, statistic, largest | 推計の時間値の最大 |
| Screen, statistic, smallest | 推計の時間値の最小 |
| Screen, statistic, percentile | 自身の時間値のパーセンタイル |
| Screen, statistic, percentile, field | パーセンタイル(1〜99) |
| Screen, statistic, percentile, in condition | 自身の時間値の{p}パーセンタイル |
| Screen, statistic, percentile, invalid | 1〜99の整数を入力してください。 |
| Screen, statistic, hours above | ある値を超える時間数 |
| Screen, statistic, hours above, field | 時間数を数える値(MW) |
| Screen, statistic, hours above, in condition | {fy}年度に{x} MWを超える時間数 |
| Screen, statistic, hours above, invalid | MW単位の数値を、正負とも1,000,000以内、小数6桁までで入力してください。 |
| Screen, statistic, headroom, in condition | {fy}年度の時間の{share}%以上で確保される余地 |
| Screen, side, reverse flow, in condition | 発電の追加(逆潮流) |
| Screen, side, load, in condition | 需要の追加 |
| Screen, operator, above | より大きい |
| Screen, operator, below | より小さい |
| Screen, operator, between | の範囲 |
| Screen, operator, at least | 以上 |
| Screen, operator, at most | 以下 |
| Screen, value | 値 |
| Screen, value, second | から |
| Screen, value, invalid | 120や−40のように数値を入力してください。 |
| Screen, add | 条件を追加 |
| Screen, remove | この条件を削除 |
| Screen, mode, all | すべての条件 |
| Screen, mode, any | いずれかの条件 |
| Screen, show only within | スクリーニングの範囲内の配変だけを表示 |
| Screen, tag | 値のある配変{w}か所のうち、{n}か所がスクリーニングの範囲内です |
| Screen, tag, in scope | {scope}の値のある配変{w}か所のうち、{n}か所がスクリーニングの範囲内です |
| Screen, tag, no values | この条件の値を取得できないため、スクリーニングしていません。 |
| Screen, condition | 推計の{quantity}({statistic})が{value} {unit}{operator} |
| Screen, condition, between | 推計の{quantity}({statistic})が{low}〜{high} {unit}の範囲 |
| Screen, condition, headroom | {quantity}({statistic}・{side})が{value} MW{operator} |
| Screen, condition, headroom, between | {quantity}({statistic}・{side})が{low}〜{high} MWの範囲 |
| Screen, condition, next | 推計の{quantity}({statistic})が{value} {unit}{operator} |
| Screen, condition, between, next | 推計の{quantity}({statistic})が{low}〜{high} {unit}の範囲 |
| Screen, condition, headroom, next | {quantity}({statistic}・{side})が{value} MW{operator} |
| Screen, condition, headroom, between, next | {quantity}({statistic}・{side})が{low}〜{high} MWの範囲 |
| Screen, condition, joined, all | {first}、かつ{next} |
| Screen, condition, joined, any | {first}、または{next} |
| Screen, unit, hours | 時間 |
| Screen, condition, sentence | {condition}です。 |
| Screen, not validated | 時間別の値は検証していません。 |
| Screen, close | スクリーニングを解除 |
| Screen, legend, not decided | 値が欠けて判定できない:{total}か所中{k}か所 |
| Screen, export | スクリーニングの範囲内の配変を書き出す |
| Screen, export, header | {condition}。値のある配変{w}か所のうち{n}か所が範囲内で、{k}か所は値が欠けているため判定できません。推計値で、時間別の値は検証していません。 |
```

## Shell chrome

The frame's own labels and lines (`docs/design/spec-shell-control.md`, sections 3, 4, 8 and 9), from the Product
Engineer's list of 2026-11-13. Each is a required value in the frame, so a missing row fails the build. Keys name the
part of the frame, grouped by the spec's sections.

- **Reused, not repeated.** The status bar's link is "Footer, method link"; the build date, "Finding, as of"
  ("Estimate built {date}"), is Monitoring's, not the status bar's. Neither has a new row.
- **"Total demand", not "Gross demand".** The spec's cell name is the glossary's "total demand", which every other
  page uses.
- **The headroom cell is a count, never a sum of MW** (section 4): "{n} of {m} substations have a value", both
  for the breadcrumb's scope (the Validator, 2026-11-16). The verb keeps `{m}` the whole register in scope: "{n} of
  {m} substations with a value" read as if all `{m}` had one, and set beside the net-flow cell's counted set it
  invited a comparison of two different sets (the Lead, 2026-11-18). The JA row already says it this way.
  `{m}` is the register substations in that scope (5,968 at Japan, from the headroom map's own counts), not the counted set. `{n}` is those with an indicative headroom value
  on the side in view, so the cell follows the side: the load side has far fewer. At Japan both are served; below
  it the shell counts them from the same map data. Neither is typed, and the EN singular is for `{m}` = 1.
- **The KPI cells are the layer switch** (the Lead and the Designer, 2026-11-16). Each cell keeps its own label row
  as its visible text, and "Scope bar, cell, show on map" is its accessible name, with `{layer}` that label.
- **The inspector's head** names what the figures under it add up: "Inspector, head, Japan" and "Inspector, head,
  utility area", with `{m}` the same counted set as the scope bar's sums, at the cursor hour. The head relates that
  set to the register (the Validator, 2026-11-17, [Zetrach-Solution/power-grid-dt-history#1506](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1506)): at Japan its denominator is `stations.headline`, never
  typed; for an area `{total}` is the area's register stations, counted in code from the same served station rows as
  `{m}`, and the ten totals sum to `stations.headline`. The head names a set, not an hour, so it carries no "at this
  hour". A municipality or a station scope says "{m} counted substations" with no "of" until the municipality's
  register count is served. It wraps rather than truncating, so the denominator stays readable.
- **The below-zero line counts the counted substations** (glossary), at the shared hour, with `{share}` and `{m}`
  served for the scope; never over the register's headline count.
- **One line names what the scope's figures are** (the Designer's ruling, [Zetrach-Solution/power-grid-dt-history#1398](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1398), section 4). The shell draws it at
  the right of the bar, before the below-zero line. Every figure in it is served (`{m}` and `{k}` from the area
  frame, `{n}` and `{share}` from the municipality's allocation), and `{area}` and `{municipality}` are the
  breadcrumb's own labels.
  - Japan and a utility area: sums over the counted substations, the same `{m}` as the headroom count.
  - A municipality: substation estimates allocated to it, with the share of its allocated weight that lies on
    substations with a series (glossary, "allocated weight"). The share is per variable, so the row gives total
    demand's and PV's; net flow has none of its own. Platform serves each as `coverage.demand` and `coverage.pv` from
    `GET /v1/lens/municipality` (0 to 1, four decimals); the shell writes it as a whole percent rounded down, so it
    never reads as more coverage than there is. Where one share is null (the unit has no allocated weight of that
    variable), the row for that case replaces the plain one ("no PV weight", "no demand weight", each with its
    incomplete form), so the sentence says the weight is absent and never reads as "the substations carry none"
    (the Validator, [Zetrach-Solution/power-grid-dt-history#1399](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1399)). A unit with no weight of either variable has no line. The row says that it is allocation, not a count of substations
    located in the municipality, as the lens never claims one.
  - Under the minimum coverage the unit is incomplete: "Scope bar, municipality, incomplete" replaces the plain row,
    and the unit carries the incomplete mark; which share sets the mark follows the lens rule (section 6, rule 9).
  - No row shows a number of substations for a municipality. The lens serves allocated weight, not substations
    assigned to the unit, so a count of substations whose point lies inside it would be the claim the row denies.
  - A substation: its own estimate, next to its basis chip. A substation with no series shows "Scope bar, station,
    no series" in place of the figures. The chip describes the substation's net-flow series; PV is a model estimate
    for every substation. No basis chip is shown at the Japan, area or municipality scope, where the basis is mixed
    (the Validator and the Lead, 2026-11-16).
- **"Details panel"** names the inspector, as "Panel, heading, details" does; "inspector" is not a member word.
- **"Display unit", not "lens"** (the Validator, [Zetrach-Solution/power-grid-dt-history#1399](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1399)). The status bar names how the layer is drawn with the
  glossary's new "display unit", and so does the map toolbar's switcher ("Toolbar, display unit"); "lens" stays the design documents' word and is not shown.
- **The Layer menu** (spec-shell-control section 8, at widths too narrow for the segmented switch) has
  four entries that reuse existing rows, so the switch and the menu use the same words: "Variable, net flow", "Variable, PV", "Variable, total demand" and "Scope bar, cell, headroom". The
  headroom entry reads "Indicative headroom", the glossary term, and not "Headroom" alone; only the rail's
  navigation label is shortened (see the rail note). The menu's second
  section, where it has one, is headed by "Toolbar, display unit".
- **The tablet's details panel button** (spec-shell-control, [Zetrach-Solution/power-grid-dt-history#1482](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1482)) sits at the right end of the map toolbar from
  640 to 1099 px and opens the drawer. "Toolbar, details panel" is its visible label and "Toolbar, details panel,
  name" its accessible name. The design documents call the button "Controls" and the panel the inspector; a page
  names the panel by the glossary's "details panel", the name every other inspector row already uses. "Controls"
  alone would not say what opens, and the drawer also holds the selected scope's details.
- **The status bar's "Show all" link** (spec-shell-control section 8, [Zetrach-Solution/power-grid-dt-history#1482](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1482)) ends the status line whenever an item
  is dropped or shortened, at any width, and opens the seven contents in full. The spec calls it "Details", but on a
  tablet it can share the screen with the "Details panel" button, and the two open different things. So the link
  says what it does instead, and "Details" names only the panel.
- **A load still unfinished at 20 s** (spec-shell-control section 11) shows "Slow start, line" in that load's place,
  with a "Slow start, retry" button. The button retries that load only. The line names no cause and no time, and
  it never replaces a figure that has already arrived.
- **Units are the shell's.** The cells show GW at the Japan and area scopes and MW below (section 4); the number
  format stays with the notation tokens.

| Key | EN |
|---|---|
| Inspector, splitter | Resize the details panel |
| Inspector, collapse | Collapse the details panel |
| Inspector, expand | Expand the details panel |
| Inspector, close | Close the details panel |
| Inspector, sheet | Change the height of the details panel |
| Toolbar, details panel | Details panel |
| Toolbar, details panel, name | Open the details panel and the map's controls |
| Top bar, info, name | About this site and how to use it |
| Top bar, info, close | Close the guide to this site |
| Rail, overview | Overview |
| Rail, headroom map | Headroom |
| Rail, net-flow analysis | Net flow |
| Rail, data | Data |
| Rail, docs | Docs |
| Rail, monitoring | Monitoring |
| Rail, monitoring, short | Monitor |
| Rail, more | More |
| Top bar, path, root | Japan |
| Top bar, path, name | You are here |
| Top bar, path, more | Show the levels in between |
| Top bar, search, placeholder | Find a substation, place or municipality |
| Top bar, search, name | Search for a substation, a place or a municipality |
| Scope bar, scope and hour | Selection and hour |
| Scope bar, cell, net flow | Net flow |
| Scope bar, cell, PV | PV |
| Scope bar, cell, total demand | Total demand |
| Scope bar, cell, headroom | Indicative headroom |
| Scope bar, cell, show on map | Show {layer} on the map |
| Inspector, head, Japan | {k} utility areas · {m} of {kn:stations.headline} substations counted |
| Inspector, head, utility area | {m} of {total} substations counted |
| Scope bar, headroom count | {n} of {m} substations have a value |
| Scope bar, headroom count_one | {n} of {m} substation has a value |
| Scope bar, unit, GW | GW |
| Scope bar, unit, MW | MW |
| Scope bar, below zero | {share}% of the {m} counted substations have net flow below zero at this hour |
| Scope bar, sums, Japan | Sums over the {m} counted substations of the {k} utility areas; not the whole grid |
| Scope bar, sums, utility area | Sums over the {m} counted substations of {area} |
| Scope bar, municipality | Substation estimates allocated to {municipality}: substations with a series carry {demand} of its allocated weight for total demand and {pv} for PV. This is allocation, not a count of substations located there |
| Scope bar, municipality, incomplete | Incomplete: substations with a series carry only {demand} of {municipality}'s allocated weight for total demand and {pv} for PV. This is allocation, not a count of substations located there |
| Scope bar, municipality, no PV weight | Substation estimates allocated to {municipality}: substations with a series carry {demand} of its allocated weight for total demand. No PV weight is allocated to {municipality}. This is allocation, not a count of substations located there |
| Scope bar, municipality, incomplete, no PV weight | Incomplete: substations with a series carry only {demand} of {municipality}'s allocated weight for total demand. No PV weight is allocated to {municipality}. This is allocation, not a count of substations located there |
| Scope bar, municipality, no demand weight | Substation estimates allocated to {municipality}: substations with a series carry {pv} of its allocated weight for PV. No total-demand weight is allocated to {municipality}. This is allocation, not a count of substations located there |
| Scope bar, municipality, incomplete, no demand weight | Incomplete: substations with a series carry only {pv} of {municipality}'s allocated weight for PV. No total-demand weight is allocated to {municipality}. This is allocation, not a count of substations located there |
| Scope bar, station | One substation's own estimate |
| Scope bar, station, no series | There are no figures for this substation |
| Status bar, claim | Estimates · hourly values are not validated |
| Toolbar, display unit | Display unit |
| Slow start, line | This is taking longer than expected. |
| Slow start, retry | Retry |
| Status bar, lens | Display unit: {name} |
| Status bar, lens, estimated | (estimated) |
| Status bar, map position | Map centre {lat}, {lon} · zoom {zoom} |
| Status bar, basemap credit | [Protomaps](https://protomaps.com) © [OpenStreetMap](https://www.openstreetmap.org/copyright) |
| Status bar, show all | Show all |

JA UI copy:

```text
| Inspector, splitter | 詳細パネルの幅を変える |
| Inspector, collapse | 詳細パネルを折りたたむ |
| Inspector, expand | 詳細パネルを開く |
| Inspector, close | 詳細パネルを閉じる |
| Inspector, sheet | 詳細パネルの高さを変える |
| Toolbar, details panel | 詳細パネル |
| Toolbar, details panel, name | 詳細パネルと地図の操作を開く |
| Top bar, info, name | このサイトの説明と使い方 |
| Top bar, info, close | このサイトの説明を閉じる |
| Rail, overview | 概要 |
| Rail, headroom map | 接続余地マップ |
| Rail, net-flow analysis | ネット潮流 |
| Rail, data | データ |
| Rail, docs | 資料 |
| Rail, monitoring | モニタリング |
| Rail, monitoring, short | モニタ |
| Rail, more | その他 |
| Top bar, path, root | 全国 |
| Top bar, path, name | 現在の位置 |
| Top bar, path, more | 途中の階層を表示 |
| Top bar, search, placeholder | 配変・地名・市区町村を検索 |
| Top bar, search, name | 配変・地名・市区町村を検索 |
| Scope bar, scope and hour | 選択範囲と時刻 |
| Scope bar, cell, net flow | ネット潮流 |
| Scope bar, cell, PV | 太陽光発電 |
| Scope bar, cell, total demand | 総需要 |
| Scope bar, cell, headroom | 接続余地の目安 |
| Scope bar, cell, show on map | {layer}を地図に表示 |
| Inspector, head, Japan | {k}エリア・配変{kn:stations.headline}か所中{m}か所を集計 |
| Inspector, head, utility area | 配変{total}か所中{m}か所を集計 |
| Scope bar, headroom count | {m}か所中{n}か所に値あり |
| Scope bar, unit, GW | GW |
| Scope bar, unit, MW | MW |
| Scope bar, below zero | この時刻、集計対象の配変{m}か所のうち{share}%でネット潮流が負 |
| Scope bar, sums, Japan | {k}エリアの集計対象の配変{m}か所の合計(系統全体の値ではありません) |
| Scope bar, sums, utility area | {area}の集計対象の配変{m}か所の合計 |
| Scope bar, municipality | {municipality}に割り当てた配変の推計:系列のある配変が、割り当てられた重みのうち総需要で{demand}、太陽光発電で{pv}を占めます。割り当ての割合で、そこに立地する配変の数ではありません |
| Scope bar, municipality, incomplete | 一部のみ:系列のある配変が占めるのは、{municipality}に割り当てられた重みのうち総需要で{demand}、太陽光発電で{pv}にとどまります。割り当ての割合で、そこに立地する配変の数ではありません |
| Scope bar, municipality, no PV weight | {municipality}に割り当てた配変の推計:系列のある配変が、割り当てられた重みのうち総需要で{demand}を占めます。{municipality}には太陽光発電の重みが割り当てられていません。割り当ての割合で、そこに立地する配変の数ではありません |
| Scope bar, municipality, incomplete, no PV weight | 一部のみ:系列のある配変が占めるのは、{municipality}に割り当てられた重みのうち総需要で{demand}にとどまります。{municipality}には太陽光発電の重みが割り当てられていません。割り当ての割合で、そこに立地する配変の数ではありません |
| Scope bar, municipality, no demand weight | {municipality}に割り当てた配変の推計:系列のある配変が、割り当てられた重みのうち太陽光発電で{pv}を占めます。{municipality}には総需要の重みが割り当てられていません。割り当ての割合で、そこに立地する配変の数ではありません |
| Scope bar, municipality, incomplete, no demand weight | 一部のみ:系列のある配変が占めるのは、{municipality}に割り当てられた重みのうち太陽光発電で{pv}にとどまります。{municipality}には総需要の重みが割り当てられていません。割り当ての割合で、そこに立地する配変の数ではありません |
| Scope bar, station | 1か所の配変自身の推計 |
| Scope bar, station, no series | この配変には値がありません |
| Status bar, claim | 推計・時間別の値は未検証 |
| Toolbar, display unit | 表示の単位 |
| Slow start, line | 想定より時間がかかっています。 |
| Slow start, retry | 再試行 |
| Status bar, lens | 表示の単位:{name} |
| Status bar, lens, estimated | (推計) |
| Status bar, map position | 地図の中心 {lat}, {lon}・ズーム{zoom} |
| Status bar, basemap credit | [Protomaps](https://protomaps.com) © [OpenStreetMap](https://www.openstreetmap.org/copyright) |
| Status bar, show all | すべて表示 |
```

### Checks before these ship

- **"Status bar, claim" is the bar's claim** (the Designer, [Zetrach-Solution/power-grid-dt-history#1506](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1506)): the bar never says less than that its values are
  estimates and that hourly values are not validated. It carries no count, and it is never dropped (see "The laptop
  frame" below).
- **"Counted substations" in the scope rows** (the Validator). The area frame's per-area count and the scope sums
  both count the member set: own series, with the covariates its estimate needs, no hour of total demand below zero,
  substations compared with measurements included (Platform, 2026-11-13). The Japan and utility-area rows take `{m}`
  from `/v1/areas/frame`, never a key number; no new count goes into the key numbers. The glossary row is corrected
  to name the three conditions in the Lead's own pull request, and these rows keep the term.
- **"Incomplete" and "allocated weight"** are glossary rows that [Zetrach-Solution/power-grid-dt-history#1393](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1393) adds; this PR merges after it.
- **The basemap credit** (the Validator, as for the GSI terms note). The frame draws a Protomaps and OpenStreetMap
  basemap. The row follows OpenStreetMap's attribution guidance, a credit linked to its copyright page; the
  Validator confirms it against both terms before it ships. The row is drawn only by the frame that draws the
  Protomaps basemap, so no served page credits Protomaps before the switch is live. About's "Basemap and borders"
  text in `shell.md` still describes the GSI map; it changes in a product-manager pull request timed with the
  basemap switch ([Zetrach-Solution/power-grid-dt-history#1389](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1389), [Zetrach-Solution/power-grid-dt-history#1395](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1395)), not before (Lead, 2026-11-13).
- **The rail's labels** fit a 56 px rail under the icon. The rail carries [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 14's five navigation entries
  (the Lead's scope for item 21, [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) comment 6905015622): Overview, Headroom map, Net-flow analysis, Data and
  Documentation, each a glossary term. In EN three are shortened for the rail only: "Headroom" for the headroom
  map, "Net flow" for the net-flow analysis, and "Docs" for Documentation. Each page's own heading keeps the full
  name.
  - **The rail is the one place "Headroom" stands alone.** A navigation label names a page, not a value, and the
    full name does not fit 56 px. The Layer menu, the page heading, the layer name and every value keep "Indicative
    headroom" (see the Layer menu note above).
  - **The JA label for the headroom map is the page's full glossary term** (the headroom map row), on two lines. The
    shorter form would be the glossary's term for hosting capacity, which is never on screen. The net-flow analysis's
    JA label is the glossary's source term for net flow, and Overview, Data and Documentation use their pages' own
    source terms.
  - **Monitoring has a rail-only short label** (the Designer, [Zetrach-Solution/power-grid-dt-history#1542](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1542), 2026-11-18): "Monitoring" clips at the rail's
    56 px in EN, so the rail shows "Rail, monitoring, short" ("Monitor"), and its JA row is the glossary's rail-only
    short form. The rail is not widened. "Rail, monitoring" stays the rail item's accessible name and the label in
    the phone's More sheet, and the page title keeps the full word.
  A change to these labels is a change to item 14.
  - **The phone's bottom bar has five items** (the Designer, [Zetrach-Solution/power-grid-dt-history#1542](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1542), 2026-11-17): "Rail, overview", "Rail, headroom
    map", "Rail, net-flow analysis", "Rail, data", then "Rail, more", which opens a sheet with "Rail, docs" and
    "Rail, monitoring". "Rail, more" is the slot `nav.more`.

## The laptop frame

The rows the laptop frame adds (`docs/design/spec-one-fact-one-place.md`, [#328](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/328) and [Zetrach-Solution/power-grid-dt-history#1589](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1589)), as the project lead ruled
on 2026-11-19. The spec gives each fact one home on the page; these rows are the short marks that stay on the page,
the names of the info buttons that open the full sentences, and the labels that give a bar its base. Each full
sentence is an approved row already, moved, not rewritten.

- **The KPI strip is empty until a substation is selected** (the project lead, 2026-11-19). Its cell labels stay and
  each empty value is drawn as "—", the Designer's mark (`spec-one-fact-one-place.md` at [Zetrach-Solution/power-grid-dt-history#1595](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1595)), never a zero. "KPI
  strip, hint" is the spec's hint row and shows once in the strip; "KPI strip, no selection" is its accessible name.
  Once a substation is selected, by the map, the search or the breadcrumb, the cells show its values at the time
  card's time, with their units. The strip carries no count of substations and no scope sentence.
- **The counted set heads the Profile tab at Japan and at a utility area** in one line with its info button, so the
  count sits with the bars it describes: "Inspector, head, Japan, short" or "Inspector, head, utility area, short",
  which name the substations and still take one line at the panel's 280 px default. The info button is "Inspector,
  head, about", and it opens the full wording: the existing "Inspector, head, Japan" or "Inspector, head, utility
  area" (the Validator's wording of [Zetrach-Solution/power-grid-dt-history#1506](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1506)), then the scope's basis sentence, "Scope bar, sums, Japan" or "Scope bar,
  sums, utility area", unchanged. `{m}`, `{total}` and the headline are the same served counts as the full rows. The
  headroom page's twin is in `headroom.md`.
- **A selected substation that is not counted** shows its values in the cells, and beside them in the strip one short
  line: the mark "KPI strip, not counted" and its reason, "Card, not counted" (`grid-web.md`), the two rows the spec
  names (`spec-one-fact-one-place.md` at [Zetrach-Solution/power-grid-dt-history#1595](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1595); the Validator on [Zetrach-Solution/power-grid-dt-history#1591](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1591)). The mark has an info button, named "KPI
  strip, not counted, about", which opens the `notCounted` row its served code names ("notCounted.series-shared" and
  the others, `grid-web.md`; glossary, counted substations), or "Card, not counted" for a build with no code. When the
  strip narrows the line may shorten to the mark and its info button, with the reason behind the button, but the mark
  never leaves the strip while a value is shown. The details panel repeats neither.
- **The "Why, short" rows** are the reason words of `headroom.md`'s "No value, why" rows without their count, so a
  reason reads the same in the no-value list and in a cell. They are keyed by the served code, as the `notCounted`
  rows are. The headroom page uses them in a cell with no value (`headroom.md`).
- **The Profile tab's below-zero bars**, one per child of the scope, each carry "Profile, bar, below zero" as their
  tooltip and accessible name, so each share has its count and base at the bar, "{n} of {m}" (the Validator's ruling
  on [Zetrach-Solution/power-grid-dt-history#1589](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1589), item 1; spec [Zetrach-Solution/power-grid-dt-history#1595](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1595), acceptance 7(b)): `{m}` is that child's counted substations at the shared hour, served
  with the share, and `{n}` those with net flow below zero, so `{share}` is `{n}` over `{m}`. The EN singular follows
  `{m}`, and the wording keeps the verb off `{n}`, so it reads right for any `{n}`.
- **The status bar keeps "Status bar, claim"**, which already says the values are estimates and that hourly values are
  not validated. It does not say "model estimates": in the glossary that marks some substations' series only. Its info
  button is named "Status bar, claim, about" and opens "Status bar, claim, detail", which explains the claim and
  nothing more: no count (the count's home is the Profile head) and no second not-validated clause (the Validator on
  [Zetrach-Solution/power-grid-dt-history#1591](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1591)). The claim is the one status bar item that never drops, under "Show all" or the dropping order (the map
  position and zoom go first). It is on the headroom page too. Below 1100, where the status bar is not drawn, the
  sheet or the drawer carries it once (the Validator's ruling on [Zetrach-Solution/power-grid-dt-history#1589](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1589), item 2).
- **The map credit is one short mark** at the map's bottom right, "Map credit, short": OpenStreetMap's credit, linked
  to its copyright page as its attribution guidance asks, and GSI's, whose place-name layer the map keeps (the project
  lead, 2026-11-19). Its info button, "Map credit, about", opens the full credit and the terms: "Status bar, basemap
  credit", "Map, attribution, place names", "Map, attribution, borders" and "Map, place names note" (`shell.md`), then
  "Map credit, terms link", which opens Documentation's "Sources and terms", where each source's licence is linked.
- **Rows that leave only when no build reads them.** The status bar's count line and its screening line left once the
  laptop frame's status bar ([Zetrach-Solution/power-grid-dt-history#1600](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1600)) stopped drawing them. "Top bar, period" stays: Monitoring reads it for the period
  it covers. "Finding, as of" and "Card, estimate built" stay while Monitoring and the headroom card read them; each
  leaves in the product manager's change after the build that stops reading it, so the served copy never lacks a row
  a build still reads.
- **The station Profile's lowest hour** (slice C, `spec-one-fact-one-place.md` at [Zetrach-Solution/power-grid-dt-history#1595](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1595)): "Profile, station, lowest
  net flow" labels the figure, the glossary's "lowest net flow of the year", the smallest hourly net flow at the
  substation over the year, in MW; "Profile, station, lowest net flow, hour" gives the hour it falls in, `{hour}` in
  the time card's long form. It is not "Card label, lowest hour", which is the headroom card's and names a headroom
  value. The label carries no not-validated clause, because "Status bar, claim" says it once for the page (the
  laptop frame's one home); the year is not typed either, since the time card's date carries it. The operating
  capacity beside it keeps "Card label, capacity" (`headroom.md`).
- **The tab labels are the existing rows**: "Inspector, tab, headroom", "Inspector, tab, data" and "Inspector, tab,
  method" on the headroom page. The net-flow page has no tabs ([#349](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/349), slice 3).

| Key | EN |
|---|---|
| KPI strip, no selection | No substation selected |
| KPI strip, hint | Select a substation to see its values. |
| Inspector, head, about | About this count |
| Inspector, head, Japan, short | {m} of {kn:stations.headline} substations counted |
| Inspector, head, utility area, short | {m} of {total} substations counted |
| KPI strip, not counted | Not counted |
| KPI strip, not counted, about | Why this substation is not counted |
| Why, short, series-shared | No series of its own |
| Why, short, no-covariates | No series of its own |
| Why, short, negative-demand | Estimated total demand below zero in at least one FY{fy} hour |
| Why, short, no-capacity | No operating capacity |
| Why, short, no-published-flow | Level from equipment capacity, not set by a published flow |
| Status bar, claim, about | About the estimates |
| Status bar, claim, detail | Each substation's hourly values are this project's estimates from public data. How they compare with measurements is in Monitoring, on the Validation tab. |
| Map credit, short | [© OpenStreetMap](https://www.openstreetmap.org/copyright) · GSI |
| Map credit, about | Map sources and terms |
| Map credit, terms link | The terms of use of each source |
| Profile, station, lowest net flow | Lowest net flow of the year (MW) |
| Profile, station, lowest net flow, hour | at {hour} |
| Profile, bar, below zero | {child}: net flow below zero at this hour at {n} of {m} counted substations ({share}%) |
| Profile, bar, below zero_one | {child}: net flow below zero at this hour at {n} of {m} counted substation ({share}%) |

JA UI copy:

```text
| KPI strip, no selection | 配変を選んでいません |
| KPI strip, hint | 配変を選ぶと値を表示します。 |
| Inspector, head, about | この数について |
| Inspector, head, Japan, short | 配変{kn:stations.headline}か所中{m}か所を集計 |
| Inspector, head, utility area, short | 配変{total}か所中{m}か所を集計 |
| KPI strip, not counted | 集計対象外 |
| KPI strip, not counted, about | この配変を集計対象にしていない理由 |
| Why, short, series-shared | 独自の系列がない |
| Why, short, no-covariates | 独自の系列がない |
| Why, short, negative-demand | {fy}年度のある時間に推計した総需要が負 |
| Why, short, no-capacity | 運用容量がない |
| Why, short, no-published-flow | 水準が公開された潮流ではなく設備容量から来ている |
| Status bar, claim, about | 推計について |
| Status bar, claim, detail | 各配変の時間別の値は、本プロジェクトが公開データから推計したものです。実測との比較は、モニタリングの「検証」タブにあります。 |
| Map credit, short | [© OpenStreetMap](https://www.openstreetmap.org/copyright)・国土地理院 |
| Map credit, about | 地図の出典と利用条件 |
| Map credit, terms link | 各出典の利用条件 |
| Profile, station, lowest net flow | 年度最小ネット潮流(MW) |
| Profile, station, lowest net flow, hour | {hour} |
| Profile, bar, below zero | {child}:この時刻、集計対象の配変{m}か所のうち{n}か所({share}%)でネット潮流が負 |
```

## Slot empty states

The shell frame (`docs/design/spec-pluggable-views.md`) draws a slot's empty state in place of its view when the
view fails, or when a figure it would draw arrives without its basis, grain or denominator (sections 3 and 6). The
frame takes the text as a required value; there is one row per slot, keyed by the slot id. The list is the
fourteen slots of the Designer's slot list ([Zetrach-Solution/power-grid-dt-history#1398](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1398), section 2), the same as `SLOTS` in `web/src/shell/contract.ts` ([Zetrach-Solution/power-grid-dt-history#1396](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1396)).

- **One text serves both causes**, so each row is true of either: it says what cannot be shown and where to go
  next. It never apologises and never says "error".
- **"Cannot be shown", not "is hidden" or "has no value"**: the row does not imply that a value exists behind it,
  and does not claim that none exists. It names no figure and no estimate, so it makes no claim about the values.
- **The next step names only what the frame keeps**: search and the path in the top bar, the hour, the area, the
  About page, and reloading the page. The legend's row adds that the map's colours have no key without it, so the
  map is not read without one.
- The words in the rows ("section menu", "indicative headroom card", "summary card", "hour control") describe the parts; they
  are not slot names. "Indicative headroom" in them is the glossary's term; the part names around it are not glossary
  terms.

| Key | EN |
|---|---|
| Slot empty, rail | The section menu cannot be shown. Search for a substation or a place from the top bar, or reload the page. |
| Slot empty, map.canvas | The map cannot be shown for this selection. Choose another hour or area, search for a substation from the top bar, or reload the page. |
| Slot empty, map.toolbar | The map controls cannot be shown. Reload the page. |
| Slot empty, map.legend | The legend cannot be shown for this selection, so the map's colours have no key. Choose another hour or area, or reload the page. |
| Slot empty, inspector.section.headline | The indicative headroom card cannot be shown for this selection. Choose another substation, or reload the page. |
| Slot empty, inspector.section.hour | The values at the chosen hour cannot be shown for this selection. Choose another hour, or reload the page. |
| Slot empty, inspector.section.extremes | The lowest hour in the estimate and the operating capacity cannot be shown for this selection. Choose another substation, or reload the page. |
| Slot empty, inspector.section.year | The year chart cannot be shown for this selection. Choose another substation or area, or reload the page. |
| Slot empty, inspector.section.related | The related areas and substations cannot be shown for this selection. Move to them with the path in the top bar or with search, or reload the page. |
| Slot empty, inspector.section.summary | The summary card cannot be shown for this selection. Choose another hour or area, or reload the page. |
| Slot empty, inspector.section.trend | The year trend cannot be shown for this selection. Choose another area, or reload the page. |
| Slot empty, inspector.section.children | The list of areas and substations within this selection cannot be shown. Move with the path in the top bar or with search, or reload the page. |
| Slot empty, time.panel | The hour control cannot be shown. Reload the page to choose an hour. |
| Slot empty, status.bar | The status bar cannot be shown. The caveat is on the About page; reload the page. |

JA UI copy:

```text
| Slot empty, rail | セクションのメニューを表示できません。上部の検索で配変や地点を探すか、ページを再読み込みしてください。 |
| Slot empty, map.canvas | この選択では地図を表示できません。時刻やエリアを変えるか、上部の検索で配変を探すか、ページを再読み込みしてください。 |
| Slot empty, map.toolbar | 地図の操作ボタンを表示できません。ページを再読み込みしてください。 |
| Slot empty, map.legend | この選択では凡例を表示できないため、地図の色の意味を示せません。時刻やエリアを変えるか、ページを再読み込みしてください。 |
| Slot empty, inspector.section.headline | この選択では接続余地の目安のカードを表示できません。別の配変を選ぶか、ページを再読み込みしてください。 |
| Slot empty, inspector.section.hour | この選択では、選んだ時刻の値を表示できません。時刻を変えるか、ページを再読み込みしてください。 |
| Slot empty, inspector.section.extremes | この選択では、推計で最も低い時刻と運用容量を表示できません。別の配変を選ぶか、ページを再読み込みしてください。 |
| Slot empty, inspector.section.year | この選択では1年間のグラフを表示できません。別の配変やエリアを選ぶか、ページを再読み込みしてください。 |
| Slot empty, inspector.section.related | この選択では関連するエリアや配変を表示できません。上部の階層表示か検索から移動するか、ページを再読み込みしてください。 |
| Slot empty, inspector.section.summary | この選択では概要のカードを表示できません。時刻やエリアを変えるか、ページを再読み込みしてください。 |
| Slot empty, inspector.section.trend | この選択では1年間の推移を表示できません。別のエリアを選ぶか、ページを再読み込みしてください。 |
| Slot empty, inspector.section.children | この選択に含まれるエリアや配変の一覧を表示できません。上部の階層表示か検索から移動するか、ページを再読み込みしてください。 |
| Slot empty, time.panel | 時刻の操作部を表示できません。時刻を選ぶには、ページを再読み込みしてください。 |
| Slot empty, status.bar | ステータスバーを表示できません。注意書きは「このサイトについて」のページにあります。ページを再読み込みしてください。 |
```

## Open before it ships

- **The caveat** (Validator). The three rows restate what the validation account says and add no claim. The
  Validator checks them against the account's "Published flow" section, for a series at each of the three series
  bases, and that the About row keeps its pointer to the validation account.
- **Analyst line and run label** (Lead, 2026-10-22). The analyst line is the tier-count line already in
  `grid-web.md` ("First screen, check line", [Zetrach-Solution/power-grid-dt-history#787](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/787)), shown on the Overview and in the Net-flow map module; it has no
  row here. The run label is a different line, above every chart and on every export of an internal build, naming the
  estimate run; it is the row above. The two keep separate names.
- **Run label is internal-only** (Lead's rulings, 2026-10-23). The served estimate is not a released estimate tag, and
  a run id is internal jargon, so a member build never shows this row and shows neither the estimate version nor any
  run id anywhere. Members see "Estimate status, member" in `grid-web.md` instead, which names no version. The Product
  Engineer's test in `web/` checks that a member build renders the status row, and neither the run label nor the
  top bar's estimate release.
- **Supply-demand balance** (Lead, 2026-10-22): estimate-side quantities only, estimated demand and estimated PV
  aggregated over areas and hours. It never shows the area supply-and-demand record or any examiner statistic beside
  the estimate. It has no copy of its own until its content is defined.
- **Compare series card.** Shown only once "add series" works in `web/` and the 0033 API serves the area series.
- **No series-basis pointer.** The About row does not say what each substation's series rests on: those words are
  held back on the register's standing ruling, and return only on a Validator and Lead ruling.
- **Headroom card** ([Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 12, 2026-11-05). The Overview opens the demo's central module, so step 1 of the walk
  leads to step 2 on screen. It names the task with the glossary's terms (indicative headroom, for added load and
  added generation) and states no value; it sits first because the headroom module is the demo's subject. It names no
  time step: the map shows one value per substation for the year and does not follow the time cursor (Reviewer, [Zetrach-Solution/power-grid-dt-history#1115](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1115)).
- **Below-zero card.** Uses "counted substations", whose glossary row is in [Zetrach-Solution/power-grid-dt-history#787](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/787); this file merges after it.
- **Imbalance** (Lead agreed, 2026-10-22). No row yet. In Japanese power markets the usual Japanese word for imbalance names a balancing group's deviation from its plan, a
  different thing from the supply-demand gap the direction means. When the analysis
  is defined it takes an English term that cannot be confused with that, such as "supply-demand gap", with its own
  glossary row first.
- **Internal-preview rows elsewhere.** `shell.md` "About, what this is, text" and the glossary rows "internal preview"
  and "not for publication" say every such page carries the banner. They change when grid-0.6.0 removes it, in the
  same release, not before.
