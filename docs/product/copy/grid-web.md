# Copy: the new grid front end (first screen)

Product manager, 2026-10-22, for the product engineer's grid-0.6.0 prototypes (`web/`; design brief
`PGDT_state/pm/grid_web_brief.md`). It holds only the strings that no other copy file has. Every other string the new
front end shows comes from the file that already holds it, keyed as in that file. The prototypes' placeholders map as
follows:
- "Loading…": `shell.md`, `Shell, loading`.
- Net-flow legend: `station-card.md`, the net flow row (`net`).
- The typical-day chart: `station-card.md`, the typical-day rows (weekday, weekend, typical day by month). The glossary's
  "typical day" (`docs/GLOSSARY.md`) is a station's net flow averaged hour by hour over one month, separately for
  weekdays and weekend days. A chart that averages each clock hour over the whole year is not a typical day. It would
  need its own glossary term first, and none is proposed here.

**Rules the text follows.**
- No figure is typed. Counts are `{kn:<key>}` placeholders from `docs/key_numbers.json`. `{date}` and `{hh}` are filled
  from the build's opening-finding record, and `{excluded}` from the build's filter, never from config.
- The opening rows describe the rule the Validator agreed (`PGDT_state/validator/opening_finding_rule_2026-10-22.md`):
  the FY2024 hour with the lowest summed net flow over the counted substations. If the rule changes, the reason row
  changes with it, here first.
- The first-screen check line restates the validation account's tiers with their register-basis counts. It is the same
  basis as the card's area lines and adds no claim. Claims route: Validator, then Reviewer, then the Lead.
- **One counted set for every build** (decision 0038, 2026-10-27). It replaces the Lead's ruling on [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) (2026-10-22), under which
  a member build gave no reasons for the substations it left out. The counted substations are those with a series
  of their own, with the covariates their estimate needs, and with no hour of total demand below zero; substations
  compared with measurements are counted (glossary, "counted substations"). "Ranking, left out, internal" names the
  reasons on every build. "Ranking, left out" is no
  longer served; it is removed once no build reads it. The Lead confirmed the one set on 2026-10-27, on the
  Validator's recommendation. Every count of left-out substations, the combined `{excluded}` and any count per reason,
  comes from the one eligibility computation, on the register basis, and is never typed. The member build gets these
  rows only once Platform's 0038 change serves the full reason codes to members.
- **The card names the reason** (decision 0038; Lead, 2026-10-29, for grid-0.6.0). A substation outside the counted set
  shows the "notCounted" row keyed by its reason code, the code the bundle serves as `flagReason` from the headroom
  flags (Platform, 2026-11-13): `series-shared`, `no-covariates` and `negative-demand` are the codes that leave a
  substation out of the counted set. The key is the code itself, so the card looks the row up and never shows the
  code or a served string. `series-shared` and `no-covariates` both read as "no series of its own", as the
  glossary's own series says and as "No value, why" in `headroom.md` already reads. A code with no row shows no
  sentence. There is no row for `compared-with-measurements`, which no route serves, since compared substations are
  counted; nor for `no-own-series`, which is served as `series-shared`.
  "Card, not counted" stays for a build that has no code.
- **One opening shape, from the API** (Platform's 0033 draft, `OpeningFinding`). `{reason}` is the row the finding's
  `hour.labelKey` names, `opening.hourLabel` (the hour called the lowest in the estimate); the row key matches the
  API's label key, so no mapping sits between them. The hour may be called the lowest in the estimate. No opening
  row names an area or a substation.
- The ranking caveat is the Validator's wording (ruling addendum D, 2026-10-22), under the left-out line.
- The ranking heading names what is counted: the counted substations (glossary) whose net flow is below zero at the
  hour shown. The left-out line, directly under the heading, says how many the filter removed, as one combined number.
- **The opening statement belongs to the opening hour only** (Lead, 2026-10-22, after the Product Designer's review of
  prototype C2 found it rewritten with the cursor's hour while still calling it the lowest). Once the cursor leaves
  the opening hour, "Opening, after the cursor moves" keeps the opening hour and its reason and names the hour now
  shown. `{view_date}` and `{view_hh}` are the cursor's; `{date}`, `{hh}` and `{reason}` never change with it.
- **The opening hour lives on the time card** (Lead's ruling of 2026-11-19; the Designer's placement in
  `spec-one-fact-one-place.md`, [Zetrach-Solution/power-grid-dt-history#1618](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1618)). One icon button after the hour label carries it, and "Opening, button" is its
  accessible name. Its tooltip is "Opening, short" while the cursor is at the opening hour and "Opening, after the
  cursor moves" once it has moved; away from the opening hour a press moves the cursor back, and "Opening, return"
  names that action. These three rows are the only opening rows the time card reads. The name says which hour the
  button is about, not what a press does, because at the opening hour a press does nothing.
- **Two map notes, kept apart** (Lead, 2026-10-22). "Map note, no service area" is for substations with recorded
  coordinates but no estimated service area. The map does not draw them (Product Designer, [#305](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/305): the hollow circles
  are gone from both maps), and search finds them. "Map note, not drawn" is for those with neither a service area
  nor coordinates. `{n_points}` and `{n_unplaced}` are build values, from the build definitions `service_area_points`
  and `service_area_unplaced`, never typed. The notes do not say "in the
  register": the counts are over the substations the map covers (register coverage), and in this project the register
  is a larger list (Validator, 2026-10-27). Each note shows only when its count is
  above zero.
- **In the legend the two notes sit under one collapsed row** (the Designer's ruling on [Zetrach-Solution/power-grid-dt-history#1567](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1567), 2026-11-18). "Map
  note, not drawn, all" is the row's label and opens to the two notes as they are. `{n}` is `{n_points}` plus
  `{n_unplaced}`, added by the page from the same build values, never typed; the row shows only when `{n}` is above
  zero, and inside it each note still shows only when its own count is. The label is a phrase with no full stop,
  because the sentences under it carry the reasons. It says "not drawn" without "on the map": the row is in the
  map's legend, and the longer form wrapped to two lines at the legend's 224 px in EN (the Designer's walk of [Zetrach-Solution/power-grid-dt-history#1574](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1574)).
- **The service areas are said to be approximate** (Lead, 2026-10-27). "Map note, service areas approximate" shows
  on every map that draws estimated service areas, the net-flow map and the headroom map alike, for members and
  internal builds, with no count. The areas are drawn around the substations' recorded locations (the glossary's
  Voronoi tessellation) and simplified for drawing (Platform [Zetrach-Solution/power-grid-dt-history#888](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/888)), so a boundary is indicative only. The note does
  not name the method or give how far a boundary may move: no figure is typed, and the reader needs only that the
  line is approximate and is not the utility's. It ships with or after [Zetrach-Solution/power-grid-dt-history#888](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/888)'s simplification, never before, or it
  would describe a step the served map did not take (Validator, 2026-10-27).
- **The legend states its scale's basis.** By default the scale is fixed for the period (Lead, 2026-10-22), and
  `{scale}` is a build value, never typed. The "follows the hour" toggle is optional; when it is on, the legend shows
  the follows-the-hour note instead.
- The check line no longer opens "Estimates, not measurements": where a utility publishes a substation's flow, the
  estimate uses it (the validation account, "Published flow"), so the denial was false for those series (Validator on
  [Zetrach-Solution/power-grid-dt-history#791](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/791), 2026-10-22). Most of the substations compared with measurements are in the Tokyo area, where that comparison
  is not independent of the calibration, so the line says so (Validator on [Zetrach-Solution/power-grid-dt-history#787](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/787)).
- **No member row says "ranking".** The area list is a share by area, not a ranking, so the left-out line says
  "left out of this count", as the internal row does, and the card's not-counted rows say "Not among the counted
  substations", the glossary term, with their reasons unchanged (the Validator, 2026-11-16). The keys keep their
  names.
- **A count takes a plural form**, as `headroom.md` sets out: a `_one` variant in English for a count of 1, and the
  bare key in Japanese.
- **The estimate's status on member builds** (Lead's ruling, 2026-10-23). The estimate served is not a released
  estimate tag. "Estimate status, member" tells a member the figures are an estimate under development (glossary). It
  names no version and never says "released". Internal views show the build's own label instead, and a member build
  shows no run label that carries a version.

| Key | EN |
|---|---|
| First screen, check line | Estimates, built on the utilities' published flow where there is one, apart from the measurements held back for checking. Of {kn:stations.headline} substations, {kn:tiers.register.total.T1} are compared with measurements, most of them in the Tokyo area, where the method was calibrated; {kn:tiers.register.total.T2} are checked against the area total only; {kn:tiers.register.total.T3} are not yet validated; and {kn:tiers.register.total.none} have no validation tier yet. |
| Opening, short | Opened at the FY2024 hour of lowest total net flow across the counted substations |
| opening.hourLabel | the hour of FY2024 with the lowest total net flow in the estimate, across the counted substations |
| Opening, after the cursor moves | Opened at {date} {hh}:00: {reason}. You are now viewing {view_date} {view_hh}:00. |
| Opening, return | Back to the opening hour |
| Opening, button | Opening hour |
| Chart, PV legend | PV |
| Panel, nothing selected | Select a substation on the map. |
| Ranking, heading | Share of the counted substations with net flow below zero at this hour, by area |
| Ranking, left out | {excluded} substations are left out of this count. |
| Ranking, left out_one | {excluded} substation is left out of this count. |
| Ranking, left out, internal | {excluded} substations are left out of this count: those with hours of total demand below zero, those compared with measurements, and those without a series of their own. |
| Ranking, left out, internal_one | {excluded} substation is left out of this count: one with hours of total demand below zero, one compared with measurements, or one without a series of its own. |
| Ranking, caveat | A negative value here means the estimated PV is larger than the estimated demand at that substation. No substation's PV is checked against a measurement, so the largest values are estimates. |
| Card, not counted | Not among the counted substations. |
| notCounted.series-shared | Not among the counted substations: this substation has no series of its own. |
| notCounted.no-covariates | Not among the counted substations: this substation has no series of its own. |
| notCounted.negative-demand | Not among the counted substations: this substation's estimated total demand is below zero in at least one FY2024 hour. |
| Legend, fixed scale | Fixed scale for {period}: ±{scale} MW, so a colour means the same value at every hour. Values beyond it take the end colour. |
| Legend, follows the hour, toggle | Scale follows the hour |
| Legend, follows the hour, note | Scale for this hour only: ±{scale} MW. Colours at different hours cannot be compared. |
| Estimate status, member | These figures are an indicative estimate, and the method behind them is still under development, so they may change as it is refined. |
| Map note, no service area | {n_points} substations have no estimated service area and are not drawn on the map; search finds them. |
| Map note, no service area_one | {n_points} substation has no estimated service area and is not drawn on the map; search finds it. |
| Map note, not drawn | {n_unplaced} substations have no recorded location and are not drawn on the map; search finds them. |
| Map note, not drawn_one | {n_unplaced} substation has no recorded location and is not drawn on the map; search finds it. |
| Map note, not drawn, all | {n} substations not drawn |
| Map note, not drawn, all_one | {n} substation not drawn |
| Map note, service areas approximate | Estimated service areas are approximate: each is drawn from the substations' recorded locations and simplified for the map, so its boundaries are indicative and are not a utility's own supply territory. |

JA UI copy:

```text
| First screen, check line | 推計値です。電力会社が潮流を公開している箇所では、検証のために取り置いている実測を除き、それを用いています。配変{kn:stations.headline}か所のうち、実測と照合した配変が{kn:tiers.register.total.T1}(大半は手法を標定した東京エリア)、エリア合計とのみ照合した配変が{kn:tiers.register.total.T2}、未検証の配変が{kn:tiers.register.total.T3}、検証区分が未付与の配変が{kn:tiers.register.total.none}です。 |
| Opening, short | 2024年度のうち、集計対象の配変のネット潮流の合計が最も小さい時刻で開いています |
| opening.hourLabel | 2024年度のうち、推計で集計対象の配変のネット潮流の合計が最も小さい時刻です |
| Opening, after the cursor moves | {date} {hh}時に開きました。{reason}。いま表示しているのは{view_date} {view_hh}時です。 |
| Opening, return | 開いた時刻に戻る |
| Opening, button | 開いた時刻 |
| Chart, PV legend | 太陽光発電 |
| Panel, nothing selected | 地図上で配変を選んでください。 |
| Ranking, heading | 集計対象の配変のうち、この時刻にネット潮流が負の配変の割合(エリア別) |
| Ranking, left out | この集計からは{excluded}か所の配変を除いています。 |
| Ranking, left out, internal | この集計からは{excluded}か所の配変を除いています。総需要が負になる時間がある配変、実測と照合した配変、系列を持たない配変です。 |
| Ranking, caveat | ここでの負の値は、その配変で推計した太陽光発電が推計した需要を上回っていることを示します。太陽光発電を実測と照合した配変はないため、最も大きな値も推計値です。 |
| Card, not counted | 集計対象の配変に含めていません。 |
| notCounted.series-shared | 集計対象の配変に含めていません。この配変には独自の系列がありません。 |
| notCounted.no-covariates | 集計対象の配変に含めていません。この配変には独自の系列がありません。 |
| notCounted.negative-demand | 集計対象の配変に含めていません。この配変は、2024年度のある時間に推計した総需要が負になっています。 |
| Legend, fixed scale | {period}を通じて固定したスケール:±{scale} MW。同じ色はどの時刻でも同じ値を表します。範囲を超える値は端の色で示します。 |
| Legend, follows the hour, toggle | スケールを時刻に合わせる |
| Legend, follows the hour, note | この時刻だけのスケール:±{scale} MW。時刻が違うと、色どうしは比べられません。 |
| Estimate status, member | これらの値は目安としての推計で、その手法は引き続き開発中です。手法の改良にあわせて値が変わることがあります。 |
| Map note, no service area | {n_points}か所の配変は推定供給区域がないため、地図には示していません。検索では見つかります。 |
| Map note, not drawn | {n_unplaced}か所の配変は位置の記録がないため、地図には示していません。検索では見つかります。 |
| Map note, not drawn, all | 地図に示していない配変{n}か所 |
| Map note, service areas approximate | 推定供給区域は近似です。配変の記録された位置から描き、地図用に簡略化しているため、境界は目安であり、電力会社が実際に供給している範囲ではありません。 |
```

## Open before it ships

- **First screen, check line.** The panel asked for it, and the Lead recommends it: no first-screen version today
  answers "how much is checked". The counts are on the register basis, the same as the card's area lines. The Validator
  checks the wording against the account, and that the four counts add up to the headline.
- **Opening rows.** The rule is agreed (Validator, `PGDT_state/validator/opening_finding_rule_2026-10-22.md` and
  `eligibility_filter_2026-10-22.md`), and the build's opening record says so (`agreed` true), so "Opening, short"
  states the rule with no caveat (Lead, 2026-11-04, from the real-data walk). A build whose record had `agreed` false
  would need a placeholder row first; none is kept, because no build serves one.
- **Ranking, heading and left-out line** (Lead's ruling, 2026-10-22; filter agreed by the Validator). The ranking ships
  only on the counted substations. `{excluded}` is the number the filter left out, computed by the build and never
  typed. It is one combined count, so the page never shows any one reason's count.
- **After the cursor moves, and the legend** (Lead, 2026-10-22). The Validator checks that "Opening, after the cursor
  moves" makes no claim about the hour now shown, and the Product Engineer's build is walked with Playwright before
  either ships.
