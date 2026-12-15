"""The estimator (Algorithm 1 of the manuscript) behind the scikit-learn estimator API.

    features -> level (load-factor model, area load factor, measured circuit levels)
             -> per area: classes, reference shapes, behind-the-meter PV
             -> hourly net load d_i, gross demand g_i, PV v_i and the class of every substation

Class 1 (nodal balance): a residual exists at i, its mean exceeds 0.5 MW, q_i = mean residual / L_i
lies in [0.6, 1.4], and it is negative in no more than 1 % of the hours in which the area's
balances are measured. Then d_i(t) = R_i(t) and g_i = d_i + v_i.
Class 2 (transferred shape): g_i(t) = (L_i + mean v_i) s_i(t) and d_i = g_i - v_i.

`SubstationLoadEstimator` follows scikit-learn's conventions: the constructor stores its arguments
and does nothing else; `fit(X, y)` estimates the coefficients the manuscript calibrates in the
Tokyo area (the load-factor model, its clip ranges, the area index and the calibration-area load
factor) from the metered annual means `y`, and keeps them in fitted attributes that end in an
underscore; `predict(X)` returns the hourly frame. X is the feature set of features.py.

`from_published` gives the estimator fitted with the manuscript's published calibration, the
values of constants.toml: the estimate the manuscript reports, to the last digit. `fit` on the
same inputs reproduces those values to about 1e-7 (the load-factor coefficients), which moves
hourly values by up to 1 kW at the output's rounding; `fit_report_` records the difference.
Evaluation is not part of the estimator: it is the pipeline's validation step (evaluate.py).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator
from sklearn.utils.validation import check_is_fitted

from . import circuits, config, level, line_flows, pv, schemas, shape
from .config import CALIBRATION_AREA, Calibration, Constants
from .features import COVARIATES, AreaFeatures, Features
from .inputs import HOURS

# Lambda_T is used at four decimals (constants.toml, [level]).
CALIBRATION_AREA_LOAD_FACTOR_DECIMALS = 4
# The output's precision: MW at 1 kW.
OUTPUT_DECIMALS = 3


class SubstationLoadEstimator(BaseEstimator):
    """Hourly load of every distribution substation from public data.

    Parameters
    ----------
    constants : Constants or None
        The parameter table (config.py). None reads the packaged constants.toml when needed.
    calibration_area : str
        The area whose ground truth fits the coefficients (domain term: the calibration area).
    """

    def __init__(
        self, constants: Constants | None = None, calibration_area: str = CALIBRATION_AREA
    ):
        self.constants = constants
        self.calibration_area = calibration_area

    # ---- construction ---------------------------------------------------------------------------
    def _constants(self) -> Constants:
        return self.constants if self.constants is not None else config.load()

    @classmethod
    def from_calibration(
        cls, calibration: Calibration, constants: Constants | None = None, source: str = "artefact"
    ) -> SubstationLoadEstimator:
        """An estimator fitted with the given coefficients (a stored calibration)."""
        est = cls(constants=constants)
        est.calibration_ = Calibration.model_validate(calibration)
        est.calibration_source_ = source
        est.fit_report_ = {}
        return est

    @classmethod
    def from_published(cls, constants: Constants | None = None) -> SubstationLoadEstimator:
        """An estimator fitted with the manuscript's published calibration (constants.toml)."""
        constants = constants if constants is not None else config.load()
        return cls.from_calibration(constants.level.calibration(), constants, source="published")

    # ---- fit ------------------------------------------------------------------------------------
    def fit(self, X: Features, y: pd.Series) -> SubstationLoadEstimator:
        """Estimate the calibration-area coefficients.

        y: metered annual mean load per substation of the calibration area, MW, indexed by
        substation key (features.calibration_target).
        """
        cfg = self._constants()
        y = schemas.CALIBRATION_TARGET.validate(y)
        phi = cfg.level.residential_pv_capacity_factor
        area = self.calibration_area
        d = X.listed_substations[X.listed_substations.utility == area].copy()
        d["metered_mw"] = d.substation.map(y)
        loaded = d.metered_mw.notna() & (d.metered_mw > 0.5)
        lam_t = float(d.metered_mw[loaded].sum() / d.capacity_mw.sum())
        report: dict = dict(
            listed_substations=int(len(d)),
            metered_substations=int(loaded.sum()),
            metered_total_mw=float(d.metered_mw[loaded].sum()),
            listed_capacity_mw=float(d.capacity_mw.sum()),
            calibration_area_load_factor=lam_t,
        )
        subs = X.substations[(X.substations.utility == area) & X.substations.has_cells]
        metered = d[loaded][["substation", "capacity_mw", "metered_mw"]]
        cols = ["households", "manufacturing_employees", "tertiary_employees", "establishments"]
        for tag, pv_res, pv_all in (
            ("bounded_pv", "pv_res_mw", "pv_mw"),
            ("registry_pv", "pv_res_registered_mw", "pv_registered_mw"),
        ):
            cov = subs[["substation", *cols]].assign(pv_res_mw=subs[pv_res], pv_mw=subs[pv_all])
            s = level.fitting_sample(metered, cov)
            report[f"load_factor_model_{tag}"] = level.fit_load_factor_model(s, phi)
            report[f"area_index_{tag}"] = level.fit_area_index(s)
        m, a = report["load_factor_model_bounded_pv"], report["area_index_registry_pv"]
        self.calibration_ = Calibration(
            beta0=m["beta0"],
            beta1=m["beta1"],
            beta2=m["beta2"],
            fit_substations=m["fit_substations"],
            r_squared=m["r_squared"],
            ln_households_per_capacity_range=m["ln_households_per_capacity_range"],
            ln_employees_per_establishment_range=m["ln_employees_per_establishment_range"],
            calibration_area_load_factor=round(lam_t, CALIBRATION_AREA_LOAD_FACTOR_DECIMALS),
            area_index_manufacturing_share=a["manufacturing_share"],
            area_index_ln_households_per_capacity=a["ln_households_per_capacity"],
            area_index_pv_per_capacity=a["pv_per_capacity"],
        )
        published = cfg.level.calibration()
        report["against_published"] = {
            k: dict(
                fitted=getattr(self.calibration_, k),
                published=getattr(published, k),
                max_abs_difference=float(
                    np.max(
                        np.abs(np.subtract(getattr(self.calibration_, k), getattr(published, k)))
                    )
                ),
            )
            for k in Calibration.model_fields
        }
        self.calibration_source_ = "fit"
        self.fit_report_ = report
        return self

    # ---- predict --------------------------------------------------------------------------------
    def levels(self, X: Features) -> tuple[pd.DataFrame, pd.Series, pd.DataFrame]:
        """The level L_i of every substation, the area load factors and the accepted circuits."""
        check_is_fitted(self, "calibration_")
        cfg = self._constants()
        c = {**cfg.level.model_dump(), **self.calibration_.model_dump()}
        frame, area = X.substations, self.calibration_area
        # The area index reads the registered PV capacity of the area, before the hosting bound.
        lf_frame = frame.assign(pv_mw=frame.pv_registered_mw.fillna(0.0))
        area_lf = level.area_load_factors(lf_frame, X.areas, c, area)
        lev = level.modelled_levels(frame.assign(pv_res_mw=frame.pv_res_mw.fillna(0.0)), area_lf, c)
        meas = pd.DataFrame(columns=["substation", "level_mw", "ratio", "busbar", "circuit"])
        if X.circuits is not None:
            ci = {**c, **cfg.implementation.model_dump()}
            meas = circuits.measured_levels(X.circuits, lev[lev.utility == area], ci)
        measured = pd.Series(
            meas.level_mw.to_numpy(float),
            index=pd.MultiIndex.from_arrays([[area] * len(meas), meas.substation.to_numpy()]),
        )
        return level.apply_circuit_levels(lev, measured), area_lf, meas

    def estimate_area(self, X: Features, lev: pd.DataFrame, area: str) -> dict:
        """One area: the hourly net load, gross demand and PV (unrounded), and the per-substation
        record (substations.csv), the chosen references and the area's summary."""
        cfg = self._constants()
        s, b, impl = (
            cfg.shape.model_dump(),
            cfg.balance.model_dump(),
            cfg.implementation.model_dump(),
        )
        h: AreaFeatures = X.hourly[area]
        frame = X.substations
        f = frame[frame.utility == area].set_index("substation")
        L = lev[lev.utility == area].set_index("substation").level_mw
        keys = list(f.index)

        # nodal residuals and the hours in which the area's balances are measured
        R, reference_source = h.residuals, h.reference_profiles
        with_cells = set(f.index[f.has_cells])
        balance = [k for k in R.columns if k in with_cells and k in L.index]
        covered = line_flows.covered_hours(R, balance, impl)

        # covariates: a substation without cells takes the area median and no PV
        cov = f[COVARIATES].copy()
        med = cov.loc[
            f.has_cells, ["households", "manufacturing_employees", "tertiary_employees"]
        ].median()
        nocells = ~f.has_cells.to_numpy()
        for col in ("households", "manufacturing_employees", "tertiary_employees"):
            cov.loc[nocells, col] = med[col]
        for col in ("establishments", "pv_res_mw", "pv_com_mw", "pv_mw"):
            cov.loc[nocells, col] = 0.0

        # behind-the-meter PV
        vis = float(X.areas.at[area, "visible_share"])
        w_com = pv.commercial_weight(
            float(cov.pv_res_mw.sum()), float(cov.pv_com_mw.sum()), vis, cfg.pv.model_dump()
        )
        p_eff = (cov.pv_res_mw + w_com * cov.pv_com_mw).to_numpy(float)
        profile = h.pv_profile.to_numpy(float)
        per_mw = profile / max(float(p_eff.sum()), 1e-6)
        PV = pv.allocate(p_eff, profile)

        # shapes from the reference pool
        refs, ref_shapes = shape.reference_pool(
            reference_source, L, dict(zip(keys, p_eff, strict=True)), per_mw, covered, s
        )
        if len(refs) < impl["min_reference_pool"]:
            raise ValueError(f"{area}: only {len(refs)} admissible references")
        shapes, chosen = shape.transferred_shapes(keys, refs, ref_shapes, cov, L, s, impl)

        Lv = L.reindex(keys).to_numpy(float)
        gross = shapes * (Lv + p_eff * per_mw.mean())[:, None]
        net = gross - PV

        # Class 1: the nodal balance closes
        lo, hi = b["class1_ratio"]
        basis = covered if covered.any() else np.ones(len(HOURS), dtype=bool)
        klass = np.full(len(keys), 2, dtype=np.int8)
        rbar = np.full(len(keys), np.nan)
        neg = np.full(len(keys), np.nan)
        for i, k in enumerate(keys):
            if k not in R.columns:
                continue
            r = R[k].to_numpy()
            rbar[i] = r.mean()
            neg[i] = float((r[basis] < 0).mean())
            if not (Lv[i] > 0 and rbar[i] > b["min_mean_residual_mw"]):
                continue
            if lo <= rbar[i] / Lv[i] <= hi and neg[i] <= s["max_negative_share"]:
                net[i] = r
                gross[i] = r + PV[i]
                klass[i] = 1

        la = lev[lev.utility == area].set_index("substation")
        table = pd.DataFrame(
            dict(
                utility=area,
                substation=keys,
                capacity_mw=f.capacity_mw.to_numpy(),
                level_mw=Lv,
                level_source=la.level_source.reindex(keys).to_numpy(),
                load_factor=la.load_factor.reindex(keys).to_numpy(),
                has_cells=f.has_cells.to_numpy(),
                pv_capacity_mw=cov.pv_mw.to_numpy(),
                pv_effective_mw=p_eff,
                mean_residual_mw=rbar,
                residual_to_level=rbar / np.where(Lv > 0, Lv, np.nan),
                negative_hour_share=neg,
                reference=[k in set(refs) for k in keys],
                klass=klass,
                mean_net_mw=net.mean(1),
                mean_gross_mw=gross.mean(1),
                mean_pv_mw=PV.mean(1),
            )
        )
        info = dict(
            area=area,
            substations=len(keys),
            class1=int((klass == 1).sum()),
            references=len(refs),
            balance_substations=len(balance),
            covered_share=float(covered.mean()),
            visible_share=vis,
            commercial_weight=w_com,
            effective_pv_mw=float(p_eff.sum()),
            area_pv_mean_mw=float(profile.mean()),
        )
        return dict(keys=keys, net=net, gross=gross, pv=PV, table=table, chosen=chosen, info=info)

    def predict(self, X: Features) -> pd.DataFrame:
        """The hourly estimate of every area in `X.hourly` (schemas.HOURLY_ESTIMATE)."""
        lev, _, _ = self.levels(X)
        frames = [hourly_frame(area, self.estimate_area(X, lev, area)) for area in X.hourly]
        out = frames[0] if len(frames) == 1 else pd.concat(frames, ignore_index=True)
        return schemas.HOURLY_ESTIMATE.validate(out)


def hourly_frame(area: str, r: dict) -> pd.DataFrame:
    """One area's hourly rows, substations in key order, MW rounded to 1 kW."""
    keys = r["keys"]
    order = np.argsort(np.array(keys, dtype=object), kind="mergesort")
    n, H = len(keys), len(HOURS)
    klass = r["table"].klass.to_numpy()[order]
    return pd.DataFrame(
        {
            "utility": np.full(n * H, area, dtype=object),
            "substation": np.repeat(np.array(keys, dtype=object)[order], H),
            "hour": np.tile(HOURS.to_numpy(), n),
            "net_load_mw": np.round(r["net"][order], OUTPUT_DECIMALS).ravel(),
            "gross_demand_mw": np.round(r["gross"][order], OUTPUT_DECIMALS).ravel(),
            "pv_mw": np.round(r["pv"][order], OUTPUT_DECIMALS).ravel(),
            "class": np.repeat(klass, H).astype(np.int8),
        }
    )
