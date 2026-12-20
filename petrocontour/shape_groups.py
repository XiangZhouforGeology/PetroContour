"""Persistent crystal-shape rules. Every in-scope grain has exactly one owner."""

from dataclasses import dataclass, replace
import math


def checked_axes(values):
    if not isinstance(values, (tuple, list)) or (values and (
            len(values) != 3 or any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
            or not 0 < values[0] <= values[1] <= values[2] <= values[0] * 100)):
        raise ValueError("请填写短轴 ≤ 中轴 ≤ 长轴的三项正数，长短比不超过 100。")
    return tuple(values)


@dataclass(frozen=True)
class ShapeGroup:
    name: str
    axes: tuple = ()
    category: str = ""
    gray: tuple = ()
    ids: tuple = ()

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 100:
            raise ValueError("晶形组名称应为 1 到 100 个字符。")
        if (not isinstance(self.category, str) or not isinstance(self.ids, (tuple, list))
                or not isinstance(self.gray, (tuple, list))
                or sum(map(bool, (self.category, self.gray, self.ids))) != 1):
            raise ValueError("一个晶形组只能使用一种分组依据。")
        if self.gray and (len(self.gray) != 2 or
                          any(type(v) not in (int, float) or not math.isfinite(v) for v in self.gray)
                          or self.gray[0] >= self.gray[1]):
            raise ValueError("灰度下限必须小于上限。区间含下限，不含上限。")
        if any(not isinstance(v, str) or not v for v in self.ids):
            raise ValueError("手选晶形组中的颗粒编号无效。")
        object.__setattr__(self, "axes", checked_axes(self.axes))
        object.__setattr__(self, "gray", tuple(self.gray))
        object.__setattr__(self, "ids", tuple(dict.fromkeys(self.ids)))
        object.__setattr__(self, "name", self.name.strip())

    @property
    def description(self):
        if self.ids:
            return f"手选 {len(self.ids)} 颗"
        if self.gray:
            return f"{self.gray[0]:g} ≤ 平均灰度 < {self.gray[1]:g}"
        return f"类别 · {self.category}"


def checked_groups(groups):
    if not isinstance(groups, (list, tuple)):
        raise ValueError("晶形分组格式无效。")
    rules = []
    names, categories, ids = {"其余颗粒"}, set(), set()
    for item in groups:
        if isinstance(item, dict):
            try:
                item = ShapeGroup(**item)
            except TypeError as error:
                raise ValueError("工程中的晶形组字段不完整或无法识别。") from error
        if not isinstance(item, ShapeGroup):
            raise ValueError("晶形分组格式无效。")
        if item.name in names:
            raise ValueError(f"请更换重复或保留的组名「{item.name}」。")
        if item.category and item.category in categories:
            raise ValueError("同一类别只能设置一组晶形。")
        if ids.intersection(item.ids):
            raise ValueError("手选组中存在重复颗粒。请先移除原分组。")
        names.add(item.name)
        categories.add(item.category)
        ids.update(item.ids)
        rules.append(item)
    bands = sorted(r.gray for r in rules if r.gray)
    if any(lo < end for (_, end), (lo, _) in zip(bands, bands[1:])):
        raise ValueError("平均灰度区间不能重叠。相邻区间可以共用一个端点。")
    return tuple(rules)


def update_manual_groups(project, *, parent=None, children=()):
    """Remove obsolete identifiers and give split fragments their parent's rule."""
    groups = project.options.groups
    if not any(r.ids for r in groups):
        return
    live = {g.id for g in project.grains}
    updated = []
    for rule in groups:
        if not rule.ids:
            updated.append(rule)
            continue
        ids = tuple(k for k in rule.ids if k in live)
        if parent in ids:
            ids += tuple(children)
        if ids:
            updated.append(replace(rule, ids=ids))
    if tuple(updated) != groups:
        project.options = replace(project.options, groups=tuple(updated))


def mean_grays(project, grains, size):
    """Use original (including high-bit-depth) intensities inside each ROI-clipped mask."""
    import numpy as np
    from .core import _mask
    from .gray_sampling import open_gray
    from .project import photo_sha256
    from .review_masks import review_roi_mask

    if project.sha256 and photo_sha256(project.image_path) != project.sha256:
        raise ValueError("原图已变化，无法按平均灰度分组。请重新关联原图。")
    pixels = open_gray(project.image_path)
    if pixels.shape != (size[1], size[0]):
        raise ValueError("原图尺寸不一致，无法按平均灰度分组。")
    roi = review_roi_mask(*size, project.roi) if project.roi else None
    means = {}
    for g in grains:
        x, y, mask = _mask(g.polygon, *size)
        rect = np.s_[y:y+mask.shape[0], x:x+mask.shape[1]]
        if roi is not None:
            mask = mask & roi[rect]
        values = pixels[rect][mask]
        if values.size:
            value = float(values.mean(dtype=np.float64))
            if not math.isfinite(value):
                raise ValueError(f"{g.id} 覆盖了非有限灰度值。请检查原图。")
            means[g.id] = value
    return means


def partition_shapes(rules, grains, means, default_axes=()):
    by_id = {k: i for i, rule in enumerate(rules) for k in rule.ids}
    by_category = {r.category: i for i, r in enumerate(rules) if r.category}
    bands = [(r.gray, i) for i, r in enumerate(rules) if r.gray]
    parts = [dict(name=r.name, source=r.description, axes=r.axes, ids=[]) for r in rules]
    parts.append(dict(name="其余颗粒", source="默认晶形", axes=default_axes, ids=[]))
    for grain in grains:
        index = by_id.get(grain.id)
        if index is None and grain.id in means:
            level = means[grain.id]
            index = next((i for (lo, hi), i in bands if lo <= level < hi), None)
        if index is None:
            index = by_category.get(grain.category, -1)
        parts[index]["ids"].append(grain.id)
    if not parts[-1]["ids"]:
        parts.pop()
    return parts
