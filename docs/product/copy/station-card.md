# Copy: the substation card's labels

Product manager, 2026-10-17, for Platform. These are the labels that `dt/publish/card_page.py`
(`I18N`) and `dt/publish/station_card.py` carry in code today (grid-0.2.0 consistency audit, S3).
Platform wires them from this file, so that the card has no wording of its own. The area lines
are in `docs/product/copy/area-lines.md`. Every term is in `docs/GLOSSARY.md`. Platform places the
text as given, and any change to the wording comes back here first.

**Rules the text follows.**
- The series words are the register's: own series, shared with another substation, series not
  available. The card and the register say the same thing in the same words.
- One as-of sentence per reloaded area, and it is the one in the area line. The second note that
  `dt/validate/tier_notes.py` builds is not shown on the card (audit S2). No decision number is
  printed on a page.
- `{names}` and `{n}` are filled by the build from the register; they are not figures.

| Key | EN |
|---|---|
| Tab title | Substation card |
| Title | Substation card |
| Subtitle | Estimated hourly net flow for one distribution substation, FY2024. Choose an area, then search by name. |
| Search, placeholder | Search substations by name |
| Series, own | Own series |
| Series, shared | Series shared with another substation ({names}) |
| Series, shared, count only | Series shared with another substation ({n} substations) |
| Series, not available | Series not available |
| Series, not available, larger shown | Series not available. It is shown only for the larger substation of the same name: {names} |
| Several series | {n} series in the estimate for this substation; they are not combined |
| Typical days, caption | Typical days by month |
| Typical weekday | Typical weekday |
| Typical weekend day | Typical weekend day |
| Net flow, axis | Net flow (MW) |
| Total demand, axis | Total demand (MW) |
| Full year, caption | Full year, hourly |
| Full year, loading | Loading the full year... |
| Full year, needs a standard browser | The full-year series loads in a standard browser |
| Full year, not read | The full-year series could not be read |
| Levels note | Outside the Tokyo area, levels rest on two constants fitted in Tokyo: the load factor, scaled by a fixed adjustment for each area, and the closure factor on the level. The inputs to that adjustment cannot be rebuilt or checked today, and no date is set to rebuild them. |
| Validation tier, label | Validation tier |
| Validation tier, compared with measurements | Compared with measurements |
| Validation tier, checked against the area total | Checked against the area total |
| Validation tier, not yet validated | Not yet validated |
| Validation tier, none | No validation tier yet |
| Validation tier, caveat | Two limits apply: some of the Tokyo area's FY2023 measurements were loaded from a file that has since been lost, and the rule that chose which devices' measurements are held back for checking has not been recovered. |

JA UI copy (the same items, composed in Japanese with the glossary's terms):

```text
| Tab title | 配変カード |
| Title | 配変カード |
| Subtitle | 配電用変電所(配変)ごとの時間別の推計ネット潮流(2024年度)です。エリアを選び、名称で検索してください。 |
| Search, placeholder | 配変を名称で検索 |
| Series, own | 独自の系列 |
| Series, shared | 他の配変と系列を共有({names}) |
| Series, shared, count only | 他の配変と系列を共有({n}配変) |
| Series, not available | 系列なし |
| Series, not available, larger shown | 系列なし。同じ名称の配変のうち、容量の大きい配変にのみ表示しています:{names} |
| Several series | この配変には推計の系列が{n}本あり、合算していません |
| Typical days, caption | 月ごとの代表日 |
| Typical weekday | 平日の代表日 |
| Typical weekend day | 土日の代表日 |
| Net flow, axis | ネット潮流(MW) |
| Total demand, axis | 総需要(MW) |
| Full year, caption | 通年・時間別 |
| Full year, loading | 通年データを読み込み中... |
| Full year, needs a standard browser | 通年の系列は標準的なブラウザで読み込まれます |
| Full year, not read | 通年の系列を読み込めませんでした |
| Levels note | 東京エリア以外の水準は、東京で求めた2つの定数に基づいています。各エリアの固定の補正を掛けた負荷率と、水準整合係数です。この補正の入力は、現在は作り直すことも確かめることもできず、作り直す時期も決まっていません。 |
| Validation tier, label | 検証区分 |
| Validation tier, compared with measurements | 実測と照合 |
| Validation tier, checked against the area total | エリア合計とのみ照合 |
| Validation tier, not yet validated | 未検証 |
| Validation tier, none | 検証区分はまだありません |
| Validation tier, caveat | 2つの制約があります。東京エリアの2023年度の実測の一部は、取り込み元のファイルが失われています。また、検証のためにどの機器の実測を取り置くかを選んだ規則は復元できていません。 |
```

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

## grid-0.5.1: the validation tier on the panel

Product manager, 2026-10-21 ([#214](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/214)). The Lead's ruling on [#13](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/13) (2026-10-20): show each substation's validation tier on
internal-preview pages only, on the register basis, with the Validator's two caveats (2026-10-16). The rows above give
the label, the three tiers, the register's "no tier yet" value and the caveat line, in the glossary's terms (the validation tier row and the three
rows it names).
- The tier is the register basis's. A register station with no tier says "No validation tier yet"; it is not counted as
  not yet validated.
- The caveat line shows wherever the tier shows. It names both limits and no number.
- Every build, members' included (decision 0038, 2026-10-27, which decides D54 as "show"). It was internal-preview pages only until
  then, and the caveat line no longer says so.
- The register keeps its rule: no tier column and no tier filter. The tier is read one substation at a time, on its
  panel or card.
  Superseded on 2026-10-22 for internal pages: the Lead lifted [#13](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/13), and the register carries a tier column and filter on
  internal-preview builds (grid-0.5.2, `register.md`).
- Claims route: Validator (the line, the caveats, and that the served tiers equal the register basis), then Reviewer,
  then the Lead.
