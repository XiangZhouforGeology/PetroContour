"""One calculation contract for the editable project, the result viewer and exports."""

from collections import Counter
from dataclasses import asdict, dataclass, replace
import math

import numpy as np

from . import __version__
from .core import Analysis, Grain, analyze
from .csd import _planes, _profile_factors, calculate_csd, fit_shape, normalized_shape, shape_stability
from .csd_inputs import from_analysis
from .project import Project


@dataclass(frozen=True)
class Results:
    project: Project
    grains: tuple[Grain, ...]
    analysis: Analysis
    rows: list
    metadata: dict
    note: str


def scoped_grains(project):
    selected = set(project.options.categories)
    return tuple(g for g in project.grains if (not selected or g.category in selected)
                 and (not project.options.confirmed_only or g.confirmed))


def measure(grains, size, roi, calibration, *, cache=None):
    # Review status belongs to the project. Inclusion here is an explicit calculation choice.
    if cache is not None:
        return cache.measure_all(grains, size, roi, calibration)
    return analyze(*size, grains, roi, calibration, include_pending=True)


def _profile(axes, observed):
    short, inter, long = normalized_shape(axes)
    height, _, ratios = _profile_factors((short, inter, long), _planes(1024))
    distribution = np.histogram(ratios, bins=25, range=(0, 1), weights=height)[0] / height.sum()
    variance = np.sum((observed - observed.mean()) ** 2)
    return {
        "axes": [1.0, inter / short, long / short], "s_i": short / inter, "i_l": inter / long,
        "frequency": distribution.tolist(),
        "frequency_r_squared": float(1 - np.sum((observed - distribution) ** 2) / variance)
        if variance > 1e-14 else None,
    }


def shape_report(measurements, axes=()):
    complete = [m for m in measurements if m.status == "complete"]
    if not complete:
        return None
    ratios = np.array([m.minor / m.major for m in complete])
    best, candidates = fit_shape(ratios)
    observed, edges = np.histogram(ratios, bins=25, range=(0, 1))
    frequencies = observed / len(ratios)
    profiles = [dict(_profile(c["axes_short_intermediate_long"], frequencies), distance=c["cdf_distance"])
                for c in candidates]
    return {
        "n": len(complete), "observed": frequencies.tolist(), "edges": edges.tolist(),
        "applied": _profile(axes or best, frequencies), "fixed": bool(axes),
        "candidates": profiles, "ranking": "ascending maximum CDF distance, 101 thresholds",
        "frequency_score": "1 - SSE/SST in 25 uniform minor/major bins (undefined for flat frequencies)",
        "orientation_samples": 1024,
        "stability": shape_stability(ratios), "resampling": {"seed": 2741, "draws": 256, "unit": "section"},
    }


def _size_groups(measurements, scale):
    # Independent population fits for up to four contiguous size ranges. Ties stay together.
    complete = [m for m in measurements if m.status == "complete"]
    if not complete:
        return []
    lengths = np.array([m.major for m in complete])
    limits = np.unique(np.quantile(lengths, [0.25, 0.5, 0.75], method="higher"))
    groups = []
    for indexes in np.split(np.argsort(lengths), np.unique(np.searchsorted(np.sort(lengths), limits))):
        if len(indexes) == 0:
            continue
        best, top = fit_shape([complete[i].minor / complete[i].major for i in indexes])
        groups.append({"min_major": float(lengths[indexes].min()), "max_major": float(lengths[indexes].max()),
                       "unit": scale, "n": len(indexes), "axes": [v / best[0] for v in best],
                       "s_i": best[0] / best[1], "i_l": best[1] / best[2], "distance": top[0]["cdf_distance"]})
    return groups


def compute_results(project, size, *, cache=None, bootstrap=256):
    from .progress import report
    project = replace(project, grains=list(project.grains))
    grains = scoped_grains(project)
    if not grains:
        raise ValueError("当前范围没有颗粒。请选择有颗粒的类别，或取消“仅已确认”。")
    analysis = measure(grains, size, project.roi, project.calibration, cache=cache)
    report("统计颗粒分布")
    summary = analysis.summary
    unreviewed = sum(not g.confirmed for g in grains)
    options = project.options
    sample = analysis.measurements
    note = ""
    warnings = []
    settings = project.segmentation
    if settings.get("excluded_by_capacity"):
        warnings.append(
            f"自动分割的最小面积从 {settings['initial_min_area_px']} 调至 {settings['min_area_px']} px²，"
            f"另有 {settings['excluded_by_capacity']:,} 个较小候选未纳入。"
            "这会影响小粒径分布。可缩小分析区，或用“按明暗或颜色分割”指定最小面积。"
        )
    if unreviewed:
        warnings.append(f"试算含 {unreviewed} 个待复核轮廓。颗粒边界及类别仍需核对。")
    if any(g.polygon.islands for g in grains):
        warnings.append("分离片段按同一颗粒计数，间隙不计面积。等效轴长和方向受各片段间距影响。")
    if not math.isclose(sum(m.area or 0 for m in analysis.measurements), summary.target_area, rel_tol=1e-10):
        warnings.append("存在重叠轮廓。面积占比按并集统计，粒径按轮廓计数，请检查重复颗粒。")
    groups, means = [], {}
    if options.groups:
        from .shape_groups import mean_grays, partition_shapes

        if any(r.gray for r in options.groups):
            means = mean_grays(project, grains, size)
        groups = partition_shapes(options.groups, grains, means, options.axes)
    elif len({g.category for g in grains}) > 1:
        warnings.append("所选多个类别合并为一个总体拟合，混合晶形可能影响校正。")
    rows, metadata = [], {}
    if not summary.complete_count:
        note = "没有完整颗粒。触边颗粒只计区内面积，请检查分析区或分割。"
    elif not project.calibration:
        note = "尚未标定。可查看像素测量和轴比，请返回原图标定实际长度后计算 CSD。"
    else:
        try:
            report("计算晶体粒度分布")
            data = from_analysis(analysis, name=project.specimen or project.image_path.stem)
            data = replace(data, source=project.image_path.name, warnings=())
            if options.edges:
                included = {g.grain_id for g in data.grains if options.edges[0] <= g.major_mm <= options.edges[-1]}
                sample = [m for m in sample if m.grain_id in included]
            if groups:
                from .group_csd import grouped_csd
                rows, metadata = grouped_csd(data, groups, edges=options.edges or None,
                                             bins_per_decade=options.bins, bootstrap=bootstrap)
            else:
                rows, metadata = calculate_csd(data, shape=options.axes or "auto", bins_per_decade=options.bins,
                                               edges=options.edges or None, bootstrap=bootstrap)
        except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
            note = f"本次 CSD 未生成。{exc}"
    volume = metadata.get("total_modeled_volume_fraction")
    shape = populations = None
    if groups:
        complete = {m.grain_id: m for m in analysis.measurements if m.status == "complete"}
        in_range = {m.grain_id for m in sample if m.status == "complete"}
        for group in groups:
            subset = [complete[k] for k in group["ids"] if k in in_range]
            count = sum(k in complete for k in group["ids"])
            group.setdefault("rows", [])
            info = group.setdefault("metadata", {})
            info.update(complete_count=count, shape_report=shape_report(subset, group["axes"]),
                        size_groups=_size_groups(subset, summary.unit), summary={"unit": summary.unit},
                        csd_unavailable=note or ("该组没有入档截面。" if count else "该组没有完整颗粒。"))
            if group["rows"]:
                info["csd_unavailable"] = ""
        metadata.update(shape_groups=groups, gray_means=means,
                        assignment_priority=["manual", "mean_gray", "category", "default"])
    else:
        shape = shape_report(sample, options.axes)
        populations = _size_groups(sample, summary.unit)
    metadata.update(
        petrocontour_version=__version__,
        input={"kind": "project", "name": project.image_path.name, "sha256": project.sha256,
               "specimen": project.specimen, "target": project.target, "illumination": project.illumination,
               "targets": list(project.targets),
               "photo_dimensions_px": list(size), "segmentation": project.segmentation,
               "calibration": asdict(project.calibration) if project.calibration else None},
        options=asdict(options), categories=dict(Counter(g.category for g in grains)),
        multipart_grains={g.id: len(g.polygon.parts) for g in grains if g.polygon.islands},
        pending_in_scope=unreviewed, excluded_by_scope=len(project.grains) - len(grains),
        area_fraction=summary.area_fraction, summary=asdict(summary),
        volume_minus_area_pp=(volume - summary.area_fraction) * 100 if volume is not None else None,
        shape_report=shape, size_groups=populations,
        warnings=warnings + metadata.get("warnings", []), csd_unavailable=note,
    )
    return Results(project, grains, analysis, rows, metadata, note)
