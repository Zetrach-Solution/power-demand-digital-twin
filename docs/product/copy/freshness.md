# Copy: the data freshness page, "published by the utility" column

Product manager, 2026-10-17, for Platform to wire into `orchestration/freshness.py`
(`_published` and the "As of" cell of `_sources`). It replaces the right column's wording only.
The left column, the sources table's licence cell and the page's other lines are unchanged.
Every term is in `docs/GLOSSARY.md`. Platform places the text as given, and any change to the
wording comes back here first.

**Why it changes** (Platform's gap list for data-platform-0.1.0, 2026-10-17): the served column
reads "published page looked at 2026-09-29", where the link word runs into the status, and "not
published page as of 2026-09-29; latest listed FY2024", which is not a sentence. A presenter
reads it aloud on 10-23.

**Rules the text follows.**
- `{date}` is `checked` and `{fy}` is `published_through`, both from the dbt catalogue
  (`dbt/models/sources.yml`, the flow source's `config.meta.published_through`). They are
  recorded facts, not figures; nothing is typed.
- The status word stands on its own line, with no link in it. The link is a separate phrase on
  the second line: "the utility's page".
- "Published" here means a fiscal year's flow data is listed on the utility's own page. It is
  never "published figure", which is the project's own (glossary).
- "Checked" is the date a person read the page by hand. It is never "retrieved", which is when
  the project downloaded a file.
- The two columns may disagree, for example a year not published but one hour of it loaded.
  The page shows both and reconciles neither.

| Key | EN |
|---|---|
| Column heading | Published by the utility (checked by hand) |
| Published, status | Published |
| Published, detail | Listed on [the utility's page], checked {date} |
| Not published, status | Not published yet |
| Not published, detail | [The utility's page] lists up to FY{fy}, checked {date} |
| No record | No record of the utility's page |
| Sources table, "As of" heading | Checked |
| Sources table, "As of" cell | {date}; lists up to FY{fy} |
| Footnote, right column | Source of the right column: each utility's own page, checked by hand on the date shown. A utility may revise its pages without notice. |

Square brackets mark the link text; the link goes to `page`. Where `page` is not a URL, the same
words are shown without a link.

JA UI copy (the same items, composed in Japanese with the glossary's terms; kept for a later language switch: the page renders English today, Lead 10-19):

```text
| Column heading | 電力会社の公開状況(手作業で確認) |
| Published, status | 公開済み |
| Published, detail | [電力会社のページ]に掲載({date}に確認) |
| Not published, status | 未公開 |
| Not published, detail | [電力会社のページ]の掲載は{fy}年度まで({date}に確認) |
| No record | 電力会社のページの記録がありません |
| Sources table, "As of" heading | 確認日 |
| Sources table, "As of" cell | {date}、{fy}年度まで掲載 |
| Footnote, right column | 右の列の出典:各電力会社のページを、表示の日付に手作業で確認したものです。電力会社はページを予告なく改訂することがあります。 |
```

## data-platform-0.1.3: consent and the utilities' names

Product manager, 2026-10-19, after the client panel's pre-check. These are new rows. The rows above are unchanged.

- **Consent.** The project has not asked any utility for consent to reuse its flow data. That is a recorded fact and
  needs no ruling. The page states it per source. Since 2026-10-27 the note also says that showing values derived from
  it to members was decided by the project lead (decision 0038; data-platform-0.2.1, after the client panel's 0.2.0
  verdict). The note is true for all ten utilities: decision 0038 lets members see flow-derived values for every area,
  and its point 3 records the decision not to seek consent for TEPCO and Kansai, whose terms require it. The note does
  not say "without asking" for all ten; if the record is widened to all ten, the note may say so. The decision is
  stated as the project lead's, and the page never says the terms allow it. The consent cell stays "Not requested", which is still the fact.
- **Names.** The utility column shows the area name, as the glossary asks ("Chubu", never "CHUBU"), with the publisher's
  Japanese name beside it. The Japanese names are the glossary's source-term column for the ten transmission and
  distribution companies.

| Key | EN |
|---|---|
| Sources table, consent heading | Consent |
| Sources table, consent cell | Not requested |
| Sources table, consent note | The project has not asked any utility for consent to reuse its flow data. Showing values derived from it to members was decided by the project lead. |
| Utility cell | {area name} ({publisher}) |

On English pages `{area name}` is one of TEPCO, Chubu, Kansai, Kyushu, Tohoku, Hokkaido, Hokuriku, Chugoku, Shikoku
and Okinawa. On Japanese pages it is the area's Japanese name, listed in the JA UI copy below, never the English list.
`{publisher}` is that utility's company name in Japanese, from the glossary's source-term column: the Chubu row
shows Chubu Electric Power Grid's Japanese name. On Japanese pages the area name takes the glossary's
"<name> area" form, followed by the company name (JA UI copy below).

JA UI copy (kept for a later language switch, as above):

```text
| Sources table, consent heading | 利用の同意 |
| Sources table, consent cell | 依頼していません |
| Sources table, consent note | 本プロジェクトは、潮流データの再利用について、どの電力会社にも同意を依頼していません。潮流から導いた値を会員に示すことは、プロジェクトの責任者の判断です。 |
| Utility cell | {area name}エリア({publisher}) |
| Area names | 北海道 / 東北 / 東京 / 中部 / 北陸 / 関西 / 中国 / 四国 / 九州 / 沖縄 |
```

## data-platform-0.1.4: the left column in a reader's word

Product manager, 2026-10-19, from the data-platform-0.1.3 walk. The left column's heading says "canonical", a word
for the project's internal tables that a reader does not have. It now says who loaded the data and how the page knows,
in the same shape as the right column's heading. "Measured" goes too: on these pages it means measured flow, and the
left column is a count from the database. The two lines the page shows when the database cannot be read use the same
words. The rows above are unchanged. "Loaded" is in `docs/GLOSSARY.md`. Control Plane wires these into
`orchestration/freshness.py`.

| Key | EN |
|---|---|
| Loaded, column heading (replaces "Loaded into canonical (measured)") | Loaded by the project (counted from its database) |
| Loaded, not read, note (replaces "Loaded into canonical: not measured.") | Loaded by the project: could not be counted. |
| Loaded, not read, cell (replaces "not measured") | could not count |

The note keeps its reason and its second sentence as they are today; only its first words change.

JA UI copy (kept for a later language switch, as above):

```text
| Loaded, column heading (replaces "Loaded into canonical (measured)") | 本プロジェクトの取込(データベースで集計) |
| Loaded, not read, note (replaces "Loaded into canonical: not measured.") | 本プロジェクトの取込:集計できませんでした。 |
| Loaded, not read, cell (replaces "not measured") | 集計できず |
```

## data-platform-0.1.5: when the right column was checked

Product manager, 2026-10-20, after the client panel's data-platform-0.1.4 verdict and the Lead's ruling. Each cell of the
right column gives its date ("checked {date}"), but nothing at the top of the page says when that column as a whole was
last read. Readers see the build time printed above the table and take both columns as current. One page-level line, the
date only, says when the right column was checked. There is no age threshold and no stale-case note (Lead, 10-20). The
rows above are unchanged.

| Key | EN |
|---|---|
| Right column, checked line | Right column checked by hand on {checked}. |
| Right column, checked line, dates differ | Right column checked by hand between {oldest} and {newest}. |

- `{checked}` is the `checked` date of `config.meta.published_through` on the flow source in `dbt/models/sources.yml`,
  the same date the cells show. It is a recorded fact, not a figure, so nothing is typed. When the ten pages are read
  again, the date changes in that record, and the line and the cells follow.
- **If the utilities' dates ever differ**, the second row is used: `{oldest}` and `{newest}` are the earliest and latest
  `checked` dates. The line never shows only the newest (Lead, 10-20). Today the file holds one date for all ten, so the
  first row is served. The code has a test for each form.
- "Checked" keeps its glossary sense: the date a person read a source page by hand, never "retrieved". No new term.
- **Where it sits:** directly under the page's opening sentence ("Generated ... Two separate questions ..."), before the
  table. It is read with the build time it qualifies and stands next to the right column's heading below it.

JA UI copy (kept for a later language switch, as above; nothing reads it today):

```text
| Right column, checked line | 右の列は{checked}に手作業で確認しました。 |
| Right column, checked line, dates differ | 右の列は{oldest}から{newest}の間に手作業で確認しました。 |
```

## data-platform-0.2.0: when FY2025 flow is loaded (item 4)

Product manager, 2026-10-21, for Control Plane (data-platform-0.2.0 scope, item 4). Member archetype B asked whether
FY2025 flow is loaded where the utility has published it. The page answers with when an area can be loaded, and no date. The intake is
not scheduled, so the line states a rule, not a plan with dates. Which areas are loaded is already in the left column,
which counts the database; this line does not repeat it, and never says "loaded" for an area on its own.

| Key | EN |
|---|---|
| FY2025 load order | FY2025 flow is loaded area by area, after each utility publishes it. The left column shows where it is loaded. No date is set. Loading it changes no published figure until a new estimate release. |

- **Where it sits:** below the table, after its footnotes, as the page's last line before the sources table.
- **No order, no automatic load.** There is no FY2025 flow loader that runs by itself: a person runs the loader for chosen
  areas, after the utility has published. So the line says "after each utility publishes it" and names no order (Platform,
  corrected 2026-10-21 on [Zetrach-Solution/power-grid-dt-history#759](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/759)). If a scheduled loader is built, the line changes here first.
- "Published figure" keeps its glossary sense (a figure with a key in the key numbers). No new term.
- The item key stays "FY2025 load order": the page's test in [Zetrach-Solution/power-grid-dt-history#759](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/759) finds the row by that key, and a key is a name, not
  a claim. The heading says what the line is about (Reviewer, on [Zetrach-Solution/power-grid-dt-history#761](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/761)).

JA UI copy (kept for a later language switch, as above; nothing reads it today):

```text
| FY2025 load order | 2025年度の潮流は、各電力会社が公開した後に、エリアごとに取り込みます。取り込んだエリアは左の列に示します。日付は決めていません。取り込んでも、新しい推計のリリースまでは公表値は変わりません。 |
```
