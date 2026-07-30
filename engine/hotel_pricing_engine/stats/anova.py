"""
ANOVA para separar factores que impulsan los ingresos de los incidentales.
Fiel al TFM: valores p y tamanos del efecto (eta cuadrado).
"""
from __future__ import annotations
import pandas as pd
from scipy import stats


def anova_effect(df: pd.DataFrame, factor_col: str, target_col: str) -> dict:
    groups = [g[target_col].dropna().values for _, g in df.groupby(factor_col) if len(g) > 1]
    if len(groups) < 2:
        return {"factor": factor_col, "p_value": None, "eta_sq": None, "significant": False}

    f_stat, p_value = stats.f_oneway(*groups)

    grand_mean = df[target_col].mean()
    ss_between = sum(len(g) * (g.mean() - grand_mean) ** 2 for g in groups)
    ss_total = sum((df[target_col] - grand_mean) ** 2)
    eta_sq = ss_between / ss_total if ss_total > 0 else 0.0

    return {
        "factor": factor_col,
        "f_stat": f_stat,
        "p_value": p_value,
        "eta_sq": eta_sq,
        "significant": p_value < 0.05,
    }


def rank_factors(df: pd.DataFrame, factor_cols: list[str], target_col: str) -> pd.DataFrame:
    results = [anova_effect(df, f, target_col) for f in factor_cols]
    return pd.DataFrame(results).sort_values("eta_sq", ascending=False)
