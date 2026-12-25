# Copy: the grid workbench's controls

Product manager, 2026-10-23, for the Product Engineer's `web/` (grid-0.6.0). It holds the labels of the workbench's
controls, regions, charts and card that no other copy file has: the rows the Product Engineer's perception pass of
2026-10-23 showed as `[ja]` placeholders on the Japanese pages. Members see the product in Japanese by default, so none
of these may stay a placeholder. The new terms (time cursor, window, zoom, layer) are in `docs/GLOSSARY.md` first.

**What this file reuses rather than repeats.** A placeholder whose row already exists elsewhere is not repeated here;
the page reads that row under its own key. The map from each placeholder key to its row is in
`PGDT_state/pm/ja_placeholder_map_2026-10-23.md`. In short: the module names and the footer caveat are `workbench.md`'s;
the navigation entries for the register, the validation account and About, the navigation label and "Loading" are
`shell.md`'s; the search box's placeholder is `register.md`'s; the legend's scale rows, the ranking and the empty
panel are `grid-web.md`'s; the headroom statistic, the side switch, the reasons, the card labels, the caveat lead and
"Claim reference" are `headroom.md`'s.

**Rules the text follows.**
- **The net-flow map's legend title, play, pause and the search's no-result line are here** (Lead's ruling, 2026-11-04:
  a member page reads no held stem). They were `hourly-lead-view.md`'s, which stays internal; the rows keep its names
  and its wording in both languages, so only the namespace changes.
- **The headroom card's day chart has its own day** (redesign brief S2, 2026-11-09). The headroom map has no time
  cursor, so the chart's title names the chosen day, and "Chart, day control" labels the card's own date control.
  "Chart, day control, opening day" says why the card opens on that day: the day of the lowest hour already shown as
  "Detail, lowest hour". `{date}` is never typed.
- **One download, the map's file, for what is on the screen** (Lead, 2026-11-04, [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 6; redesign brief S8,
  2026-11-09). "Download, button, map" saves every substation in the country that shows a value on this map, on the
  side in view, whatever area is chosen (`/v1/headroom/export`), so the label says "in the country" and names no
  selection. The Designer's walk found the label naming a selection the file does not follow
  (https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799#issuecomment-6817318014), and the Validator checked this
  label against the route: on each side, the file's rows are every substation with a value, as
  `dt/api/app.py` serves them (https://github.com/Zetrach-Solution/power-grid-dt-history/pull/1350#issuecomment-6817676799). The file's header carries the file note ("Download, file note" and its member row in
  `headroom.md`, which the data side's export writes), the scope ("Download, file scope") and the caveat, once each.
  The label says "show a value", because a substation with no value is drawn on the map but is not in the file. The card's one-substation
  download and its "Download, button" row are removed; it can return later as its own item.
- **The map button's refused or failed click** shows the series download's "Series download, failed", with "Series
  download, retry" after a failure only, since a refusal would only be refused again. It names no substation. This is
  the map button's rule. It differs from the series download's own rule ("Series download" section), where every
  failure other than its own refusal rows shows "failed" with one retry.
- No figure is typed. `{share}` is the build's share-of-hours value, the same as in `headroom.md`'s legend row.
- **The headroom map's layer and value** (Lead's option 1, 2026-11-01). "Long-feeder flag, toggle" switches the
  glossary's long-feeder flag on the map, named for what it marks, not for how it is drawn; its key avoids the word
  "layer", which the disclosure rules reserve for the model's layers. "Map shows, headroom" says
  which value colours the map, in the legend row's own words (`headroom.md`, "Legend, headroom statistic"), with no
  unit, because the legend carries it. The card's chip and the legend note reuse `headroom.md`'s long-feeder rows.
- "Time cursor" is the hour the workbench is set to; the "window" is the span the charts show, which a member sets
  by dragging across the time dock's year track or its chart to zoom (glossary). The text never says "brush", which
  is chart-library jargon.
- A station with no estimated service area, or with no recorded location, has its own sentence here: the singular
  of `grid-web.md`'s map notes, in the same words. Neither is drawn on the map ([#305](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/305)). Neither says "register": the map covers the substations of register coverage, and the register
  is a larger list (Validator, 2026-10-27).
- **The search list tags a substation that is not on the map** with "Search, tag, not on the map", for either reason
  above, so a reader who picks it expects the card and no area on the map (Designer's walk, [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) comment 6788543181).
  The tag says only that; the card gives the reason.
- "Basis, run" is for internal builds only: a member build shows no run id. "Basis, heading" and "No value, show
  reverse flow" show on every build, because members see the basis marker and the load side (decision 0038, 2026-10-27;
  `headroom.md`).
- **"App, copy failed to load"** is the one line shown when the copy itself cannot load. The Product Engineer embeds it
  in the build, in both languages, so it can be shown without the copy files.
- Area names are data values from the build, in each language, not copy rows. The fixture's "Area A" goes away with
  real data.

## Top bar and regions

| Key | EN |
|---|---|
| App, copy failed to load | The page's text could not load. Reload the page to try again. |
| Period, FY2024 | FY{fy} |
| Region, function | Function |
| Region, display | Display |
| Region, time | Time |
| Region, map | Map |
| Region, show | Show |
| Region, hide | Hide |
| Peek, open | Details |
| Panel, resize | Resize the panel |
| Search, label | Search substations |

JA UI copy:

```text
| App, copy failed to load | ページの文言を読み込めませんでした。ページを再読み込みしてください。 |
| Period, FY2024 | {fy}年度 |
| Region, function | 機能 |
| Region, display | 表示 |
| Region, time | 時間 |
| Region, map | 地図 |
| Region, show | 表示する |
| Region, hide | 隠す |
| Peek, open | 詳細 |
| Panel, resize | パネルの幅を変える |
| Search, label | 配変を検索 |
```

## Areas, layers and the legend

| Key | EN |
|---|---|
| Areas, heading | Areas |
| Areas, all | All areas |
| Layers, heading | Layers |
| Quantity label | Net flow (MW) |
| Layer, service areas | Estimated service areas |
| Long-feeder flag, toggle | Long-feeder flag |
| Legend, heading | Legend |
| Legend, heading, net flow | Net flow legend |
| Legend, heading, headroom | Headroom legend |
| Legend, no value | No value |
| Legend, finer near zero | Colour steps are finer near zero, not equal in MW; ticks are in MW. |
| Map shows, heading | Map shows |
| Map shows, headroom | Headroom reached or exceeded in at least {share}% of FY{fy} hours |
| Map, net flow, label | Map of estimated net flow by estimated service area. Arrow keys move between substations. |
| Map, headroom, label | Map of indicative headroom. Arrow keys move between substations. |
| Map, step, selected | Selected: {name}, {place} |
| Map, step, headroom | Indicative headroom: {value} |
| Map, step, cleared | Selection cleared |
| Map, hour note | The map shows the hour at the time cursor. |
| Map, whole-year note | The map shows a value for the whole year, so it does not follow the time cursor. The cursor marks the hour on the day's chart. |
| Station, no service area | This substation has no estimated service area and is not drawn on the map; search finds it. |
| Station, not drawn | This substation has no recorded location and is not drawn on the map; search finds it. |
| Search, tag, not on the map | Not on the map |
| Search, result, place | {area} · {municipality} |

JA UI copy:

```text
| Areas, heading | エリア |
| Areas, all | すべてのエリア |
| Layers, heading | レイヤー |
| Quantity label | ネット潮流(MW) |
| Layer, service areas | 推定供給区域 |
| Long-feeder flag, toggle | 長い配電線の印 |
| Legend, heading | 凡例 |
| Legend, heading, net flow | ネット潮流の凡例 |
| Legend, heading, headroom | 接続余地の目安の凡例 |
| Legend, no value | 値なし |
| Legend, finer near zero | 色はゼロ付近ほど細かく、MWで等間隔ではありません。目盛はMW値です。 |
| Map shows, heading | 地図の表示 |
| Map shows, headroom | {fy}年度の時間の{share}%以上で確保される余地 |
| Map, net flow, label | 推定供給区域ごとの推計ネット潮流の地図です。矢印キーで配変を移動できます。 |
| Map, headroom, label | 接続余地の目安の地図です。矢印キーで配変を移動できます。 |
| Map, step, selected | 選択中:{name}、{place} |
| Map, step, headroom | 接続余地の目安:{value} |
| Map, step, cleared | 選択を解除しました |
| Map, hour note | 地図には、時刻カーソルの時刻の値を示しています。 |
| Map, whole-year note | 地図は通年の値を示しているため、時刻カーソルには連動しません。カーソルは、その日のグラフ上の時刻を示します。 |
| Station, no service area | この配変は推定供給区域がないため、地図には示していません。検索では見つかります。 |
| Station, not drawn | この配変は位置の記録がないため、地図には示していません。検索では見つかります。 |
| Search, tag, not on the map | 地図に表示なし |
| Search, result, place | {area}・{municipality} |
```

## Time cursor and window

The window is the span of time the charts show and playback loops inside (`docs/design/spec-time-mode.md`, [#320](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/320)).
Nothing is averaged over it and the map never reads it, so no row pairs the window with a value. "Window, label" names
it in the time dock only while it is not the whole year; "Window, reset" returns it to the whole year;
"Window, start" and "Window, end" are the accessible names of the two handles that set its edges. `{from}` and `{to}`
are dates in the page's language, served, never typed.

**Every chart says what it draws** (`spec-time-mode.md` item 5). The time dock's chart draws each hour's value while
the window is 8 days or shorter, captioned "Chart, hourly", and each day's minimum to maximum as a band with the
median as a line while it is longer, captioned "Chart, band"; the caption changes with the window, never with a
control. A chart that draws means says so ("Chart, daily mean", "Chart, monthly mean").

"Cursor, keys hint" is the line beside the time cursor's slider. It names the keys the slider answers to: an arrow key
steps one hour and Page Up or Page Down steps one day (Product Engineer, 2026-11-12, from the laptop-size walk).

"Cursor, previous day" and "Cursor, next day" are the accessible names of the two buttons beside the hour in the
phone's time row, which move the time cursor one day back or forward inside the window ([#314](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/314)). The buttons show an
arrow and no text, so each row says the whole action.

| Key | EN |
|---|---|
| Cursor, slider | Time cursor: one step is one hour |
| Cursor, keys hint | Arrow keys step one hour, one day or one month, as chosen; Page Up and Page Down step one day. |
| Cursor, previous day | Move the time cursor back one day |
| Cursor, next day | Move the time cursor forward one day |
| Year chart, label | The FY{fy} chart |
| Window, label | Window: {from} – {to} |
| Window, reset | Show the whole year |
| Window, start | Window start |
| Window, end | Window end |
| Chart, daily mean | Daily mean |
| Chart, monthly mean | Monthly mean |
| Chart, band | Daily minimum to maximum, median |
| Chart, hourly | Hourly values |
| Playback button | Play |
| Pause button | Pause |
| Time mode, label | Time mode |
| Time mode, hour | Hour |
| Time mode, day | Day |
| Time mode, month | Month |
| Time mode, hour, name | Hour: the value at the time cursor |
| Time mode, day, name | Day mean: the mean over the calendar day that holds the time cursor |
| Time mode, month, name | Month mean: the mean over the calendar month that holds the time cursor |
| Map, area label, HOKKAIDO | Hokkaido |
| Map, area label, TOHOKU | Tohoku |
| Map, area label, TEPCO | Tokyo |
| Map, area label, CHUBU | Chubu |
| Map, area label, HOKURIKU | Hokuriku |
| Map, area label, KANSAI | Kansai |
| Map, area label, CHUGOKU | Chugoku |
| Map, area label, SHIKOKU | Shikoku |
| Map, area label, KYUSHU | Kyushu |
| Map, area label, OKINAWA | Okinawa |
| Headroom, chart note | Moves the chart only |

JA UI copy:

```text
| Cursor, slider | 時刻カーソル(1目盛りが1時間) |
| Cursor, keys hint | 矢印キーで、選んだ単位(1時間・1日・1か月)ずつ動かせます。Page Up・Page Downキーでは1日ずつ動かせます。 |
| Cursor, previous day | 時刻カーソルを1日戻す |
| Cursor, next day | 時刻カーソルを1日進める |
| Year chart, label | {fy}年度のグラフ |
| Window, label | 表示期間:{from}–{to} |
| Window, reset | 1年全体を表示 |
| Window, start | 表示期間の開始 |
| Window, end | 表示期間の終了 |
| Chart, daily mean | 日平均 |
| Chart, monthly mean | 月平均 |
| Chart, band | 日ごとの最小〜最大と中央値 |
| Chart, hourly | 時間ごとの値 |
| Playback button | 再生 |
| Pause button | 一時停止 |
| Time mode, label | 時間の表示 |
| Time mode, hour | 時刻 |
| Time mode, day | 日 |
| Time mode, month | 月 |
| Time mode, hour, name | 時刻:時刻カーソルの1時間の値 |
| Time mode, day, name | 日平均:時刻カーソルを含む暦日の平均 |
| Time mode, month, name | 月平均:時刻カーソルを含む暦月の平均 |
| Map, area label, HOKKAIDO | 北海道 |
| Map, area label, TOHOKU | 東北 |
| Map, area label, TEPCO | 東京 |
| Map, area label, CHUBU | 中部 |
| Map, area label, HOKURIKU | 北陸 |
| Map, area label, KANSAI | 関西 |
| Map, area label, CHUGOKU | 中国 |
| Map, area label, SHIKOKU | 四国 |
| Map, area label, KYUSHU | 九州 |
| Map, area label, OKINAWA | 沖縄 |
| Headroom, chart note | 動くのはグラフだけです |
```

- **Day and Month** (spec-shell-control, [Zetrach-Solution/power-grid-dt-history#1492](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1492); the project lead's pick of the mock). The time mode has Hour, Day
  and Month. Day is the mean over the calendar day that holds the cursor hour, and Month the mean over its calendar
  month. A substation counts only if it has a value in every hour of the period, and a share below zero over the
  period is the share of those counted substations whose period mean is below zero, never a share of hours (the
  Validator, 2026-11-17). The count behind a Day or Month figure is served or computed, never typed, and sits beside
  it with its denominator.
- **The control is three short segments; "mean" stands wherever a mean is read** (the Designer, 2026-11-16, on the
  Validator's note). The segments are Hour, Day and Month, in EN and JA alike, at every width: no label changes
  with the width, and none wraps or shrinks. One segment is always selected; dragging on the year chart changes
  the window, never the time mode. Every value read under Day or Month carries the
  word: each segment's "name" row, which is both its
  tooltip and its accessible name. The one-line caption under the control shows the selected segment's "name"
  row. If the full labels are later measured to stay on one
  line at 390 px in EN and JA, the Designer may switch the segments to them.

## Time dock

The region under the net-flow map that holds time ([#349](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/349)): the time bar, and once a substation is selected, its
series over the window. Its name is the glossary's "time series".

- **"Time dock, heading" is the dock's title**, at the left of its header row, and "Time dock, substations" sits
  beside it. `{count}` is the number of selected substations, counted by the page, never typed. The English words
  change with the count, so it has a `_one` row.
- **"Time dock, empty" is the one line inside the closed dock's year track** while no substation is selected. It says
  what to do and where the year will appear; it goes when the first selection opens the dock.
- **"Time dock, chart" names the dock's chart**, as its title and its accessible name. The unit (MW) is drawn after it
  and is not part of the row; the caption that follows is "Chart, hourly" or "Chart, band" (rules above).
- **"Series, heading" names the dock's variable control**; its segments are the "Variable, ..." rows.

| Key | EN |
|---|---|
| Time dock, heading | Time series |
| Time dock, substations | {count} substations |
| Time dock, substations_one | {count} substation |
| Time dock, empty | Select a substation on the map to see its whole year here. |
| Time dock, chart | Values over the window |

JA UI copy:

```text
| Time dock, heading | 時系列 |
| Time dock, substations | 配変{count}か所 |
| Time dock, empty | 配変を選ぶと、その1年間の推移をここに表示します。 |
| Time dock, chart | 表示期間の推移 |
```

## Series, selection and comparison

- **The empty right panel says what to click** ([#349](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/349)). "Inspector, empty, click" is its first line, the action,
  "Inspector, empty, shift-click" its second and "Inspector, empty, search" its third. The second begins with
  "Shift + " in both languages, and the third holds " / " once, so the page can draw each key as a key cap. A phone
  has neither key, so it shows the first line only. All three go once a substation is selected; under the list of
  selected substations, "Inspector, empty, shift-click" stays as the way to add one.
- **The right panel holds the selection only** ([#349](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/349), slice 3; the Designer's proposal, section 3). On the net-flow
  page it has no tabs and the same parts at every scope, in this order: the header, "Selection, heading" (each
  selected substation with its colour, a button that highlights it, and "Compare, remove"), "Inspector, section,
  properties", and the context. Before the first selection the properties show their labels with a dash for each
  value, so the frame does not change when the values arrive.
- **The properties are one table**, with one value column per selected substation, headed by its colour and name, in
  the order of the selection. The labels reuse their rows: "Inspector, data, area", "Inspector, data, built on" and
  "Profile, station, lowest net flow" with its hour (`workbench.md`), "Panel, details, municipality" (`shell.md`),
  and "Card label, capacity" and the basis markers (`headroom.md`). Whether a substation is counted is not among
  them: that mark and its reason stay the KPI strip's alone (`spec-one-fact-one-place.md`).
- **The context** is the scope's share bars while nothing is selected, under the scope's name ("Top bar, path, root"
  for Japan). With a substation selected it is "Inspector, section, nearby": the other substations of the highlighted
  one's municipality (by its code), in the register's order, with no value beside them. Each row adds its substation
  to the comparison ("Compare, add").
- **The map's own tools are under "Region, display"** in the map toolbar: the area filter, the layers and the scale,
  with their rows from "Areas, layers and the legend" above.

| Key | EN |
|---|---|
| Series, heading | Series |
| Search, no result, name, code or municipality | No substation matches that name, code or municipality |
| Variable, net flow | Net flow |
| Variable, PV | PV |
| Variable, total demand | Total demand |
| Variable, net flow, in text | net flow |
| Variable, PV, in text | PV |
| Variable, total demand, in text | total demand |
| Selection, heading | Selected substations |
| Inspector, empty, click | Click a substation on the map |
| Inspector, empty, shift-click | Shift + click to add one to the comparison |
| Inspector, empty, search | or press / to search |
| Compare, add | Add to the comparison |
| Compare, remove | Remove from the comparison |
| Inspector, section, properties | Properties |
| Inspector, section, nearby | In the same municipality |

JA UI copy:

```text
| Series, heading | 系列 |
| Search, no result, name, code or municipality | その名前・コード・市区町村に当たる配変は見つかりません。 |
| Variable, net flow | ネット潮流 |
| Variable, PV | 太陽光発電 |
| Variable, total demand | 総需要 |
| Variable, net flow, in text | ネット潮流 |
| Variable, PV, in text | 太陽光発電 |
| Variable, total demand, in text | 総需要 |
| Selection, heading | 選択中の配変 |
| Inspector, empty, click | 地図の配変をクリック |
| Inspector, empty, shift-click | Shift + クリックで比較に追加 |
| Inspector, empty, search | または / で検索 |
| Compare, add | 比較に追加 |
| Compare, remove | 比較から外す |
| Inspector, section, properties | 属性 |
| Inspector, section, nearby | 同じ市区町村の配変 |
```

## Derived views

The three views under the time dock's year track ([#349](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/349), slice 2; the Designer's proposal of 2026-11-24, section 3):
the heat map, the duration curve and the daily profile. They stand side by side, all over the window and the dock's
variable; no control chooses between them. The terms are in `docs/GLOSSARY.md` first.

- **Each view's title is its "name" row.** A view with a value axis adds the unit (MW) after it, outside the row. The
  heat map draws the highlighted substation only, so its title adds that substation's name after " · ".
- **Each caption names the window** with "Window, label" (rules above), at every window, the whole year included. A view
  that draws a statistic names it in its title after " · ", as the proposal's mock does: "Daily profile, band" is the
  Designer's wording of the proposal (mean with a 10–90% band). The duration curve and the heat map draw every hour of
  the window and state no statistic.
- **The method is behind each view's info button**, its "info" row, followed by the method page's link ("Footer, method
  link"). An info row says what is drawn and over what, and that an hour with no value is left out, never drawn as zero.
  It states no accuracy (that is the validation account's).
- **The heat map uses the map's colour scale**, the same ramp at the same ends as the legend, so its info row says so
  and gives no numbers of its own.
- "Chart axis, hours of the year" stays the headroom card's duration curve; the dock's curve counts the window's hours.

| Key | EN |
|---|---|
| Heat map, name | Day × hour heat map |
| Heat map, info | Each column is one day of the window and each row one hour of the day, midnight at the top. The colours are the map's, on the same scale. A blank cell has no value. A click on a cell moves the time cursor to that hour. |
| Duration curve, name | Duration curve |
| Duration curve, info | The window's hourly values, sorted from highest to lowest, one line per selected substation. An hour with no value is left out. |
| Daily profile, name | Daily profile |
| Daily profile, band | Mean and 10–90% |
| Daily profile, info | For each hour of the day, the mean of that hour over the window's days, one line per selected substation. The band runs from the 10th to the 90th percentile of those days, for the highlighted substation. A day with no value at that hour is left out. The vertical line is the time cursor's hour. |
| Chart axis, hours of the year | Hours of the year, sorted |
| Chart axis, hours of the window | Hours of the window, sorted |

JA UI copy:

```text
| Heat map, name | 日 × 時のヒートマップ |
| Heat map, info | 列は表示期間の1日、行は1日の時刻です(上が0時)。色は地図と同じ尺度です。空白のマスには値がありません。マスをクリックすると、時刻カーソルがその時刻に移ります。 |
| Duration curve, name | デュレーションカーブ |
| Duration curve, info | 表示期間の時間ごとの値を、大きい順に並べたものです。選んだ配変ごとに1本の線です。値のない時間は含めません。 |
| Daily profile, name | 日内プロファイル |
| Daily profile, band | 平均と10〜90% |
| Daily profile, info | 1日の時刻ごとに、表示期間の各日の値の平均を、選んだ配変ごとに1本の線で示します。帯は、強調中の配変について、各日の値の10パーセンタイルから90パーセンタイルまでの範囲です。その時刻に値のない日は含めません。縦線は時刻カーソルの時刻です。 |
| Chart axis, hours of the year | 年間の時間(大きい順) |
| Chart axis, hours of the window | 表示期間の時間(大きい順) |
```

## Substation list: select and compare

The list docked beside the headroom map (redesign brief S6 and S7, 2026-11-09), built on the substation grid of
`docs/design/spec-station-grid.md`. Its column and filter rows are the grid's; these are the rows the list adds.
- **An order of the list by headroom carries the key line of decision 0044 point 4**: once, in the header or key,
  that the order is of indicative values and carries their error, with its denominator, and the substations with no
  value counted and shown as having none, never placed last as if they were the lowest.
- **"Compare, selected" shows the chosen substations side by side, in the list's own order**, with no best mark,
  label or colour and no difference mark between two of them (decision 0044 point 5): the difference of two
  indicative values has an error larger than either. Higher and lower appear only as the sort direction, never as a
  verdict between two substations.
- **The load side is counted only over the substations that have a load headroom value** (Validator's amendment of
  2026-11-09). "List, demand side, count" is drawn only while a load technology is chosen, in the key and above the
  list. `{total}` is the number of substations with a load headroom value in the build, the map response's
  `counts.units` less `counts.withoutValue`, and `{n}` is how many of them the current filter leaves; neither is
  typed. No row counts load stations over the register.
- **A load buyer is not offered the other side** (S7). Under the data-centre technology the no-value card offers no
  button. Under battery charging it offers "No value, see the discharging side", which switches the technology to
  battery discharging. "No value, show reverse flow" is removed once no build reads it.
- The words of "Compare, selected" do not change with the count, so it has no `_one` row.

| Key | EN |
|---|---|
| Compare, selected | Compare selected ({count}) |
| Compare, too few | Select two or more substations to compare them. |
| Compare, clear | Clear selection |
| List, demand side, count | Showing {n} of the {total} substations with a load headroom value |
| No value, see the discharging side | See the discharging side |

JA UI copy:

```text
| Compare, selected | 選んだ配変を比べる({count}) |
| Compare, too few | 比べるには、配変を2か所以上選んでください。 |
| Compare, clear | 選択を解除 |
| List, demand side, count | 需要の余地の値がある{total}か所の配変のうち、{n}か所を表示しています |
| No value, see the discharging side | 放電側を見る |
```

## Headroom card and download

| Key | EN |
|---|---|
| Card, screening | Screening value |
| Chart, headroom on the day | Headroom over the chosen day |
| Chart, day control | Day |
| Chart, day control, opening day | Opens on the day of the lowest hour in the estimate. |
| Chart, operating capacity line | Operating capacity |
| Chart, share-of-hours marker | {share}% of hours |
| Chart, median marker | Median |
| Download, button, map | Download every substation in the country that shows a value on this map (CSV) |
| No value, show reverse flow | Show headroom for added generation instead |
| Basis, heading | Basis marker |
| Basis, run | Run id |
| Basis, as of | As of |

JA UI copy:

```text
| Card, screening | スクリーニング用の値 |
| Chart, headroom on the day | 選んだ日の余地 |
| Chart, day control | 日付 |
| Chart, day control, opening day | 推計で最も小さい時間を含む日から表示します。 |
| Chart, operating capacity line | 運用容量 |
| Chart, share-of-hours marker | 時間の{share}% |
| Chart, median marker | 中央値 |
| Download, button, map | 全国の配変のうち、この地図で値のあるものをダウンロード(CSV) |
| No value, show reverse flow | 代わりに発電の追加の余地を表示する |
| Basis, heading | 根拠の区分 |
| Basis, run | 実行ID |
| Basis, as of | 時点 |
```

## Legend marks and the finding strip

The legend and the finding strip follow `docs/design/spec-legend-and-finding-strip.md` ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) options 1B and 3B).

**The legend names each mark in view, in words, and a mark's hover text reuses the same row.** Rows that already
have a home are reused, not repeated:
- the long-feeder notch is `headroom.md`'s "Flag, long feeder, chip" and "Legend, long feeder, note";
- the colour scale's title is `headroom.md`'s "Legend, headroom statistic", or this file's "Quantity label".
- **the closed legend chip names its layer** (Designer, 2026-11-20): "Legend, heading, net flow" and "Legend, heading, headroom" are read by the map legend's chip
  (`MapLegend`), the first on the net flow map and the second on the headroom map. "Legend, heading" stays: the display region's legend heading still reads it.

The new rows are:
- the sentence for a substation with no value. The map draws no mark for a substation without an estimated service
  area, so the legend has no row for one ([#305](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/305)); the map note says how many there are;
- "All symbols";
- **one short row per mark in the collapsed legend** (Product Designer, [#308](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/308)), with the full sentences behind "All
  symbols". The no-value mark reuses "Legend, no value" and the long-feeder notch reuses `headroom.md`'s "Flag, long
  feeder, chip";
- **the outline ring of substations sent from the list** ("Grid, show on map"): "Legend mark, from the list, short"
  and its sentence "Legend mark, from the list", shown only while such a set is on the map (Designer's re-walk, [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799)
  comment 6792472213). The list is the grid's "Grid, heading";
- **the outline ring of substations screened** ([#1989](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1989)): "Legend mark, screened, short" and its
  sentence "Legend mark, screened", shown only while a multi-site run's "What-if, sites, table" (`headroom.md`) is
  open. Counted and uncounted substations are ringed alike; the ring names no order and no result;
- **the firm-size layer of a screening** ([#2034](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2034)): while `headroom.md`'s "What-if, sites, colour
  by firm size" is pressed, the headroom map is coloured by the first part's firm size in this run, every counted substation of the run on its
  own ramp from 0 to the run's largest firm size. The key's title is "Legend, firm size, demand" or "Legend, firm size, pv", by the first
  part's kind; its ends read 0 and the largest firm size in `headroom.md`'s "What-if, unit, power". A substation of the run not counted, or with
  no firm size, is hatched, and the key's no-value row, short and long, is "Legend mark, firm size, no value". The arrow-key step says the
  substation, then "Map, step, firm size" (`{value}`, the firm size in kW). The colour is a screening figure, never a verdict or a pick;
  no row says fits, suitable, best, recommended, candidate or passes. The same layer follows the run's order
  ([#2073](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2073)): ordered by the first store's trading revenue,
  "What-if, sites, colour by revenue" colours it by that revenue, from 0 to the run's largest, under the title "Legend, revenue"; a
  substation not counted, or with no revenue or a revenue below zero, is hatched, its row "Legend mark, revenue, no value"; a no market price
  area (glossary, [#2102](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/2102)) has no revenue, so it is hatched too; the step says
  "Map, step, revenue" (`{value}`, in yen). Never a revenue forecast;
- the method link, which is drawn only once the Method tab has content. It reads "How to read this map" and leads to the
  Method page (redesign brief S1, 2026-11-09);
- **the compact key's own rows** (redesign brief S1, 2026-11-09). The key holds at most six lines at 1366 px, so its
  ramp title is "Legend, ramp title, headroom", the statistic without the year; the year is named once, in the strip's
  first line. **Wherever the strip's first line is not drawn, or a window is set, the key's title names the year or
  the window** (the Validator's condition for dropping the year): the key then uses "Legend, headroom statistic", or
  the window's own wording under the 2026-11-01 ruling, never the short title. The key's no-value line names its side and its denominator, as the Lead's rule of 2026-11-03 asks of
  every no-value count, with the same bindings as `headroom.md`'s "No value, count" rows (generation side) and "No
  value, count, demand side" rows (demand side). Its words do not change with the count, so it has no `_one` row.

- **Utility area labels** (the Designer and the Lead, 2026-11-16). Below zoom 6 the map names the ten utility areas,
  one label each, keyed by the area code. The words are the area's short name as member copy already uses it
  ("Tokyo area" in the area lines, so "Tokyo" for TEPCO's area) and the JA short names of the freshness copy,
  in sentence case: never the upper-case code. The look (ink, weight, spacing, halo) is the Designer's. From zoom 6
  the place-name layer names places as before.

**The finding strip is gone** with the laptop frame ([Zetrach-Solution/power-grid-dt-history#1600](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1600)) and the headroom module. One of its rows stays, because
Monitoring reads it.
- **"Finding, as of" names the build date, in the card's own words** ("Card, estimate built", `headroom.md`). The
  date is the read model's `as_of`, the JST date the served estimate was built. It is not the date of the utilities'
  flow data, so the strip does not say "data as of" (Product Designer and PM, 2026-11-08; glossary row "build date").
  A member build shows no estimate version or run id (Lead's rulings, 2026-10-23), so the spec's "with the release"
  is not shown to members. An internal build adds the run label (`workbench.md`) as it does elsewhere.
- The strip claims nothing about accuracy (Validator to confirm).

**The by-area list** moves to a display-region tab, "Display tab, by area". Its heading stays `grid-web.md`'s
"Ranking, heading".

| Key | EN |
|---|---|
| Legend mark, no value | No value for this substation; its card says why |
| Legend, all symbols | All symbols |
| Legend mark, from the list, short | Shown from the list |
| Legend mark, from the list | Substations chosen in the substation list and shown on the map with "Show on map" |
| Legend mark, screened, short | Screened in this run |
| Legend mark, screened | Substations the open what-if run screens the project at, as listed under "Substations screened" |
| Legend, firm size, demand | Firm size of the added load in this run (kW) |
| Legend, firm size, pv | Firm size of the added PV in this run (kW) |
| Legend mark, firm size, no value | Not counted, or no firm size |
| Map, step, firm size | Firm size: {value} |
| Legend, revenue | Trading revenue of the first store in this run, on the price curve it used (yen) |
| Legend mark, revenue, no value | Not counted, no trading revenue, or a revenue below zero |
| Map, step, revenue | Trading revenue: {value} |
| Legend, method link | How to read this map |
| Legend, ramp title, headroom | Headroom in at least {share}% of hours (MW) |
| Legend, no value, generation side | No reverse-flow headroom value: {excluded} of {total} substations |
| Legend, no value, demand side | No load headroom value: {excluded} of {total} substations |
| Finding, as of | Estimate built {date} |
| Display tab, by area | By area |

JA UI copy:

```text
| Legend mark, no value | この配変には値がありません。理由はカードに示しています |
| Legend, all symbols | すべての記号 |
| Legend mark, from the list, short | 一覧から表示 |
| Legend mark, from the list | 配変一覧で選び、「地図に表示」で地図に示した配変 |
| Legend mark, screened, short | この試算の配変 |
| Legend mark, screened | 開いている試算で事業を試算した配変(「試算した配変」の表と同じ配変) |
| Legend, firm size, demand | この試算での需要の追加のファーム容量(kW) |
| Legend, firm size, pv | この試算での太陽光発電の追加のファーム容量(kW) |
| Legend mark, firm size, no value | 集計対象外、またはファーム容量なし |
| Map, step, firm size | ファーム容量:{value} |
| Legend, revenue | この試算での1つ目の蓄電池の売買収益(試算に使った価格カーブによる、円) |
| Legend mark, revenue, no value | 集計対象外、売買収益なし、または売買収益がマイナス |
| Map, step, revenue | 売買収益:{value} |
| Legend, method link | この地図の読み方 |
| Legend, ramp title, headroom | 時間の{share}%以上で確保される余地(MW) |
| Legend, no value, generation side | 逆潮流の余地の値なし:{total}か所中{excluded}か所 |
| Legend, no value, demand side | 需要の余地の値なし:{total}か所中{excluded}か所 |
| Finding, as of | 推計の作成日:{date} |
| Display tab, by area | エリア別 |
```

## Series download

The buttons and states of the member series export on the substation card and the area view (`GET /v1/export/series`,
[Zetrach-Solution/power-grid-dt-history#1205](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1205); the file's own text is `workbench.md`'s "Station series export, file"). Agreed with the Product Engineer,
2026-11-08.

- **The button names the scope, and the hint names the content.** "Estimated" and the glossary's terms, as in the
  file. The filtered-list button and the Download tab (`spec-station-grid.md`, Export) are not here: the first
  switch-on covers one substation and one area only.
- **A refusal says what happened and what to do, and names no rule.** `{limit}` is the route's limit, which comes
  from its 413 answer and is never typed. Every other failure (400, 404, network) uses the
  one "failed" row with one retry, and names no substation.
- **"Not available yet" is a state, not an error**: the route answers 503 until it is switched on.

| Key | EN |
|---|---|
| Series download, button, substation | Download this substation's hourly series (CSV) |
| Series download, button, area | Download this area's hourly series (CSV) |
| Series download, hint | Estimated net flow, total demand and PV, for each hour of FY{fy}. |
| Series download, preparing | Preparing the file... |
| Series download, not available | Hourly downloads are not available yet. |
| Series download, too large | This file would be larger than one download allows (at most {limit} substations). Download one substation at a time. |
| Series download, failed | The file could not be made. |
| Series download, retry | Try again |

JA UI copy:

```text
| Series download, button, substation | この配変の時間別の系列をダウンロード(CSV) |
| Series download, button, area | このエリアの時間別の系列をダウンロード(CSV) |
| Series download, hint | {fy}年度の各時間について、推計したネット潮流、総需要、太陽光発電の出力です。 |
| Series download, preparing | ファイルを準備しています... |
| Series download, not available | 時間別の系列のダウンロードは、まだご利用いただけません。 |
| Series download, too large | 1回でダウンロードできる量を超えます(1ファイルあたり{limit}か所まで)。配変を1か所ずつダウンロードしてください。 |
| Series download, failed | ファイルを作成できませんでした。 |
| Series download, retry | もう一度試す |
```

## Station grid

The Stations tab of the Data entry (`docs/design/spec-station-grid.md`, [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 17). Asked for by the Product
Engineer, 2026-11-11, by key. The export panel's rows come after Platform's export contract and are not here.

- **The terms are the glossary's**: substation, utility area, municipality, operating capacity, load headroom and
  reverse-flow headroom. The two headroom columns carry the unit in the header and the statistic in one note,
  "Grid, column, headroom note", filled from `headroom.share_of_hours` as `{share}`, as in the legend. No figure
  is typed. That note, "Grid, column, operating capacity, note" and the caveat below are lines above the grid at
  every width, never tooltips.
- **Reused, not repeated.** The hatched no-value state reads "Legend, no value". The row's fixed caveat phrase is
  `workbench-controls.md`'s "Card, screening"; `headroom.md`'s "Headroom, caveat, member, lead" is a line above
  the grid, so the grid and the card read one source. Search keeps "Search, no result, name, code or municipality"
  for a search that finds nothing.
- **`{shown}` and `{total}`** are the build's counts for the view, never typed: `{total}` is the rows the view
  serves, and `{shown}` is the rows left after the filters. `{date}` is the build date in the long form the strip and
  the card use. `{filters}` is the list of the filter chips in force, in their labels, joined by the page's list
  separator.
- **No row grades or bands a value.** A verbal grade or band (high, medium, low, or a letter) is a verdict and
  claims a precision the value does not have. The map's colour classes are a scale, not a verdict.
- **An order by headroom carries two lines above the list, once** (decision 0044 point 4, the Validator's ruling on
  [#325](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/325), part b). "Grid, order, headroom, key" says that the order is of indicative values and carries their error,
  that substations close in value are not ordered with any confidence, and that it is not a ranking of where to
  connect. "Grid, order, headroom, count" states the denominator: `{n}` the substations shown with a value on the
  side the list is ordered by, which are the ones in the order; `{m}` the rows shown; `{none}` the rows with no
  value on that side. The rows with no value are listed after the ordered rows and show as having none. The row says
  only that: it never names the lowest in order to deny it, which would put the word in front of the member (the
  Validator, 2026-11-19). When every row shown has a value, "Grid, order, headroom, count, all" takes its place. The EN
  singulars follow `{n}` (for "all", `{m}`). The counts are counted in code from the rows shown, never typed. The
  position in the list is the only rank shown: no rank number, no "No. 1", no superlative. The not-validated line
  and the operating-capacity basis stay beside the list as they are.
- **No tier, no basis marker, and no held-back designation** appear in any row. The held-back designation stays the
  disclosure review's decision.

| Key | EN |
|---|---|
| Grid, heading | Substations |
| Grid, count | {shown} of {total} substations · estimate built {date} |
| Grid, column, station | Substation |
| Grid, column, area | Area |
| Grid, column, municipality | Municipality |
| Grid, column, operating capacity | Operating capacity (MW) |
| Grid, column, operating capacity, note | Each substation's filed operating capacity, from the register, in MVA read as MW. |
| Grid, column, headroom, demand side | Load headroom (MW) |
| Grid, column, headroom, generation side | Reverse-flow headroom (MW) |
| Grid, column, headroom note | Each value is the headroom reached or exceeded in at least {share}% of FY{fy} hours. |
| Grid, column, caveat | Caveat |
| Grid, search, placeholder | Substation name or code |
| Grid, filter, area | Area |
| Grid, filter, municipality | Municipality |
| Grid, filter, reverse-flow value | Reverse-flow headroom |
| Grid, filter, reverse-flow value, has a value | Has a value |
| Grid, filter, reverse-flow value, no value | No value |
| Grid, filter, map view | Only the map's current view |
| Grid, filter, map view, on | On |
| Grid, filter, map view, off | Off |
| Grid, clear all | Clear all filters |
| Grid, sort, ascending | Sort ascending |
| Grid, sort, descending | Sort descending |
| Grid, select row | Select {station} |
| Grid, select all | Select every row shown |
| Grid, show on map | Show on map |
| Grid, empty | No substations match these filters: {filters}. |
| Grid, empty, clear | Clear the filters |
| Grid, columns | Columns |
| Grid, columns, done | Done |
| Grid, drawer, close | Close |
| Grid, filters | Filters |
| Grid, sort | Sort |
| Grid, order, headroom, key | Ordered by indicative headroom, an estimate with its error: substations close in value are not ordered with any confidence, and the order is not a ranking of where to connect. |
| Grid, order, headroom, count | {n} of the {m} substations shown have a value and are in the order. The other {none}, with no value, are listed after them as having none. |
| Grid, order, headroom, count_one | {n} of the {m} substations shown has a value and is in the order. The other {none}, with no value, are listed after them as having none. |
| Grid, order, headroom, count, all | All {m} substations shown have a value and are in the order. |
| Grid, order, headroom, count, all_one | The {m} substation shown has a value and is in the order. |

JA UI copy:

```text
| Grid, heading | 配変一覧 |
| Grid, count | {total}か所中{shown}か所の配変・推計の作成日:{date} |
| Grid, column, station | 配変 |
| Grid, column, area | エリア |
| Grid, column, municipality | 市区町村 |
| Grid, column, operating capacity | 運用容量(MW) |
| Grid, column, operating capacity, note | 台帳に記録した各配変の運用容量です。MVAの値をMWとして読んでいます。 |
| Grid, column, headroom, demand side | 需要の余地(MW) |
| Grid, column, headroom, generation side | 逆潮流の余地(MW) |
| Grid, column, headroom note | いずれの値も、{fy}年度の時間の{share}%以上で確保される余地です。 |
| Grid, column, caveat | 注意 |
| Grid, search, placeholder | 配変の名前またはコード |
| Grid, filter, area | エリア |
| Grid, filter, municipality | 市区町村 |
| Grid, filter, reverse-flow value | 逆潮流の余地 |
| Grid, filter, reverse-flow value, has a value | 値あり |
| Grid, filter, reverse-flow value, no value | 値なし |
| Grid, filter, map view | 地図に表示中の範囲だけ |
| Grid, filter, map view, on | オン |
| Grid, filter, map view, off | オフ |
| Grid, clear all | 絞り込みをすべて解除 |
| Grid, sort, ascending | 昇順に並べる |
| Grid, sort, descending | 降順に並べる |
| Grid, select row | {station}を選択 |
| Grid, select all | 表示中の行をすべて選択 |
| Grid, show on map | 地図に表示 |
| Grid, empty | この絞り込みに当たる配変はありません:{filters} |
| Grid, empty, clear | 絞り込みを解除 |
| Grid, columns | 表示する列 |
| Grid, columns, done | 完了 |
| Grid, drawer, close | 閉じる |
| Grid, filters | 絞り込み |
| Grid, sort | 並べ替え |
| Grid, order, headroom, key | 接続余地の目安(誤差を含む推計値)の順に並べています。値の近い配変の順序に確かさはなく、接続先の順位でもありません。 |
| Grid, order, headroom, count | 表示中の{m}か所のうち、値のある{n}か所を順に並べています。値のない{none}か所はその後に値なしとして並べています。 |
| Grid, order, headroom, count, all | 表示中の{m}か所すべてに値があり、順に並べています。 |
```

## Substation export panel

The panel of the substation export (`spec-station-grid.md`, Export; requirement [Zetrach-Solution/power-grid-dt-history#1190](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1190); routes `GET /v1/export/stations` and
`GET /v1/export/stations/count`, Platform's). It opens from the Download button above the grid, from the Download tab, and from "Download this
substation" on a card. The file's own text is `workbench.md`'s "Export file" rows.

- **Rows that already have a home are reused.** Preparing, retry and the series content's file text are the series
  download's rows ("Series download, preparing", "Series download, retry"; `workbench.md`'s "Series export" rows).
  The terms line in the panel is `workbench.md`'s "Series export, terms", the same words as in the file, in the
  language the member is reading. The caveat in the panel is `headroom.md`'s "Headroom, caveat, member, lead", and in
  the file the full "Headroom, caveat, member".
- **The terms line is the requirement's default until the project lead decides the licence ([Zetrach-Solution/power-grid-dt-history#1190](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1190))**: for the member's
  own use, not to be redistributed. It is the more restrictive reading and can be reversed.
- **Counts come from the request and the build, never typed.** `{n}` is the substations the file will hold, `{m}` the
  substations in the chosen scope, and `{limit}` the route's limit from its answer.
- **The series lines name the scope, not the list**, so they are right for a list, one area and one substation.
  "Export, count, series fewer" shows when some but not all of the chosen substations have an hourly series;
  "Export, count, series none" shows, with the action off, when none has.
- **Over the limit, the action is off and the sentence names the nearer scope.** The file is never cut short.
  "Export, too large" is for the list. "Export, series too large" is for an area whose substations with an hourly
  series are more than one file holds: the member has already chosen the area, so the nearer scope is one substation.
  It names no substation and no rule.
- **A refusal or a failure gives no file and names no substation or column** (spec, Export point 5). A failure, and a
  refusal that carries no limit, offer one retry. A 413 that carries a limit offers none: the same request would be
  refused again, and "Export, too large" or "Export, series too large" already names the nearer scope to choose
  (Product Engineer and PM, 2026-11-13).
- No tier, no basis marker and no held-back designation appear in any row, as in the grid.

| Key | EN |
|---|---|
| Export, heading | Download substations |
| Export, button | Download |
| Export, button, substation | Download this substation |
| Export, scope, heading | Which substations |
| Export, scope, list | This list ({n} substations) |
| Export, scope, list_one | This list ({n} substation) |
| Export, scope, area | One area |
| Export, scope, substation | One substation |
| Export, content, heading | What the file holds |
| Export, content, list | The list as shown |
| Export, content, series | FY{fy} hourly series: estimated net flow, total demand and PV, in MW (CSV) |
| Export, format, heading | Format |
| Export, count | The file will hold {n} substations. |
| Export, count_one | The file will hold {n} substation. |
| Export, count, series fewer | {n} of the {m} substations chosen have an hourly series. The file holds those {n}. |
| Export, count, series fewer_one | {n} of the {m} substations chosen has an hourly series. The file holds that one. |
| Export, count, series none | None of the substations chosen has an hourly series, so no hourly file can be made. |
| Export, too large | This file would be larger than one download allows (at most {limit} substations). Narrow the list or choose one area. |
| Export, series too large | This area has more substations with an hourly series than one file holds (at most {limit}). Choose one substation. |
| Export, ready | Your file is ready: {file} |
| Export, not created | The file was not created, and no part of it was kept. |
| Export, not available | Substation downloads are not available yet. |

JA UI copy:

```text
| Export, heading | 配変のダウンロード |
| Export, button | ダウンロード |
| Export, button, substation | この配変をダウンロード |
| Export, scope, heading | 対象の配変 |
| Export, scope, list | この一覧({n}か所) |
| Export, scope, area | 1つのエリア |
| Export, scope, substation | 1か所の配変 |
| Export, content, heading | ファイルの内容 |
| Export, content, list | 一覧の表示どおり |
| Export, content, series | {fy}年度の時間別の系列:推計したネット潮流、総需要、太陽光発電(MW、CSV) |
| Export, format, heading | 形式 |
| Export, count | ファイルには{n}か所の配変を収めます。 |
| Export, count, series fewer | 選んだ{m}か所のうち、時間別の系列があるのは{n}か所です。ファイルにはその{n}か所を収めます。 |
| Export, count, series none | 選んだ配変には時間別の系列がないため、時間別のファイルは作成できません。 |
| Export, too large | 1回でダウンロードできる量を超えます(1ファイルあたり{limit}か所まで)。一覧を絞り込むか、エリアを1つ選んでください。 |
| Export, series too large | このエリアには、時間別の系列がある配変が1ファイルに収められる数(最大{limit}か所)より多くあります。配変を1か所選んでください。 |
| Export, ready | ファイルの準備ができました:{file} |
| Export, not created | ファイルは作成されませんでした。途中までのファイルも残していません。 |
| Export, not available | 配変のダウンロードは、まだご利用いただけません。 |
```

## Open

- **The product's name.** The fixture shows "Grid" as the product name in the top bar. No name is registered for the
  member product, and a name is not coined in a copy file. Until the Lead names it, the top bar shows no product name.
- **The task cards' detail lines.** The fixture gives each Overview card a second line. `workbench.md`'s cards name a
  task and its module only; a detail line is added there, if the Product Designer wants one, with no result and no
  figure in it.
