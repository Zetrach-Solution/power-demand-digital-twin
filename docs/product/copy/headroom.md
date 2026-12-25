# Copy: the indicative headroom module

Product manager, 2026-10-22, for the grid workbench's headroom module (Lead's strategy note of 2026-10-22, for
distributed-resource developers; brief `PGDT_state/pm/grid_web_brief.md` section 7). The claim and its limits are the
Validator's ruling (`PGDT_state/validator/headroom_ruling_2026-10-22.md`); this file composes it as page text. The terms
(indicative headroom, load headroom, reverse-flow headroom, connection study, basis marker) are in `docs/GLOSSARY.md`
first.

**What this file reuses rather than repeats.** The levels note travels with the module, because headroom is a level
quantity; it is `register.md`'s "Levels note" row, shown as it is. The duration curve is the glossary's term. The
footer caveat of the workbench is `workbench.md`'s.

**Rules the text follows.**
- No figure is typed. `{run}` is the run id, on internal builds only. `{built}` is the date the estimate's build was
  made (the read model's `as_of`, the JST date of `build_info.built_at`).
  `{share}`, `{hours}`, `{value}`, `{capacity}`, `{field}`, `{date}`, `{excluded}` and `{claim_id}` are build values
  with the run id, never config.
- **No version and no run id on member builds** (Lead's rulings, 2026-10-23). The served estimate is not a released
  estimate tag, and a run id is internal jargon. A member row says "an estimate under development" (glossary) with
  `{built}` instead: "Headroom, caveat, member" and "Download, file note, member". The internal rows keep `{run}`.
- **A count takes a plural form.** A row whose text counts something has a `_one` variant in English, used when the
  count is 1; the row without a suffix is the form for every other count (the i18next convention, which falls back to
  the bare key). Japanese has no plural, so the Japanese block holds the bare key only.
- **Member builds show both sides** (decision 0038, 2026-10-27). Members see the load side, the basis marker, the side switch and the
  technology filter, as internal builds do. The rule this replaces (Validator and Lead, 2026-10-22) kept them off
  member builds because the basis marker can single out substations whose flow is held back. The record lets members
  see that designation, never the measured values. Member and internal rows now differ only where a run id or an
  estimate version would show (the rulings of 2026-10-23, unchanged): a member build uses "Headroom, caveat, member".
  "Headroom, member heading" and "Headroom, load not shown" are no longer served; they are removed once no build reads
  them.
- **"Differs" names the quantity, so a side-by-side comparison meets a specification, not an excuse** (Lead, from the
  Researcher's note of 2026-10-22). It never says which value is right. The TEPCO Power Grid sentence paraphrases that
  utility's notes on its forecast-flow information, read on 2026-10-22 (Validator's ruling, finding 4). It speaks of
  "operating capacity values in the forecast-flow tables", never "published capacity values", which names the old
  map. The document is marked "no reproduction", so it is never quoted. Its address and the date read are in
  `docs/product/claims/external-sources.md`, so a change in the notes triggers a recheck. It names one utility only,
  because only that one has been checked.
- **The headroom map opens with nothing selected** (redesign brief S1, 2026-11-09), so its empty panel is the first
  thing a member reads in it. "Panel, nothing selected, headroom" says what to do and what they will get; the
  net-flow analysis keeps `grid-web.md`'s "Panel, nothing selected".
- **The map's file names its scope** (redesign brief S8, 2026-11-09). "Download, file scope" is a header line of the
  file: `{scope}` is the area names of the current choice, in the file's language, joined as the area chips join
  them, or "Download, file scope, all areas"; `{n}` is the rows in the file. Both come from the request and the
  file, never typed. A filter or list narrower than an area names the area it lies in. The line counts the file,
  never the area: it does not say how many of the area's substations show a value, because the file travels
  without the page and a selection must not read as the area's total (Reviewer, [Zetrach-Solution/power-grid-dt-history#1229](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1229)). The file name carries the same
  scope as area codes, which is the data side's.
- **The size mark** (project lead, 2026-11-10, [#290](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/290); the Validator's conditions in
  `PGDT_state/validator/ruling_headroom_threshold_mark_2026-11-09.md`, and section F of
  `headroom_ruling_2026-10-22.md` as amended on 2026-11-10: a typed size is allowed as the mark, not as a line over
  the duration curve). The counts' `_one` rows are EN only, as for every count row in this file. The member types a size; a substation is
  marked where its stored share-of-hours headroom on the side in view is at least that size. The rows follow:
  - The statement is the Validator's sentence, "Size mark, statement", shown once above the list and the map, beside
    the control; it keeps to two lines at 390 px (Product Engineer, 2026-11-10). It is always drawn with its side
    row, "Size mark, side, generation side" or "Size mark, side, demand side", which names the side and its formula
    in the glossary's words. A marked row carries a symbol only, whose accessible name is the side row and the
    statement. No row says fits, can connect, available, suitable or passes. `{size}` is the member's own entry,
    shown back as typed; `{share}` is the build's share-of-hours value, as in "Legend, headroom statistic", so the
    statement and the legend say "at least" alike; nothing else is typed.
  - "Size mark, caveat" and "Headroom, connection study" sit beside the control, on every surface where the mark is
    set, in the control's disclosure and never over the map.
  - The count names its denominator: the substations in the current selection that have a value on that side.
    `{marked}` and `{total}` come from the served rows. A substation with no value is in neither number and keeps its
    no-value state; "Size mark, no value" says so once. The load side's count reads "with a load value", and the
    basis marker "Built on a published flow" ("Basis marker, published flow") shows beside its statement. "Current
    selection" is the list's filter (area, municipality, voltage); before the list lands, the chosen areas.
  - The two sides are two marks with two counts. No row combines them, and none says "either".
  - The mark orders nothing: no row names an order, a list of areas or a count per area.
  - The statement names FY{fy}. When a window is built under the 2026-11-01 ruling, its rows name the window and come
    in their own pull request.
- **No project-size line on the duration curve.** A size drawn over the duration curve would turn a screening value
  into a pass or fail reading (Validator, 2026-10-22). The card offers only the curve's own gridlines and the
  share-of-hours value; the size mark is on the map and the list.
- **It is a screening bound, never connectable capacity.** The page never calls its own value hosting capacity or
  available capacity, and never says "can connect". The caveat and the "Differs" rows name a utility's available
  capacity only as the other quantity. No row says the largest, highest or best headroom, and no view sums it: the
  first row of a list sorted by headroom is a position, not a maximum.
- **Who shows no value, and why** (Validator): no operating capacity; a series that is not the substation's own;
  hours of total demand below zero; and, for load headroom only, a substation whose level no published flow set. Each
  has its own line, so the page always says why. The count left without a value is one build number.
- **"No value, count" counts the reverse-flow side only, and says so** (Lead, 2026-11-03, [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 2). The build
  number counts the reverse-flow map alone, and the load map's count differs (Validator's note on [Zetrach-Solution/power-grid-dt-history#1008](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1008)), so the row
  names its side and its denominator. Bindings: `{excluded}` = `headroom.n_no_value`, `{total}` =
  `stations.headline`, both read from `docs/key_numbers.json` and never typed. The row says "reverse-flow headroom",
  the glossary's term for that side, where the ruling said "generation headroom", which is not in the glossary.
- **The load map says how many show no value, and why** ([Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 11, finding 1, 2026-11-05). "No value, count,
  demand side" binds `{excluded}` and `{total}` to the map response's own `counts.withoutValue` and `counts.units`,
  which the server counts from the lists the map is drawn from, so nothing is typed. One "No value, why, <code>" line
  per code in `counts.byReason`, with `{n}` its count; the key is the API's reason code, and an unknown code shows no
  line. Each line reuses wording already cleared for members: "no-covariates" and "series-shared" both read "no
  series of its own", as in `memberReason.noOwnSeries` and `grid-web.md`'s `notCounted.no-covariates`, so the page
  shows one line with their sum; "no-published-flow" says what the member caveat already says. No line names a
  covariate, a model or a layer. The keys say "demand side" and "why" because "load" and "reason" are risk words in
  `dt/core/disclosure_rules.py`, and the text is unaffected.
- **The two reasons a member may be told** are `memberReason.noOwnSeries` and `memberReason.negativeDemand`. Their row
  keys match the API's `MemberReason` values (0033 draft). Neither is ever shown beside a layer, tier or basis word
  (Validator's condition, 2026-10-22; it stands until the Validator restates or lifts it after decision 0038). "No
  value, no capacity" and "No value, load, level from capacity" show on every build (decision 0038, 2026-10-27):
  the second names what set the level, a basis word, which members may now see.
- **C is the operating capacity** (`opcap_mva`, MVA read as MW), one filed definition for every substation
  (Validator, ruling G). The engine's own C is larger in four areas, so the headroom shown there is on the cautious
  side, and "Area note, capacity gap" says so in the areas a recorded build threshold selects. `{area_list}` and
  `{share}` are build values; the note never claims the true headroom is higher.
- **The above-capacity mark waits on one check** (ruling I): on the model layers the net flow was scaled from the
  larger C, so hours above operating capacity can come from the capacity mismatch. Platform counts them under both
  Cs; where they differ materially the mark shows only with the capacity-gap note, or not at all.
- **The long-feeder flag waits for one agreement** before it ships: Platform's and the Operator's flag counts at the
  4 km threshold must match (Validator's condition).
- **The long-feeder flag** (ruling J) is computed for every substation from public geometry with one recorded
  threshold. It describes the thermal bound's limit, never the estimate's accuracy, and is shown in every area.
  Its legend note says that no flag is not a clearance; the area share is a build value, shown so the flag reads as a
  property of the land.
- **The voltage caveat** (ruling H) carries no figure: the study's "near half of capacity" and any "quarter" stay out
  of member text.
- **Negative headroom** shows as 0, with its hours counted and the mark below. The mark is shown only when `{hours}`
  is above zero, with the same wording on member and internal builds (Validator, 2026-10-22). "Detail, above
  capacity" is the separate case of headroom above the capacity, and has its own line. Headroom above the operating capacity
  is correct when the existing flow runs the other way, and the detail says so.
- The lowest single hour is shown only with its "not validated" label. Hourly values are not validated, and the page
  states no hourly accuracy.
- The technology filter chooses the side (load or reverse flow) only. It does not restrict the hours: no per-technology
  window has been ruled.
- Every export row carries the value, the capacity and its field, the estimate's build date (`{built}`), the claim
  id and the caveat (PRODUCTIONIZATION_PLAN section 4.1). It passes `dt/disclosure`. Every export adds the
  basis marker (decision 0038, 2026-10-27). An internal export also adds the run id; a member export carries no run id (Lead,
  2026-10-23).
- **The card shows labels and values** (Lead, 2026-10-23, from the Product Engineer's card). "Card label, capacity",
  "Card label, median", "Card label, hours above capacity" and "Card label, lowest hour" are the labels; the value
  beside each is the build's number with its unit in the label. The "Detail, ..." sentences stay for any surface that
  shows a sentence. The lowest-hour label keeps "not validated", because that value is never shown without it.
- **The capacity's source line** (Lead, 2026-11-20): "Card, capacity source" is read by the headroom station card's capacity block,
  in small type under the figure. It says where the value comes from in words, never the register field's name. The register's
  own date is not served, so the line carries no date; when it is, a separate row with `{date}` is added and this one stays.
- **The caveat on the card is one short line** (Product Designer, 2026-10-27: two lines at most at 390 px, about
  100 characters; the card's heading already names indicative headroom). "Headroom,
  caveat, member, lead" stays visible on the member card and on the internal card alike; the full caveat of each
  build sits behind "Claim reference" and opens on click. The line says the three limits a reader needs at a glance:
  thermal capacity only, not a utility's available capacity, not a connection study. The estimate's status is not in
  it: the footer's "Estimate status, member" says that for the whole view. The line adds no claim: each part is a
  sentence of the full caveat, shortened. It does not say "public data": the estimate is built on public data outside
  the calibration area, and the caveat says so in its own words (the Tokyo constants), so a shorter phrase would
  overstate it.
- **The build date has its own row** (Product Designer, 2026-10-27). "Card, estimate built" is a muted row in the
  basis block, and the caveat line no longer carries the date. The card's only date is the build date (the read
  model's `as_of`), so it is labelled as that and nothing else. The operating capacity has no date of its own in the
  read model; the card shows its field instead, and no row may give the capacity a date until one is recorded
  (Validator, 2026-10-27). A member card shows the build date and no run id or version; an internal card adds the run
  id.
- **"Claim reference"** is the citation on the member card: it links to the claim's text and caveat in `claims.md`.
  The claim id (the build definition's `headroom_claim_id`) is carried as data and not shown (Product Engineer,
  2026-10-29: an empty id left "()" on the card).
- **"Card, details"** labels the control that opens the card's or the footer's details (Product Engineer, 2026-10-29);
  it replaces the borrowed "Peek, open".

## Module and controls

| Key | EN |
|---|---|
| Headroom, member heading | Headroom for added generation (reverse flow), such as PV or a battery discharging |
| Headroom, load not shown | Headroom for added load, such as a data centre or a battery charging, is not shown. |
| Headroom, side, heading | Headroom for |
| Headroom, side, load | Added load |
| Headroom, side, reverse flow | Added generation (reverse flow) |
| Technology, heading | Technology |
| Technology, data centre | Data centre (load) |
| Technology, battery charging | Battery, charging (load) |
| Technology, battery discharging | Battery, discharging (reverse flow) |
| Technology, PV | PV (reverse flow) |

JA UI copy:

```text
| Headroom, member heading | 発電の追加(逆潮流)の余地。太陽光発電や蓄電池の放電など |
| Headroom, load not shown | データセンターや蓄電池の充電など、需要の追加の余地は表示していません。 |
| Headroom, side, heading | 余地の対象 |
| Headroom, side, load | 需要の追加 |
| Headroom, side, reverse flow | 発電の追加(逆潮流) |
| Technology, heading | 設備の種類 |
| Technology, data centre | データセンター(需要) |
| Technology, battery charging | 蓄電池の充電(需要) |
| Technology, battery discharging | 蓄電池の放電(逆潮流) |
| Technology, PV | 太陽光発電(逆潮流) |
```

## Map and detail

| Key | EN |
|---|---|
| Legend, headroom statistic | Headroom reached or exceeded in at least {share}% of FY{fy} hours (MW) |
| Panel, nothing selected, headroom | Choose a substation on the map, or search by name, to see its headroom over FY{fy}. |
| Panel, municipality, substations | Substations in {municipality} |
| Detail, capacity | Operating capacity: {capacity} MVA, read as MW |
| Area note, capacity gap | In {area_list}, the operating capacity filed is lower than the equipment capacity at {share} of substations, so the headroom shown there is lower than it would be on equipment capacity. |
| Flag, long feeder | Large, sparsely populated estimated service area: a long feeder is likely, so voltage may limit connection before this thermal bound. |
| Flag, long feeder, chip | Long feeder likely |
| Legend, long feeder, note | No flag does not mean voltage will not limit connection: the estimated service area's size is only a lower bound on the longest feeder. |
| Area note, long feeder share | {share}% of this area's substations carry the long-feeder flag. The flag follows the land; it does not rate the area. |
| Detail, median | Median headroom: {value} MW |
| Detail, hours above capacity | Hours with estimated flow above the operating capacity: {hours} |
| Detail, duration curve, heading | Headroom over FY{fy}, hours sorted from highest to lowest (duration curve) |
| Detail, lowest hour | Lowest hour in the estimate: {value} MW. Hourly values are not validated. |
| Detail, above capacity | Above the operating capacity at these hours, because the existing flow runs the other way and would offset the new one. |
| Mark, flow exceeds capacity | In {hours} hours of FY{fy} the estimated flow is above this substation's operating capacity, so its headroom is shown as 0 in those hours. This points to a mismatch between the capacity and the estimate, not to a recorded overload. |
| Mark, flow exceeds capacity_one | In {hours} hour of FY{fy} the estimated flow is above this substation's operating capacity, so its headroom is shown as 0 in that hour. This points to a mismatch between the capacity and the estimate, not to a recorded overload. |
| Basis marker, published flow | Built on a published flow |
| Basis marker, model estimate | Model estimate |
| Card label, capacity | Operating capacity (MVA, read as MW) |
| Card label, median | Median headroom (MW) |
| Card label, hours above capacity | Hours with estimated flow above the operating capacity |
| Card label, lowest hour | Lowest hour in the estimate (MW; hourly values are not validated) |

JA UI copy:

```text
| Legend, headroom statistic | {fy}年度の時間の{share}%以上で確保される余地(MW) |
| Panel, nothing selected, headroom | 地図上で配変を選ぶか名前で検索すると、その配変の{fy}年度の余地を表示します。 |
| Panel, municipality, substations | {municipality}の配変 |
| Detail, capacity | 運用容量:{capacity} MVA(MWとして扱っています) |
| Area note, capacity gap | {area_list}では、{share}の配変で届け出られた運用容量が設備容量を下回っているため、ここで示す余地は設備容量で求めた場合より小さくなっています。 |
| Flag, long feeder | 推定供給区域が広く人口がまばら:配電線が長いと見込まれ、この熱容量の上限より先に電圧が接続を制約することがあります。 |
| Flag, long feeder, chip | 長い配電線の見込み |
| Legend, long feeder, note | 印がなくても、電圧が接続を制約しないとは限りません。推定供給区域の大きさは、最も長い配電線の長さの下限にすぎません。 |
| Area note, long feeder share | このエリアの配変の{share}%に長い配電線の印が付いています。印は土地の条件によるもので、エリアの評価ではありません。 |
| Detail, median | 余地の中央値:{value} MW |
| Detail, hours above capacity | 推計潮流が運用容量を超える時間:{hours}時間 |
| Detail, duration curve, heading | {fy}年度の余地(時間を大きい順に並べたデュレーションカーブ) |
| Detail, lowest hour | 推計で最も小さい時間の値:{value} MW。時間ごとの値は検証していません。 |
| Detail, above capacity | これらの時間は、いまの潮流が逆向きで新たな潮流を打ち消すため、余地が運用容量を上回ります。 |
| Mark, flow exceeds capacity | {fy}年度のうち{hours}時間は、推計したネット潮流がこの配変の運用容量を上回っているため、その時間の余地を0として示しています。実際の過負荷を示すものではなく、容量と推計の食い違いを示します。 |
| Basis marker, published flow | 公開された潮流に基づく |
| Basis marker, model estimate | モデルによる推計 |
| Card label, capacity | 運用容量(MVA、MWとして扱っています) |
| Card label, median | 余地の中央値(MW) |
| Card label, hours above capacity | 推計潮流が運用容量を超える時間 |
| Card label, lowest hour | 推計で最も小さい時間の値(MW。時間ごとの値は検証していません) |
```

## Size mark

| Key | EN |
|---|---|
| Size mark, heading | Mark a size |
| Size mark, size | Size (MW) |
| Size mark, size, hint | Type a size in MW, above 0. |
| Size mark, clear | Clear the mark |
| Size mark, side, generation side | Reverse-flow side: operating capacity plus estimated net flow |
| Size mark, side, demand side | Load side: operating capacity minus estimated net flow |
| Size mark, statement | Marked: the screening bound is at least {size} MW in at least {share}% of the hours of FY{fy}. |
| Size mark, count, generation side | {marked} of the {total} substations with a reverse-flow headroom value in the current selection are marked. |
| Size mark, count, generation side_one | {marked} of the {total} substations with a reverse-flow headroom value in the current selection is marked. |
| Size mark, count, demand side | {marked} of the {total} substations with a load value in the current selection are marked. |
| Size mark, count, demand side_one | {marked} of the {total} substations with a load value in the current selection is marked. |
| Size mark, caveat | A statement about this estimate, on thermal capacity only: voltage, the lines, protection and loss of a circuit (N-1) are not tested. |
| Size mark, no value | Substations with no value are neither marked nor counted. |
| Size mark, heading, set | Mark a size · {size} MW |
| Size mark, show marked only | Show only the marked substations |
| Size mark, shown, marked | Showing {marked} marked substations in the current selection. |
| Size mark, shown, marked_one | Showing {marked} marked substation in the current selection. |
| Size mark, shown, hidden | The other {unmarked} with a value are hidden; substations with no value stay shown. |
| Size mark, shown, hidden_one | The other {unmarked} with a value is hidden; substations with no value stay shown. |

JA UI copy:

```text
| Size mark, heading | 規模の印をつける |
| Size mark, size | 規模(MW) |
| Size mark, size, hint | 規模をMW単位で入力してください(0より大きい値)。 |
| Size mark, clear | 印を外す |
| Size mark, side, generation side | 逆潮流の余地:運用容量に推計ネット潮流を加えた値 |
| Size mark, side, demand side | 需要の余地:運用容量から推計ネット潮流を引いた値 |
| Size mark, statement | 印:{fy}年度の時間の{share}%以上で、スクリーニング用の上限が{size} MW以上 |
| Size mark, count, generation side | 現在の選択で逆潮流の余地の値がある{total}か所のうち、{marked}か所に印がついています。 |
| Size mark, count, demand side | 現在の選択で需要の余地の値がある{total}か所のうち、{marked}か所に印がついています。 |
| Size mark, caveat | この推計についての記述で、熱容量だけを見ています。電圧、線路、保護、1回線故障(N-1)は確かめていません。 |
| Size mark, no value | 値のない配変には印をつけず、数にも入れません。 |
| Size mark, heading, set | 規模の印:{size} MW |
| Size mark, show marked only | 印のついた配変だけを表示 |
| Size mark, shown, marked | 現在の選択で印のついた{marked}か所を表示しています。 |
| Size mark, shown, hidden | 値のあるほかの{unmarked}か所は隠しています。値のない配変は表示したままです。 |
```

- **"Size mark, heading, set"** is the toolbar control's label once a size is set (spec-shell-control section 5a);
  `{size}` is the size the member typed.
- **The marked-only filter** (the Validator, 2026-11-13) is optional in the design and is built only on these
  conditions. If they cannot all be met, it waits, and the mark and its count ship without it.
  - It removes rows and never reorders them: the list keeps the order the member has set, area then key by
    default, and nothing is brought forward ahead of the unmarked rows. It is off by default, is offered only while
    a mark is set, and is switched off by "Size mark, clear".
  - Substations with no value are never hidden, on the list or on the map. They keep their no-value state and the
    map's hatch, and "Size mark, no value" stays on screen.
  - While the filter is on, the statement, the side row, "Size mark, caveat" and both "Size mark, shown" rows are
    visible together. On the map they sit in the strip attached under the toolbar.
  - Downloads do not follow the filter.
  - `{marked}` plus `{unmarked}` equals the count row's `{total}` for the same side and selection. With `{marked}` = 0
    it reads "Showing 0 marked substations in the current selection."
- No size-mark row says candidate, shortlist, match, meet, meets, fits, passes, qualifies or suitable.

## No value

| Key | EN |
|---|---|
| No value, no capacity | No headroom is shown: this substation has no operating capacity. |
| memberReason.noOwnSeries | No headroom is shown: this substation has no series of its own. |
| memberReason.negativeDemand | No headroom is shown for now: this substation's estimated total demand is below zero in at least one FY2024 hour. |
| No value, load, level from capacity | No load headroom value here. No published flow sets this substation's level, so its level comes from its equipment capacity, and a load value would only repeat that capacity. |
| No value, count | {excluded} of {total} substations show no reverse-flow headroom value. |
| No value, count_one | {excluded} of {total} substations shows no reverse-flow headroom value. |
| No value, count, demand side | {excluded} of {total} substations show no load headroom value. |
| No value, count, demand side_one | {excluded} of {total} substations shows no load headroom value. |
| No value, why, no-capacity | No operating capacity: {n} |
| No value, why, series-shared | No series of its own: {n} |
| No value, why, no-covariates | No series of its own: {n} |
| No value, why, negative-demand | Estimated total demand below zero in at least one FY{fy} hour: {n} |
| No value, why, no-published-flow | Level from equipment capacity, not set by a published flow, so load headroom would only restate that capacity: {n} |

JA UI copy:

```text
| No value, no capacity | この配変には運用容量がないため、余地を表示しません。 |
| memberReason.noOwnSeries | この配変には独自の系列がないため、余地を表示しません。 |
| memberReason.negativeDemand | この配変は、2024年度のある時間に推計した総需要が負になっているため、当面、余地を表示しません。 |
| No value, load, level from capacity | ここには需要の余地の値がありません。この配変の水準は公開された潮流で決まっておらず設備容量から来ているため、需要の余地は容量を言い直すだけになります。 |
| No value, count | {total}か所の配変のうち{excluded}か所には、逆潮流の余地の値がありません。 |
| No value, count, demand side | {total}か所の配変のうち{excluded}か所には、需要の余地の値がありません。 |
| No value, why, no-capacity | 運用容量がない:{n}か所 |
| No value, why, series-shared | 独自の系列がない:{n}か所 |
| No value, why, no-covariates | 独自の系列がない:{n}か所 |
| No value, why, negative-demand | {fy}年度のある時間に推計した総需要が負:{n}か所 |
| No value, why, no-published-flow | 水準が公開された潮流ではなく設備容量から来ており、需要の余地は容量を言い直すだけになる:{n}か所 |
```

## Claim, connection study, download

| Key | EN |
|---|---|
| Headroom, caveat | Indicative headroom is a screening value from each substation's operating capacity and this project's estimated hourly net flow ({run}). It is a screening bound on thermal capacity only. It does not test voltage, which on a long feeder can limit connection first, so the value may overstate what can be connected; it also leaves out the thermal limits of lines, protection and loss of a circuit (N-1), and it is not at feeder level. It is least reliable for substations with large, sparsely populated estimated service areas. It is not the available capacity a utility publishes, and it does not replace the utility's connection study. Outside the Tokyo area the estimated levels rest on two constants fitted in Tokyo, whose inputs cannot be rebuilt or checked today. Where no published flow set a substation's level, its estimated level comes from its equipment capacity, so its load headroom would only restate that capacity: no load headroom is shown for it. |
| Headroom, caveat, member | Indicative headroom is a screening value from each substation's operating capacity and this project's estimated hourly net flow (an estimate under development, built {built}). It is a screening bound on thermal capacity only. It does not test voltage, which on a long feeder can limit connection first, so the value may overstate what can be connected; it also leaves out the thermal limits of lines, protection and loss of a circuit (N-1), and it is not at feeder level. It is least reliable for substations with large, sparsely populated estimated service areas. It is not the available capacity a utility publishes, and it does not replace the utility's connection study. Outside the Tokyo area the estimated levels rest on two constants fitted in Tokyo, whose inputs cannot be rebuilt or checked today. Where no published flow set a substation's level, its estimated level comes from its equipment capacity, so its load headroom would only restate that capacity: no load headroom is shown for it. |
| Headroom, caveat, member, lead | A screening value on thermal capacity only: not a utility's available capacity or a connection study. |
| Headroom, connection study | Whether a connection is possible is decided by the utility's connection study. |
| Differs, heading | How this differs from a utility's available capacity |
| Differs, text | A utility's published available capacity and this indicative headroom are different quantities, and they will not match. They can differ in what they describe (here a distribution substation, in a utility's figures often a transformer bank), in the flow direction they cover, in their date, and in what they rest on (here an estimated flow, there the utility's planning values). TEPCO Power Grid's notes on its forecast-flow information (read 2026-10-22) say that the operating capacity values in its forecast-flow tables are calculated in principle from thermal capacity, that voltage, stability and protection can still limit a connection, and that the values are a guide and a connection study decides. Its colour-coded available-capacity map is not published in that form at the date read, so a comparison today is with those tables. |
| Download, file note | Indicative headroom, estimate {run}, as of {date}. Screening values, not connectable capacity; the caveat is in this file. |
| Download, file note, member | Indicative headroom, from an estimate under development built {built}, as of {date}. Screening values, not connectable capacity; the caveat is in this file. |
| Download, file scope | This file holds {n} substations that show a value, from {scope}. |
| Download, file scope_one | This file holds {n} substation that shows a value, from {scope}. |
| Download, file scope, all areas | all areas |
| Claim reference | What this value is, and its limits |
| Card, estimate built | Estimate built {built} |
| Card, details | Details |

JA UI copy:

```text
| Headroom, caveat | 接続余地の目安は、各配変の運用容量と、本プロジェクトが推計した時間別のネット潮流({run})から求めたスクリーニング用の値です。熱容量だけを見た上限で、電圧は確かめていません。配電線が長いと電圧が先に接続を制約することがあるため、この値は接続できる量を多めに示すことがあります。線路の熱容量、保護、1回線故障(N-1)も考慮しておらず、配電線単位の値でもありません。推定供給区域が広く人口がまばらな配変では、最も当てになりません。電力会社が公開している空容量ではなく、電力会社の接続検討に代わるものでもありません。東京エリア以外の推計の水準は、東京で求めた2つの定数に基づいており、その入力は現在、作り直すことも確かめることもできません。公開された潮流で水準が決まっていない配変では、推計の水準が設備容量から来ているため、需要の余地は容量を言い直すだけになります。そのため、その配変には需要の余地を表示しません。 |
| Headroom, caveat, member | 接続余地の目安は、各配変の運用容量と、本プロジェクトが推計した時間別のネット潮流(開発中の推計、{built}作成)から求めたスクリーニング用の値です。熱容量だけを見た上限で、電圧は確かめていません。配電線が長いと電圧が先に接続を制約することがあるため、この値は接続できる量を多めに示すことがあります。線路の熱容量、保護、1回線故障(N-1)も考慮しておらず、配電線単位の値でもありません。推定供給区域が広く人口がまばらな配変では、最も当てになりません。電力会社が公開している空容量ではなく、電力会社の接続検討に代わるものでもありません。東京エリア以外の推計の水準は、東京で求めた2つの定数に基づいており、その入力は現在、作り直すことも確かめることもできません。公開された潮流で水準が決まっていない配変では、推計の水準が設備容量から来ているため、需要の余地は容量を言い直すだけになります。そのため、その配変には需要の余地を表示しません。 |
| Headroom, caveat, member, lead | 熱容量だけを見たスクリーニング用の値で、電力会社の空容量でも接続検討の結果でもありません。 |
| Headroom, connection study | 接続できるかどうかは、電力会社の接続検討で決まります。 |
| Differs, heading | 電力会社の空容量との違い |
| Differs, text | 電力会社が公開している空容量と、この接続余地の目安は別の量であり、一致しません。対象(ここでは配電用変電所、電力会社の値ではバンク単位のことが多い)、対象とする潮流の向き、時点、そして根拠(ここでは推計した潮流、電力会社の値では計画上の値)が異なることがあります。東京電力パワーグリッドは、予想潮流等の情報についての留意事項(2026年10月22日に確認)で、予想潮流等の一覧表に載せる運用容量の値は原則として熱容量に基づいて算定していること、電圧・系統安定度・保護などにより接続が制約されることがあること、値は目安であり接続検討で決まることを示しています。色分けした空容量のマップは確認日の時点でその形では公開されていないため、現在比べる相手はこの一覧表です。 |
| Download, file note | 接続余地の目安、推計{run}、{date}時点。接続可能量ではなくスクリーニング用の値です。注意書きはこのファイルに含まれています。 |
| Download, file note, member | 接続余地の目安({built}作成の開発中の推計による)、{date}時点。接続可能量ではなくスクリーニング用の値です。注意書きはこのファイルに含まれています。 |
| Download, file scope | このファイルには、{scope}から値のある配変{n}か所を収めています。 |
| Download, file scope, all areas | 全エリア |
| Claim reference | この値の意味と限界 |
| Card, estimate built | 推計の作成日:{built} |
| Card, details | 詳細 |
```

## Station panel

The rows the station panel adds to the headroom rows above ([Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 22; the project lead picked Control, C, on
[Zetrach-Solution/power-grid-dt-history#1370](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1370)). The panel answers, in this order: how much room on the side in view, what the value rests on, what it is not,
when the room is there, and how fresh it is. The other substations in the municipality come last. Every other element
of the panel reuses a row that is already here or in `workbench.md`.

| Key | EN |
|---|---|
| Card, screened on | Screened on: thermal capacity at the substation. Not screened: voltage, the lines, protection, loss of a circuit (N-1). |
| Card, capacity source | As filed in the register |
| Card, year profile, heading | Headroom in every hour of FY{fy} (MW) |
| Card, nearby, heading | Other substations in {municipality}, on the same value |
| Card, nearby, note | Compared on the same screening value; the list is not ordered by value. |
| Card, nearby, no value | {n} others in {municipality} show no value on this side. |
| Card, nearby, no value_one | {n} other in {municipality} shows no value on this side. |
| Card, nearby, no value, of total | {n} of the {total} others in {municipality} show no value on this side. |
| Card, nearby, no value, of total_one | {n} of the {total} others in {municipality} shows no value on this side. |

JA UI copy:

```text
| Card, screened on | スクリーニングで見たもの:配変の熱容量。見ていないもの:電圧、線路、保護、1回線故障(N-1)。 |
| Card, capacity source | 台帳に記録した値 |
| Card, year profile, heading | {fy}年度の各時間の余地(MW) |
| Card, nearby, heading | {municipality}のほかの配変(同じ値で比較) |
| Card, nearby, note | 同じスクリーニング用の値で比べたもので、値の大きさの順には並べていません。 |
| Card, nearby, no value | {municipality}のほかの{n}か所には、この側の値がありません。 |
| Card, nearby, no value, of total | {municipality}のほかの{total}か所のうち、{n}か所にはこの側の値がありません。 |
```

- **The screened line** is no wider than "Size mark, caveat" (the Validator, 2026-11-13). It starts "Screened on", not
  "Tested", which could read as "passed a test". No tick, green mark or pass icon sits beside it, and "Headroom,
  caveat, member, lead" sits directly under it.
- **The year profile adds a view.** The duration curve and the day chart stay. The Validator's conditions:
  - "Hourly values are not validated" is visible in the same card as the chart, never behind a hover or a fold.
  - Any single-hour readout, such as a tooltip or a cursor, carries that line or the label form of "Card label,
    lowest hour".
  - There is no peak mark, no maximum and no project-size line. Negative headroom is drawn at 0 with its existing
    mark.
  - It is on the member build only.
- **The nearby list has one fixed order**, alphabetical or register order, because it gives context, not a
  comparison. Its conditions:
  - "Card, nearby, note" names the order the list has and never denies another (the Lead, 2026-11-16): a member row
    that denies a ranking still puts the word in front of the member. A sort by value, if one is offered here,
    carries the key line of decision 0044 point 4.
  - The municipality is the neighbourhood. "Service areas that touch this one" would claim that the estimated
    polygons are adjacent, so it is not used.
  - "Card, nearby, no value" gives the count of the others with no value on the side in view.
  - "Card, nearby, no value, of total" gives the denominator when rows show above the line (the Validator on [Zetrach-Solution/power-grid-dt-history#1682](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1682)). When the line stands alone, "Card, nearby, no value" already counts every other substation and stays as it is.
  - Every row carries the basis chip.
  - If any of these cannot be built for the demo, the list and its three rows wait, and the panel ships without them.
- **Words never used for this value:** "firm", "limiting factor", "binding constraint", "capacity" on its own,
  "available", "fits" and "hosting capacity". They may still name a utility's own quantity, as "not a utility's
  available capacity" does. The lowest hour is not "firm capacity", which is a utility term with a contractual
  meaning.

## KPI strip

The headroom page's KPI strip (`docs/design/spec-one-fact-one-place.md` section 4, [#328](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/328) and [Zetrach-Solution/power-grid-dt-history#1589](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1589)), as the project
lead ruled on 2026-11-19. The page is the indicative headroom module; the rail keeps "Rail, headroom map".

- **The page's name** is "Indicative headroom" wherever the width allows, and "Headroom" only in the rail, which keeps
  "Rail, headroom map". No name holds "hosting capacity", "available capacity", "capacity" alone, "connectable" or
  "room" (the Validator's ruling on [Zetrach-Solution/power-grid-dt-history#1589](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1589), item 6).
- **One cell per side the data serves**: "Strip, cell, added generation" and "Strip, cell, added load", the side rows'
  words without the bracket, since the cell is short and the legend and the card keep the full side rows. As on the
  net-flow page, the strip is empty until a substation is selected ("KPI strip, no selection", `workbench.md`): the
  labels stay and each value is "—", with "KPI strip, hint" once in the strip. A selected substation's cells take
  "Strip, cell, added generation, this substation" and "Strip, cell, added load, this substation" as their labels and
  show its values in MW, with the unit in the cell, so a bare number under "Added load" never reads as an amount of
  load (the Validator's ruling on [Zetrach-Solution/power-grid-dt-history#1589](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1589), item 4). The strip carries no count of substations and never a sum of MW
  (decision 0044 point 3).
- **A selected substation with no value on a side** shows its reason in that cell as the cell's visible text, never an
  empty-looking cell: the "Why, short" row its served code names (`workbench.md`; "Why, short, no-capacity", "…,
  series-shared", "…, no-covariates", "…, negative-demand", or "…, no-published-flow" on the load side), the reason
  words of the "No value, why" rows. The cell's accessible name is the full sentence ("No value, no capacity", the
  `memberReason` rows, "No value, load, level from capacity"), and no tooltip carries anything the cell does not show
  (the Validator on [Zetrach-Solution/power-grid-dt-history#1591](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1591)). The longest "Why, short" rows ("…, negative-demand", "…, no-published-flow") are cut short
  with an ellipsis in a narrow cell; the full sentence stays the cell's accessible name.
- **The Headroom tab's head at Japan and at a utility area** is "Inspector, head, with a value, short", one line with
  its info button at the panel's 280 px default; it has no room for "substations", so the info button's full wording
  and the line's accessible name, both "Inspector, head, with a value", carry the noun: `{n}` the substations in scope
  with a value on the side in view, `{m}` those eligible for that side (decision 0038 and the 2026-11-09 rule; on the
  load side, those whose level a published flow sets). Its info button is "Inspector, head, about" (`workbench.md`),
  and it opens the full wording, "Inspector, head, with a value" (its EN singular follows `{n}`), then the existing
  no-value rows for the side, "No value, count" or "No value, count, demand side", with the "No value, why" lines
  under it.
- **The caveat sits once, at the right end of the strip**, whether or not a substation is selected: "Headroom, caveat,
  member, lead" and its link "Claim reference", as the card words them. No other part of the page repeats it. When the
  strip narrows it is not the part that is cut: the line, or at least its link, stays, and if the line drops it drops
  into an info button, not off the page (the Validator's ruling on [Zetrach-Solution/power-grid-dt-history#1589](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1589), item 7).
- **The national bars** in the Headroom tab, one per area, each carry "Strip, bar, with a value" as their tooltip and
  accessible name: the count with a value over the area's count that can have one on the side in view (item 1).

| Key | EN |
|---|---|
| Strip, cell, added generation | Added generation |
| Strip, cell, added load | Added load |
| Strip, cell, added generation, this substation | Added generation, this substation |
| Strip, cell, added load, this substation | Added load, this substation |
| Strip, bar, with a value | {area}: {n} of {m} substations have a value |
| Strip, bar, with a value_one | {area}: {n} of {m} substation has a value |
| Inspector, head, with a value | {n} of {m} eligible substations have a value |
| Inspector, head, with a value_one | {n} of {m} eligible substations has a value |
| Inspector, head, with a value, short | {n} of {m} with a value |

JA UI copy:

```text
| Strip, cell, added generation | 発電の追加 |
| Strip, cell, added load | 需要の追加 |
| Strip, cell, added generation, this substation | 発電の追加(この配変) |
| Strip, cell, added load, this substation | 需要の追加(この配変) |
| Strip, bar, with a value | {area}:{m}か所中{n}か所に値あり |
| Inspector, head, with a value | 対象の配変{m}か所中{n}か所に値あり |
| Inspector, head, with a value, short | {m}か所中{n}か所に値あり |
```

## What-if

The headroom page's What-if tab ([#1440](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1440), parent [#1123](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1123)): a member whose account names one
organisation enters a project at the selected substation (added load, storage or added PV), runs it on the served
base case, and reads the year without the project beside the year with it, next to the substation's indicative
headroom. The terms (overload hours, overload energy, curtailed energy, reverse-flow hours) are in `docs/GLOSSARY.md`
first. The rows live here, not in a file of their own, because the tab is part of the headroom page.

- **No verdict.** No row says fits, OK, can connect, available, suitable, passes or recommended (decision 0044 and the
  glossary row "indicative headroom"). "What-if, share" states the project's size as a share of the headroom value
  and nothing more. On screen the value is "indicative headroom", never the external term.
- **No figure is typed.** `{min}` and `{max}` are the API's own bounds (`dt/api/openapi.yaml`, through `gen:api`);
  `{share}` is computed from the member's entry and the served headroom value.
- **A refusal is a row, never the API's text**: one row per answer the routes give (403 no organisation, 422, 429,
  409, 503) and one for anything else.
- **The same project twice** answers the organisation's earlier run; the tab says so with "What-if, already run",
  not as an error.
- **A run on an earlier estimate** ([#1742](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1742)):
  when a newer estimate has been published since a run was screened, the opened run shows "What-if, base case
  refreshed" above its result, and its printed report carries it. `{screened}` is the date of the estimate the run
  read, `{built}` the current one's; neither names a build. Its hours are not added to the current year, and Run
  screens the project again on the current estimate rather than answering the earlier run.
- **Net flow below zero** names the reverse-flow hours, as the Method tab words it.
- **Run says why it cannot run** ([#1632](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1632)):
  while a field is empty, not a number, or out of range, "What-if, submit, blocked" sits under Run and describes it.
  `{fields}` lists each such field's row, after its "What-if, part" row in a combined project, joined as the page's
  language joins a list. Run stays focusable; a try marks every such field with its "What-if, range" row and moves the
  focus to the first. Text the browser cannot read as a number ([#1710](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1710))
  is marked as typed with "What-if, not a number" instead, as a number out of range is. While the parts are in an order
  the run refuses, "What-if, submit, order" sits under Run the same way: `{problems}` lists the row of each rule broken,
  "What-if, order, pv after store", "capture without pv" or "second capture", after its "What-if, part" row, and a try moves the focus to that part's kind or dispatch.
  Before anything is typed, every number field shows its accepted range under it, "What-if, accepts", or "What-if, accepts, above" for a range open at its minimum.
- **Your own load profile** ([#1930](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1930)):
  choosing "What-if, profile, custom" shows a file input labelled "What-if, profile, file", with "What-if, profile, file,
  hint" under it (`{hours}`, the base case's fiscal year counted from its weather year, never written). A file read
  shows "What-if, profile, file, read"; a re-opened run's profile, "What-if, profile, file, carried". A file with
  problems lists them under the input, one row per line of the file ("number", "columns", "below", "above",
  "refused") or for the whole file ("count", "zero", "size", "refused, whole"), at most twenty then "What-if, profile,
  file, more". `{min}`, `{max}` and `{bytes}` come from the API's bounds. Until a file with no problem is read,
  "What-if, submit, profile" sits under Run. A refusal of the profile's hours by the service is listed the same way, never in its own words.
- **The result as a file** ([#1467](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1467)): "What-if,
  download, csv" and "geojson" fetch GET /v1/scenarios/runs/{run_id}/export. The file's `#` header block is "What-if,
  file, title" (`{built}`, the data date), "What-if, file, project" once per modification (`{kind}` a "What-if, kind"
  row, `{station}` and `{size}` as entered, `{unit}` "What-if, unit, power"), "What-if, file, spec" (`{hash}`, the spec
  hash), "What-if, caveat", workbench's "Footer, caveat" and "Series export, terms"; each KPI's label is its "What-if,
  kpi" row. No figure is typed. "What-if, download, hourly" fetches GET /v1/scenarios/runs/{run_id}/hourly/export,
  every served station's hours, for a succeeded run whose hours are served; its header adds workbench's "Series
  export, sign", "What-if, hourly, curtailed", which names the two curtailment profile columns
  ([#1704](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1704)), "What-if, hourly, storage",
  which names the two storage operating profile columns
  ([#1832](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1832)), and "What-if, hourly, different
  base case" when the run's base case is not the served one.
- **The run link** ([#2091](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2091)): "What-if, link,
  copy" sits beside the downloads and copies the page's address, which names the run, the station and the language;
  "What-if, link, copied" is its polite status line. Where the browser refuses the clipboard, "What-if, link, field"
  labels a read-only field holding the address, selected. A run the status route answers with `own` false is a
  colleague's: "What-if, link, colleague" sits above its scope line.
- **My scenarios** ([#1478](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1478)): "What-if, my
  scenarios" heads the member's own runs, newest first, from GET /v1/scenarios/runs. Each row is the run's date (the
  page's date format), its "What-if, status" row and "What-if, my scenarios, project" once per modification (`{kind}` a
  "What-if, kind" row, `{station}` and `{size}` as entered, `{unit}` "What-if, unit, power"); a row re-opens its run.
  "What-if, my scenarios, more" loads the next page; "What-if, my scenarios, none" is the list with no run.
- **Scenario name** ([#1727](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1727)): a run's
  name, when its member gave one, heads its row above the date line. "What-if, rename" opens a field labelled
  "What-if, rename, field" (`{max}`, the name's limit) with "What-if, rename, save" and "What-if, rename, cancel";
  Escape cancels and focus returns to "What-if, rename". An empty name clears it. A refused name reads "What-if,
  rename, refused". The scenario report's header starts with "What-if, report, name" when the run has one. The name
  is the member's own words, shown as text: never a verdict, and the list is never ordered by it.
- **Cancelled run** ([#2189](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2189)): a queued
  or running run of the list has "What-if, cancel run", which cancels it at once and frees the organisation's slot;
  focus returns to its row. The row then reads "What-if, status, cancelled", is never ticked for a comparison and
  still re-opens its project to run it again. A run that ended before the cancel reached it reads "What-if, cancel,
  ended"; any other refusal reads its "What-if, refused" row.
- **Scenario comparison** ([#1488](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1488),
  [#2062](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2062)): a succeeded run of the list that
  names the selected substation has a "What-if, compare, select" box; ticking two or three opens "What-if, compare", the
  runs side by side in the order ticked, never a ranking, and a fourth tick drops the oldest. The headroom shows once,
  with "What-if, share" under each project's "What-if, my scenarios, project" row; the table is "What-if, column, base",
  one column per run, each headed by its project row, then one difference column per other run: "What-if, compare,
  difference", the second less the first, and with three runs "What-if, compare, difference, third", the third less the
  first. A KPI a run lacks is empty on that side and in its difference, never zero. No mark picks the smaller value.
  Runs on different base cases read "What-if, compare, different base case" and no table. "What-if, compare, end"
  closes it.
- **The comparison as a file and a page** ([#1767](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1767)):
  under a two-run comparison's table, "What-if, compare, download" fetches GET /v1/scenarios/runs/{run_id}/export with
  `compare`, the second run: one row per station and KPI, without the project, each run and the difference, second less
  first. Its `#` header block is the result file's with "What-if, file, first run" and "What-if, file, second run"
  (`{hash}`, the run's spec hash), each followed by that run's "What-if, file, project" rows. The file names one other
  run, so a three-run comparison offers no download and reads "What-if, compare, download, two runs" instead.
  "What-if, compare, print" prints one A4 page titled "What-if, compare, report" for two or three runs: the substation,
  the data date, each run's project rows under its "What-if, file, first run", "second run" or "What-if, file, third
  run" row, the table at the substation with the screen's columns, the headroom once, "What-if, report, caveat" and
  "What-if, report, footer". Never a ranking: no mark picks a value and no row is ordered by one.
- **Combined project** ([#1493](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1493)): "What-if,
  add part" appends a part and "What-if, remove part" drops one; each part is headed "What-if, part" (`{n}`, its place
  in the order). "What-if, order" states the composition rule in one line. The result keeps the scenario's KPIs in the
  table and adds one block per part, headed by its "What-if, my scenarios, project" row, with that part's own KPIs;
  "What-if, share" is shown per part on the sides its kind bears on. In the file a part's KPI is labelled "What-if,
  file, part" (`{n}`, `{kind}` a "What-if, kind" row, `{kpi}` a "What-if, kpi" row). A part's KPI a run lacks is
  empty, never zero. No figure is typed and no part is ranked.
- **Sensitivity curve** ([#1544](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1544)): under a
  succeeded run, "What-if, curve" heads the same project at other sizes, every part scaled alike, computed with the run.
  "What-if, curve, intro" says how; "What-if, curve, size" is the size column, in MW, and "What-if, curve, entered"
  (`{size}`) marks the size entered. "What-if, curve, overload" and "What-if, curve, curtailed" caption a table and
  head its chart; the curtailed one shows only when some point is above zero, in "What-if, unit, energy, large".
  "What-if, curve, none" is a run without a curve. No row gives a verdict on any size. A run with a flexible load adds
  "What-if, curve, flexible", in the same unit, when some point is above zero.
- **Efficiency sensitivity** ([#1785](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1785)):
  under the curve of a run with added storage, "What-if, efficiency sensitivity" captions a table of the same project
  with every store at each round-trip efficiency, computed with the run; "What-if, efficiency sensitivity, intro" says
  how. The first column is "What-if, efficiency", and "What-if, efficiency sensitivity, entered" (`{efficiency}`)
  marks the efficiency entered. Each other column is "What-if, efficiency sensitivity, column" (`{kpi}` a "What-if,
  kpi" row, `{unit}` "What-if, unit, hours" or "What-if, unit, energy, large"). A run without storage, or one stored
  before the table, shows none. Figures only: no verdict on any efficiency.
- **Input sensitivity** ([#1821](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1821)): under
  the curve, "What-if, tornado" heads the same project with one input moved at a time, the rest as entered;
  "What-if, tornado, intro" says how. "What-if, tornado, measure, overload" captions a table, or "What-if, tornado,
  measure, curtailed" for a run of added PV alone, and heads its chart. One row per input, its "What-if, tornado,
  input" row ("size", "efficiency", "duration", "profile", "non_firm"), under the columns "What-if, assumptions, item",
  "What-if, tornado, low", "What-if, tornado, high" and "What-if, tornado, entered". The rows go widest swing first:
  an order of this substation's inputs, never of substations. A run with fewer than two inputs moved shows none.
  Figures only: no verdict, no recommendation.
- **Flexible connection** ([#1681](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1681)): an
  added load's "What-if, connection" select offers "What-if, connection, firm" (the default) and "What-if, connection,
  flexible". Under a succeeded run, "What-if, flexible" captions one table per added load, headed by its project row:
  "What-if, flexible, firm size" in "What-if, unit, power" and, when flexible, "What-if, flexible, hours", "energy"
  and "share"; "What-if, flexible, caveat" closes it. The assumptions name the connection. A screening estimate at one
  substation: no verdict, no ranking.
- **Non-firm share** ([#1793](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1793)): a flexible
  load's "What-if, connection, share" field, in percent, 100 by default, with "What-if, connection, share, hint" under
  it; a firm load shows none. Every load's "What-if, flexible" table adds "What-if, flexible, share needed", in
  percent. The assumptions, the result file's header and the A4 parts name a share under 100 percent. A store's
  round-trip efficiency is typed in percent too, under "What-if, efficiency, field", and sent as a fraction like the share.
- **PV firm size** ([#1801](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1801)): under a
  succeeded run, each added PV has its own table in the "What-if, flexible" section, headed by its project row, with
  "What-if, pv, firm size" in "What-if, unit, power", then
  ([#1840](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1840)) "What-if, flexible, hours" and
  "What-if, pv, share", in percent. It has no connection, and its curtailed energy stays the run's "What-if, kpi,
  curtailed_energy_kwh" row, never repeated; a run from before #1840 shows its sizes alone. The result file carries the
  same rows. Never called hosting capacity.
- **Storage-backed firm size** ([#1809](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1809)):
  in a run with added storage, each added PV's table adds "What-if, pv, storage-backed firm size" and each added load's
  "What-if, flexible, storage-backed firm size", after the firm size, in "What-if, unit, power". A run without storage
  shows neither; the result file carries the same row, and the A4 report does not. The PV's figure is a bound beside
  the run, and a run reproduces it: the PV at that size followed by a storage part in "What-if, dispatch, capture" of
  the same power, duration and efficiency captures all of its curtailed energy. Never called hosting capacity.
- **Curtailment capture** ([#1846](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1846)): a
  storage part listed after an added PV is offered "What-if, dispatch, capture"; one listed before any PV is not. The
  store's part rows add "What-if, kpi, captured_energy_kwh" in "What-if, unit, energy" and "What-if, kpi,
  captured_share" in percent; a run without them shows neither, never a zero. The PV's curtailed energy stays the
  export limit's cut. The result file carries the same rows. Never called hosting capacity.
- **Storage operating schedule** ([#1968](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1968)):
  a storage part's "What-if, dispatch" select offers "What-if, dispatch, schedule"; with it the part shows a file
  input labelled "What-if, schedule, file", with "What-if, schedule, file, hint" under it. The file is read as the
  custom load profile's is, its problems listed under the input in the same rows, but a value may be below zero (a
  discharge), and a file whose every value is zero reads "What-if, schedule, file, zero"; `{min}` and `{max}` come
  from the API's bounds. A file read shows "What-if, schedule, file, read"; a re-opened run's schedule, "What-if,
  schedule, file, carried". Under a succeeded run, "What-if, kpi, schedule_clipped_energy_kwh" in "What-if, unit,
  energy" is the store's row in the result, the comparison, the A4 report and the result file, drawn only when the
  run has it, never as a zero; the assumptions and the file's header name the dispatch. A screening input: never a
  dispatch optimisation or a market model.
- **Arbitrage dispatch** ([#2048](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2048), glossary):
  a storage part's "What-if, dispatch" select offers "What-if, dispatch, arbitrage"; with it the part shows a file
  input labelled "What-if, price, file", with "What-if, price, file, hint" under it. The file is read as the storage
  operating schedule's is, a value below zero allowed, within the API's own bounds of a price; a file whose every
  value is zero reads "What-if, price, file, zero". A file read shows "What-if, price, file, read"; a re-opened run's
  curve, "What-if, price, file, carried". Like a peak-shaving store, it is listed after every added PV ("What-if,
  order, pv after store"). Under a succeeded run, "What-if, kpi, arbitrage_revenue_yen", "What-if, kpi,
  arbitrage_revenue_unconstrained_yen" and "What-if, kpi, arbitrage_revenue_lost_to_margin_yen" in "What-if, unit,
  yen", then "What-if, kpi, arbitrage_hours_limited" in "What-if, unit, hours", are the store's rows in the result,
  the comparison, the A4 report and the result file, drawn only when the run has them, never as a zero. The
  assumptions and the file's header name the dispatch and "What-if, price, own". A screening rule on the member's own
  prices, or the area price by default (#2102, below): never an optimisation, a market model or a revenue forecast.
- **Scenario assumptions** ([#1643](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1643)): under
  a succeeded run, "What-if, assumptions" lists what the run was screened with, one row per input as "What-if,
  assumptions, item" and "What-if, assumptions, value". Each part is "What-if, part" with the export header's "What-if,
  file, project" (`{station}` is "What-if, assumptions, station"), then its fields as entered; the weather year, the
  data date, "What-if, hourly, margin" (or "What-if, assumptions, margin, not served", never a typed figure), the spec
  hash, one row per register source in the page's language ("What-if, assumptions, vintage" where the row has dated
  files), "What-if, caveat", workbench's "Footer, caveat" and "Series export, terms". "What-if, assumptions, copy" puts
  the rows on the clipboard as `label: value unit (source)` lines and announces "What-if, assumptions, copied". It
  names no model, alias, version or run id (decision 0041 point 4) and no verdict.
- **Month-by-hour headroom** ([#1659](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1659)):
  under the limiting hour, "What-if, monthhour" (`{side}`, "What-if, monthhour, forward" or "reverse") captions a 12 × 24
  table of the least headroom with the project, months from April, "What-if, monthhour, intro" before it. Its switch
  is labelled "What-if, limiting, side" and starts on the limiting hour's side. A cell with days past the margin adds
  "What-if, monthhour, past", read as "What-if, monthhour, past, read". A cell with no hour of value is empty, never
  zero. One substation's year: no best hour, no order.
- **Month-by-hour curtailment** ([#1713](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1713)):
  under the month-by-hour headroom of a run with a flexible load or an added PV, "What-if, curtailment grid" heads a
  12 × 24 table, months from April, "What-if, curtailment grid, intro" before it and "What-if, flexible, caveat" after
  it. "What-if, curtailment grid, caption" (`{side}`, "What-if, curtailment grid, flexible" or "pv"; `{unit}`, "What-if,
  unit, energy") captions it. With both profiles, a switch labelled "What-if, curtailment grid, side" opens on the side
  with more curtailed energy. Each cell is its energy, then "What-if, curtailment grid, hours", read as "What-if,
  curtailment grid, hours, read", when its hours are above zero; a cell with none is 0 with no hours. A run stored before the profiles shows "What-if, curtailment grid, before"; a run
  curtailed in no hour, "What-if, curtailment grid, none"; neither draws a table. A screening estimate at one
  substation: no best hour, no order.
- **Curtailment duration curve** ([#1757](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1757)):
  under the month-by-hour curtailment, and on the same runs, "What-if, curtailment duration" heads a section,
  "What-if, curtailment duration, intro" before it. A table captioned "What-if, curtailment duration, caption" comes
  first: its first column, "What-if, curtailment duration, hours", is 1, 10, 50, 100, 250, 500, 1,000 and 2,000 hours,
  cut at the profile's own curtailed hours; each profile's column is "What-if, curtailment duration, column" (`{side}`,
  "What-if, curtailment grid, flexible" or "pv"; `{unit}`, "What-if, unit, power"). The chart after it, labelled
  "What-if, curtailment duration, chart", draws one line per profile with a curtailed hour, hours of the year on x and
  "What-if, unit, power" on y. A run stored before the profiles reuses "What-if, curtailment grid, before"; a run
  curtailed in no hour, "What-if, curtailment grid, none". A screening estimate at one substation: no order.
- **Scenario report** ([#1667](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1667)): "What-if,
  report, print", beside the downloads of a succeeded run, prints one A4 page titled "What-if, report": "What-if,
  report, substation", "What-if, report, area", the weather year, the data date and "What-if, report, printed"; then
  "What-if, report, parts", "What-if, report, kpis", "What-if, report, limiting", "What-if, report, storage", "What-if,
  report, monthhour" (`{side}` as in "What-if, monthhour"), "What-if, report, curtailment" (the tab's curtailment
  duration table, when a profile has a curtailed hour), "What-if, report, sources" and "What-if, report, caveat",
  each with the tab's own rows. A section with no input is left out, never shown as zero. Every page carries "What-if,
  report, footer" (`{built}`, the data date). One run at one substation: no verdict, no order.
- **Result scope** ([#1875](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1875)): one line
  directly above a succeeded run's result table, and above a comparison's, names the substation, the area, the weather
  year and the data date, joined as the page's language joins a list, then "What-if, scope, out of" (`{hours}`, the
  number of hours of the served year's series, counted and never written). The printed report's header adds "What-if,
  scope, hours" with "What-if, scope, hours, value". A run on an earlier build, or a comparison with one, gives no
  hour basis: the refreshed line says why.
- **Size above the operating capacity** ([#1886](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1886)):
  when the parts' total on one side (a load's size and a store's power on the load side, a PV's size and a store's power
  on the reverse-flow side) is above the substation's operating capacity, "What-if, capacity, forward" or "What-if,
  capacity, reverse" (`{total}` and `{capacity}`, each in MW) stands under the parts above Run, and again above a
  succeeded run's result, read against that run's parts. A notice, never a blocker: Run still runs. It names no other
  substation and no size to choose (decision 0044). The printed report leaves it out. The rows are keyed by the side
  of the margin, "forward" and "reverse", as the month-hour rows are.
- **Scenario templates** ([#2005](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2005), glossary):
  a select labelled "What-if, template" above the parts offers "What-if, template, none" first, then one row per
  template. Choosing one replaces the parts and leaves the screened sites alone; each size is the substation's served
  indicative headroom on the side the part bears on, never a typed figure. A polite status line then reads "What-if,
  template, applied", or "What-if, template, applied, type" where a side has no value and its size is left empty.
- **Multi-site screening** ([#1940](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1940), glossary):
  "What-if, sites" labels a search over the substations that adds each as a removable chip ("What-if, sites, remove",
  `{name}`), "What-if, sites, hint" under it (`{more}`, the bound less the inspector's station, from the API) and
  "What-if, sites, full" (`{max}`) once it is reached. Run screens the same parts at every station. While the custom
  profiles would pass the API's bound, "What-if, submit, profiles" (`{max}`, `{n}`) sits under Run. A run of more than
  one station shows "What-if, sites, table" above the result: a select "What-if, sites, order" offering the four
  "What-if, kpi" rows of the constraint KPIs, the scope line "What-if, sites, scope" (`{counted}`, `{n}`) and, when
  some are not counted, "What-if, sites, scope, rest" (`{rest}`), the columns "What-if, sites, substation" and the
  "What-if, column" rows, each row not counted with grid-web's "notCounted" reason, and "What-if, sites, caveat" beside
  it. The order is the API's, never the page's. "What-if, sites, download" under the table fetches the result file with
  the control's order, one row per substation in the table's order, its header naming the order in "What-if, file,
  order" (`{kpi}`, the chosen "What-if, kpi" row) before the scope line and the caveat. While the table is shown, the
  headroom map rings its substations (`workbench-controls.md`, "Legend mark, screened"), and "What-if, sites, show on
  map" beside the download fits the map to them; its accessible name is "What-if, sites, show on map, name" (`{n}`,
  the substations screened), which begins with the button's own words (WCAG 2.5.3). No row says fits, suitable, best, recommended, candidate or passes.
- **Area screening** ([#2022](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2022), glossary):
  above the chips, a radio group "What-if, sites, where" offers "What-if, sites, these" (the chips) and "What-if,
  sites, area" (`{area}`, the inspector's station's area); the second states "What-if, sites, area, count" (`{n}`,
  `{area}`) before Run. A custom-profile load or a schedule store in an area screening puts "What-if, submit, area"
  (`{fields}`, each part's file row) under Run. The result's order select adds "What-if, sites, order, firm", the
  default when the first part is an added load or PV; with it the scope line is "What-if, sites, scope, firm", the
  column is the part's firm-size row and the file's header "What-if, file, order, firm". A run at every counted
  substation of one area begins the scope line with "What-if, sites, scope, area" (`{area}`). Past the form's bound of rows the table
  shows the first rows in the API's order and "What-if, sites, show all" (`{n}`); the map rings the rows shown.
- **Battery siting** ([#2073](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2073), glossary "price
  curve"): an arbitrage store's price file is sent in an area screening, once for every substation of the run, and the file's
  header and the assumptions say "What-if, price, shared". When the first part is an arbitrage store, the order select adds
  "What-if, sites, order, revenue" and opens on it; with it the scope line is "What-if, sites, scope, revenue", the columns
  are "What-if, kpi, arbitrage_revenue_yen" and "What-if, kpi, arbitrage_revenue_lost_to_margin_yen" in "What-if, unit,
  yen", and the file's header "What-if, file, order, revenue". The layer toggle reads "What-if, sites, colour by revenue"
  (`workbench-controls.md`, "Legend, revenue"). A screening rule on the member's own prices: never a revenue forecast or a pick.
- **The area price by default** ([#2102](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2102), glossary
  "price curve", "area price", "no market price area"): an arbitrage store needs no file. With none chosen, the price control
  shows "What-if, price, default", and the file's header and the assumptions say "What-if, price, market" once, with the
  glossary's JEPX source line. Each result names the curve it was priced on, under "What-if, price, used": "What-if, price,
  used, market" (`{area}`, the bundle's area name of the station's utility; `{year}`, the run's fiscal year), "What-if, price,
  used, uploaded" or "What-if, price, used, none", in the assumptions, the stations table and the station card. A no market
  price area's card adds "What-if, price, no market area"; its revenue is empty, never zero, it follows every substation with
  one, and the revenue layer hatches it.
- **The firm-size layer and the GeoJSON file** ([#2034](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2034)): where the firm-size order is offered
  and the run has more than one station, a toggle button "What-if, sites, colour by firm size" colours the headroom map by the first part's
  firm size at every substation of the run, not only the rows shown (`workbench-controls.md`, "Legend, firm size, demand"); pressed again,
  or once the run is left, the map is the headroom map again. Beside "What-if, sites, download", "What-if, sites, download, geojson" fetches
  the same rows in the same order as GeoJSON for a GIS, the CSV's columns as each feature's properties and its header rows (the order, the
  scope line and the caveat included) as the file's `pgdt` member; its accessible name is "What-if, sites, download, geojson, name", which
  begins with the button's own words (WCAG 2.5.3). No row says fits, suitable, best, recommended, candidate or passes.

| Key | EN |
|---|---|
| What-if, heading | Screen a project at this substation |
| What-if, intro | Enter a project and run it on this project's published estimate. The result sets the year without the project beside the year with it, next to this substation's indicative headroom. |
| What-if, caveat | A screening result on an estimate. It is not a connection study, and it does not say whether a project can connect. |
| What-if, kind | Project |
| What-if, kind, demand | Added load |
| What-if, kind, storage | Storage |
| What-if, kind, pv | Added PV |
| What-if, size | Size (kW, highest hour of the year) |
| What-if, profile | Shape over the year |
| What-if, profile, flat | The same in every hour, as a data centre |
| What-if, profile, demand | Shaped like this substation's demand |
| What-if, profile, custom | Your own hourly load profile |
| What-if, profile, file | Hourly load profile (CSV file) |
| What-if, profile, file, hint | {hours} rows, one per hour from 1 April {year} 00:00, any unit; the size stays the peak |
| What-if, profile, file, read | {name}: {rows} rows read. The peak hour is {at}. |
| What-if, profile, file, carried | This run's own profile, {hours} hours, is kept. Choose a file to replace it. |
| What-if, profile, file, number | Row {row}: not a number. Use digits, with one decimal point at most. |
| What-if, profile, file, columns | Row {row}: more than one column. Keep one value per row. |
| What-if, profile, file, below | Row {row}: below {min}. |
| What-if, profile, file, above | Row {row}: above {max}. |
| What-if, profile, file, count | {n} rows read; {hours} are needed, one per hour of the year. |
| What-if, profile, file, zero | No value is above zero, so there is no shape to scale to the size. |
| What-if, profile, file, size | The file is larger than {bytes} bytes, more than a year of hourly values needs. Choose a file with one value per row. |
| What-if, profile, file, more | And {n} more rows. |
| What-if, profile, file, refused | Row {row}: refused by the service. |
| What-if, profile, file, refused, whole | The profile was refused by the service. Check that it has one value for each hour of the year. |
| What-if, dispatch | How the storage runs |
| What-if, dispatch, reverse flow | Charges from reverse flow, discharges into load |
| What-if, dispatch, peak shave | Peak shaving: discharges above the operating margin, charges from the grid below it |
| What-if, dispatch, capture | Capture curtailed PV |
| What-if, dispatch, schedule | Follows your own charge and discharge schedule |
| What-if, schedule, file | Hourly charge and discharge schedule (CSV file) |
| What-if, schedule, file, hint | {hours} rows, one per hour from 1 April {year} 00:00: a charge above zero, a discharge below it, any unit; the largest value runs at the power |
| What-if, schedule, file, read | {name}: {rows} rows read. The largest charge or discharge is at {at}. |
| What-if, schedule, file, carried | This run's own schedule, {hours} hours, is kept. Choose a file to replace it. |
| What-if, schedule, file, zero | Every value is zero, so there is no charge or discharge to run at the power. |
| What-if, dispatch, arbitrage | Trades on your own price curve |
| What-if, price, file | Hourly price curve (CSV file, yen per kWh) |
| What-if, price, file, hint | {hours} rows, one per hour from 1 April {year} 00:00, in yen per kWh; a price may be below zero |
| What-if, price, file, read | {name}: {rows} rows read. The price furthest from zero is at {at}. |
| What-if, price, file, carried | This run's own price curve, {hours} hours, is kept. Choose a file to replace it. |
| What-if, price, file, zero | Every price is zero, so no hour is cheaper to charge in than another. |
| What-if, price, own | Price curve: the member's own |
| What-if, price, shared | Price curve: one price curve, the member's own, for every substation |
| What-if, price, default | No file chosen: the store trades the JEPX day-ahead area price of its substation's area for the run's fiscal year. A file you choose replaces it. |
| What-if, price, market | Price curve: the JEPX day-ahead area price of each substation's area for the run's fiscal year, each hour the mean of its two half-hour slots. Source: Japan Electric Power Exchange (JEPX) |
| What-if, price, used | Price curve used |
| What-if, price, used, market | JEPX {area} FY{year} |
| What-if, price, used, uploaded | Uploaded |
| What-if, price, used, none | No market price area |
| What-if, price, no market area | No market price area: JEPX publishes no price for this substation's area (Okinawa), so its store was not run and has no revenue. Upload a price curve to screen it. |
| What-if, connection | Connection |
| What-if, connection, firm | Firm: never curtailed |
| What-if, connection, flexible | Flexible (non-firm): curtailed last in, first out where it would take the flow above the operating margin |
| What-if, connection, share | Non-firm share (%) |
| What-if, connection, share, hint | The part of the load that may be curtailed in any hour; the rest is never curtailed. |
| What-if, power | Power (kW) |
| What-if, duration | Hours at full power (h) |
| What-if, efficiency | Round-trip efficiency |
| What-if, efficiency, field | Round-trip efficiency (%) |
| What-if, accepts | From {min} to {max} |
| What-if, accepts, above | Above {min}, up to {max} |
| What-if, range | Enter a number from {min} to {max}. |
| What-if, range, above | Enter a number above {min} and at most {max}. |
| What-if, not a number | This is not a number. Type digits, with one decimal point at most. |
| What-if, submit | Run |
| What-if, submit, blocked | To run, enter a value in range for: {fields}. |
| What-if, submit, order | To run, change the order of the parts: {problems}. |
| What-if, submit, profile | To run, choose a file with no problem listed under it for: {fields}. |
| What-if, order, pv after store | an added PV comes after a store that runs in peak shaving, captures curtailed PV or trades on a price curve, so list the added PV above the store |
| What-if, order, capture without pv | a store set to capture curtailed PV has no added PV above it, so list an added PV above it or choose another way for it to run |
| What-if, order, second capture | a second store is set to capture curtailed PV, and only one can, so choose another way for this one to run |
| What-if, status, queued | Waiting to start |
| What-if, status, running | Running |
| What-if, status, succeeded | Done |
| What-if, status, failed | The run did not finish. Try again later. |
| What-if, already run | Your organisation has run this project before; that run is shown. |
| What-if, refused, organisation | Your account is not linked to one organisation, so it cannot run a project. Contact the person who invited you. |
| What-if, refused, invalid | The project was not accepted. Check its values and try again. |
| What-if, refused, quota | Your organisation has as many runs waiting or running as it may. Try again when one has finished. |
| What-if, refused, not ready | The result is not ready yet. It is shown when the run is done. |
| What-if, refused, unavailable | Running a project is not available right now. Try again later. |
| What-if, refused, other | The run could not be started. Try again later. |
| What-if, column, base | Without the project |
| What-if, column, scenario | With the project |
| What-if, column, change | Change |
| What-if, kpi, reverse_flow_hours | Hours of net flow below zero |
| What-if, kpi, overload_hours | Overload hours |
| What-if, kpi, overload_energy_kwh | Overload energy |
| What-if, kpi, added_energy_kwh | Energy added by the project |
| What-if, kpi, curtailed_energy_kwh | Curtailed energy |
| What-if, kpi, charged_energy_kwh | Energy charged |
| What-if, kpi, discharged_energy_kwh | Energy discharged |
| What-if, kpi, captured_energy_kwh | Curtailed PV energy captured |
| What-if, kpi, captured_share | Share of curtailed PV energy captured |
| What-if, kpi, schedule_clipped_energy_kwh | Scheduled energy the battery could not follow |
| What-if, kpi, arbitrage_revenue_yen | Trading revenue within the operating margin |
| What-if, kpi, arbitrage_revenue_unconstrained_yen | Trading revenue the same rule earns with no operating margin |
| What-if, kpi, arbitrage_revenue_lost_to_margin_yen | Trading revenue the operating margin takes away |
| What-if, kpi, arbitrage_hours_limited | Hours the operating margin cut the trading plan |
| What-if, unit, hours | h |
| What-if, unit, energy | kWh |
| What-if, unit, yen | yen |
| What-if, headroom, added generation | Indicative headroom, added generation |
| What-if, headroom, added demand | Indicative headroom, added load |
| What-if, headroom, none | No value on this side |
| What-if, share | The project's size is {share} of this value. |
| What-if, download, csv | Download the result (CSV) |
| What-if, download, geojson | Download the result (GeoJSON) |
| What-if, download, hourly | Download the hours (CSV) |
| What-if, link, copy | Copy link |
| What-if, link, copied | Link copied. A colleague in your organisation who opens it sees this run. |
| What-if, link, field | Link to this run. Copy it to share it with a colleague in your organisation. |
| What-if, link, colleague | A colleague in your organisation ran this screening. You can read, print and download it. It is not in My scenarios, and only the colleague who ran it can rename it. |
| What-if, file, title | What-if screening result. Data as of {built}. |
| What-if, file, project | Project as entered: {kind} at {station}, {size} {unit}. |
| What-if, file, spec | Scenario spec {hash}. |
| What-if, unit, power | kW |
| What-if, my scenarios | My scenarios |
| What-if, my scenarios, project | {kind} at {station}, {size} {unit} |
| What-if, my scenarios, more | Show earlier runs |
| What-if, my scenarios, none | You have not run a project yet. |
| What-if, compare | My runs side by side, each against the first ticked |
| What-if, compare, select | Compare |
| What-if, compare, difference | Difference, second run less first |
| What-if, compare, difference, third | Difference, third run less first |
| What-if, compare, different base case | These runs were screened on different published estimates, so they are not set side by side. Run both projects again to compare them. |
| What-if, compare, end | Stop comparing |
| What-if, compare, download | Download the comparison (CSV) |
| What-if, compare, download, two runs | The comparison file sets two runs side by side: untick one run to download it. |
| What-if, compare, print | Print the comparison |
| What-if, compare, report | Comparison report, indicative: two or three runs at one substation side by side, each against the first, neither a pre-application report nor a connection study |
| What-if, file, first run | First run: scenario spec {hash}. |
| What-if, file, second run | Second run: scenario spec {hash}. |
| What-if, file, third run | Third run: scenario spec {hash}. |
| What-if, part | Part {n} |
| What-if, add part | Add a part |
| What-if, remove part | Remove part {n} |
| What-if, order | The parts run in the order shown: each is screened on the year the parts above it leave, and an added PV listed later is curtailed first. |
| What-if, file, part | Part {n}, {kind}: {kpi} |
| What-if, curve | The same project at other sizes |
| What-if, curve, intro | Screened with this run at smaller and larger sizes, every part scaled alike; a store keeps its hours at full power. The first row is the year without the project. |
| What-if, curve, size | Project size (MW) |
| What-if, curve, entered | {size} (as entered) |
| What-if, curve, overload | Overload hours by project size |
| What-if, curve, curtailed | Curtailed energy by project size |
| What-if, curve, none | This run has no curve: it was run before curves were added, or a part has no size to scale. |
| What-if, unit, energy, large | MWh |
| What-if, curve, flexible | Load curtailed by project size |
| What-if, efficiency sensitivity | The same project at other round-trip efficiencies |
| What-if, efficiency sensitivity, intro | Screened with this run with every store at each round-trip efficiency and the rest of the project as entered. The loss is counted on charge. |
| What-if, efficiency sensitivity, entered | {efficiency} (as entered) |
| What-if, efficiency sensitivity, column | {kpi} ({unit}) |
| What-if, tornado | One input at a time |
| What-if, tornado, intro | Screened with this run: each input moved alone to a lower and a higher value, the rest of the project as entered. The widest swing comes first. |
| What-if, tornado, measure, overload | Overload hours (h) with one input moved |
| What-if, tornado, measure, curtailed | Curtailed energy (MWh) with one input moved |
| What-if, tornado, low | Lower value |
| What-if, tornado, high | Higher value |
| What-if, tornado, entered | As entered |
| What-if, tornado, input, size | Project size, at half and one and a half times |
| What-if, tornado, input, efficiency | Round-trip efficiency, at 80 and 100 percent |
| What-if, tornado, input, duration | Storage duration, at half and one and a half times |
| What-if, tornado, input, profile | Load profile, as entered and the other one |
| What-if, tornado, input, non_firm | Non-firm share, at 50 and 100 percent |
| What-if, flexible | Firm size and curtailment |
| What-if, flexible, firm size | Firm size: the largest load of this shape that adds no hour above the operating margin |
| What-if, pv, firm size | Firm size: the largest PV of this shape that is never curtailed at the operating margin |
| What-if, pv, storage-backed firm size | Firm size with the run's storage: the largest PV of this shape that the storage keeps from curtailment at the operating margin |
| What-if, pv, share | Share of the PV's annual energy curtailed |
| What-if, flexible, storage-backed firm size | Firm size with the run's storage: the largest load of this shape that the storage keeps from adding an hour above the operating margin |
| What-if, flexible, hours | Hours curtailed |
| What-if, flexible, energy | Energy curtailed |
| What-if, flexible, share | Share of the load's energy curtailed |
| What-if, flexible, share needed | Least non-firm share that adds no overload hour (%) |
| What-if, flexible, caveat | A screening estimate at one substation. It is not a utility's flexible connection offer or a connection study, and it ranks no site. |
| What-if, hourly | Which hours: net flow over the year |
| What-if, hourly, intro | Net flow at this substation in every hour of the year, without the project and with it, set against the operating margin, {margin} of the operating capacity, either way. A screening delta on an estimate: it is not the headroom left after the project. |
| What-if, hourly, no margin | This substation has no operating capacity in the register, so no operating margin is drawn. |
| What-if, hourly, duration | Net flow without and with the project, hours from highest to lowest (MW) |
| What-if, hourly, heat map | Net flow with the project, by day and hour of the day (MW) |
| What-if, hourly, months | Highest and lowest net flow by month (MW) |
| What-if, hourly, months, with | Highest and lowest net flow by month, with the project (MW) |
| What-if, monthhour | Month-by-hour headroom with the project, {side} (MW): indicative, not a connection study |
| What-if, monthhour, intro | With the project, the least headroom left in each month at each hour of the day, on the side chosen; ▲ and a number count the days of that month past the operating margin at that hour. Indicative, from the estimate: not a connection study. |
| What-if, monthhour, forward | Load headroom |
| What-if, monthhour, reverse | Reverse-flow headroom |
| What-if, monthhour, past | ▲{days} |
| What-if, monthhour, past, read | past the margin on {days} days |
| What-if, curtailment grid | When curtailment falls |
| What-if, curtailment grid, intro | In each month at each hour of the day, the energy curtailed and the hours with any curtailment. One substation's year, from the estimate: not a utility's curtailment forecast or offer. |
| What-if, curtailment grid, caption | Month-by-hour curtailment, {side} ({unit}) |
| What-if, curtailment grid, flexible | Flexible loads |
| What-if, curtailment grid, pv | Added PV |
| What-if, curtailment grid, side | Curtailment of |
| What-if, curtailment grid, hours | ({hours} h) |
| What-if, curtailment grid, hours, read | curtailed in {hours} hours |
| What-if, curtailment grid, before | This run was stored before hourly curtailment was kept. Run it again to see when its curtailment falls. |
| What-if, curtailment grid, none | No hour of this run is curtailed. |
| What-if, curtailment duration | How deep and how often curtailment goes |
| What-if, curtailment duration, intro | Each profile's hourly curtailment over the year, sorted from highest to lowest: the power curtailed in at least so many hours. One substation's year, from the estimate: not a utility's curtailment forecast or offer. |
| What-if, curtailment duration, caption | Power curtailed in at least so many hours a year |
| What-if, curtailment duration, hours | Hours a year |
| What-if, curtailment duration, column | {side} ({unit}) |
| What-if, curtailment duration, chart | Curtailment duration curve: the power curtailed against the hours of the year, highest first |
| What-if, report, curtailment | Curtailment duration (indicative) |
| What-if, hourly, month | Month |
| What-if, hourly, highest | {side}, highest |
| What-if, hourly, lowest | {side}, lowest |
| What-if, hourly, margin | Operating margin |
| What-if, hourly, different base case | This run was screened on an earlier published estimate, so its hours are not added to the current year. Run the project again to see them. |
| What-if, base case refreshed | This run was screened on the estimate published on {screened}. A newer estimate was published on {built}, so this run's hours are not added to the current year. Run the project to screen it on the current estimate. |
| What-if, hourly, curtailed | pv_curtailed_kw is the added PV curtailed in the hour, and load_curtailed_kw the flexible added load curtailed, in kW; the PV and demand changes are after curtailment. Empty where the run was stored before these columns. A screening estimate, not a utility's curtailment estimate or offer. |
| What-if, hourly, storage | storage_kw is the added storage's flow from the grid in the hour, in kW: positive while it charges, negative while it discharges. storage_soc_kwh is the energy it holds at the end of the hour, in kWh. Both come from the run's rule-based screening dispatch, not an optimised dispatch. Empty where the run was stored before these columns. |
| What-if, hourly, not served | This run holds more substations than hourly results are kept for, so its hours are not shown. Its totals above are. |
| What-if, limiting | Limiting hour |
| What-if, limiting, intro | The hour of the year, with the project, that comes nearest the operating margin or goes furthest past it, on either side. Screened against the substation's operating capacity only: line thermal limits, voltage, protection and N-1 are not screened. |
| What-if, limiting, side | Side of the margin |
| What-if, limiting, hour | Date and hour |
| What-if, limiting, at | {date}, {hh}:00 |
| What-if, limiting, without | Net flow without the project |
| What-if, limiting, with | Net flow with the project |
| What-if, limiting, distance | Distance to the margin |
| What-if, limiting, left | {value} left |
| What-if, limiting, past | {value} past |
| What-if, limiting, first past | First hour past the margin |
| What-if, limiting, never past | No hour of the year goes past the margin on this side. |
| What-if, assumptions | Scenario assumptions |
| What-if, assumptions, intro | What this run was screened with: each input with its unit and where it comes from, and the public sources the estimate rests on. It describes this one run only; it is not a ranking, a verdict or an input set for a connection study. |
| What-if, assumptions, item | Assumption |
| What-if, assumptions, value | Value |
| What-if, assumptions, station | {name} ({key}) |
| What-if, assumptions, size | Size, highest hour of the year |
| What-if, assumptions, power | Power |
| What-if, assumptions, duration | Hours at full power |
| What-if, assumptions, weather year | Weather year |
| What-if, assumptions, data date | Data as of |
| What-if, assumptions, margin, not served | Not shown: this run's hours are not served, so its margin is not either. |
| What-if, assumptions, spec | Scenario spec hash |
| What-if, assumptions, vintage | {provides}. Dates of the files held: {dates} |
| What-if, assumptions, entered | as entered |
| What-if, assumptions, estimate | the published estimate |
| What-if, assumptions, rule | share of the operating capacity |
| What-if, assumptions, note | Note |
| What-if, assumptions, terms | Terms |
| What-if, assumptions, copy | Copy as text |
| What-if, assumptions, copied | Copied |
| What-if, report, print | Print report |
| What-if, report | Scenario report, indicative: one run at one substation, neither a pre-application report nor a connection study |
| What-if, report, substation | Substation |
| What-if, report, area | Utility area |
| What-if, report, printed | Printed on |
| What-if, report, name | Scenario name |
| What-if, scope, hours | Hour basis |
| What-if, scope, hours, value | {hours} hours of the weather year |
| What-if, scope, out of | Every count of hours is out of the {hours} hours of the weather year. |
| What-if, capacity, forward | The project's total on the load side, {total}, is above this substation's operating capacity, {capacity}, the capacity its headroom is read against. |
| What-if, capacity, reverse | The project's total on the reverse-flow side, {total}, is above this substation's operating capacity, {capacity}, the capacity its headroom is read against. |
| What-if, template | Start from a scenario template, a typical project |
| What-if, template, none | None |
| What-if, template, data centre firm | Data centre, firm |
| What-if, template, data centre flexible | Data centre, flexible |
| What-if, template, commercial | Commercial load |
| What-if, template, battery 2h | Grid battery, 2 h |
| What-if, template, battery 4h | Grid battery, 4 h |
| What-if, template, pv | PV |
| What-if, template, pv storage | PV plus storage |
| What-if, template, applied | Each size starts at this substation's indicative headroom. Check every field before Run. |
| What-if, template, applied, type | Each size starts at this substation's indicative headroom; where it has no value, the size is left empty for you to type. Check every field before Run. |
| What-if, sites | Also screen at |
| What-if, sites, hint | Up to {more} more substations. The same parts run at each, on its own estimated year. |
| What-if, sites, remove | Remove {name} |
| What-if, sites, full | One run screens at most {max} substations. Remove one to add another. |
| What-if, submit, profiles | One run carries at most {max} own load profiles, and this one would carry {n}: screen at fewer substations or choose another profile. |
| What-if, sites, table | Substations screened |
| What-if, sites, order | Order by, with the project |
| What-if, sites, substation | Substation |
| What-if, sites, scope | {counted} of the {n} substations screened are counted substations. They come first, the lowest value with the project first. |
| What-if, sites, scope, rest | The {rest} not counted follow, each with its reason. |
| What-if, sites, caveat | Thermal screening only: each substation's flow against its operating margin, with no N-1 contingency and no voltage check. The order is one of screening figures, not of where a project can connect. |
| What-if, sites, download | Download the substations screened (CSV) |
| What-if, sites, show on map | Show on map |
| What-if, sites, show on map, name | Show on map: the {n} substations screened |
| What-if, file, order | Substations in the order of the table: the counted substations first, by {kpi} with the project, the lowest first. |
| What-if, sites, where | Screen at |
| What-if, sites, these | These substations |
| What-if, sites, area | Every counted substation in {area} |
| What-if, sites, area, count | {n} counted substations in {area}, this one first. The same parts run at each, on its own estimated year. |
| What-if, submit, area | An area screening sends no hourly load profile or operating schedule: for {fields}, choose another profile or dispatch, or screen at these substations. |
| What-if, sites, order, firm | Firm size of the first part, the largest first |
| What-if, sites, scope, firm | {counted} of the {n} substations screened are counted substations. They come first, the largest firm size of the first part first. |
| What-if, sites, scope, area | Screened at every counted substation in {area}. |
| What-if, sites, show all | Show all {n} |
| What-if, sites, colour by firm size | Colour the map by firm size |
| What-if, sites, download, geojson | Download GeoJSON |
| What-if, sites, download, geojson, name | Download GeoJSON: the substations screened, for a GIS |
| What-if, file, order, firm | Substations in the order of the table: the counted substations first, by the first part's firm size, the largest first. |
| What-if, sites, order, revenue | Trading revenue of the first store, the largest first |
| What-if, sites, scope, revenue | {counted} of the {n} substations screened are counted substations. They come first, the largest trading revenue of the first store first, each on the price curve it was priced on. |
| What-if, sites, colour by revenue | Colour the map by trading revenue |
| What-if, file, order, revenue | Substations in the order of the table: the counted substations first, by the first store's trading revenue within the operating margin, the largest first. |
| What-if, rename | Rename |
| What-if, rename, field | Scenario name (up to {max} characters) |
| What-if, rename, save | Save |
| What-if, rename, cancel | Cancel |
| What-if, rename, refused | The name was not saved. Use up to {max} characters, with no line break. |
| What-if, status, cancelled | Cancelled |
| What-if, cancel run | Cancel run |
| What-if, cancel, ended | This run had already finished, so it was not cancelled. |
| What-if, report, parts | The project as entered (indicative) |
| What-if, report, kpis | The year without and with the project (indicative) |
| What-if, report, limiting | Limiting hour (indicative) |
| What-if, report, storage | Storage sizing hint (indicative) |
| What-if, report, monthhour | Month-by-hour headroom with the project, {side} (MW, indicative) |
| What-if, report, sources | Rules and sources (indicative) |
| What-if, report, caveat | What this value is, and its limits (indicative) |
| What-if, report, footer | Indicative scenario report, not a connection study · data as of {built} · page {page} of {pages} |
| What-if, storage hint | Storage sizing hint |
| What-if, storage hint, intro | The battery that would keep this run's year at or under the operating margin on the load side, sized by one stated rule: it discharges whatever flows above the margin, and in the other hours charges from the grid without lifting the flow above it. A screening figure for this substation and this run. |
| What-if, storage hint, power | Power (MW) |
| What-if, storage hint, energy | Energy (MWh) |
| What-if, storage hint, duration | Hours at full power (h) |
| What-if, storage hint, efficiency | Round-trip efficiency |
| What-if, storage hint, beyond | This size is beyond what a run takes as added storage. |
| What-if, storage hint, short | No store meets the rule: over the year, the hours under the margin cannot recharge {short} {unit} of the energy above it. |
| What-if, storage hint, none | This run has no storage sizing hint: it was run before the hint was added. |
| What-if, storage hint, caveat | A run with added storage at this size, in peak-shaving dispatch and listed after the other parts, reproduces the hint within rounding. It is not a connection study. |

JA UI copy:

```text
| What-if, heading | この配変で事業を試算する |
| What-if, intro | 事業の内容を入力すると、本プロジェクトが公開している推計をもとに試算します。事業がない場合とある場合の1年間を、この配変の接続余地の目安と並べて示します。 |
| What-if, caveat | 推計にもとづくスクリーニングの結果です。接続検討ではなく、事業が接続できるかどうかを示すものでもありません。 |
| What-if, kind | 事業の種類 |
| What-if, kind, demand | 需要の追加 |
| What-if, kind, storage | 蓄電池 |
| What-if, kind, pv | 太陽光発電の追加 |
| What-if, size | 規模(kW、年間で最も大きい時間の値) |
| What-if, profile | 1年間の形 |
| What-if, profile, flat | 毎時同じ(データセンターなど) |
| What-if, profile, demand | この配変の需要と同じ形 |
| What-if, profile, custom | 持ち込んだ1時間ごとの負荷の形 |
| What-if, profile, file | 1時間ごとの負荷の形(CSVファイル) |
| What-if, profile, file, hint | {year}年4月1日0時から1時間に1行ずつ、{hours}行。単位は問わず、規模は最も大きい時間の値のままです |
| What-if, profile, file, read | {name}:{rows}行を読み込みました。最も大きい時間は{at}です。 |
| What-if, profile, file, carried | この試算で使った{hours}時間分の形をそのまま使います。ファイルを選ぶと置き換わります。 |
| What-if, profile, file, number | {row}行目:数値として読み取れません。半角数字で、小数点は1つまでにしてください。 |
| What-if, profile, file, columns | {row}行目:列が2つ以上あります。1行に値を1つだけ書いてください。 |
| What-if, profile, file, below | {row}行目:{min}より小さい値です。 |
| What-if, profile, file, above | {row}行目:{max}より大きい値です。 |
| What-if, profile, file, count | 読み込めたのは{n}行です。1年の1時間ごとに1行、{hours}行が必要です。 |
| What-if, profile, file, zero | ゼロより大きい値が1つもないため、規模に合わせる形がありません。 |
| What-if, profile, file, size | ファイルが{bytes}バイトを超えており、1年分の1時間ごとの値には大きすぎます。1行に値が1つのファイルを選んでください。 |
| What-if, profile, file, more | ほかに{n}行あります。 |
| What-if, profile, file, refused | {row}行目:サービスが受け付けませんでした。 |
| What-if, profile, file, refused, whole | サービスがこの形を受け付けませんでした。1年の1時間ごとに値が1つずつあるか確かめてください。 |
| What-if, dispatch | 蓄電池の運転方法 |
| What-if, dispatch, reverse flow | 逆潮流で充電し、需要に向けて放電する |
| What-if, dispatch, peak shave | ピークカット運転:運用マージンを超える分を放電し、下回る時間に系統から充電する |
| What-if, dispatch, capture | 抑制される太陽光発電で充電する |
| What-if, dispatch, schedule | 自社の充放電計画どおりに運転する |
| What-if, schedule, file | 1時間ごとの充放電計画(CSVファイル) |
| What-if, schedule, file, hint | {year}年4月1日0時から1時間に1行ずつ、{hours}行。充電はゼロより大きく、放電はゼロより小さく書き、単位は問いません。絶対値が最も大きい時間を出力いっぱいで運転します |
| What-if, schedule, file, read | {name}:{rows}行を読み込みました。充電か放電が最も大きい時間は{at}です。 |
| What-if, schedule, file, carried | この試算で使った{hours}時間分の充放電計画をそのまま使います。ファイルを選ぶと置き換わります。 |
| What-if, schedule, file, zero | どの値もゼロのため、出力に合わせて運転する充電も放電もありません。 |
| What-if, dispatch, arbitrage | 自社の価格カーブで裁定運用する |
| What-if, price, file | 1時間ごとの価格カーブ(CSVファイル、円/kWh) |
| What-if, price, file, hint | {year}年4月1日0時から1時間に1行ずつ、{hours}行。単位は円/kWhで、ゼロより小さい価格も書けます |
| What-if, price, file, read | {name}:{rows}行を読み込みました。価格の絶対値が最も大きい時間は{at}です。 |
| What-if, price, file, carried | この試算で使った{hours}時間分の価格カーブをそのまま使います。ファイルを選ぶと置き換わります。 |
| What-if, price, file, zero | どの価格もゼロのため、ほかより安く充電できる時間がありません。 |
| What-if, price, own | 価格カーブ:利用者自身が用意したもの |
| What-if, price, shared | 価格カーブ:利用者自身が用意した1本を、すべての配変に共通して使います |
| What-if, price, default | ファイル未選択:蓄電池は、配変のエリアの試算年度のJEPXスポット市場エリアプライスで売買します。ファイルを選ぶと、そちらに置き換わります。 |
| What-if, price, market | 価格カーブ:各配変のエリアの、試算年度のJEPXスポット市場エリアプライス(1時間ごとに、30分コマ2つの平均)。出典:日本卸電力取引所(JEPX) |
| What-if, price, used | 使った価格カーブ |
| What-if, price, used, market | JEPX {area} FY{year} |
| What-if, price, used, uploaded | 利用者のファイル |
| What-if, price, used, none | 市場価格のないエリア |
| What-if, price, no market area | 市場価格のないエリアです。JEPXはこの配変のエリア(沖縄)の価格を公表していないため、蓄電池の試算は行わず、収益もありません。価格カーブのファイルを選ぶと試算できます。 |
| What-if, connection | 接続の種類 |
| What-if, connection, firm | ファーム型:抑制しない |
| What-if, connection, flexible | ノンファーム型接続:運用マージンを超える分を、後から接続したものから順に抑制する |
| What-if, connection, share | ノンファーム比率(%) |
| What-if, connection, share, hint | どの時間でも抑制してよい負荷の割合です。残りは抑制しません。 |
| What-if, power | 出力(kW) |
| What-if, duration | 最大出力で続く時間(時間) |
| What-if, efficiency | 往復効率 |
| What-if, efficiency, field | 往復効率(%) |
| What-if, accepts | {min}から{max}まで |
| What-if, accepts, above | {min}より大きく{max}以下 |
| What-if, range | {min}から{max}までの数値を入力してください。 |
| What-if, range, above | {min}より大きく{max}以下の数値を入力してください。 |
| What-if, not a number | 数値として読み取れません。半角数字で、小数点は1つまでにして入力してください。 |
| What-if, submit | 試算する |
| What-if, submit, blocked | {fields}に範囲内の値を入力すると試算できます。 |
| What-if, submit, order | 要素の順を変えると試算できます:{problems}。 |
| What-if, submit, profile | {fields}に、下に問題が1つも示されないファイルを選ぶと試算できます。 |
| What-if, order, pv after store | ピークカット運転、抑制される太陽光発電での充電、または価格カーブでの裁定運用をする蓄電池の後に太陽光発電の追加が並んでいるため、太陽光発電の追加を蓄電池の上に並べてください |
| What-if, order, capture without pv | 抑制される太陽光発電で充電する蓄電池の上に太陽光発電の追加がないため、太陽光発電の追加をその上に並べるか、別の運転方法を選んでください |
| What-if, order, second capture | 抑制される太陽光発電で充電する蓄電池は1つだけのため、この蓄電池には別の運転方法を選んでください |
| What-if, status, queued | 開始待ち |
| What-if, status, running | 試算中 |
| What-if, status, succeeded | 完了 |
| What-if, status, failed | 試算が完了しませんでした。しばらくしてからもう一度お試しください。 |
| What-if, already run | 所属組織でこの事業を試算済みのため、その結果を示します。 |
| What-if, refused, organisation | このアカウントは1つの組織に結び付いていないため、試算できません。招待した担当者にお問い合わせください。 |
| What-if, refused, invalid | 事業の内容を受け付けられませんでした。値を確かめて、もう一度お試しください。 |
| What-if, refused, quota | 所属組織の試算が、待機中・実行中の上限に達しています。どれかが完了してから、もう一度お試しください。 |
| What-if, refused, not ready | 結果はまだ準備できていません。試算が完了すると表示します。 |
| What-if, refused, unavailable | 現在、試算は利用できません。しばらくしてからもう一度お試しください。 |
| What-if, refused, other | 試算を開始できませんでした。しばらくしてからもう一度お試しください。 |
| What-if, column, base | 事業なし |
| What-if, column, scenario | 事業あり |
| What-if, column, change | 差 |
| What-if, kpi, reverse_flow_hours | ネット潮流が負の時間 |
| What-if, kpi, overload_hours | 過負荷の時間 |
| What-if, kpi, overload_energy_kwh | 過負荷の電力量 |
| What-if, kpi, added_energy_kwh | 事業で加わる電力量 |
| What-if, kpi, curtailed_energy_kwh | 出力抑制の電力量 |
| What-if, kpi, charged_energy_kwh | 充電した電力量 |
| What-if, kpi, discharged_energy_kwh | 放電した電力量 |
| What-if, kpi, captured_energy_kwh | 蓄電池が回収した抑制電力量 |
| What-if, kpi, captured_share | 抑制電力量のうち蓄電池が回収した割合 |
| What-if, kpi, schedule_clipped_energy_kwh | 計画のうち蓄電量の制約で充放電できなかった電力量 |
| What-if, kpi, arbitrage_revenue_yen | 運用マージンの範囲で得られる売買収益 |
| What-if, kpi, arbitrage_revenue_unconstrained_yen | 運用マージンがないとした場合に同じ運用で得られる売買収益 |
| What-if, kpi, arbitrage_revenue_lost_to_margin_yen | 運用マージンのために得られなくなる売買収益 |
| What-if, kpi, arbitrage_hours_limited | 運用マージンのために売買計画が抑えられた時間数 |
| What-if, unit, hours | 時間 |
| What-if, unit, energy | kWh |
| What-if, unit, yen | 円 |
| What-if, headroom, added generation | 接続余地の目安(発電の追加) |
| What-if, headroom, added demand | 接続余地の目安(需要の追加) |
| What-if, headroom, none | この側の値なし |
| What-if, share | 事業の規模は、この値の{share}に当たります。 |
| What-if, download, csv | 結果をダウンロード(CSV) |
| What-if, download, geojson | 結果をダウンロード(GeoJSON) |
| What-if, download, hourly | 1時間ごとの値をダウンロード(CSV) |
| What-if, link, copy | リンクをコピー |
| What-if, link, copied | リンクをコピーしました。同じ組織の方がこのリンクを開くと、この試算を見られます。 |
| What-if, link, field | この試算のリンクです。コピーして、同じ組織の方に共有してください。 |
| What-if, link, colleague | この試算は、同じ組織の別の方が行ったものです。閲覧、印刷、ダウンロードができます。「自分の試算」には表示されず、名前を変えられるのは試算した方だけです。 |
| What-if, file, title | 事業の試算結果です。{built}時点のデータによります。 |
| What-if, file, project | 入力した事業:{station}の{kind}、{size} {unit}。 |
| What-if, file, spec | 試算の条件:{hash}。 |
| What-if, unit, power | kW |
| What-if, my scenarios | 自分の試算 |
| What-if, my scenarios, project | {station}の{kind}、{size} {unit} |
| What-if, my scenarios, more | それより前の試算を表示 |
| What-if, my scenarios, none | まだ試算した事業はありません。 |
| What-if, compare | 試算の比較(最初に選んだ試算が基準) |
| What-if, compare, select | 比較する |
| What-if, compare, difference | 差(2件目の試算から1件目を引いた値) |
| What-if, compare, difference, third | 差(3件目の試算から1件目を引いた値) |
| What-if, compare, different base case | もとにした推計が異なる試算どうしのため、並べて示しません。比べるには、両方の事業をもう一度試算してください。 |
| What-if, compare, end | 比較を終える |
| What-if, compare, download | 比較をダウンロード(CSV) |
| What-if, compare, download, two runs | 比較のファイルは2件の試算を並べるものです。ダウンロードするには、選んだ試算を1件外してください。 |
| What-if, compare, print | 比較を印刷 |
| What-if, compare, report | 比較レポート(目安):1つの配変での2件または3件の試算を、最初の試算を基準に並べたものです。事前相談の回答でも接続検討でもありません |
| What-if, file, first run | 先の試算:試算の条件 {hash}。 |
| What-if, file, second run | 後の試算:試算の条件 {hash}。 |
| What-if, file, third run | 3件目の試算:試算の条件 {hash}。 |
| What-if, part | 要素{n} |
| What-if, add part | 要素を追加 |
| What-if, remove part | 要素{n}を除く |
| What-if, order | 要素は表示の順に試算します。各要素は、上の要素を加えた後の1年間に対して試算し、後に並ぶ太陽光発電の追加から先に出力を抑制します。 |
| What-if, file, part | 要素{n}({kind}):{kpi} |
| What-if, curve | 規模を変えた同じ事業 |
| What-if, curve, intro | この試算とあわせて、規模を小さくした場合と大きくした場合を試算しました。各要素の規模を同じ割合で変え、蓄電池は最大出力で続く時間を変えません。最初の行は事業がない場合の1年間です。 |
| What-if, curve, size | 事業の規模(MW) |
| What-if, curve, entered | {size}(入力した規模) |
| What-if, curve, overload | 事業の規模ごとの過負荷の時間 |
| What-if, curve, curtailed | 事業の規模ごとの出力抑制の電力量 |
| What-if, curve, none | この試算には規模ごとの結果がありません。この機能より前の試算か、規模を変えられない要素を含む試算です。 |
| What-if, unit, energy, large | MWh |
| What-if, curve, flexible | 事業の規模ごとの負荷の抑制電力量 |
| What-if, efficiency sensitivity | 往復効率を変えた同じ事業 |
| What-if, efficiency sensitivity, intro | この試算とあわせて、すべての蓄電池の往復効率をそれぞれの値に変え、ほかの要素は入力したままで試算しました。損失は充電時に計上します。 |
| What-if, efficiency sensitivity, entered | {efficiency}(入力した効率) |
| What-if, efficiency sensitivity, column | {kpi}({unit}) |
| What-if, tornado | 入力をひとつずつ変えた場合 |
| What-if, tornado, intro | この試算とあわせて、入力をひとつだけ低い値と高い値に変え、ほかは入力したままで試算しました。振れ幅の大きい入力から並べています。 |
| What-if, tornado, measure, overload | 入力をひとつ変えたときの過負荷の時間(時間) |
| What-if, tornado, measure, curtailed | 入力をひとつ変えたときの出力抑制の電力量(MWh) |
| What-if, tornado, low | 低い値 |
| What-if, tornado, high | 高い値 |
| What-if, tornado, entered | 入力したまま |
| What-if, tornado, input, size | 事業の規模(0.5倍と1.5倍) |
| What-if, tornado, input, efficiency | 往復効率(80%と100%) |
| What-if, tornado, input, duration | 蓄電池の継続時間(0.5倍と1.5倍) |
| What-if, tornado, input, profile | 負荷の形(入力した形ともう一方の形) |
| What-if, tornado, input, non_firm | ノンファーム比率(50%と100%) |
| What-if, flexible | ファーム容量と抑制 |
| What-if, flexible, firm size | ファーム容量:運用マージンを超える時間を生じない、この形の負荷の最大の規模 |
| What-if, pv, firm size | ファーム容量:運用マージンで一度も抑制されない、この形の太陽光発電の最大の規模 |
| What-if, pv, storage-backed firm size | 蓄電池込みのファーム容量:この実行の蓄電池により運用マージンで抑制されない、この形の太陽光発電の最大の規模 |
| What-if, pv, share | 太陽光発電の年間電力量のうち抑制される割合 |
| What-if, flexible, storage-backed firm size | 蓄電池込みのファーム容量:この実行の蓄電池により運用マージンを超える時間を生じない、この形の負荷の最大の規模 |
| What-if, flexible, hours | 抑制される時間 |
| What-if, flexible, energy | 抑制される電力量 |
| What-if, flexible, share | 負荷の電力量のうち抑制される割合 |
| What-if, flexible, share needed | 過負荷の時間を生じない最小のノンファーム比率(%) |
| What-if, flexible, caveat | 1つの配変での試算による推計です。電力会社のノンファーム型接続の提示でも接続検討でもなく、地点の順位付けでもありません。 |
| What-if, hourly | どの時間か:1年間のネット潮流 |
| What-if, hourly, intro | この配変のネット潮流を、事業がない場合とある場合について1年間の毎時で示し、順方向と逆方向の両側で、運用容量の{margin}に当たる運用マージンと比べます。推計にもとづくスクリーニングの差分であり、事業の後に残る接続余地ではありません。 |
| What-if, hourly, no margin | この配変は台帳に運用容量がないため、運用マージンの線を示しません。 |
| What-if, hourly, duration | 事業なしと事業ありのネット潮流を、大きい順に並べた時間(MW) |
| What-if, hourly, heat map | 事業ありのネット潮流、日と時刻ごと(MW) |
| What-if, hourly, months | 月ごとのネット潮流の最大と最小(MW) |
| What-if, hourly, months, with | 事業ありの月ごとのネット潮流の最大と最小(MW) |
| What-if, monthhour | 事業ありの月×時刻の余地、{side}(MW):目安であり、接続検討ではありません |
| What-if, monthhour, intro | 事業がある場合に、選んだ側で各月の各時刻に残る余地の最小値です。▲と数字は、その月のうち、その時刻に運用マージンを超える日数です。推計にもとづく目安であり、接続検討ではありません。 |
| What-if, monthhour, forward | 需要の余地 |
| What-if, monthhour, reverse | 逆潮流の余地 |
| What-if, monthhour, past | ▲{days} |
| What-if, monthhour, past, read | 運用マージンを超える日が{days}日 |
| What-if, curtailment grid | 抑制が生じる時期 |
| What-if, curtailment grid, intro | 各月の各時刻に抑制される電力量と、抑制が生じる時間数です。推計にもとづく1つの配変の1年分であり、電力会社の抑制見通しや提示ではありません。 |
| What-if, curtailment grid, caption | 月×時刻の抑制、{side}({unit}) |
| What-if, curtailment grid, flexible | ノンファーム型接続の負荷 |
| What-if, curtailment grid, pv | 追加する太陽光 |
| What-if, curtailment grid, side | 抑制の対象 |
| What-if, curtailment grid, hours | ({hours}時間) |
| What-if, curtailment grid, hours, read | 抑制される時間は{hours}時間 |
| What-if, curtailment grid, before | この試算は、時刻別の抑制を保存する前に実行されました。抑制が生じる時期を見るには、もう一度試算してください。 |
| What-if, curtailment grid, none | この試算では、抑制される時間はありません。 |
| What-if, curtailment duration | 抑制の深さと頻度 |
| What-if, curtailment duration, intro | 1年間の時刻別の抑制を、大きい順に並べたものです。表の値は、少なくともその時間数にわたって抑制される電力です。推計にもとづく1つの配変の1年分であり、電力会社の抑制見通しや提示ではありません。 |
| What-if, curtailment duration, caption | 年間の時間数ごとの、少なくともその時間にわたって抑制される電力 |
| What-if, curtailment duration, hours | 年間の時間数 |
| What-if, curtailment duration, column | {side}({unit}) |
| What-if, curtailment duration, chart | 抑制の持続曲線:抑制される電力を大きい順に、年間の時間に対して描いたもの |
| What-if, report, curtailment | 抑制の持続曲線(目安) |
| What-if, hourly, month | 月 |
| What-if, hourly, highest | {side}の最大 |
| What-if, hourly, lowest | {side}の最小 |
| What-if, hourly, margin | 運用マージン |
| What-if, hourly, different base case | この試算は以前に公開した推計にもとづくため、その時間別の結果を現在の1年間に加えません。表示するには、事業をもう一度試算してください。 |
| What-if, base case refreshed | この試算は{screened}に公開した推計にもとづきます。{built}に新しい推計を公開したため、この試算の時間別の結果を現在の1年間に加えません。現在の推計で試算するには、事業を試算してください。 |
| What-if, hourly, curtailed | pv_curtailed_kw は追加した太陽光のうちその時間に抑制される出力、load_curtailed_kw はノンファーム型接続で追加した負荷のうち抑制される分で、単位はkWです。太陽光と需要の変化は抑制した後の値です。これらの列ができる前に保存した試算では空欄です。試算による推計であり、電力会社の出力抑制の見込みや提示ではありません。 |
| What-if, hourly, storage | storage_kw は追加した蓄電池がその時間に系統から受ける電力で、単位はkWです。充電中は正、放電中は負の値になります。storage_soc_kwh はその時間の終わりに蓄電池にたまっている電力量で、単位はkWhです。どちらも試算の簡易な運転ルールによる値で、最適化した運転計画ではありません。これらの列ができる前に保存した試算では空欄です。 |
| What-if, hourly, not served | この試算は、時間別の結果を保存する配変の数の上限を超えるため、時間別の結果を表示しません。上の集計は表示しています。 |
| What-if, limiting | 制約となる時間 |
| What-if, limiting, intro | 事業ありの1年間のうち、順方向と逆方向のどちらかで運用マージンに最も近づく、または最も大きく超える時間です。配変の運用容量だけと比べた結果であり、線路の熱容量、電圧、保護、N-1は見ていません。 |
| What-if, limiting, side | 運用マージンの側 |
| What-if, limiting, hour | 日時 |
| What-if, limiting, at | {date} {hh}時 |
| What-if, limiting, without | 事業なしのネット潮流 |
| What-if, limiting, with | 事業ありのネット潮流 |
| What-if, limiting, distance | 運用マージンまで |
| What-if, limiting, left | 残り{value} |
| What-if, limiting, past | {value}超過 |
| What-if, limiting, first past | 運用マージンを初めて超える時間 |
| What-if, limiting, never past | この側では、1年間のどの時間も運用マージンを超えません。 |
| What-if, assumptions | 試算の前提 |
| What-if, assumptions, intro | この試算に用いた入力を、単位と出どころとともに並べ、推計のもとになった公開の出典を添えています。この1件の試算を説明するものであり、順位づけや判定ではなく、接続検討に用いる入力でもありません。 |
| What-if, assumptions, item | 前提 |
| What-if, assumptions, value | 値 |
| What-if, assumptions, station | {name}({key}) |
| What-if, assumptions, size | 規模(年間で最も大きい時間の値) |
| What-if, assumptions, power | 出力 |
| What-if, assumptions, duration | 最大出力で続く時間 |
| What-if, assumptions, weather year | 気象年 |
| What-if, assumptions, data date | データの時点 |
| What-if, assumptions, margin, not served | 表示しません。この試算の時間別の結果を提供していないため、運用マージンも示しません。 |
| What-if, assumptions, spec | 試算条件のハッシュ |
| What-if, assumptions, vintage | {provides}。保有しているファイルの日付:{dates} |
| What-if, assumptions, entered | 入力値 |
| What-if, assumptions, estimate | 公開している推計 |
| What-if, assumptions, rule | 運用容量に対する割合 |
| What-if, assumptions, note | 注記 |
| What-if, assumptions, terms | 利用条件 |
| What-if, assumptions, copy | テキストとしてコピー |
| What-if, assumptions, copied | コピーしました |
| What-if, report, print | レポートを印刷 |
| What-if, report | 試算レポート(目安):1つの配変での1件の試算です。事前相談の回答でも接続検討でもありません |
| What-if, report, substation | 配変 |
| What-if, report, area | エリア |
| What-if, report, printed | 印刷日 |
| What-if, report, name | 試算名 |
| What-if, scope, hours | 時間数の母数 |
| What-if, scope, hours, value | 気象年の{hours}時間 |
| What-if, scope, out of | 時間数はいずれも、気象年の{hours}時間に対する値です。 |
| What-if, capacity, forward | 需要側の事業の合計{total}は、この配変の運用容量{capacity}を上回っています。接続余地の目安は、この運用容量をもとに求めています。 |
| What-if, capacity, reverse | 逆潮流側の事業の合計{total}は、この配変の運用容量{capacity}を上回っています。接続余地の目安は、この運用容量をもとに求めています。 |
| What-if, template | よくある事業のシナリオのひな形から始める |
| What-if, template, none | 使わない |
| What-if, template, data centre firm | データセンター(ファーム型) |
| What-if, template, data centre flexible | データセンター(ノンファーム型) |
| What-if, template, commercial | 業務用の需要 |
| What-if, template, battery 2h | 系統用蓄電池(2時間) |
| What-if, template, battery 4h | 系統用蓄電池(4時間) |
| What-if, template, pv | 太陽光発電 |
| What-if, template, pv storage | 太陽光発電と蓄電池 |
| What-if, template, applied | 規模は、この配変の接続余地の目安を初期値にしています。試算の前に、すべての項目を確かめてください。 |
| What-if, template, applied, type | 規模は、この配変の接続余地の目安を初期値にしています。目安の値がない側の規模は空欄のため、入力してください。試算の前に、すべての項目を確かめてください。 |
| What-if, sites | ほかの配変でも試算 |
| What-if, sites, hint | さらに{more}か所まで加えられます。同じ要素を、それぞれの配変の推計の1年間で試算します。 |
| What-if, sites, remove | {name}を外す |
| What-if, sites, full | 1件の試算で扱える配変は{max}か所までです。別の配変を加えるには、1か所外してください。 |
| What-if, submit, profiles | 1件の試算に含められる持ち込みの負荷の形は{max}件までで、この試算では{n}件になります。配変を減らすか、別の負荷の形を選んでください。 |
| What-if, sites, table | 試算した配変 |
| What-if, sites, order | 並べる基準(事業あり) |
| What-if, sites, substation | 配変 |
| What-if, sites, scope | 試算した{n}か所のうち{counted}か所が集計対象の配変で、事業ありの値が小さいものから先に並べています。 |
| What-if, sites, scope, rest | 集計対象でない{rest}か所は、それぞれの理由とともにその後に並べています。 |
| What-if, sites, caveat | 熱的な制約だけを見たスクリーニングです。各配変の潮流を運用マージンと比べたもので、N-1も電圧も確かめていません。並びはスクリーニングの値の順であり、事業がどこに接続できるかを示すものではありません。 |
| What-if, sites, download | 試算した配変の一覧をダウンロード(CSV) |
| What-if, sites, show on map | 地図に表示 |
| What-if, sites, show on map, name | 試算した{n}か所の配変を地図に表示 |
| What-if, file, order | 画面の表と同じ順です。集計対象の配変を先に、事業ありの{kpi}が小さいものから並べています。 |
| What-if, sites, where | 試算する配変 |
| What-if, sites, these | 選んだ配変 |
| What-if, sites, area | {area}の集計対象のすべての配変 |
| What-if, sites, area, count | {area}の集計対象の配変{n}か所で、この配変を先頭に試算します。同じ要素を、それぞれの配変の推計の1年間で試算します。 |
| What-if, submit, area | エリア単位の試算では時間別の負荷の形や運転計画のファイルを送れません。{fields}で別の負荷の形か運転方法を選ぶか、選んだ配変で試算してください。 |
| What-if, sites, order, firm | 1つ目の要素のファーム容量(大きい順) |
| What-if, sites, scope, firm | 試算した{n}か所のうち{counted}か所が集計対象の配変で、1つ目の要素のファーム容量が大きいものから先に並べています。 |
| What-if, sites, scope, area | {area}の集計対象のすべての配変で試算しました。 |
| What-if, sites, show all | {n}か所すべてを表示 |
| What-if, sites, colour by firm size | 地図をファーム容量で色分け |
| What-if, sites, download, geojson | GeoJSONをダウンロード |
| What-if, sites, download, geojson, name | GeoJSONをダウンロード:GISで使う、試算した配変の一覧 |
| What-if, file, order, firm | 画面の表と同じ順です。集計対象の配変を先に、1つ目の要素のファーム容量が大きいものから並べています。 |
| What-if, sites, order, revenue | 1つ目の蓄電池の売買収益(大きい順) |
| What-if, sites, scope, revenue | 試算した{n}か所のうち{counted}か所が集計対象の配変で、1つ目の蓄電池の売買収益が大きいものから先に並べています。収益はそれぞれの配変を試算した価格カーブによるものです。 |
| What-if, sites, colour by revenue | 地図を売買収益で色分け |
| What-if, file, order, revenue | 画面の表と同じ順です。集計対象の配変を先に、1つ目の蓄電池が運用マージンの範囲で得られる売買収益が大きいものから並べています。 |
| What-if, rename | 名前を変更 |
| What-if, rename, field | 試算名({max}文字まで) |
| What-if, rename, save | 保存 |
| What-if, rename, cancel | キャンセル |
| What-if, rename, refused | 名前を保存できませんでした。改行を含まない{max}文字以内で入力してください。 |
| What-if, status, cancelled | 取り消し済み |
| What-if, cancel run | 試算を取り消す |
| What-if, cancel, ended | この試算はすでに終了していたため、取り消されませんでした。 |
| What-if, report, parts | 入力した事業(目安) |
| What-if, report, kpis | 事業なしと事業ありの1年間(目安) |
| What-if, report, limiting | 制約となる時間(目安) |
| What-if, report, storage | 蓄電池の規模の目安 |
| What-if, report, monthhour | 事業ありの月×時刻の余地、{side}(MW、目安) |
| What-if, report, sources | 規則と出典(目安) |
| What-if, report, caveat | この値が示すものと、その限界(目安) |
| What-if, report, footer | 試算レポート(目安)、接続検討ではありません・データの時点 {built}・{page}/{pages}ページ |
| What-if, storage hint | 蓄電池の規模の目安 |
| What-if, storage hint, intro | この試算の1年間について、順方向のネット潮流を運用マージン以下に保つ蓄電池の規模を、定めた一つの規則で求めた値です。運用マージンを超える分を放電し、それ以外の時間には潮流が運用マージンを超えない範囲で系統から充電します。この配変とこの試算についてのスクリーニングの値です。 |
| What-if, storage hint, power | 出力(MW) |
| What-if, storage hint, energy | 容量(MWh) |
| What-if, storage hint, duration | 最大出力で続く時間(時間) |
| What-if, storage hint, efficiency | 往復効率 |
| What-if, storage hint, beyond | この規模は、試算で蓄電池として入力できる範囲を超えています。 |
| What-if, storage hint, short | この規則を満たす蓄電池はありません。1年間を通じて、運用マージンを下回る時間の充電では、運用マージンを超える電力量のうち{short} {unit}を補えません。 |
| What-if, storage hint, none | この試算には蓄電池の規模の目安がありません。この機能より前の試算です。 |
| What-if, storage hint, caveat | この規模の蓄電池をピークカット運転とし、ほかの事業の後に並べて試算すると、端数の誤差の範囲でこの目安が再現されます。接続検討ではありません。 |
```

## Open before it ships

- **The caveat** (Validator). The EN row is the Validator's required text, word for word; the JA row is composed from
  it. The Validator checks the JA against the EN, and whether the caveat's levels sentence and the "Levels note" row,
  shown together, say the same thing twice. If so, one of them is dropped, here first.
- **Basis marker.** On every build (decision 0038, 2026-10-27). It was internal builds only until then (Validator's measurement,
  2026-10-22).
- **The member caveat** carries the load-side sentence again (Validator's amendment of 2026-10-27, adopted by the
  Lead): with the load side on member builds (decision 0038), the reason it was internal only no longer holds. The
  member and internal caveats now differ only in the parenthetical: the run id on internal builds, "an estimate under
  development, built {built}" on member builds, with no run id or estimate version.
- **Equipment capacity names the source of a level** (Validator's text, 2026-10-27). Where a row says what set a
  substation's level (the internal caveat's last sentence, "No value, load, level from capacity"), it says "equipment
  capacity", the capacity the engine reads; "operating capacity" stays where a row names what headroom rests on.
- The earlier PV hosting-capacity metric is superseded (Lead, 2026-10-22). Nothing here uses it.
- **Technology hours.** If a technology should look only at some hours (PV in daytime, say), the statistic changes, and
  the Validator rules on it first.
- **The build.** Nothing is rendered yet. The module is walked with Playwright, with data loaded, in both languages,
  before any of this ships.
