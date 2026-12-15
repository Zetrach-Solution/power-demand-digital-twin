# Validation account

**A claims text, served word for word on the grid pages.** First merged in [Zetrach-Solution/power-grid-dt-history#274](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/274) (2026-10-16,
e3f7408); no approval of that head is recorded on the pull request. Revised on 2026-10-17 in [Zetrach-Solution/power-grid-dt-history#334](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/334)
(merged as 6725900) and approved under the internal claims route: the Validator's fact check,
the Reviewer's verdict, then the Lead's approval at ed967f7 (D55, the project lead's delegation
of 2026-10-16). Since that revision the area total is annual: over FY2024, the estimate's mean
net flow summed over the area's substations, against the area's mean published sales to high-
and low-voltage customers over the same year. The page line names the closure factor. Revised again on 2026-10-19 in [Zetrach-Solution/power-grid-dt-history#383](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/383) under the internal claims route: the area total is summed over every substation the estimate covers in the area, which includes some not listed in the register. Revised again on 2026-10-19 for grid-0.3.3 under the internal claims route: the page line and "What goes into the estimate" say where the substation locations come from. Revised again on 2026-10-19 for grid-0.4.0's validation page under the internal claims route: the part a page shows, from "In three sentences" to "As of when", is in plain words, and its internal references moved to "Internal references" after the end marker. Revised again on 2026-10-20 for grid-0.5.0 under the internal claims route: the part a page shows is also composed in Japanese, under "The account in Japanese", and a Japanese page shows it in place of the English. Revised again on 2026-10-21 for grid-0.5.1 under the internal claims route, from the client panel's grid-0.5.0 verdict: the Japanese account names the three checks with the glossary's term for validation tier, and calls the PV page by its menu name. Written by the product manager and checked by the validator. It is the one account
of validation that any page, deck or document of this project carries, word for word or by
reference. A page that needs to say something about validation says this, or links here, and
says nothing else.

Every figure below is read from `docs/key_numbers.json` (generated {kn_generated}, key `_provenance.generated`); each figure's key is
listed under "Internal references" at the end.

## In three sentences

1. **One area is calibrated.** The estimate's derived constants and its seasonal and
   time-of-day corrections are fitted against measured data in one utility area, Tokyo (TEPCO).
   The load factor fitted there is carried to every area, scaled by a fixed adjustment for each
   area's industry and household mix, and so is the closure factor on the level.
2. **Outside Tokyo, the estimate uses public data only:** published flow where it exists, no
   measurement held back for checking, and no area demand statistic, with one documented
   exception: published PV curtailment figures. An automatic check, run on every change to the code,
   keeps the measurements and statistics held back for checking out of the estimate. Where the substation locations come from is set out below, under "What goes into the
   estimate".
3. **The results are checked afterwards, at three strengths.** Some substations are compared
   with measurements, some are checked only against their area's total demand, and most are not
   yet validated.

## What goes into the estimate

- **Published flow.** Where a utility publishes the hourly flow of a transformer or line, the
  estimate uses it, in every area. The devices held back for checking are kept out: they are
  the answer key.
- **Substation locations.** Each substation's location places it on the 1 km mesh, which feeds the
  estimate. For most Tokyo substations the location comes from internal source files whose
  provenance is still being established. For many substations in other areas it comes from a third
  party's web map whose terms we could not find. The rest are recorded as coming from the utilities'
  own rosters and maps, and from OpenStreetMap.
- **One area statistic, by exception.** The curtailment column of each utility's area
  supply-and-demand record is subtracted from PV. Nothing else from those
  records enters the estimate.
- **No other statistic held back for checking** (area demand, sales, municipal statistics)
  enters it, in any area.

## What is calibrated, and where

- **Where:** Tokyo (TEPCO) only. It is the calibration area.
- **What:** the derived constants (the load factor among them) and the seasonal and time-of-day
  corrections.
- **What carries to other areas:** the load factor does, scaled by a fixed adjustment for each
  area's industry and household mix (its share of manufacturing and its households per unit of
  capacity). The program that produced the adjustment's inputs has not survived, so they cannot be rebuilt
  or checked today. A second derived constant carries with it: the closure factor on
  the level. So the level of every area rests on two constants derived in Tokyo.
  The closure factor may count some substations twice; the size of the effect has not been
  measured yet.
- **What does not carry:** the seasonal and time-of-day corrections are applied in Tokyo only.
  Whether a correction transfers was tested against other areas' measurements; none was adopted,
  because the result got worse.
- **Consequence:** in Tokyo, a comparison of the estimate with measurements is not independent
  of the calibration. Tokyo's substation scores show how well the method fits where it was
  tuned. They are not a test of how well it works elsewhere.

## What is checked against what

| Strength | What it means | Substations (register, {kn:stations.headline}) |
|---|---|---|
| Compared with measurements | The substation's own hourly measurement over the fiscal year, after a fault mask, against the estimate | {kn:tiers.register.total.T1} |
| Checked against the area total | Checked only against the area's total demand; no substation has a measurement to compare with. All of them are in two whole areas, Tohoku and Hokkaido | {kn:tiers.register.total.T2} |
| Not yet validated | No measurement to compare with. The value is the method's result alone | {kn:tiers.register.total.T3} |
| No tier yet | In the register, but no validation tier is assigned yet | {kn:tiers.register.total.none} |

- **Most of the measured comparisons are in Tokyo,** the calibration area. Outside Tokyo,
  substation-level comparison rests on few substations. A substation-level accuracy figure is
  therefore, in practice, a Tokyo figure, and is never quoted as national.
- **Each area's total** is compared over the whole of FY2024 (April 2024 to March 2025): the
  estimate's mean net flow, summed over every substation the estimate covers in the area, which includes some not listed in the register, against the area's mean published
  sales to high- and low-voltage customers over the same year.
  It is not a representative-week comparison. That statistic never enters the estimate. {kn:capture_fy2024.within_10pct} of {kn:regions}
  areas fall within ten percent. The exception is Okinawa, where the
  estimate totals {kn:capture_fy2024.outside_10pct.OKINAWA} percent of the statistic.
  {kn:capture_fy2024.in_band_102_108} areas fall inside the narrower physical band.
- **No leave-one-out or similar design** is used anywhere: a check that consumes measurements to
  build the estimate is not a check.

## What is not validated

- **Most substations** (the "not yet validated" row above).
- **Hourly and daily values.** No daily or hourly accuracy figure is stated for any substation.
  A page may show an hourly series; it does not say how accurate that series is.
- **The PV part on its own.** PV behind a substation is estimated from public data and is not
  compared with a measurement of PV at that substation.
- **Error per substation.** No uncertainty band or confidence grade is published per value yet.
  Where an error is shown, it is for an area or for the measured substations, which are not a
  random sample.
- **The grid page's values** (certified PV capacity on the 500 m grid and its roll-up to
  substations) are calculations from public data and are not validated.

## As of when

The figures above were generated on {kn_generated}. Kansai and Chubu were reloaded on 2026-10-13
and Hokuriku on 2026-10-14; none has been scored again yet. For those three areas, the counts and
scores here describe the data before the reload.

## How to say it on a page

> The estimate is calibrated against measurements in the Tokyo area only. The load factor fitted
> there, scaled by a fixed adjustment for each area's industry and household mix, and a closure
> factor that makes the summed level match the measured Tokyo total, are carried to every area, so
> each area's level rests on those two Tokyo constants. Substation locations, which feed the
> estimate, come for most Tokyo substations from internal source files whose provenance is still
> being established, and for many others from a third party's web map whose terms we could not find.
> Everything else comes from public data, published flow included. Some substations are compared
> with measurements; most are not yet validated. No hourly or daily accuracy is stated.

JA UI copy (the same line, composed in Japanese with the glossary's terms):

```text
推計は東京エリアのみで実測値により標定しています。そこで求めた負荷率(各エリアの産業・世帯構成による固定の補正を掛けたもの)と、合計した水準を東京の実測の合計に合わせる水準整合係数を全エリアに適用しているため、各エリアの水準はこの東京の2つの定数に基づいています。推計に使う配変の位置は、東京エリアの大半の配変では非公開の内部ファイルによるもので、その出所は確認中です。他の多くの配変では、利用条件が見つからない第三者のウェブ地図によるものです。それ以外は公開データ(公開されている潮流を含む)だけで作成しています。実測と照合できた配変は一部で、大半は未検証です。時間別・日別の精度は示していません。
```

Each term is in `docs/GLOSSARY.md`: calibration, load factor, measured, power flow, validation, not yet validated, area supply-and-demand record, closure factor, published sales to high- and low-voltage customers.

## The account in Japanese

The part a page shows, from "In three sentences" to "As of when", composed in Japanese with the glossary's terms, not
translated. It says what the English says and nothing more. A Japanese page shows it in place of the English and of
the English-only note. Its figures are the same key-number placeholders as the English, filled from `docs/key_numbers.json`.

Where the English names a method or a quantity that has no row in `docs/GLOSSARY.md` (derived constants, the
seasonal and time-of-day corrections, the physical band, leave-one-out, an uncertainty band), the Japanese describes
it in plain words instead of coining a term.

JA UI copy, the account (Markdown, rendered as the English is):

```text
## 3つの要点

1. **標定しているのは1つのエリアだけです。** 推計で導出する定数と、季節・時間帯による補正は、東京エリア(東京電力パワーグリッド)の実測によって求めています。そこで求めた負荷率は、各エリアの産業・世帯構成に応じた固定の補正を掛けて全エリアに適用しており、水準整合係数も同じく全エリアに適用しています。
2. **東京エリア以外では、公開データだけで推計しています。** 公開されている潮流があればそれを使い、検証のために取り置いた実測と、エリアの需要の統計は使いません。例外は1つだけで、公表されている太陽光の出力抑制量を使っています。検証のために取り置いた実測と統計が推計に入らないことは、コードを変更するたびに自動の検査で確かめています。配変の位置がどこから来ているかは、下の「推計に入るもの」に記載しています。
3. **結果は推計の後で確認し、配変を3つの検証区分に分けています。** 実測と照合した配変、エリア合計とのみ照合した配変があり、大半はまだ検証していません。

## 推計に入るもの

- **公開されている潮流。** 電力会社が変圧器や送電線の時間別の潮流を公開している場合、どのエリアでも推計に使います。検証のために取り置いた機器は使いません。それが答え合わせの基準になるためです。
- **配変の位置。** 各配変の位置によって1 kmメッシュ上の配置が決まり、それが推計に入ります。東京エリアの大半の配変の位置は非公開の内部ファイルによるもので、その出所は確認中です。他のエリアの多くの配変の位置は、利用条件が見つからない第三者のウェブ地図によるものです。それ以外は、電力会社自身の一覧・地図とOpenStreetMapによるものとして記録されています。
- **例外として使うエリアの統計は1つ。** 各電力会社のエリア需給実績のうち、出力抑制の列だけを太陽光発電から差し引いています。エリア需給実績のそれ以外の値は推計に入りません。
- **検証のために取り置いたそれ以外の統計**(エリアの需要、販売電力量、市区町村の統計)は、どのエリアでも推計に入りません。

## 何を、どこで標定しているか

- **どこで:** 東京エリア(東京電力パワーグリッド)のみです。ここが標定区域です。
- **何を:** 推計で導出する定数(負荷率を含む)と、季節・時間帯による補正です。
- **他のエリアに適用するもの:** 負荷率は、各エリアの産業・世帯構成(製造業の比率と、容量あたりの世帯数)に応じた固定の補正を掛けて適用します。この補正の入力を作ったプログラムは残っていないため、現在は作り直すことも確かめることもできません。もう1つの導出した定数である水準整合係数も、同じく適用します。したがって、すべてのエリアの水準は、東京で導出した2つの定数に基づいています。水準整合係数は一部の配変を二重に数えている可能性があり、その影響の大きさはまだ測っていません。
- **他のエリアに適用しないもの:** 季節・時間帯による補正は東京エリアにだけ適用しています。補正を他のエリアに移せるかは他のエリアの実測で試しましたが、結果が悪くなったため、どれも採用していません。
- **その結果:** 東京エリアでは、推計と実測の照合は標定から独立していません。東京エリアの配変の評価は、手法を調整した場所でどれだけ合うかを示すもので、他の場所でどれだけ機能するかの検証ではありません。

## 何を何と照合しているか

| 強さ | 意味 | 配変(台帳、{kn:stations.headline}) |
|---|---|---|
| 実測と照合 | 配変自身の年度を通した時間別の実測(異常値マスクを適用したもの)と推計を照合しています | {kn:tiers.register.total.T1} |
| エリア合計とのみ照合 | エリアの需要の合計とだけ照合しています。照合できる実測のある配変はありません。すべて東北と北海道の2つのエリア全体にあります | {kn:tiers.register.total.T2} |
| 未検証 | 照合できる実測がありません。値は手法による結果だけです | {kn:tiers.register.total.T3} |
| 検証区分が未付与 | 台帳にはありますが、検証区分がまだ付与されていません | {kn:tiers.register.total.none} |

- **実測と照合した配変の多くは、標定区域である東京エリアにあります。** 東京エリア以外では、配変ごとの照合は少数の配変に限られます。したがって、配変ごとの精度の数値は実質的に東京エリアの数値であり、全国の数値として示すことはありません。
- **各エリアの合計**は、2024年度(2024年4月〜2025年3月)全体で照合しています。推計の対象となるエリア内のすべての配変(台帳に載っていない配変を含む)の推計ネット潮流の平均を合計した値と、同じ年度のエリアの公表されている高圧・低圧の販売電力量の平均を比べています。代表週による比較ではありません。この統計は推計には使っていません。{kn:regions}エリアのうち{kn:capture_fy2024.within_10pct}エリアが10%以内に収まっています。例外は沖縄エリアで、推計の合計はこの統計の{kn:capture_fy2024.outside_10pct.OKINAWA}%です。より狭い物理的な許容範囲に収まっているのは{kn:capture_fy2024.in_band_102_108}エリアです。
- **実測を推計の作成に使う検証方法**(1つずつ取り除いて残りで推計する方法など)は、どこでも使っていません。実測を使って推計を作る確認は、確認になりません。

## 検証していないもの

- **大半の配変**(上の表の「未検証」の行)。
- **時間別・日別の値。** どの配変についても、日別・時間別の精度の数値は示していません。ページに時間別の系列を表示することはありますが、その精度は示していません。
- **太陽光発電の部分だけ。** 配変の太陽光発電は公開データから推計したもので、その配変での太陽光発電の実測とは照合していません。
- **配変ごとの誤差。** 値ごとの誤差の幅や信頼度の区分はまだ示していません。誤差を示す場合は、エリアについてのもの、または実測のある配変についてのもので、それらの配変は無作為に選んだものではありません。
- **「太陽光の認定容量(500mメッシュ)」のページの値**(メッシュごとの太陽光の認定容量と、その配変への集計)は公開データによる計算値で、検証していません。

## いつの時点か

上の数値は{kn_generated}に作成したものです。関西エリアと中部エリアは2026-10-13に、北陸エリアは2026-10-14にデータを読み込み直しましたが、いずれもまだ再評価していません。この3つのエリアについては、ここでの件数と評価は読み込み直す前のデータによるものです。
```

## Internal references

Not shown on any page. The sources of the statements above, for reviewers:

- What the estimate learns from (no measurement or examiner statistic outside TEPCO): the model card, `docs/MODEL_CARD.md`.
- The curtailment exception: decision 0006. No hourly or daily accuracy figure: decision 0004.
- The industry and household adjustment's lost inputs: IWA-119. The closure factor is `PLOAD_SCALE`; its possible
  double count: IWA-68.
- The area-total comparison: `dt/validate/coverage_reconcile.py`.
- The keys behind the figures, each beside the figure it feeds:
  - "Substations (register, ...)" in the strength table's heading: `stations.headline`;
  - "Compared with measurements": `tiers.register.total.T1`;
  - "Checked against the area total": `tiers.register.total.T2`;
  - "Not yet validated": `tiers.register.total.T3`;
  - "No tier yet": `tiers.register.total.none`;
  - "... of ... areas fall within ten percent": `capture_fy2024.within_10pct` of `regions`;
  - "the estimate totals ... percent of the statistic" (Okinawa): `capture_fy2024.outside_10pct.OKINAWA`;
  - "... areas fall inside the narrower physical band": `capture_fy2024.in_band_102_108`;
  - the generation date in the preamble and under "As of when": `_provenance.generated`.
- The grid page's values were described as "grid-0.1.x" before the release label left the shown text.
- The three reloaded areas not yet scored again: D48 (open).
