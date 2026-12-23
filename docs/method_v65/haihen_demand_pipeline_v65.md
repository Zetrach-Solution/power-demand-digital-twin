# Distribution substation demand estimate: the estimation steps in detail (v6.5)

This document sets out in detail the steps the overview summarises in its §2 ([haihen_demand_method_v65.md](haihen_demand_method_v65.md)). It describes, in order from ⓪ to ⑦, how the estimate gives three series for the distribution substations of all ten utility areas, hourly (8,760 points a year): net flow, total demand and PV generation.

The skeleton of the method is that size (the net-flow level) and form (the hourly shape) are built separately. PV makes net flow non-stationary, so the shape is learned in the total-demand space, with PV added back, and PV is subtracted at the end to return to net flow. This round trip is the backbone of the estimate.

## Notation

- `n`: distribution substation (hereafter substation), `t`: hour (0 to 8759), `U`: utility area
- `cap_n`: capacity in MW (equipment capacity, or operating capacity where there is none)
- `LF_adj(U)`: the area's net-flow load factor = the area's annual mean net flow ÷ equipment capacity (dimensionless)
- `level_n`: net-flow level [MW] = the estimate of the substation's annual mean net flow (capacity × net-flow load factor × load probability)
- `R_net(n,t)`: the difference between inflow and outflow on the published transmission lines (inflow − outflow) [MW]
- `PV_n(t)`: the substation's PV generation [MW]
- `pv_eff_n`: effective PV capacity in MW (the PV capacity visible from the distribution side; ③)
- `g(t)`: the PV unit profile in MW/MW (generation at each hour per 1 MW of effective capacity; ③)
- `shape_n(t)`: the hourly shape of demand (normalised to an annual mean of 1)
- `D_net(n,t)` / `D_gross(n,t)`: estimated net flow / total demand

The relations are D_net = D_gross − PV and, on the total-demand side, R_gross = R_net + PV (the known PV moves to the left-hand side).

## ⓪ The input boundary

**Why this step exists.** Each substation's demand exists as a measurement inside its utility. Using it would raise accuracy, but the estimate would then be an answer written after reading the answer, and no outside third party could reproduce or check it. What this estimate sets out to show is how far one can get from outside with public data alone. So the line is drawn first.

Inputs are limited to public quantities. Utility-internal records, examiner statistics and measured ground truth do not enter the estimate; they are used for validation only. The design shows the limit a third party can reach with public data alone, and it keeps the validation independent. No later step refers to an outside answer. The boundary is this method's research design under decision 0069, not a rule of the platform.

## ① Purifying the register

**Why this step exists.** Before estimating, one must decide what is counted. The register built from the published system diagrams holds upstream substations and switching stations as well as distribution substations. Counting them too would easily inflate an area total by tens of percent. So the population is fixed first.

The register of distribution substations contains upstream substations and equipment of a different kind. A station is removed if its secondary side is 66 kV or above, if its capacity exceeds 150 MW (the largest distribution substation in TEPCO's measurements is about 137 MW), if its name contains 「中間」 (intermediate) or 「開閉」 (switching), or if its secondary is 22/33 kV alone with no 6.6 kV winding listed. What remains are the distribution substations that step extra-high voltage down to 6.6 kV. These are matched by name normalisation to remove duplicates, and they are the target of the estimate. <!-- cjk-ok: data -->

The target is identified by its secondary voltage; the primary side is not used. A secondary of the 6.6 kV class (6.6 kV, 6 kV, 6.6 kV or below) is taken as a distribution winding. Multi-winding stations such as "22/6kV" or "33/6.6kV" have a 6.6 kV winding and are included. This split matches the sales statistics (high- plus low-voltage) used as the validation denominator.

The figures agree with the substation register of the map and the digital twin (6,378 stations). The register is already limited to distribution substations, and most of it (6,344) has a secondary of the 6.6 kV class.

**Breakdown by primary voltage**:

| Primary voltage | Substations | Primary voltage | Substations |
|---|---|---|---|
| 66kV | 3,136 | 33kV | 369 |
| 77kV | 1,683 | 110–154kV | 427 |
| 22kV | 664 | Other or unknown | 99 |

**Primary voltage × secondary voltage**:

| Primary / secondary | 6.6 kV class (distribution) | 22/33 kV only | Other or blank | Total |
|---|---|---|---|---|
| **66kV** | 3,118 | 14 | 4 | **3,136** |
| **77kV** | 1,683 | 0 | 0 | **1,683** |
| **22kV** | 664 | 0 | 0 | **664** |
| **33kV** | 369 | 0 | 0 | **369** |
| **110–154kV** | 416 | 10 | 1 | **427** |
| **Other or unknown** | 94 | 2 | 3 | **99** |
| **Total** | **6,344** | **26** | **8** | **6,378** |

66 kV and 77 kV make up about 76% of the primary side: taking power in at extra-high voltage is the norm. Secondaries of "22/33 kV only" (26) or blank (8) are very few; they are exceptional equipment without a 6.6 kV winding. The 5,964 stations the estimate targets are the 6,344 with a 6.6 kV-class secondary, less those without coordinates, those above 150 MW and duplicates. The list before purification has 6,622 entries, upstream substations included. The tables above show the register after only distribution substations are kept, the same scope as the map and its register tab.

## The residual method: building measured net flow

**Why this step exists.** The power through a distribution transformer is not published. But the flow on the transmission lines into and out of a substation's bus often is. The difference between what flows in and what flows out is exactly the power that went down from that bus. So, from public data alone, a measurement of demand is available for some substations. This measurement supports both the learning and the checking in the steps that follow.

Steps ④ (learning the shape) and ⑥ (replacing the model with measurement) both rest on the measured net flow derived from the published transmission lines. Flow through distribution transformers is not published, but if every transmission line into and out of a bus is published, Kirchhoff's current law gives the substation's net flow as a residual (inflow − outflow). This is the residual method, and a substation for which it gives a measurement is a "measured station". There are about 3,077 nationally.

At a substation where the published lines do not close, the residual cannot be computed, or it is inflated by through-flow. How complete the published lines are differs by area, and the share of target substations with a residual (the residual coverage) ranges from under 30% to over 90%.

| Area | Target substations | Measured stations | Residual coverage | Area | Target substations | Measured stations | Residual coverage |
|---|---|---|---|---|---|---|---|
| Tohoku | 615 | 568 | 92% | Kansai | 1,271 | 743 | 58% |
| Chugoku | 485 | 356 | 73% | Hokkaido | 374 | 229 | 61% |
| Hokuriku | 195 | 100 | 51% | Shikoku | 219 | 112 | 51% |
| Kyushu | 668 | 286 | 43% | Okinawa | 113 | 44 | 39% |
| TEPCO | 1,415 | 383 | 27% | Chubu | 915 | 256 | 28% |

TEPCO's 27% means that the residual method gives net flow for only 27% of its target substations. The connections of the published lines are incomplete there, and the rest are given their shape by the model of ④ (z2). Measurements are most plentiful in Tohoku, at 92%. These measurements are what ④ learns the shape from and what ⑥ uses to decide where measurement replaces the model.

## ② The net-flow level

**Why this step exists.** A demand estimate is easier to reason about when it is split into size and form. The residual method gives measurements for only some substations, so the others must be given their size from another clue. The one clue every substation has is the equipment capacity in the register. Capacity is not demand, but equipment is built to match demand, so the two are linked. This step puts a number on that link.

**Terms.** The net-flow level is the annual mean net flow through the substation [MW]. It is not total demand: it is what actually passes through the transformer, after PV generation is subtracted. Step ④ gives the hourly variation, so ② fixes only the vertical scale, and the net-flow level = capacity × net-flow load factor × load probability. The net-flow load factor is on the same basis: annual mean net flow ÷ equipment capacity (dimensionless). Capacity is the register's equipment capacity, or the operating capacity where there is none (wherever ② says simply "capacity", it means this). The load probability is the probability that the substation actually carries load. Each is described below.

### The area's net-flow load factor

Only TEPCO has measured net flow for each substation. So the absolute size is fixed from TEPCO's measurements, and the relative height of each area is set from that area's public statistics. The result is checked against sales statistics, which are only read and never enter the estimate.

First, for TEPCO, only the substations that actually carry load are taken, and the sum of their measured net flow is divided by the sum of their equipment capacity: 23,031 ÷ 56,757 = 0.406. This is the absolute reference.

Next, for TEPCO's 1,154 loaded stations, the log of the load factor is regressed on the manufacturing share and ln(households ÷ capacity), and each area's aggregate values are substituted to give its net-flow load factor. The capacity in the denominator is the station's equipment capacity in MW (the operating capacity where there is no equipment capacity), the same as in the net-flow level of ②. The households in the numerator are counted over the service area (②), so the ratio says how many households 1 MW of transformer capacity serves [households/MW]. The manufacturing share is manufacturing employees ÷ (manufacturing + tertiary). The fitted equation is below; its coefficient of determination is 0.163.

```
ln(load factor) = −2.294 − 0.085 × manufacturing share + 0.2003 × ln(households ÷ capacity)
```

The more households per unit of capacity, the higher the load factor; the higher the manufacturing share, the lower.

The table needs care. The column "structural-model index" is the relative height this regression gives, not a value used as it stands. TEPCO's index is 0.343, while the reference just derived from measurement is 0.406. The two differ because their denominators differ. 0.343 is an old value computed with the capacity of stations that carry no load in the denominator, and it is diluted by that much. 0.406 is computed over loaded stations only.

The current estimate uses this column only as a ratio of heights, and 0.406 carries the absolute size. That is, the load factor used = 0.406 × (the area's index ÷ TEPCO's index). The dilution is handled separately by the load probability of the next section. The values actually used run from 0.337 (Hokuriku) to 0.406 (TEPCO).

| Area | Manufacturing share | Households ÷ capacity | Structural-model index | Load factor used | Ratio to sales, uniform | Ratio to sales, structural |
|---|---|---|---|---|---|---|
| TEPCO | 0.126 | 319 | 0.343 | 0.406 | 1.012 | 1.012 |
| Hokkaido | 0.090 | 307 | 0.341 | 0.403 | 0.989 | 0.982 |
| Kansai | 0.163 | 262 | 0.326 | 0.386 | 1.131 | 1.075 |
| Kyushu | 0.129 | 263 | 0.327 | 0.387 | 1.028 | 0.979 |
| Chugoku | 0.179 | 237 | 0.317 | 0.375 | 1.078 | 0.997 |
| Shikoku | 0.156 | 232 | 0.316 | 0.374 | 1.045 | 0.963 |
| Okinawa | 0.060 | 224 | 0.314 | 0.371 | 1.381 | 1.265 |
| Chubu | 0.246 | 203 | 0.304 | 0.360 | 1.151 | 1.019 |
| Tohoku | 0.170 | 198 | 0.303 | 0.358 | 1.193 | 1.053 |
| Hokuriku | 0.225 | 161 | 0.285 | 0.337 | 1.093 | 0.907 |

Finally, Σ(capacity × load factor) / sales statistics (high- plus low-voltage) is computed. Chubu 1.15, Tohoku 1.19 and Kansai 1.13, outside the band under a uniform load factor, come in to 1.02, 1.05 and 1.08 with the structural correction, and 7 of 9 areas are within ±10%. Sales statistics are read for this comparison only and are not used in the regression.

This regression explains little. Its coefficient of determination is 0.16, and the manufacturing coefficient is not significant. But the estimate uses area sums, not individual stations, and the error of an area mean shrinks with the square root of the number of stations. The absolute size comes from the measured 0.406; this regression only finishes the relative heights between areas. Disabling the structural term would merely return to a uniform load factor, and most areas would still be within ±10%. With no per-station ground truth in the other areas, the transfer is not claimed to be right in advance; the comparison with sales statistics is the only judge. Okinawa, which falls outside, is not forced to fit; it is replaced by the official loaded value.

### Load probability

The published system diagrams the register comes from include substations that are drawn as equipment but carry no actual load: idle, standby, or already retired. In TEPCO's measured transformer flow, 219 of the 1,415 substations left after purification (13.7% of capacity) either never appear in the measurements during FY2024 or appear with an annual mean of 0.5 MW or less. Stacking capacity × load factor on them uniformly would inflate the area total by that much.

But not appearing in the measurements is not the same as carrying no load. A station may be absent because it is truly idle, but also because it is not metered, or because its name failed to match. The 219 does not separate these three causes, so it is an upper bound, and the number of truly idle stations should be taken to be smaller.

So, with TEPCO as the teacher, since its measurements show which stations carry load, a logistic regression estimates from public features alone the probability that a substation appears in the measurements. There are six features: capacity (log), capacity per transformer (capacity ÷ number of transformers, log), households (log), tertiary employees (log), households ÷ capacity, and whether the primary side includes 154 kV. Every capacity here is the register's equipment capacity (the operating capacity where there is none).

Its discrimination is poor. The AUC is 0.620 (1,154 loaded, 205 not loaded): it has almost no power to say which individual station is idle. Its probabilities, however, are well calibrated: across the deciles of predicted probability, predicted and actual rates agree, as in 0.64 vs 0.65, 0.80 vs 0.81, 0.84 vs 0.82 and 0.91 vs 0.89. It is a classifier that cannot pick out individuals but gets the share of the group right.

So no 0-or-1 call is made: the probability itself multiplies capacity, as an expected value (TEPCO's mean is 0.85). It is used only for what fraction of an area's capacity is live, never for which station is idle. Its validity is checked on area totals: in all 10 areas, estimated total ÷ sales statistics falls between 0.91 and 1.09, and in TEPCO, the teacher, it is 0.995. The learned coefficients are applied unchanged to the same public features in every area.

## ③ Separating PV

**Why this step exists.** The net flow through a substation is the electricity its area used, less the PV generated in that area. With PV now widespread, the two have very different shapes. Demand peaks in the morning and the evening, while net flow dips deeply at noon. Learning the shape of demand directly from net flow would make the shape depend on how much PV sits behind it, and areas and periods could not be compared. So PV is estimated independently first and added back, which moves the work into the space of demand itself. This is the key to estimating demand now that PV is widespread.

That needs an hourly PV series for every substation. The estimate uses the zero-fit
series, `lab_data.pv_regional_gen`. It is built from FIT capacity by municipality, MSM
weather and fixed JIS parameters by `dt/foundation/pv_potential.py`, and
it reads no truth and no examiner statistic. A second series, pv1
(`lab_data.pv1_totalgen_regional`, from `dt/foundation/pv1_national.py`), fits its
monthly factor on area supply-demand. The map's PV layer uses pv1. The estimate does
not, and must not, because that fit uses an examiner statistic. pv1 is described in
the appendix.

### PV generation: the zero-fit series

Canonical code: `dt/foundation/pv_potential.py` (its check mode
reproduces the table byte for byte). The rest of this section describes how the
zero-fit series is allocated to individual substations. pv1's own construction,
including the monthly fit against area supply-demand, is moved to the appendix so it
is not read as a description of what the estimate itself does.

### Allocation to substations and separation

This section does two things. First, it drops the PV that does not pass through distribution substations. Second, it spreads what remains over the substations in space.

The first point. Large PV plants connect directly to the extra-high-voltage network and do not pass through distribution substations, so they do not appear in a substation's net flow. Only residential and commercial PV, connected at low and high voltage, may therefore be allocated to substations. Of the size bands of FIT AC capacity, 2,000 kW and above is taken as connected directly at extra-high voltage, and the share below that is the visible share. The capacity that keeps only what the distribution side actually sees is the effective PV capacity, set as effective capacity = residential + w × commercial. Residential PV is always taken as visible from the distribution side, and the coefficient w is solved so that the area total equals visible share × all capacity. Only commercial PV takes w because commercial PV includes equipment close to extra-high voltage that the size bands cannot separate. The implementation has one more stage, a compression that softens the concentration of large solar plants in a mesh cell, but the exponent that sets its strength is currently 1.0, that is, no compression, so the current effective capacity is exactly the equation above.

The second point, spatial allocation, goes through the 1 km mesh. Here too, residential and commercial PV use different FIT sources.

- **Residential (below 10 kW)**: the capacity by municipality in the capacity tables (https://www.fit-portal.go.jp/publicinfosummary) is spread over the mesh by the census count of households in detached houses. Residential systems are small and numerous, so following the distribution of households is more natural than tracking individual locations.
- **Commercial (20 kW and above)**: the address (lot number) of each per-facility record (https://www.fit-portal.go.jp/publicinfo) is geocoded with the location reference information and placed in the mesh. Where the lot number cannot be identified, the chome is used, and failing that the representative point of the municipality. Commercial systems are large, and where they sit changes the load on a substation, so their real addresses are used. 384 thousand facilities and 58.3 GW nationally are covered.

The mesh capacities obtained this way are aggregated to substations, weighted by the service areas built in ② (the nearest-substation Voronoi tessellation with the substations as generators).

**The 10–20 kW band is missing.** As the two items above show, the apportionment by detached houses covers below 10 kW, and the address geocoding covers 20 kW and above. The 10–20 kW band in between enters by neither route: the apportionment is limited to residential PV, that is, below 10 kW, and the per-facility records that feed the geocoding hold only 20 kW and above, so this band alone drops out of the input to spatial allocation.

As for its size: the 10–50 kW band of the capacity tables is 18.5 GW, of which the 20–50 kW captured by the per-facility records is 14.6 GW, so about 3.9 GW falls in this band. That is about 5% of the national FIT installed capacity of 74 GW (an approximation, because the capacity tables count installed capacity and the per-facility records count certified capacity).

**The effect is limited to spatial allocation.** As ⑤ describes, each substation's PV is effective capacity × the area PV profile (defined at the end of this section). So Σ(effective capacity × area PV profile) equals the area's generation exactly, and the area-total PV is not short by the 10–20 kW band. The missing capacity is absorbed by the allocation weight shifting to other substations.

Put differently, it is implicitly assumed that 10–20 kW systems are located according to the combined distribution of residential PV and commercial PV of 20 kW and above. This band is thought to be mostly small rooftop commercial systems (shops, small factories, installations on farmland and the like), whose distribution may differ from both that of houses and that of large commercial systems. An improvement would allocate the remainder, the 10–50 kW band of the capacity tables less the 20–50 kW of the per-facility records, separately, by a distribution such as that of business establishments. This is not implemented and is recorded as a known limit.

pv1 has its own allocation by mesh area; the map's PV layer uses it. The estimate uses
the allocation described above and the zero-fit series.

The regional shape is the zero-fit PV potential in `lab_data.pv_regional_gen` less
curtailment (floored at zero), times the area's visible share, divided by the area's
total effective capacity. A station's effective capacity is its residential PV plus
its commercial PV times `w_com`; `w_com` is set so that the area's effective capacity
equals its visible share of all FIT capacity
(`dt/engine/estimate/v6_5/engine.py:314-320`). Each substation's PV at time *t* is
effective capacity × regional shape(*t*), so the stations together carry the area's
visible PV. Subtracting this from total demand, as §⑤ describes, gives net flow back.

## ④ The hourly shape of demand

**Why this step exists.** Step ② fixed the size, but there is no 8,760-hour shape yet. Measured stations have their own shapes; the others have nothing. Still, a residential district and a factory district must use electricity differently, and that difference shows in the Population Census and the Economic Census. Lining up the hundreds of measured stations side by side and reading what kind of population draws how much power at what hour lets the stations without measurements be given a shape from their population make-up. That is the aim of this step.

For each hour, across the stations whose residual gives a measurement, total demand is regressed on three variables: households, manufacturing employees and tertiary employees.

```
R_gross_n(t) = f_hh(t)·hh_n + f_mfg(t)·mfg_n + f_ter(t)·ter_n
```

In the equation, hh_n, mfg_n and ter_n are the households, manufacturing employees and tertiary-industry employees counted over the service area (②). The coefficient f(t) is the power one unit of each sector (one household, one employee) draws at hour t; solving it for all 8,760 hours gives three daily load curves, one per sector. The coefficients are constrained to be non-negative, and each station is normalised by its time mean before solving, so that large stations and correlation between the explanatory variables do not drag the fit. Stations that fit very badly are dropped and the fit is solved again. All 10 areas learn from their own area's data alone, and none has needed to borrow TEPCO's curves. The regression uses the measured stations of the previous section (about 3,077).

**Why capacity was dropped from the explanatory variables.** An earlier version had equipment capacity as a fourth explanatory variable, to carry a base load the population statistics could not explain. It was removed for three reasons.

First, collinearity was suspected and measured, and the diagnosis was wrong. The largest correlation between explanatory variables was 0.36, between capacity and households, and the variance inflation factors (VIF) were 1.07 to 1.23: there was no classical multicollinearity.

Second, the capacity term still took explanatory power away from households. The cause was not collinearity but the non-negativity constraint. Because a coefficient cannot go negative, at hours when the household contribution should be small its coefficient stuck at zero, and the smooth capacity term picked up the difference. With capacity in, the household coefficient was zero in 81% of all hours, and its annual mean was 0.009 kW/household, two orders of magnitude below a household's actual consumption (a few hundred W). In contribution to the area total, households took only 1.1% and capacity 25%.

Third, removing it did not change the result. Comparing the final net flow in four areas, TEPCO, Chubu, Hokuriku and Okinawa, the difference in annual mean and in the time series was 0.00%. Against TEPCO's ground truth for 1,204 stations, the median level error of 20.8% and the median shape correlation of 0.7741 were identical to the last decimal place.

Without it, the coefficients became well behaved. Households rose more than tenfold to 0.097 kW/household, and the share of hours stuck at zero fell to 0.6%. Manufacturing was 3.77 kW/employee and tertiary 0.29 kW/employee, and the contributions to the area total became households 12%, manufacturing 58% and tertiary 30%: the three sectors share it with nothing left over.

Figure 1 shows the coefficient curves obtained for TEPCO. The daily shapes separate by sector. Households sink at night and form two peaks, around 09:00 and around 21:00. Tertiary swells broadly around midday and stays high into the evening. Manufacturing is the flattest across the day, with the smallest swing. The shapes read naturally as the mornings and evenings of home life, the daytime of business and the round-the-clock factory.

The annual mean coefficients are households 0.097 kW/household, manufacturing 3.77 kW/employee and tertiary 0.29 kW/employee. In contribution to the area total: manufacturing 58%, tertiary 30%, households 12%. Still, they are better not read as unit consumption per sector. The 0.097 kW/household remains below a household's actual consumption (a few hundred W), because under the non-negativity constraint the three sectors share the explanatory power between them. The order of magnitude and the daily shape can be trusted; the unit values themselves cannot.

<img src="fig_sector_curves_tepco.png" width="660">

Figure 1. Sector coefficient curves f(t) (TEPCO, total-demand space). (a) The mean daily shape of each sector, normalised to an annual mean of 1. (b) The coefficient values for 5–11 August 2024 (per household, per employee). (c) The area total for the same week, stacked by sector.

This regression explains little. Measured on TEPCO's 412 observable stations, the per-station relative error has a median of 81% (interquartile range 64–97%), and the coefficient of determination across stations is negative. Four explanatory variables cannot predict an individual station's daily shape; the rest scatters into measurement noise and the character of each station.

It is still usable because what is wanted is not the individual station. What is wanted is a mean curve, the shape typical of a population make-up, and that is determined stably from thousands of stations × hours. Moreover, this mean feeds the final output directly only for stations without measurements (z2): measured stations switch to their own shape in ⑥, and even in z2 the borrowed shape of ⑦ overrides it. The sector curves are a base layer, and they seldom show through unchanged. Even so, this remains the weakest part of the estimate, and the borrowing of ⑦ supplements it further.

## ⑤ Assembly for every substation

**Why this step exists.** By now size (②), PV (③) and shape (④ and ⑦) are each in hand. This step multiplies them into values for every substation and every hour. The difficulty is that the size was set in the net-flow space while the shape was learned in the total-demand space. Quantities on different bases cannot simply be multiplied, so everything is first brought into the total-demand space, multiplied there, and returned to net flow at the end.

The net-flow level of ②, the PV of ③ and the sector curves of ④ (with the borrowed shapes of ⑦) are applied to every substation and every hour, giving three series: total demand, net flow and PV.

```
total-demand level  = net-flow level + effective capacity × mean PV
total demand(t)     = shape(t) × total-demand level
PV(t)               = effective capacity × area PV profile(t)
net flow(t)         = total demand(t) − PV(t)
```

Each of the four terms is defined as follows.

```
net-flow level      = capacity × net-flow load factor × load probability          (②)
effective capacity  = residential capacity + w × commercial capacity               (③)
area PV profile(t)  = area PV generation(t) ÷ area total of effective capacity     (③)
mean PV             = annual mean of area PV profile(t)
shape(t)            = base shape(t) ÷ annual mean of base shape                    (④)
base shape(t)       = f_hh(t)·hh + f_mfg(t)·mfg + f_ter(t)·ter
```

shape(t) is normalised to an annual mean of 1, so the total-demand level carries all of the vertical size. Where a sound measured station is nearby, the base shape is not used as it stands but replaced by the borrowed shape of ⑦ (normalised the same way).

② set the size in the net-flow space and ④ learned the shape in the total-demand space, so the two are on different bases. The net-flow level is therefore moved to the total-demand level by adding effective capacity × mean PV, the shape is multiplied in the total-demand space, and finally each hour's PV is subtracted to return to net flow. This round trip reproduces the noon dip of net flow without smoothing it away.

A substation without coordinates cannot take mesh values and has no explanatory variables. Earlier, 406 such stations nationally (2.2 GW, including stations the size of those serving Marunouchi and Ginza) silently dropped out. They are now filled with the area median of the explanatory variables (PV is unknown and set to 0), so that every substation in the register is sure to have an estimate. An area's own sector curves are learned only in the hours that have observations, so in the missing hours TEPCO's curves are joined on by the ratio of the means, to make the 8,760 hours continuous.

Next, with the sector-curve shape as the base layer, each substation is assigned the distance-weighted total-demand shape of its k=5 nearest sound measured stations, which overrides the base (how the sources are chosen, and the check of the effect, are in ⑦). So the shape a z2 station actually receives comes mainly from nearby measurements, and the sector curves only assist: as the base, to fill missing hours, and as the fallback where nothing can be borrowed. At this point every substation has its three series, and in ⑥ the measured stations switch to their own shape.

## ⑥ Replacing the model with measurement (the three shape layers)

**Why this step exists.** Steps ② to ⑤ gave every substation values, but all of them are products of the model. Some substations, however, have measurements from the residual method, and where there is a measurement it should be preferred to the model. But the residual is not necessarily that substation's own demand. If some of the lines are not published, through-flow to downstream stations mixes in and inflates it. So the residual is not taken unconditionally: whether it can be trusted is judged first.

Steps ② to ⑤ are a model estimate covering every substation. The residual R of the residual method, by contrast, is computed mechanically from the published flows alone, independently of the model. In order, R is computed before the estimate and uses no estimated value. What ⑥ does is set that R against the net-flow level of ②, judge whether the computed residual really is the substation's net flow, and replace the model with measurement at the substations that can be trusted. If some of the lines into or out of a bus are not published, through-flow to downstream may mix into the residual, or part of the inflow may be missing, so the residual cannot be taken at face value without this test.

The test uses the ratio q = R̄ ÷ level, where R̄ is the annual mean of the residual and level is the net-flow level of ②. Physically, q is a check ratio: does the balance of the published lines match the size of the substation? If every line in and out is published and Kirchhoff's law closes, the residual equals the actual net flow, its annual mean roughly agrees with the estimated net-flow level, and q comes close to 1. q well above 1 means that through-flow beyond an unpublished outgoing line has mixed into the residual: the size is inflated, but the time variation is the measurement itself. q too small, or negative, means only part of the incoming lines is published and the information is insufficient.

So for 0.6 ≤ q ≤ 1.4 the residual is taken as the net flow as it stands (z1, level and shape both measured). For 1.4 < q ≤ 4.0 only the shape is taken from the residual, and the level is set by ② (z1s); as an equation, D_net_n(t) = level_n × R_n(t) ÷ R̄_n. Everything else stays the model (z2). The boundary is narrowed to [0.6, 1.4] rather than [0.5, 2] because TEPCO's ground truth showed that loosening it lets in lines bundling two substations, which degrades accuracy. As preprocessing, a station whose residual mean is persistently negative is taken to have its meter facing the wrong way, and its sign is flipped; a mean of 0.5 MW or less is excluded. z1 is about 1,356 and z1s about 872; together, about 37% of the estimated stations have a measured shape. The map's measured-support ring marks these two layers.

## ⑦ Borrowing measured shapes from neighbours

**Why this step exists.** In ⑥ only the substations whose residual can be trusted switch to measurement. The rest keep the mean curves of ④, which cannot express the habits of an individual substation. Yet the same area has hundreds of substations whose shape is measured. A nearby substation with similar attributes should use electricity in a similar way. Borrowing the real shape of a close match might fit better than applying the mean: that is the idea of this step.

The sector curves of ④ give the mean shape typical of a population make-up, and cannot express an individual substation's habits (a factory's operating calendar, a commercial district's opening hours, the waves of commuting). Meanwhile the same area has hundreds of substations with measured shapes. Nearby substations with similar attributes should be used similarly from day to day, so for a substation without measurement (z2), borrowing the shape of a closely similar measured substation as it stands fits better than applying the mean curve. This is the idea of ⑦. Checked against TEPCO's ground truth, the shape correlation of z2 rises from 0.538 with the sector curves to 0.745 with borrowing, and the share of stations with a correlation of 0.8 or more grows from 6% to 39%.

Sources are limited to sound measured stations: R̄/level between 0.5 and 2.0, mean total demand above 0.5 MW, and a noon that does not sink below 85% of the morning and evening. A station that sinks deeply at noon has not had its PV fully removed: what is meant to be total demand is still net flow, and it is not a fit source to borrow from. Distance is measured in a standardised feature space (the logs of households, manufacturing and tertiary, and PV density), and the total-demand shapes of the 5 nearest stations are averaged with distance weights and assigned (only when there are 10 or more source stations). The sector curves are only the base; what actually decides the shape of z2 is this borrowing.

## Parameters

| Symbol | Value | Meaning |
|---|---|---|
| z1 boundary | 0.6 ≤ q ≤ 1.4 | Range where the residual is taken as it stands. [0.5,2] degrades through bundled lines |
| z1s upper limit | 4.0 | 1.4 < q ≤ 4.0 takes only the shape from measurement |
| PV concentration compression | 1.0 | 1.0 means no compression. Currently inactive (only the mechanism is kept) |
| Number of sources | 5 | Nearby measured stations (distance-weighted) |
| Source condition | R̄/level 0.5–2.0 | Test for a sound station |
| Noon dip | noon ÷ morning and evening < 0.85 | Excludes sources whose PV removal is incomplete |
| Outlier removal | median + 3×1.4826×median absolute deviation | Outliers of the regression |
| Condition for learning from the own area | 30 or more measured stations and 4,000 or more observed hours | Otherwise TEPCO's curves |
| Net-flow load factor | 0.337–0.406 (by area) | Annual mean net flow ÷ equipment capacity |

---

## Appendix: pv1 — the map's PV layer, not read by the estimate

pv1 (`lab_data.pv1_totalgen_regional`, produced by `dt/foundation/pv1_national.py`) is
a second PV series, distinct from the zero-fit series §③ describes. It is the PV
estimation method built by a colleague outside PGDT, extended here to all ten
areas; the platform integrates it as a faithful port of its owner's method, calibration
included (decision 0013). The map's PV layer reads pv1. The estimate does not, and
must not: pv1's monthly factor `k` is fitted against each utility's area supply-demand
figures (their electricity forecast pages), which this method's input boundary treats as an examiner statistic
outside the calibration area. That fit is the owner's to defend; it is recorded here
so that no document describes pv1 as a public-data-only estimate of PGDT's own.

**The two FIT sources.** The published FIT certification data comes from two sources of different character.

| Source | Content | Has | Lacks |
|---|---|---|---|
| **Capacity tables** (published-information summary)<br>https://www.fit-portal.go.jp/publicinfosummary | Installed capacity summed by municipality × size band (Table B) | AC capacity. Installed capacity, with new certifications and those migrated from the earlier scheme combined | DC output, location, number of facilities |
| **Per-facility records** (published information)<br>https://www.fit-portal.go.jp/publicinfo | One record per facility, one Excel file per prefecture. **Only 20 kW and above are listed** | DC output, location (lot number), month of commissioning | Facilities below 20 kW (all residential and all of 10–20 kW) |

Neither is enough alone. The generation calculation needs DC capacity, which the capacity tables lack; the per-facility records list only 20 kW and above, so they cannot serve as installed capacity. The roles are therefore split: absolute capacity from the capacity tables, the form and place of the equipment from the per-facility records. The effect of the records being limited to 20 kW and above is noted below wherever it arises.

#### Step 1: Collect capacity (capacity tables + per-facility records)

AC capacity comes from the capacity tables. For Table B ② as of the end of September 2024, the new certifications (B②-1) and the migrations from the earlier scheme (B②-2) are summed by municipality, and the size bands are folded into four: below 10 kW / 10–50 kW / 50–2,000 kW / 2,000 kW and above (the table's original bands split 50–500, 500–1,000 and 1,000–2,000, so they are added together). Municipalities are assigned to areas by name normalisation against the area column of METI's Electric Power Survey Statistics.

DC capacity comes from the per-facility records. The 「認定設備」 (certified facilities) sheet of each of the 47 prefectures' Excel files is read, and only facilities whose type is solar and that started operation by the end of September 2024 are kept. They are put into size bands by AC output, and for each facility the ratio of DC output (the total output of its PV modules) to AC output (its generating output) is taken. As the original author pointed out, the capacity data contains errors, so facilities with a ratio of 2 or more are excluded when the mean DC/AC overload ratio per size band is computed, and facilities missing DC or with a ratio of 2 or more are given that mean. This gives the DC/AC overload ratio by area × size band. <!-- cjk-ok: data -->

But the per-facility records hold only 20 kW and above. Checking all 47 prefectures, the smallest AC output was 20.0 kW, and not a single record was below 20 kW. So an overload ratio from actual facility data is available only for 20 kW and above. Below 10 kW a national flat 1.08 is applied, and for the 10–50 kW band the ratio from the 20–50 kW facilities is applied unchanged to 10–20 kW as well (no measurement of this band alone is available).

```
DC capacity(area, band) = AC capacity(capacity tables) × overload ratio(per-facility records)
```

Where an area's ratio cannot be computed, or falls below 1, 1.08 is applied below 10 kW and 1.28 elsewhere.

The count of facilities below 10 kW, used for self-consumption in Step 3, cannot come from the per-facility records (they list only 20 kW and above), so the FIT published counts by area are used separately.

#### Step 2: Build the unit-generation curves (weather)

The weather is the downward shortwave radiation and the 1.5 m air temperature of JMA's MSM-GPV. The following is computed for every weather point in the area and averaged by area and hour into a representative curve. Two curves are made, one for rooftop and one for ground-mounted systems.

```
cell temperature = air temperature + c / 1000 × irradiance
unit generation u = irradiance × (1 − (cell temperature − 25) × 0.0045) / 1000
```

c is 21.5 for rooftop and 18.4 for ground-mounted systems. Below 10 kW is taken as rooftop, and everything from 10 kW up as ground-mounted.

So 10–20 kW is not treated like residential PV: it falls on the ground-mounted side as part of 10–50 kW. The band may include small rooftop commercial systems, but the original method also applies the ground-mounted curve to 10–20 kW, and that is followed here. Rooftop and ground-mounted differ only in the coefficient for warming by irradiance (21.5 vs 18.4), and the effect on generation is a few percent.

#### Step 3: Fit the monthly performance factor k

The comparison target is the potential output: each utility's PV actual from its electricity forecast page, with the curtailment added back. The model side is set as follows.

```
reverse-flow model = k × Σ(DC capacity by band × unit generation) − self-consumption
self-consumption   = min( count below 10 kW × unit consumption , k × DC capacity(below 10 kW) × unit generation )
```

Unit consumption is 0.4 kW in summer and winter (July to September, December to February) and 0.3 kW in the intermediate seasons. The count is the FIT published count by area below 10 kW described in Step 1. Self-consumption is capped at the generation itself so that self-consumption alone is not subtracted in hours with no generation.

k is searched from 0.001 to 1.250 in steps of 0.001, and for each month the value that minimises the squared error over the generating hours (08:00 to 15:00) is chosen. In this window the overload clipping hardly acts, so during the fit the linear form without clipping is used. This is repeated for 10 areas × 12 months.

The mean of the k obtained falls between 0.79 and 0.89 in all 10 areas, close to the fixed coefficient 0.756 of JIS C 8907 and to the original method's fitted value of 0.775. Although every area and year is fitted separately, they gather in the same place: the coefficient is a real quantity, not an artefact of the fit.

#### Step 4: Combine the generation

Once k is fixed, the generation is combined, this time with overload clipping.

```
LV/HV generation  = Σ(below 10 kW, 10–50 kW, 50–2,000 kW) min( k × DC capacity × unit generation , AC capacity )
EHV generation    = min( k × DC capacity(2,000 kW and above) × unit generation , AC capacity(2,000 kW and above) )
self-consumption  = min( count below 10 kW × unit consumption , k × DC capacity(below 10 kW) × unit generation )
```

The smaller value is taken because, where the panels are larger than the power conditioner, noon output is clipped. Extra-high voltage does not pass through the distribution network, so it is kept separately rather than mixed into the total. pv1's mesh allocation uses the low- and high-voltage part.

#### Step 5: Check the accuracy

(LV/HV generation − self-consumption) + EHV generation is compared with the electricity forecast page's actual with the curtailment added back: a comparison on the same basis.

**Accuracy.** The results are below.

| Area | k range (monthly) | Mean k | Annual bias | Monthly MAPE | Hourly coefficient of determination |
|---|---|---|---|---|---|
| Hokkaido | 0.761–1.107 | 0.882 | +0.6% | 0.9% | 0.963 |
| Tohoku | 0.683–0.932 | 0.787 | +0.9% | 1.1% | 0.970 |
| TEPCO | 0.763–0.932 | 0.852 | +1.1% | 1.5% | 0.974 |
| Chubu | 0.793–0.933 | 0.860 | +0.6% | 1.2% | 0.976 |
| Hokuriku | 0.692–1.032 | 0.893 | +0.3% | 1.4% | 0.952 |
| Kansai | 0.742–0.920 | 0.815 | −0.9% | 1.5% | 0.972 |
| Chugoku | 0.695–0.943 | 0.819 | −1.2% | 1.2% | 0.976 |
| Shikoku | 0.700–0.886 | 0.798 | −1.6% | 1.6% | 0.973 |
| Kyushu | 0.691–0.880 | 0.805 | +0.4% | 1.2% | 0.976 |
| Okinawa | 0.767–0.922 | 0.833 | −4.4% | 4.4% | 0.899 |

The annual bias is within ±1.7% in the 9 areas other than Okinawa, and the hourly coefficient of determination is 0.95 or more. Only Okinawa is looser, because on its islands the weather grid is coarse and the capacity small. This table shows pv1's self-consistency, whether the area total agrees with the electricity forecast page's actual; it is not compared with per-substation demand truth.

**The original method and this work.** The method itself is the original method's pipeline. How the weather is taken, the physics of generation following JIS C 8907, the monthly fit of k to area actuals, the combination rules by size band and the handling of self-consumption are all used as in the original. The weather extraction program and the time-series synthesis program (03b_pv_timeseries.R) were ported from R to Python and used after confirming, under the same conditions, that every value matches. What this work added is what nationwide coverage needs: the national capacity collection by size band and the overload-ratio correction of Step 1, repeating Step 3 for 10 areas, adding the curtailment back, and pv1's mesh allocation.

**A note on the fit.** The monthly k is fitted to area actuals, so this single point is where pv1 refers to an area-level actual. The demand estimate does not read pv1, so this reference does not touch the estimate's input boundary.

**A note on the basis.** Both the fit and the check are at area level, so whether each substation's generation is right cannot be checked. pv1's mesh allocation depends on the connection topology and is uncertain to that extent.

**Canonical code.** Step 1's capacity-table side is `build_fit_regional.py`; the per-facility side is `fetch_fit_national.py` and `reaggregate_fit_dc.py`. Steps 2 to 5 are in `pv1_national.py` (its three outputs: monthly k, generation by area and the accuracy table). Allocation to substations is `dt/foundation/pv1_haihen_alloc.py` ([Zetrach-Solution/power-grid-dt-history#74](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/74), IWA-119 row 7). Both reproduce the current tables in check mode ([Zetrach-Solution/power-grid-dt-history#71](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/71), [Zetrach-Solution/power-grid-dt-history#74](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/74)).
