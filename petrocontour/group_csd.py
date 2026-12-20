"""Separate stereological corrections on one shared grid and one effective area."""

from dataclasses import replace
import math

import numpy as np

from .csd import REFERENCES, _checked_edges, _fit_curve, _log_edges, calculate_csd


def grouped_csd(data, groups, *, edges=None, bins_per_decade=4, bootstrap=256):
    if type(bootstrap) is not int or (bootstrap != 0 and not 40 <= bootstrap <= 10000):
        raise ValueError("自助重复次数应为 40 到 10000 之间的整数，或使用 0 关闭区间。")
    major = np.array([g.major_mm for g in data.grains])
    if not len(major):
        raise ValueError("没有完整颗粒。")
    bounds = _log_edges(major, bins_per_decade) if edges is None else _checked_edges(edges)
    index = {g.grain_id: g for g in data.grains}
    draws = np.zeros((bootstrap, len(bounds)-1))
    used = set()
    calculated = []
    for index_in_project, group in enumerate(groups):
        members = tuple(index[k] for k in group["ids"] if k in index)
        used.update(g.grain_id for g in members)
        if not any(bounds[0] <= g.major_mm <= bounds[-1] for g in members):
            continue
        # Preserve the photograph's effective area, including for manual selections.
        subset = replace(data, name=group["name"], grains=members, warnings=())
        seed = 1729 + index_in_project
        rows, meta = calculate_csd(subset, shape=group["axes"] or "auto", edges=bounds,
                                   bootstrap=bootstrap, _pool=(np.random.default_rng(seed), draws))
        meta["count_intervals"]["seed"] = seed
        calculated.append((group, rows, meta))
    if used != index.keys() or sum(sum(k in index for k in g["ids"]) for g in groups) != len(index):
        raise ValueError("晶形分组中有重复或遗漏的完整颗粒。")
    if not calculated:
        raise ValueError("没有测量落在指定尺寸分档内。")
    # Bootstrap draws are independent between populations. Add draws before taking quantiles.
    interval = np.quantile(draws, (0.025, 0.975), axis=0) if bootstrap else None
    rows = []
    for i, parts in enumerate(zip(*(part for _, part, _ in calculated))):
        row = dict(parts[0])
        for key in ("observed_count", "observed_per_mm2", "corrected_per_mm3",
                    "population_density_per_mm4", "reconstructed_count", "modeled_volume_fraction"):
            row[key] = sum(part[key] for part in parts)
        n, density = row["observed_count"], row["population_density_per_mm4"]
        row["ln_population_density"] = math.log(density) if density > 0 else None
        row["lower95_per_mm4"] = float(interval[0, i]) if bootstrap and n else None
        row["upper95_per_mm4"] = float(interval[1, i]) if bootstrap and n else None
        clipped = any(part["status"] == "overcorrected" for part in parts)
        row["status"] = ("overcorrected" if clipped and not density else "empty" if not density
                         else "low_count" if n < 3 else "ok")
        rows.append(row)
    counts = np.array([r["observed_count"] for r in rows])
    density = np.array([r["population_density_per_mm4"] for r in rows])
    fit = _fit_curve((bounds[:-1]+bounds[1:])/2, density, counts)
    volume = sum(r["modeled_volume_fraction"] for r in rows)
    residual = sum(abs(r["observed_count"]-r["reconstructed_count"]) for r in rows)
    warnings = list(data.warnings)
    if volume > 1:
        warnings.append("各组模型体积占比之和超过 100%，请检查轮廓重叠、有效面积和晶形设置。")
    if fit is None:
        warnings.append("合计曲线的有效连续分档不足，未拟合直线。")
    if len(calculated) < len(groups):
        warnings.append("部分组没有可入档的完整颗粒。详见各组结果。")
    if any(m["included_count"] < 100 for _, _, m in calculated):
        warnings.append("部分组的入档颗粒少于 100 颗，拟合晶形及分档结果可能不稳定。")
    if any(m["excluded_below"] or m["excluded_above"] for _, _, m in calculated):
        warnings.append("指定分档外存在截面，超出上限的晶体可能向较小分档贡献截面。")
    if any(r["status"] == "overcorrected" for _, part, _ in calculated for r in part):
        warnings.append("个别组有校正置零的分档，请分别检查各组分箱表。")
    for group, part, meta in calculated:
        group.update(rows=part, metadata=meta)
    return rows, dict(
        name=data.name, source=data.source, method="grouped_isotropic_ellipsoids_v1", references=REFERENCES,
        effective_area_mm2=float(data.effective_area_mm2), grain_count=len(major), included_count=int(counts.sum()),
        excluded_below=int((major < bounds[0]).sum()), excluded_above=int((major > bounds[-1]).sum()),
        source_pixel_size_mm=getattr(data, "pixel_size_mm", None), fit=fit, bin_edges_mm=bounds.tolist(),
        model={"shape_source": "independent group corrections", "size_coordinate": "3D longest diameter",
               "group_count": len(calculated), "combination": "sum linear densities and volumes on shared bins"},
        reconstruction_l1_fraction=residual/int(counts.sum()), reconstructed_count_l1_difference=residual,
        count_intervals={"method": "sum of independent group Poisson draws conditional on shapes and bins",
                         "draws": bootstrap, "first_seed": 1729, "seed_step": 1, "empty_observed_bins": "unreported"},
        total_modeled_volume_fraction=volume, warnings=warnings,
    )
