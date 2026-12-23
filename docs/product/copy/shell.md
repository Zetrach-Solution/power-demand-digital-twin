# Copy: the product shell (grid-0.4.0)

Product manager, 2026-10-19, for Platform. This is the text of the one product shell on port 8765, in English and
Japanese:
- the navigation;
- the landing line;
- the substation panel's own headings and actions;
- the About page's sections.

The plan is the Lead-accepted placement in `PGDT_state/pm/product_gap_audit_2026-10-19.md` (part C). Every term is in
`docs/GLOSSARY.md`; the terms new to this file land there in the same pull request. Platform places the text as given,
and any change to the wording comes back here first.

**The basemap and place names**, as 18443 serves them (web at 895289bc; the vector basemap since 2026-11-13):
- The basemap is a tile file on the site's own server: OpenStreetMap data in Protomaps' tile schema. Its credit is
  drawn by the web, not by a row here: "Protomaps © OpenStreetMap contributors", the OpenStreetMap part linked to its
  copyright page, as the data's licence asks, in the order Protomaps' notice gives (Validator, [Zetrach-Solution/power-grid-dt-history#1399](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1399)).
- GSI's optimal vector tiles give the place names drawn above the estimated service areas (spec [Zetrach-Solution/power-grid-dt-history#1307](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1307)), read by the
  browser directly from GSI. Only the names are drawn, in the site's own typeface. "Map, attribution, place names"
  is the credit GSI's repository asks for, shown beside the basemap's credit only while the names are drawn. GSI
  calls the tiles a trial publication, so the layer is optional: "Map, tile source note" and the About text say that
  the map is drawn without the names if they do not load. The names are Japanese in both interface languages, so
  "Map, place names note" is shown in the English interface only, and it has no JA row.
- GSI's names are the credit only, never the name of our map.
- "Map, attribution" (GSI Tiles and the borders) and "Map, attribution, shoreline" (VMAP0) are the credits of the
  GSI pale-map fallback, which a build without the basemap file draws (the Validator's terms note,
  `PGDT_state/validator/basemap_terms_2026-10-19.md`). The served build does not show them.
- "Map, attribution, borders" credits the borders on the map, beside the basemap's credit, in every build (Lead,
  2026-11-14): the prefecture borders are MLIT N03 (CC BY 4.0) drawn on the map, and the map credits its basemap and
  place names there too, so About alone is not enough. Its words are the borders half of "Map, attribution", which
  the Validator cleared; About's text names the same source.

**What the shell reuses rather than repeats.** The page title, the internal-preview banner, search, the time bar, the
series panel, the validation line and the source line keep their rows in `hourly-lead-view.md`. The substation
panel's body (name, series note, area line, charts) keeps its rows in `station-card.md` and `area-lines.md`. The
register keeps `register.md`, and its sources table keeps `register-sources.md`. The table moves to About; its rows
do not change.

**Rules the text follows.**
- The language switch shows each language's own name, so the English table's cell for it holds the Japanese
  language's own name. That cell is a locale name, not copy to translate.
- No figure, and no claim beyond what the validation account already says. The shell names where things are; it
  does not describe the estimate's quality.
- "Public data only" does not appear. The validation line already says what the estimate is built from, and card
  item 22 is open.
- The data console is the data team's site, shipped with the data-platform releases. The grid pages link it from
  About only; it is not part of the grid product.

## Wiring

| Wired in grid-0.4.0 | Not wired |
|---|---|
| All rows below; the header shows the lead view's `Title` row as the product's name until one is named | None |

## English

<!-- cjk-ok-begin: ja-ui (two English rows name the Japanese language as the language menu shows it) -->

| Key | EN |
|---|---|
| Shell, navigation, map | Map |
| Shell, navigation, register | Register |
| Shell, navigation, validation account | Validation account |
| Shell, navigation, about | About |
| Shell, navigation, PV grid | PV capacity (500 m) |
| Shell, navigation, label | Sections |
| Shell, language switch | 日本語 |
| Shell, landing line | Estimated hourly net flow, total demand and PV for distribution substations across Japan's ten utility areas, FY{fy}. Find a substation on the map or by search, and open it to see its year. |
| Shell, landing line, dismiss | Got it |
| Shell, loading | Loading… |
| Shell, load failed | This part of the page could not load. Reload the page to try again. |
| Panel, close | Close |
| Panel, empty state | No substation has this code. Search for a substation by name, code or municipality. |
| Panel, heading, details | Substation details |
| Panel, details, code | Code |
| Panel, details, municipality | Municipality |
| Panel, heading, year | FY{fy}, hour by hour |
| Panel, heading, typical days | Typical days by month |
| Panel, heading, sources and method | Sources and method |
| Panel, sources and method, line | Where this substation's values come from, and how the estimate is made, are on the About page. The validation account says what has been checked and what has not. |
| Panel, action, show on map | Show on the map |
| Panel, action, open in register | Open in the register |
| Panel, action, copy link | Copy link to this substation |
| Panel, action, link copied | Link copied |
| Register, row action | Open this substation |
| Register, filter, prefecture | Prefecture |
| Register, filter, all prefectures | All prefectures |
| About, heading | About this site |
| About, what this is, heading | What this is |
| About, what this is, text | An internal preview of the project's hourly estimate for distribution substations, for the project team only. It is not for publication, and consortium members cannot use it or its data yet. |
| About, what this is, text, member | This project's hourly estimate of net flow, total demand and PV for each distribution substation, for consortium members who have signed in. Every value is an estimate, and each page says what it rests on. |
| About, sources, heading | Sources |
| About, sources, intro | Every recorded source, with its publisher, its terms and the date it was read, is listed under "Sources and terms". |
| About, method, heading | How the estimate is made |
| About, method, intro | How the estimates are made is under "Method" in Docs, and how they compare with measurements, area by area, is under "Validation" in Monitoring. |
| About, glossary, heading | Terms used |
| About, glossary, intro | The Japanese and English terms these pages use, one term for each concept. |
| About, data console, heading | Data console (for the data team) |
| About, data console, text | Lineage, data freshness and run history are on the data team's console, a separate site. It shows how the data behind these pages is built and how current it is. |
| About, data console, link | Open the data console |
| Map, attribution | [GSI Tiles](https://maps.gsi.go.jp/development/ichiran.html) · Borders: MLIT N03, simplified; utility areas derived by this project |
| Map, attribution, shoreline | Shoreline data is derived from: United States. National Imagery and Mapping Agency. "Vector Map Level 0 (VMAP0)." Bethesda, MD: Denver, CO: The Agency; USGS Information Services, 1997. |
| Map, attribution, place names | GSI optimal vector tiles |
| Map, attribution, borders | Borders: MLIT N03, simplified; utility areas derived by this project |
| Map, place names note | Place names on the map are in Japanese. |
| Map, tile source note | The basemap comes from this site's own server. Your browser loads the map's place names directly from the tile server of the Geospatial Information Authority of Japan (GSI). The place names are optional: if they do not load, the map is drawn without them. |
| About, basemap and borders, heading | Basemap and borders |
| Validation account, English-only note | The account below is in English only. The line above is its summary. |
| About, basemap and borders, text | The basemap is drawn from a tile file kept on this site's own server: OpenStreetMap data, built in Protomaps' tile schema. The map credits it as "Protomaps © OpenStreetMap contributors", linked to OpenStreetMap's copyright page. The place names above the estimated service areas come from GSI's optimal vector tiles, a trial publication of the Geospatial Information Authority of Japan (GSI), which your browser reads directly from GSI; they are credited on the map. Only the names are drawn, in the same typeface as the rest of this site, and if they do not load the map is drawn without them. Prefecture borders are MLIT's administrative boundaries (N03, CC BY 4.0), simplified by this project. Utility-area borders are not official boundaries. Each is the outer edge of the merged estimated service areas of that utility's substations, which this project draws around the register's substations that have a location, clipped to a generalised coastline and simplified for the page. The borders are approximate, and the edge between two neighbouring utilities is this project's, not the utilities'. |
| Headline | Hourly estimates for {kn:stations.headline} distribution substations, FY2024. The validation account says how many have been compared with measurements. |
| Map hint | Click an estimated service area to open its substation's details. |
| Map hint, dismiss | Close the hint |
| Panel, before a choice | Choose a substation to see its FY{fy} hourly net flow, total demand and PV, its typical days by month, and its sources. Click its estimated service area on the map, or search by name, code or municipality. |
| Panel, details could not load | This substation's details could not be read. Reload the page to try again. |
| About, how to use, heading | How to use |
| About, how to use, language | Choose 日本語 or English from the language menu. The pages remember the choice. |
| About, how to use, open | Open a substation by clicking its estimated service area on the map, or by searching for its name, code or municipality. |
| About, how to use, time | On the net-flow map, move the slider or press Play to step through the year hour by hour. Drag across the year chart to zoom the charts; the map does not change. |
| About, how to use, register | The register, under Data, lists every substation with an estimate and finds one by name, code or municipality. |
| Sources, terms, more | More |
| Sources, terms, less | Less |
| Shell, fiscal year, label | Fiscal year |
| Shell, fiscal year, year | FY{fy} |

<!-- cjk-ok-end -->

## Japanese

JA UI copy (composed with the glossary's terms, not translated):

```text
| Shell, navigation, map | 地図 |
| Shell, navigation, register | 台帳 |
| Shell, navigation, validation account | 検証の説明 |
| Shell, navigation, about | このサイトについて |
| Shell, navigation, PV grid | 太陽光の認定容量(500mメッシュ) |
| Shell, navigation, label | メニュー |
| Shell, language switch | English |
| Shell, landing line | 全国10エリアの配電用変電所(配変)について、{fy}年度の時間別のネット潮流・総需要・太陽光発電を推計しています。地図または検索で配変を探し、開くと1年間の推移を確認できます。 |
| Shell, landing line, dismiss | 閉じる |
| Shell, loading | 読み込み中… |
| Shell, load failed | この部分を読み込めませんでした。ページを再読み込みしてください。 |
| Panel, close | 閉じる |
| Panel, empty state | このコードの配変はありません。配変名・コード・市区町村名で検索してください。 |
| Panel, heading, details | 配変の基本情報 |
| Panel, details, code | コード |
| Panel, details, municipality | 市区町村 |
| Panel, heading, year | {fy}年度の時間別推移 |
| Panel, heading, typical days | 月別の代表的な日 |
| Panel, heading, sources and method | 出典と推計方法 |
| Panel, sources and method, line | この配変の値の出典と推計の方法は「このサイトについて」に記載しています。何が確認済みで何が未確認かは「検証の説明」に記載しています。 |
| Panel, action, show on map | 地図で表示 |
| Panel, action, open in register | 台帳で見る |
| Panel, action, copy link | この配変へのリンクをコピー |
| Panel, action, link copied | リンクをコピーしました |
| Register, row action | この配変を開く |
| Register, filter, prefecture | 都道府県 |
| Register, filter, all prefectures | すべての都道府県 |
| About, heading | このサイトについて |
| About, what this is, heading | このサイトの位置づけ |
| About, what this is, text | 配変ごとの時間別推計を、プロジェクトチーム内で確認するための内部プレビューです。公開用ではなく、コンソーシアムの会員はまだこのサイトとそのデータを利用できません。 |
| About, what this is, text, member | 本プロジェクトが推計した、配変ごとの時間別のネット潮流・総需要・太陽光発電です。ログインしたコンソーシアムの会員が利用できます。値はすべて推計値で、何に基づくかは各ページに示しています。 |
| About, sources, heading | 出典 |
| About, sources, intro | 記録のあるすべての出典を、公表元・利用条件・確認日とともに「出典と利用条件」に一覧しています。 |
| About, method, heading | 推計の方法 |
| About, method, intro | 推計の作り方は「資料」の「推計方法」に、エリアごとの実測との照合は「モニタリング」の「検証」に記載しています。 |
| About, glossary, heading | 用語 |
| About, glossary, intro | これらのページで使っている日本語と英語の用語です。1つの概念に1つの用語を使っています。 |
| About, data console, heading | データ管理画面(データ担当向け) |
| About, data console, text | これらのページのデータがどのように作られ、どれだけ新しいか、処理がいつ実行されたかは、データ担当向けの別サイト「データ管理画面」で確認できます。 |
| About, data console, link | データ管理画面を開く |
| Map, attribution | [地理院タイル](https://maps.gsi.go.jp/development/ichiran.html)・境界:国土数値情報 行政区域(N03)を簡略化、エリアの境界は本プロジェクトが作成 |
| Map, attribution, shoreline | Shoreline data is derived from: United States. National Imagery and Mapping Agency. "Vector Map Level 0 (VMAP0)." Bethesda, MD: Denver, CO: The Agency; USGS Information Services, 1997. |
| Map, attribution, place names | 国土地理院最適化ベクトルタイル |
| Map, attribution, borders | 境界:国土数値情報 行政区域(N03)を簡略化、エリアの境界は本プロジェクトが作成 |
| Map, tile source note | 背景地図はこのサイトのサーバから読み込みます。地図上の地名は、閲覧者のブラウザが国土地理院のタイルサーバから直接読み込みます。地名は補助的な表示で、読み込めない場合は地名なしで地図を描きます。 |
| About, basemap and borders, heading | 背景地図と境界 |
| Validation account, English-only note | 以下の説明は英語のみです。上の1行がその要約です。 |
| About, basemap and borders, text | 背景地図は、このサイトのサーバに置いたタイルのファイルから描いています。データはOpenStreetMapのもので、Protomapsのタイルの形式で作られています。地図上には「Protomaps © OpenStreetMap contributors」と出典を記載し、OpenStreetMapの著作権のページにリンクしています。推定供給区域の上に示す地名は、国土地理院が試験公開している最適化ベクトルタイルによるもので、閲覧者のブラウザが国土地理院から直接読み込み、地図上に出典を記載しています。描くのは地名だけで、字体はこのサイトのほかの文字と同じです。地名を読み込めない場合は、地名なしで地図を描きます。都道府県の境界は国土交通省の国土数値情報 行政区域(N03、CC BY 4.0)を本プロジェクトが簡略化したものです。エリアの境界は公式の境界ではありません。各電力会社の配変の推定供給区域(位置の分かる台帳の配変をもとに本プロジェクトが作成)をつなぎ合わせた外縁を、一般化した海岸線で切り取り、表示用に簡略化したものです。境界はおおよそのもので、隣り合う電力会社の間の境界は本プロジェクトによるもので、電力会社が示したものではありません。 |
| Headline | 全国10エリアの配電用変電所(配変){kn:stations.headline}か所の、2024年度の時間別推計です。実測と照合した配変の数とエリアは「検証の説明」に記載しています。 |
| Map hint | 推定供給区域をクリックすると、その配変の詳細が開きます。 |
| Map hint, dismiss | ヒントを閉じる |
| Panel, before a choice | 配変を選ぶと、{fy}年度の時間別のネット潮流・総需要・太陽光発電、月別の代表的な日、出典が表示されます。地図上の推定供給区域をクリックするか、配変名・コード・市区町村名で検索してください。 |
| Panel, details could not load | この配変の詳細を読み込めませんでした。ページを再読み込みしてください。 |
| About, how to use, heading | 使い方 |
| About, how to use, language | 言語メニューで日本語またはEnglishを選びます。選んだ言語は次回以降も使われます。 |
| About, how to use, open | 地図上の推定供給区域をクリックするか、配変名・コード・市区町村名で検索すると、その配変の詳細が開きます。 |
| About, how to use, time | ネット潮流の地図では、スライダーを動かすか「再生」を押すと、1年間を1時間ずつ順に表示します。年間のグラフ上をドラッグするとグラフが拡大します。地図は変わりません。 |
| About, how to use, register | 「データ」の台帳には、推計のあるすべての配変が載っており、配変名・コード・市区町村名で探せます。 |
| Sources, terms, more | 続きを表示 |
| Sources, terms, less | 閉じる |
| Shell, fiscal year, label | 年度 |
| Shell, fiscal year, year | {fy}年度 |
```

## Glossary rows added with this file

- validation account
- data console
- methods note (the About section and the note it links)
- basemap
- Geospatial Information Authority of Japan (GSI)
- utility-area border

Each row's Japanese source term is in `docs/GLOSSARY.md`.

"Code" follows the register's own column (`register.md`, "Column: code"). "Municipality", "typical day", "data
freshness", "lineage", "run history", "internal preview" and "substation card" already have rows. The Japanese data
console line describes what the console shows in plain words, because "lineage" and "run history" have no Japanese
source term in the glossary.

## About glossary terms

The public subset of `docs/GLOSSARY.md` that About shows, by English term. Platform's build looks each one up by the
glossary's English column and shows its Japanese term and note. A term joins this list only once its note carries no
internal reference (no code identifier, file path, decision number or pointer to another row).

- utility area
- net flow
- total demand
- relative to the annual mean
- internal preview
- basemap
- utility-area border

## grid-0.5.0: the first impression

Product manager, 2026-10-20, for Platform. The project lead asked for Japanese by default, no English left on a
Japanese page, and a first screen that says what the reader is looking at and where to start. The Lead set the scope
of grid-0.5.0 the same day (`PGDT_state/pm/benchmark_gridwatch_2026-10-20.md`, `PGDT_state/pm/ja_walk_2026-10-20.md`).
The rows below are the copy. Platform builds the behaviour. The rows above are unchanged unless this section says so.

**Rules the text follows.**
- **One language rule on every page** (the map, the register, the substation card and the PV capacity page): Japanese
  unless the reader has chosen English. The choice is kept in the browser under one key that all four pages read, and
  `lang=` in the address overrides it for that visit. The browser's own language is not consulted.
- **The language menu lists Japanese first, then English**, each by its own name, as the rule above for the switch
  already says. For the same reason the "How to use" row names the two options as the menu shows them.
- **The headline names an estimate, never a live value.** It carries no clock, no "now", no "latest" and no change
  against another day. It says the values are estimates and points to the validation account, without saying they are
  never measured: for a substation with a measured flow, the estimate carries that flow. Its one figure is `{kn:stations.headline}`, filled from `docs/key_numbers.json` and never
  typed. The year is the estimate's fiscal year, as in the panel's headings.
- **The on-map hint** shows on the map's first view until the reader opens a substation or dismisses it. The browser
  remembers either, so the hint does not come back. "Area" in the hint is the estimated service area the reader
  clicks, so the text names it in full: a "utility area" is something else.
- **The empty panel** says what it will show and how to choose, before anything is chosen. When a substation's details
  cannot be read, the failure line replaces the body, so the panel is never blank.
- **"Start here" is the landing line** (`Shell, landing line`, above), which already says how to find a substation. It
  does not change. The hint and the "How to use" block follow it, and none of them repeats another word for word.
- **About's glossary on a Japanese page** leads with the Japanese term, then the English term in brackets, then the
  Japanese note below. The notes are composed here, keyed by the English term in `## About glossary terms`.
  `docs/GLOSSARY.md` keeps one note column, in English. A term listed for About without a Japanese note here stops the
  build, as a missing glossary row does.
- **No new glossary term.** Every term used is already in `docs/GLOSSARY.md`: distribution substation, estimated
  service area, utility area, net flow, total demand, register, internal preview, basemap, utility-area border,
  relative to the annual mean.

The rows are in the English table and the first Japanese block above, after the grid-0.4.0 rows, so the build
reads them as it reads the rest. `About, glossary, intro` is changed in place, so that the Japanese term is named
first in both languages. "How to use" sits at the top of About, above "What this is".

Wiring: not wired until grid-0.5.0. The Japanese glossary notes below are read by a section of their own, which
Platform adds.

### About glossary notes, Japanese

Keyed by the English term, in the order of `## About glossary terms`. Each note says what the English note in
`docs/GLOSSARY.md` says, composed in Japanese.

JA UI copy:

```text
| utility area | 一般送配電事業者1社の送配電網が受け持つ、全国10の区域の1つです。都道府県とは異なります。 |
| net flow | 計量器で見える値です。需要から、需要家側(計量器の内側)の太陽光発電を差し引いたものです。 |
| total demand | ネット潮流に太陽光発電を加えたものです。太陽光発電がなかった場合の消費量に当たります。 |
| relative to the annual mean | ある値を同じ場所の年間平均で割った百分率です。エリアの間の比較に使います。 |
| internal preview | プロジェクトチーム内だけで使うページで、公表用ではありません。該当するページにはすべて、その旨の帯を表示しています。 |
| basemap | 本プロジェクトのレイヤーの下に描く地図です。国土地理院の淡色地図を使い、出典を地図上に示しています。 |
| utility-area border | ページ上では、1社の推定供給区域をまとめた外縁を、簡略化した海岸線で切り取り、単純化したものです。本プロジェクトが作成したもので、公式の境界ではありません。おおよその線であり、隣り合う2社の間の線は本プロジェクトによるものです。2社が接する所では、隣り合う配変の中間を通ります。 |
```

## grid-0.5.1: one line each at 1024 px, in English

Product manager, 2026-10-21 ([#211](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/211), option A). With the map's top at 360 px or less as the target, two English rows
wrapped to two lines at 1024 x 768 where the Japanese fits on one: the headline here and the estimated-service-area
note in `hourly-lead-view.md`. Both are shortened in place. Each was tried in the served page at 1024 px and fits on
one line. The headline keeps the coverage, the year, that these are estimates, and the pointer to the validation
account. It drops "in Japan's ten utility areas" (the map shows them) and "and where" to fit one line; the account still names the areas,
in prose: the measured comparisons are mostly in Tokyo, and the area-total tier is Tohoku and Hokkaido. The Japanese rows do not change.

## Decision 0038: the member About text

Product manager, 2026-10-27. Decision 0038 lets signed-in members see all content. "About, what this is, text,
member" is the About text on a member build; internal builds keep "About, what this is, text", because the internal
preview and its banner still exist for them. The member row names no release, no run id and no count. "Sign in" is
the glossary's term, in both languages.

## grid-0.5.1: long terms cells

Benchmark C7 ([#217](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/217)). The terms column of
the sources table is long running text. Each terms cell shows at most three lines; a cell whose text runs longer has a
control under it that opens the full text ("Sources, terms, more") and closes it again ("Sources, terms, less"). A
cell that fits in three lines has no control. With either row missing, every cell shows its full text. The two rows are
in the English table and the first Japanese block above, after the earlier rows. No new glossary term.

## The fiscal-year selector

Epic #1397, issue #1946. The top bar offers the fiscal years with a published build (GET /v1/fiscal-years), the latest
by default. "Shell, fiscal year, label" names the control for a screen reader; "Shell, fiscal year, year" names each
year, and is the text shown in its place when one year is published. `{fy}` is the year as the address's `fy` holds it,
and each row wraps it as the glossary's *fiscal year* says, so the year is never shown as a number alone. New
glossary term: *fiscal-year selector*.

**Rows that name the served year.** A row that states the year of the build on screen reads `{fy}`, filled by the page
with the selected year: the titles, the time bar, the statistics over the hours on screen, headroom over the year and
`Period, FY2024` (a key is a name, so it keeps its year). A row that carries a `{kn:…}` figure or a validation result
keeps the year that figure was computed for, as do the rows that name a source vintage or a load plan. The key numbers
are the published `docs/key_numbers.json` year's whatever year is selected (the page sends no `fy` for them), so a
`{kn:…}` figure and the year its row names never change with the selector. A row the API
writes into a file ("Series export, title", "Export file, list, units", `headroom.md`'s "memberReason.negativeDemand")
keeps its year too: the export routes take no `fy` and fill no `{fy}`. The screen's year statistics, the substation
export and the series download read routes that take no `fy`, so the page offers them only while the API's default
year is selected; that is the only year their `{fy}` rows are shown for.
