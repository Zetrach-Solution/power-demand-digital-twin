# Copy: the grid page (`grid_platform.html`), lines changed for grid-0.2.1

Product manager, 2026-10-17, for Platform (grid-0.2.0 consistency audit, N2). These replace two
strings in `dt/publish/grid_platform.template.html`. The rest of the page's text is unchanged.
Every term is in `docs/GLOSSARY.md`. Platform places the text as given, and any change to the
wording comes back here first.

**Why they change.**
- The flows line said "Coming in a later grid release: measured flows" in EN and named three
  reloaded areas in JA. The two languages said different things. Both were out of date once
  grid-0.2.0 shipped the hourly estimate on other pages. No page labels a series as measured; the
  pages show the estimate, which for stations with a measured flow carries that flow.
- The status line said "500 m cells with PV". The page shows certified capacity, not PV output.

| Key | EN |
|---|---|
| Flows line (`flowsLine`) | This map shows certified PV capacity only. The estimated hourly net flow is on the substation card and the hourly net flow map. |
| Status line (`status`) | 500 m cells with certified PV capacity: {b} |

`{b}` is the count the page fills in as the reader moves the map; it is a preliminary
calculation, not a published figure.

JA UI copy (the same items, composed in Japanese with the glossary's terms):

```text
| Flows line (`flowsLine`) | この地図は認定容量のみを示します。時間別の推計ネット潮流は、配変カードと時間別ネット潮流マップで見られます。 |
| Status line (`status`) | 認定容量のある500 mメッシュ:{b} |
```

## grid-0.3.3: the headline and the source line

Product manager, 2026-10-19, for Platform, after the client panel's grid-0.3.2 verdict (W1, W2). The big count and its
label "Published substation headline (register coverage)" leave the page. The database-name line goes too. The page
carries the standard internal-preview banner the other pages use, so it needs no row here (W3). The internal build's
counts table is unchanged.

| Key | EN |
|---|---|
| Title (`title`) | Where is the solar PV, and how much is behind each substation? |
| Headline sentence (`headline`) | Certified PV capacity on a 500 m grid, and its total behind each distribution substation. {kn:stations.headline} substations in the register have an estimate. |
| Source line (`source`) | Source: certified PV capacity under the FIT scheme, published by the Agency for Natural Resources and Energy (ANRE): by municipality (data month {fit_city_month}), and per facility on its Renewable Energy Electronic Application site (ANRE's file saved {fit_facility_saved}, retrieved {fit_facility_retrieved}). Terms checked {read}. Apportioned to the 500 m grid and summed by this project. Page built {built}. |

- `Title` replaces the page's own title string (Platform reads it from this file from grid-0.4.0). The JA spells out
  the substation term at its first mention.
- `{kn:stations.headline}` is filled from `docs/key_numbers.json` at build time, as in the other copy rows. It is the
  register coverage, not the grid roll-up's count, so the sentence uses the register copy's words.
- The publisher is written out, not filled from a cell: ANRE publishes both FIT sources the page uses, and the
  electronic application site is recorded only for the per-facility records. `{read}` is the Date read cell of the
  FIT per-facility row in `register-sources.md`. It is the date the terms were checked, not a date of the data, and
  the line says so.
- "Apportioned to the 500 m grid and summed by this project" is the processing statement the FIT terms (the
  government standard terms) ask for.
- `{fit_city_month}`, `{fit_facility_saved}` and `{fit_facility_retrieved}` are filled from the "Data vintage of the
  FIT sources" section of `register-sources.md`, in the page's language. The two FIT halves are about nine months apart,
  so each has its own date. "Retrieved" is said only of the per-facility file.
- `{built}` is the build date the page fills in. No container or database name reaches the page.

JA UI copy (the same items, composed in Japanese with the glossary's terms):

```text
| Title (`title`) | 配電用変電所(配変)ごとの太陽光の認定容量(FIT) |
| Headline sentence (`headline`) | 太陽光の認定容量を500 mメッシュごとに示し、配電用変電所(配変)ごとに合計します。台帳のうち{kn:stations.headline}配変に推計があります。 |
| Source line (`source`) | 出典:資源エネルギー庁が公表するFIT認定の太陽光認定容量。市区町村別は{fit_city_month}のデータ、再生可能エネルギー電子申請サイトの設備別は資源エネルギー庁が{fit_facility_saved}に保存したファイル({fit_facility_retrieved}取得)。利用規約の確認 {read}。本プロジェクトが500 mメッシュに按分し、合計しました。作成 {built}。 |
```

## grid-0.4.x: the colour scale and the tile line

Product manager, 2026-10-20, after the client panel's grid-0.4.0 verdict (M2, low priority). The panel found that the
cell colours change meaning as the zoom changes the cell size, and that the page did not say so. They asked us either to fix the scale or to
say plainly that it rescales. The scale stays as it is: it runs from zero to the largest cell at the size shown, and a
fixed national scale would flatten the detail the page exists to show. So one sentence says so beside the legend: only the cell colours rescale, and only when the cell size changes; the
substation dots keep one scale. The
legend keeps its zoom and "maximum at this size" labels. These rows are new; the rows above are unchanged. Platform
places them (`dt/publish/grid_platform.template.html`).

| Key | EN |
|---|---|
| Legend, rescale note (`legRescale`) | The cell colours rescale each time the cell size changes with zoom: the scale runs from zero to the largest cell at the size shown, so one cell colour can stand for a different capacity at another size. The substation dots keep one scale at every zoom. |
| Tile line (`tiles`) | Your browser fetches the map tiles from CARTO, a third party. |

- `legRescale` sits directly under the cell legend, beside the zoom label it explains.
- The `tiles` row moves the line the template already carries into this file, unchanged in English. The Japanese
  becomes polite form, matching the page's other sentences (it was plain form).

JA UI copy (the same items, composed in Japanese with the glossary's terms):

```text
| Legend, rescale note (`legRescale`) | メッシュの色の目盛は、ズームに応じてメッシュの大きさが変わるたびに変わります。目盛は0から表示中の大きさでの最大のメッシュまでなので、同じ色でもメッシュの大きさが違えば別の容量を表します。配変の点の目盛はどのズームでも同じです。 |
| Tile line (`tiles`) | 地図タイルは、閲覧者のブラウザが第三者(CARTO)から取得します。 |
```

## grid-0.5.0: the map controls and the failure line, in both languages

Product manager, 2026-10-20 (JA walk R4, R5). The map's zoom, compass and credit buttons carry MapLibre's built-in
English labels and tooltips on a Japanese page. On failure the status line reads a typed "error", and the Japanese
failure line is in plain form. Platform passes the control labels through MapLibre's `locale` option, and sets them
again on a language switch. The status line and the failure line come from these rows. The exception text stays after
the failure line, for the team.

| Key | EN |
|---|---|
| Map control, zoom in | Zoom in |
| Map control, zoom out | Zoom out |
| Map control, reset bearing | Turn the map back to north |
| Map control, credits | Show or hide the credits |
| Map control, map label | Map |
| Status line, failed | Could not start |
| Failure line (`error`) | The page could not start: |

JA UI copy:

```text
| Map control, zoom in | 拡大 |
| Map control, zoom out | 縮小 |
| Map control, reset bearing | 北を上に戻す |
| Map control, credits | 出典の表示・非表示 |
| Map control, map label | 地図 |
| Status line, failed | 起動できませんでした |
| Failure line (`error`) | ページを起動できませんでした: |
```

## grid-0.5.1: the figure note, from copy (audit N5)

Product manager, 2026-10-21 ([#209](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/209)). The page's figure note was typed in the template, named the file that holds the
published figures, and its Japanese was in plain form, unlike the rest of the page. A reader needs to know which number
is a published figure, not where it is kept. The note now uses the glossary's term, published figure, and names
no file. Platform reads these rows in place of the template strings ([#210](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/210)).

| Key | EN |
|---|---|
| Figure note | The headline is a published figure. Every other number on this page is computed by the build from its source tables and is not a published figure. |

JA UI copy:

```text
| Figure note | 見出しの数値は公表値です。このページのそれ以外の数値は、元の表から作成処理が計算した値で、公表値ではありません。 |
```
