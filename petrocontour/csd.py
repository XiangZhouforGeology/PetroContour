"""Discrete stereological unfolding from planar sections of similar ellipsoids."""

import math
from functools import lru_cache

import numpy as np


METHOD = "isotropic_similar_ellipsoid_v1"
REFERENCES = (
    "https://doi.org/10.2307/2332027",
    "https://pmc.ncbi.nlm.nih.gov/articles/PMC4890128/",
    "https://mdhiggins.ca/csdcorrections.html",
)


def normalized_shape(shape):
    """Interpret three finite, positive axes in short/intermediate/long order."""
    parts = np.asarray(shape, dtype=float)
    if parts.shape != (3,) or not np.isfinite(parts).all() or (parts <= 0).any() or (np.diff(parts) < 0).any():
        raise ValueError("晶体轴比应为从小到大的三项正数（短轴:中轴:长轴）。")
    return tuple(float(value) for value in parts / parts[-1])


def _planes(count):
    # Equal-area Fibonacci directions and an orthonormal basis for each cut.
    index = np.arange(count, dtype=float)
    z = 1 - 2 * (index + 0.5) / count
    phi = math.pi * (3 - math.sqrt(5)) * index
    cx, sy = np.cos(phi), np.sin(phi)
    radial = np.sqrt(1 - z ** 2)
    normals = np.stack((radial * cx, radial * sy, z), axis=1)
    tangent = np.stack((-sy, cx, np.zeros_like(z)), axis=1)
    meridian = np.stack((-z * cx, -z * sy, radial), axis=1)
    return normals, tangent, meridian


def _profile_factors(shape, planes):
    normals, tangent, meridian = planes
    axes = np.asarray(shape)
    height = np.sqrt((normals ** 2) @ (axes ** 2))
    inverse = axes ** -2
    q1 = (tangent ** 2) @ inverse
    q2 = (meridian ** 2) @ inverse
    cross = (tangent * meridian) @ inverse
    separation = np.hypot(q1 - q2, 2 * cross)
    large = (q1 + q2 + separation) / 2
    # det(Q)/largest eigenvalue avoids subtracting very unequal eigenvalues.
    small = ((normals ** 2) @ (np.prod(inverse) / inverse)) / large
    return height, np.minimum(1, small ** -0.5), np.minimum(1, np.sqrt(small / large))


@lru_cache(maxsize=1)
def _shape_grid():
    thresholds = np.linspace(0, 1, 101)
    planes = _planes(1024)
    grid = np.linspace(0.2, 1.0, 9)
    models = []
    for short_index, short in enumerate(grid):
        for inter in grid[short_index:]:
            axes = (float(short), float(inter), 1.0)
            height, _, aspect = _profile_factors(axes, planes)
            order = np.argsort(aspect)
            cdf = np.r_[0.0, np.cumsum(height[order]) / height.sum()]
            model = cdf[np.searchsorted(aspect[order], thresholds, side="right")]
            models.append((axes, model))
    # Reverse lexicographic order preserves the original, deterministic tie break.
    axes, curves = zip(*reversed(models))
    return thresholds, axes, np.asarray(curves)


def fit_shape(ratios):
    """Fit a fixed grid of ellipsoid shapes to planar minor/major CDF."""
    values = np.asarray(ratios, dtype=float)
    if values.ndim != 1 or not len(values) or not np.isfinite(values).all() or (values <= 0).any() or (values > 1).any():
        raise ValueError("估算晶体形态需要有效的逐粒短轴/长轴比。")
    thresholds, axes, curves = _shape_grid()
    observed = np.searchsorted(np.sort(values), thresholds, side="right") / len(values)
    scores = np.max(np.abs(curves - observed), axis=1)
    order = np.argsort(scores, kind="stable")
    top = [{"axes_short_intermediate_long": axes[i], "cdf_distance": float(scores[i])} for i in order[:5]]
    return axes[order[0]], top


def shape_stability(ratios):
    """Refit resampled empirical CDFs on the same grid. Counts are sufficient statistics."""
    thresholds, axes, curves = _shape_grid()
    counts = np.diff(np.r_[0, np.searchsorted(np.sort(ratios), thresholds, side="right")])
    if counts.sum() != len(ratios) or len(ratios) < 2:
        return []
    draws = np.random.default_rng(2741).multinomial(len(ratios), counts / len(ratios), size=256)
    samples = draws.cumsum(axis=1) / len(ratios)
    # Keep the same bootstrap draws and tie order without allocating two
    # full (draws, shapes, thresholds) arrays at once.
    wins = np.zeros(len(axes), dtype=np.int64)
    for start in range(0, len(samples), 16):
        diff = curves[None, :, :] - samples[start:start+16, None, :]
        np.abs(diff, out=diff)
        distance = diff.max(axis=2)
        wins += np.bincount(np.argmin(distance, axis=1), minlength=len(axes))
    summary = []
    for i in np.argsort(-wins, kind="stable"):
        if wins[i]:
            s, mid, long = axes[i]
            summary.append({"axes": [1.0, mid/s, long/s], "s_i": s/mid, "i_l": mid/long,
                            "wins": int(wins[i]), "fraction": float(wins[i] / len(draws))})
    return summary


def _primitive(diameter, limit):
    """Integral of sqrt(D²−a²) restricted to D>a."""
    zero = limit == 0
    safe_limit = np.where(zero, 1, limit)
    root = np.sqrt(np.maximum(diameter ** 2 - limit ** 2, 0))
    integral = (diameter * root - limit ** 2 * np.arccosh(np.maximum(1, diameter / safe_limit))) / 2
    return np.where(zero, diameter ** 2 / 2, np.where(diameter > limit, integral, 0.0))


def _checked_edges(edges):
    bounds = np.asarray(edges, dtype=float)
    if (bounds.ndim != 1 or not 3 <= len(bounds) <= 65 or not np.isfinite(bounds).all()
            or bounds[0] < 0 or (np.diff(bounds) <= 0).any()):
        raise ValueError("需要 2–64 个分档，且边界为有限且严格递增的非负长度。")
    return bounds


def section_kernel(edges, shape=(1, 1, 1), orientation_samples=2048):
    """Map true number per volume in each class to intersections per area.

    For a given plane normal and actual longest diameter D, the intercepted
    length a is at most D times the central-profile factor m. An intersected
    plane has a uniform offset across the caliper height. The contribution
    above a is proportional to sqrt(D²-(a/m)²). Integrating this term over
    true diameter within each bin makes the spherical case analytic.
    """
    bounds = _checked_edges(edges)
    axes = normalized_shape(shape)
    if axes == (1.0, 1.0, 1.0):
        height = np.array([1.0])
        major = np.array([1.0])
    else:
        if type(orientation_samples) is not int or orientation_samples < 32:
            raise ValueError("椭球模型至少需要 32 个取向样点。")
        caliper, major, _ = _profile_factors(axes, _planes(orientation_samples))
        height = caliper / orientation_samples
    limit = bounds[:, None] / major
    by_edge = np.asarray([_primitive(value, limit) @ height for value in bounds])
    # First difference integrates over each true bin. The second selects each profile bin.
    matrix = -np.diff(np.diff(by_edge, axis=0), axis=1).T / np.diff(bounds)
    matrix = np.maximum(np.triu(matrix), 0)
    if not np.isfinite(matrix).all() or (matrix.diagonal() <= 0).any():
        raise ValueError("分档过细或晶体过于细长，当前椭球模型无法稳定求解。请调整分档或模型参数。")
    return matrix


def unfold(observed_per_area, kernel):
    """Strip contributions of larger bins; flag infeasible negative bins."""
    measured = np.asarray(observed_per_area, dtype=float)
    if measured.shape[-1] != len(kernel) or not np.isfinite(measured).all() or (measured < 0).any():
        raise ValueError("分档计数无效。")
    corrected = np.zeros_like(measured)
    clipped = np.zeros_like(measured, dtype=bool)
    for index in range(len(kernel) - 1, -1, -1):
        predicted_larger = corrected[..., index + 1:] @ kernel[index, index + 1:]
        residual = measured[..., index] - predicted_larger
        clipped[..., index] = residual < -1e-12 * np.maximum(1, measured[..., index])
        corrected[..., index] = np.maximum(residual, 0) / kernel[index, index]
    return corrected, clipped


def _log_edges(major, bins_per_decade):
    if type(bins_per_decade) is not int or not 1 <= bins_per_decade <= 16:
        raise ValueError("每十倍尺寸分档数应为 1 到 16 之间的整数。")
    first = math.floor(math.log10(float(major.min())) * bins_per_decade)
    last = max(first + 2, math.floor(math.log10(float(major.max())) * bins_per_decade) + 1)
    if last - first > 64:
        raise ValueError("自动分档超过 64 档。请选择较粗分档或限定测量尺寸范围。")
    bounds = np.power(10.0, np.arange(first, last + 1) / bins_per_decade)
    bounds[0] = min(bounds[0], major.min())
    bounds[-1] = max(bounds[-1], major.max())
    return bounds


def _fit_curve(midpoints, density, counts):
    eligible = np.flatnonzero((counts >= 3) & (density > 0))
    if len(eligible) < 3:
        return None
    runs = np.split(eligible, np.where(np.diff(eligible) != 1)[0] + 1)
    # Select by continuity and observed support, never by the highest apparent R².
    used = max(runs, key=lambda indices: (len(indices), counts[indices].sum()))
    if len(used) < 3:
        return None
    x, y, w = midpoints[used], np.log(density[used]), counts[used].astype(float)
    xc = x - np.average(x, weights=w)
    yc = y - np.average(y, weights=w)
    ssx, ssy = np.dot(w, xc ** 2), np.dot(w, yc ** 2)
    if ssx <= 0:
        return None
    slope = float(np.dot(w, xc * yc) / ssx)
    intercept = float(np.average(y, weights=w) - slope * np.average(x, weights=w))
    residual = y - (slope * x + intercept)
    r2 = None if ssy == 0 else float(1 - np.dot(w, residual ** 2) / ssy)
    return {
        "slope": slope, "intercept": intercept, "r_squared": r2,
        "size_range_mm": [float(x.min()), float(x.max())],
        "bin_indices": (used + 1).tolist(), "weights": "observed_count",
        "characteristic_length_mm": -1 / slope if slope < 0 else None,
    }


def calculate_csd(data, *, shape="auto", edges=None, bins_per_decade=4, bootstrap=256, _pool=None):
    """Return paper-table rows and provenance using a fixed, explicit model."""
    major = np.array([g.major_mm for g in data.grains], dtype=float)
    minor = np.array([g.minor_mm for g in data.grains], dtype=float)
    area = float(data.effective_area_mm2)
    if not len(major) or not np.isfinite(major).all() or not np.isfinite(minor).all() or (minor <= 0).any() or (major < minor).any():
        raise ValueError("晶体长、短轴须为有效正长度，且短轴不大于长轴。")
    if not math.isfinite(area) or area <= 0:
        raise ValueError("需要已标定且为正数的有效分析面积。")
    if type(bootstrap) is not int or (bootstrap != 0 and not 40 <= bootstrap <= 10_000):
        raise ValueError("自助重复次数应为 40 到 10000 之间的整数，或使用 0 关闭区间。")
    bounds = _log_edges(major, bins_per_decade) if edges is None else _checked_edges(edges)
    inside = (major >= bounds[0]) & (major <= bounds[-1])
    if not inside.any():
        raise ValueError("没有测量落在指定尺寸分档内。")
    counts = np.histogram(major[inside], bounds)[0]
    widths = np.diff(bounds)
    midpoints = bounds[:-1] + widths / 2
    candidates = []
    if isinstance(shape, str) and shape == "auto":
        axes, candidates = fit_shape(minor[inside] / major[inside])
        shape_source = "best candidate from intersection-weighted aspect-ratio CDF"
    elif isinstance(shape, str) and shape == "sphere":
        axes, shape_source = (1.0, 1.0, 1.0), "explicit sphere"
    else:
        axes, shape_source = normalized_shape(shape), "explicit ellipsoid axes"
    kernel = section_kernel(bounds, axes)
    corrected, clipped = unfold(counts / area, kernel)
    density = corrected / widths
    expected = kernel @ corrected * area
    volume_by_bin = (math.pi / 6) * axes[0] * axes[1] * corrected * (bounds[1:] ** 4 - bounds[:-1] ** 4) / (4 * widths)
    if bootstrap:
        rng = np.random.default_rng(1729) if _pool is None else _pool[0]
        simulated_counts = rng.poisson(counts, size=(bootstrap, len(counts)))
        draws, _ = unfold(simulated_counts / area, kernel)
        if _pool is not None:
            _pool[1][:] += draws / widths
        interval = np.quantile(draws / widths, (0.025, 0.975), axis=0)
    else:
        interval = None
    fit = _fit_curve(midpoints, density, counts)
    warnings = list(data.warnings)
    if len(major[inside]) < 100:
        warnings.append("有效颗粒少于 100 个。细分档与三轴比可能不稳定。")
    if candidates and axes[0] == 0.2:
        warnings.append("自动晶形落在候选网格的短轴下限 0.2，三轴比估计对候选范围敏感。")
    if not inside.all():
        warnings.append("指定分档外存在截面。上限之外的晶体可能向较小分档贡献截面。")
        if candidates:
            warnings.append("自动晶形仅使用入档截面，粒径筛选会改变截面轴比的分布。")
    if clipped.any():
        warnings.append("部分分档被较大晶体的预计截面完全解释。该档校正量置零，保留不匹配标记。")
    if fit is None:
        warnings.append("未找到至少三个连续的有效回归分档。表和曲线保留，斜率与截距留空。")
    condition = float(np.linalg.cond(kernel))
    if not math.isfinite(condition):
        raise ValueError("当前分档下的立体校正矩阵不可逆。")
    if condition > 10_000:
        warnings.append("立体校正矩阵对计数扰动敏感。相邻档和极端尺寸需复核。")
    if float(volume_by_bin.sum()) > 1:
        warnings.append("模型估算的体积占比超过 100%，需要复核输入面积、颗粒与晶形假设。")
    reconstruction_l1 = float(np.abs(expected - counts).sum())
    if reconstruction_l1 / counts.sum() > 0.1:
        warnings.append("模型反算分档与观测的绝对计数差合计超过观测总数的 10%。")
    if getattr(data, "roundness", None) is not None or getattr(data, "fabric", None) is not None:
        warnings.append("来源文件携带的圆度或组构参数随元数据保留。当前模型假设椭球随机取向。")
    warnings.append("反演上限取末档边界。计数区间以固定晶形和分档为条件，观测计数为零的分档留空。")
    rows = [
        {
            "lower_mm": float(bounds[i]), "upper_mm": float(bounds[i + 1]),
            "midpoint_mm": float(midpoints[i]), "observed_count": int(counts[i]),
            "observed_per_mm2": float(counts[i] / area), "corrected_per_mm3": float(corrected[i]),
            "population_density_per_mm4": float(density[i]),
            "ln_population_density": math.log(density[i]) if density[i] > 0 else None,
            "lower95_per_mm4": None if interval is None or counts[i] == 0 else float(interval[0, i]),
            "upper95_per_mm4": None if interval is None or counts[i] == 0 else float(interval[1, i]),
            "reconstructed_count": float(expected[i]),
            "modeled_volume_fraction": float(volume_by_bin[i]),
            "status": "overcorrected" if clipped[i] else ("empty" if density[i] == 0 else ("low_count" if counts[i] < 3 else "ok")),
        }
        for i in range(len(counts))
    ]
    metadata = {
        "name": data.name, "source": data.source, "method": METHOD, "references": REFERENCES,
        "effective_area_mm2": area, "grain_count": len(major), "included_count": int(counts.sum()),
        "source_pixel_size_mm": getattr(data, "pixel_size_mm", None),
        "excluded_below": int(np.count_nonzero(major < bounds[0])),
        "excluded_above": int(np.count_nonzero(major > bounds[-1])),
        "model": {
            "section": "zero-thickness planar section", "orientation": "isotropic",
            "shape": axes, "shape_order": "short:intermediate:long (long = 1)",
            "shape_source": shape_source, "shape_candidates": candidates,
            "shape_fit_grid": {"min_axis_ratio": 0.2, "ratio_step": 0.1, "uses_only_in_range_sections": True}
            if candidates else None,
            "orientation_samples": 1 if axes == (1.0, 1.0, 1.0) else 2048,
            "source_shape": getattr(data, "shape", None), "source_roundness": getattr(data, "roundness", None),
            "source_fabric": getattr(data, "fabric", None),
            "source_orientation": getattr(data, "orientation", None),
            "size_coordinate": "3D longest diameter", "within_bin_distribution": "uniform in diameter",
        },
        "fit": fit, "bin_edges_mm": bounds.tolist(),
        "kernel_condition_number": condition,
        "reconstructed_count_l1_difference": reconstruction_l1,
        "reconstructed_count_l1_fraction": reconstruction_l1 / int(counts.sum()),
        "count_intervals": {"method": "plug-in Poisson bootstrap conditional on shape and binning",
                            "draws": bootstrap, "seed": 1729, "empty_observed_bins": "unreported"},
        "total_modeled_volume_fraction": float(volume_by_bin.sum()), "warnings": warnings,
    }
    return rows, metadata
