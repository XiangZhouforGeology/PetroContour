"""Extract a benchmark overlay from the raster published as Yang et al. Fig. 9.

Run on the paper PDF (requires pypdf) or the original embedded 1890×2569 image.
The printed hand-traced outlines are an approximate reproduction fixture.
They carry no claim of independent mineral identification at full resolution.
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from petrocontour.core import _component_spans, _trace_spans, open_image


FIGURE_CROP = (8, 762, 584, 1317)
FIGURE_SIZE = (1890, 2569)
ORIGINAL_SIZE = (5690, 10086)
ORIGINAL_SHA256 = "1e924910835a3fbd253b975714edab659cce295b1ce9687c185e602b61bcd839"
RED_FRAME_RAW = (459, 4150, 5329, 9627)
FIGURE_FRAME = (677, 522.5, 1289, 1211)
PANEL_TO_PANORAMA = (
    (12.02088471595532, -0.010336501042691237, -697.0679963530652),
    (-0.0009291093273320933, 11.99840458463826, 3709.7286940878344),
)
SCALE_LINE = ((5363.5, 9537.5), (5631.0, 9537.5))
SCALE = 1 / 267.5
BLUE_THRESHOLD = 55
MIN_COMPONENT_AREA = 4


def load_figure(path):
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        images = PdfReader(path).pages[11].images
        figure = next(image.image for image in images if image.image.size == FIGURE_SIZE)
    else:
        with Image.open(path) as image:
            figure = image.copy()
    if figure.size != FIGURE_SIZE:
        raise ValueError(f"Expected the embedded {FIGURE_SIZE[0]} × {FIGURE_SIZE[1]} figure raster.")
    return figure.convert("RGB")


def recover_roi(rgb):
    # Closing joins the broken near-black outline at the red leader. The filters
    # together are equivalent to six iterations with a 3×3 square footprint.
    dark = np.max(rgb, axis=2) < 200
    boundary = Image.fromarray(dark.astype(np.uint8) * 255)
    boundary = boundary.filter(ImageFilter.MaxFilter(13)).filter(ImageFilter.MinFilter(13))
    # Keep other dark marks outside the outline out of the recovered region.
    filled = boundary.copy()
    ImageDraw.floodfill(filled, (0, 0), 127)
    interior = np.asarray(filled) != 127
    components = _component_spans(interior)
    area, spans = max(components, key=lambda item: item[0])
    if not 150_000 <= area <= 220_000:
        raise ValueError("Recovered Figure 9 outline is open or its dimensions are unexpected.")
    roi = np.zeros(interior.shape, dtype=bool)
    for y, left, right in spans:
        roi[y, left:right] = True
    return roi, spans


def ink_mask(rgb, roi, threshold):
    red, green, blue = np.asarray(rgb, dtype=np.int16).transpose(2, 0, 1)
    return (blue - red >= threshold) & (green - red >= 25) & (blue >= 132) & roi


def polygon_data(spans, transform):
    polygon = _trace_spans(spans, 1, 1)
    return {
        "points": [transform(x, y) for x, y in polygon.points],
        "holes": [[transform(x, y) for x, y in ring] for ring in polygon.holes],
    }


def recover(figure, source):
    photo = open_image(source)
    with Path(source).open("rb") as file:
        source_hash = hashlib.file_digest(file, "sha256").hexdigest()
    if (photo.width, photo.height) != ORIGINAL_SIZE or source_hash != ORIGINAL_SHA256:
        raise ValueError("Expected the unmodified PL29 image Panorama.jpg from the supplied archive.")
    rgb = np.asarray(figure.crop(FIGURE_CROP), dtype=np.int16)
    roi, roi_spans = recover_roi(rgb)
    rows, cols = np.nonzero(roi)
    left, right = int(cols.min()), int(cols.max()) + 1
    top, bottom = int(rows.min()), int(rows.max()) + 1
    (sx, xy, tx), (yx, sy, ty) = PANEL_TO_PANORAMA

    def transform(x, y):
        return sx * x + xy * y + tx, yx * x + sy * y + ty

    ink = ink_mask(rgb, roi, BLUE_THRESHOLD)
    components = _component_spans(ink)
    grains = []
    for size, spans in components:
        if size >= MIN_COMPONENT_AREA:
            grains.append({
                "id": f"P{len(grains) + 1:04d}",
                "polygon": polygon_data(spans, transform),
                "confirmed": True,
                "source_pixels": size,
            })
    sensitivity = []
    for threshold in (35, 45, 55, 65, 75):
        shapes = components if threshold == BLUE_THRESHOLD else _component_spans(ink_mask(rgb, roi, threshold))
        for minimum in (1, 4, 9):
            sizes = [size for size, _ in shapes if size >= minimum]
            sensitivity.append({
                "blue_minus_red_min": threshold, "min_component_px": minimum,
                "count": len(sizes), "ink_area_px": sum(sizes),
                "ink_area_fraction": sum(sizes) / int(roi.sum()),
            })
    pad = np.pad(ink, 1)
    inward = ink & pad[:-2, 1:-1] & pad[2:, 1:-1] & pad[1:-1, :-2] & pad[1:-1, 2:]
    eroded_sizes = [size for size, _ in _component_spans(inward) if size >= MIN_COMPONENT_AREA]
    return {
        "width": photo.width, "height": photo.height,
        "source_sha256": source_hash, "source_image": "image Panorama.jpg",
        "scale_mm_per_pixel": SCALE, "calibration_line": SCALE_LINE, "calibration_distance_mm": 1,
        "roi": polygon_data(roi_spans, transform), "grains": grains,
        "provenance": {
            "paper": "https://doi.org/10.13745/j.esf.sf.2020.5.34",
            "paper_figure": 9, "pdf_page_one_based": 12, "figure_size_px": FIGURE_SIZE,
            "panel_crop_rgb_sha256": hashlib.sha256(rgb.astype(np.uint8).tobytes()).hexdigest(),
            "panel": "bottom-left blue hand-traced inset connected to the red rectangle",
            "candidate_table_2_record": {
                "particle_count": 961, "area_mm2": 380.02, "area_percentage": 12.7,
                "association": "likely largest mapped independent region; no explicit panel-to-row key",
            },
            "panel_crop_in_figure_px": FIGURE_CROP, "panel_roi_bbox_in_crop_px": (left, top, right, bottom),
            "panel_roi_area_px": int(roi.sum()),
            "red_frame_figure_px": FIGURE_FRAME, "red_frame_raw_px": RED_FRAME_RAW,
            "red_locator_montage_raw_correlation": 0.67997,
            "mapping": "affine fit of the blue outline ink to positive red-minus-green chroma on the original panorama",
            "mapping_matrix_panel_crop_to_panorama_px": PANEL_TO_PANORAMA,
            "mapping_fit": {
                "panorama_preview_size_px": [950, 1684],
                "feature": "positive red-minus-green clipped to the search crop's 79th and 99.8th percentiles",
                "objective": "Pearson correlation of bilinear panorama-preview samples against 0.7px smoothed ink occupancy",
                "coarse_location": "FFT scan of warm chroma, 7 trial scales per axis",
                "refinement": "Powell affine fit on alternating 64px source-inset blocks after coarse location",
                "train_correlation": 0.59984, "holdout_correlation": 0.60623,
                "all_correlation": 0.60289,
                "holdout_scope": "alternating blocks held out of affine refinement, available to coarse location",
                "independent_feature_fit_correlation": {"red_minus_blue": 0.57838, "rgb_range": 0.54519},
                "local_shift_xy_raw_px": {
                    "top_left": [-2.44, -5.10], "top_right": [-5.22, 0.75],
                    "bottom_left": [-5.56, 2.36], "bottom_right": [-1.16, 2.63],
                },
                "constraints": "no Table 2 result, count, or physical area used during alignment",
            },
            "mapping_caution": "The optical fit locates the panel on the panorama. It cannot restore individual outlines changed, merged or lost in the printed raster.",
            "roi_method": "all RGB channels below 200, close with a 13px square, flood exterior, trace the largest enclosed component",
            "grain_method": {"blue_minus_red_min": BLUE_THRESHOLD, "green_minus_red_min": 25,
                             "blue_min": 132, "connectivity": 4, "min_area_source_px": MIN_COMPONENT_AREA},
            "sensitivity_source_raster": sensitivity,
            "sensitivity_one_pixel_cross_erosion": {
                "count": len(eroded_sizes), "ink_area_px": sum(eroded_sizes),
                "ink_area_fraction": sum(eroded_sizes) / int(roi.sum()),
                "role": "sensitivity check only; the benchmark uses the un-eroded mask",
            },
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("figure", type=Path, help="source PDF or unscaled embedded Figure 9 image")
    parser.add_argument("panorama", type=Path, help="the original attachment image Panorama.jpg")
    parser.add_argument("destination", type=Path, help="recovered benchmark JSON destination")
    args = parser.parse_args()
    result = recover(load_figure(args.figure), args.panorama)
    args.destination.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(result['grains'])} figure-derived components; {result['provenance']['panel_roi_area_px']} inset ROI px.")


if __name__ == "__main__":
    main()
