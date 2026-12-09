from importlib.util import find_spec
import math
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import numpy as np
from PIL import Image

from petrocontour.core import Calibration, Grain, Polygon, analyze, write_measurements, write_summary
from petrocontour.csd_inputs import CSDInput, SizeRecord, from_analysis, load_csd, load_mask, load_table


def rectangle(left, top, right, bottom):
    return Polygon([(left, top), (right, top), (right, bottom), (left, bottom)])


class CSDInputTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.folder = Path(workspace.name)

    def write(self, name, content, encoding="utf-8"):
        path = self.folder / name
        path.write_text(content, encoding=encoding)
        return path

    def mask(self, name, image):
        path = self.folder / name
        Image.fromarray(image).save(path)
        return path

    def xml(self, sections, sample="", notes="<li>Units are in mm</li>"):
        return self.write(
            "岩样.csd",
            f'<?xml version="1.0"?><CSD_data><sample_data>{sample}</sample_data>{sections}'
            f'<notes>{notes}</notes></CSD_data>',
        )

    def test_imagej_utf16_tsv_and_effective_area_in_separate_units(self):
        path = self.write("Results.tsv", "\tArea\tMajor\tMinor\tLabel\n"
                          "1\t3600\t120\t40\t薄片\n2\t\t90\t60\t薄片\n", "utf-16")
        data = load_table(path, unit="μm", effective_area=2, area_unit="mm²")
        self.assertEqual(data.effective_area_mm2, 2)
        self.assertEqual([grain.grain_id for grain in data.grains], ["1", "2"])
        self.assertAlmostEqual(data.grains[0].major_mm, 0.12)
        self.assertAlmostEqual(data.grains[0].minor_mm, 0.04)
        self.assertAlmostEqual(data.grains[0].area_mm2, 0.0036)
        self.assertIsNone(data.grains[1].area_mm2)

    def test_imagej_results_with_explicit_region_sidecar(self):
        path = self.write("ImageJ Results.csv", ",Area,Major,Minor\n1,12,5,3\n")
        region = self.write("区域汇总.csv", "unit,roi_area\nmm,50\n", "utf-8-sig")
        data = load_table(path, summary_path=region)
        self.assertEqual(data.effective_area_mm2, 50)
        self.assertEqual(data.grains, (SizeRecord("1", 5, 3, 12),))

    def test_imagej_total_particle_area_not_accepted_as_effective_area(self):
        path = self.write("Results.csv", "Area,Major,Minor\n12,5,3\n")
        region = self.write("Summary.csv", "Count,Total Area,Average Size\n1,12,12\n")
        with self.assertRaisesRegex(ValueError, "effective measured ROI area"):
            load_table(path, unit="mm", summary_path=region)

    def test_missing_uncalibrated_and_conflicting_units(self):
        uncalibrated = self.write("pixels.csv", "Major,Minor,Unit\n8,4,px\n")
        no_unit = self.write("unknown.csv", "Major,Minor\n8,4\n")
        calibrated = self.write("physical.csv", "Major,Minor,Unit\n8,4,mm\n")
        for path, unit, error in (
            (uncalibrated, "mm", "Unsupported length unit"),
            (no_unit, None, "physical length unit is required"),
            (calibrated, "um", "Conflicting physical length units"),
        ):
            with self.subTest(path=path):
                with self.assertRaisesRegex(ValueError, error):
                    load_table(path, unit=unit, effective_area=200)

    def test_invalid_axes_area_and_duplicate_ids(self):
        for values, message in (
            ("A,0,4,3", "positive"), ("A,8,NaN,3", "positive"),
            ("A,2,4,3", "Minor must be no greater"), ("A,8,4,-3", "positive"),
            ("A,8,4,3\nA,7,4,3", "identifiers must be unique"),
        ):
            with self.subTest(values=values):
                path = self.write("Results.csv", f"grain_id,Major,Minor,Area\n{values}\n")
                with self.assertRaisesRegex(ValueError, message):
                    load_table(path, unit="mm", effective_area=100)

    def test_native_contours_csv_zip_and_analysis_are_consistent(self):
        calibration = Calibration(20, 30, "µm")
        analysis = analyze(40, 30, [
            Grain("confirmed", rectangle(6, 4, 13, 11)),
            Grain("edge", rectangle(1, 2, 4, 14)),
            Grain("pending", rectangle(6, 13, 13, 19), confirmed=False),
        ], rectangle(3, 3, 29, 25), calibration)
        grain_path = self.folder / "颗粒测量.csv"
        summary_path = self.folder / "区域汇总.csv"
        write_measurements(grain_path, analysis)
        write_summary(summary_path, analysis)
        bundle = self.folder / "薄片.zip"
        with ZipFile(bundle, "w") as archive:
            archive.write(grain_path, grain_path.name)
            archive.write(summary_path, summary_path.name)
        expected = from_analysis(analysis)
        for data in (load_table(grain_path), load_table(bundle)):
            self.assertEqual(data.grains, expected.grains)
            self.assertEqual(data.warnings, expected.warnings)
            self.assertEqual(data.effective_area_mm2, expected.effective_area_mm2)
            self.assertEqual(data.pixel_size_mm, (0.02, 0.03))

    @unittest.skipUnless(find_spec("openpyxl"), "openpyxl not installed")
    def test_xlsx_reads_plain_measured_interchange_values(self):
        from openpyxl import Workbook

        path = self.folder / "ImageJ Results.xlsx"
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append(["ID", "Major", "Minor", "Area", "unit"])
        worksheet.append(["粒子-1", 45, 24, 1000, "µm"])
        workbook.save(path)
        data = load_table(path, effective_area=1, area_unit="mm")
        self.assertEqual(data.grains[0].grain_id, "粒子-1")
        self.assertAlmostEqual(data.grains[0].major_mm, 0.045)

    def test_legacy_xml_preserves_zero_roundness_and_missing_section_area(self):
        path = self.xml("""
            <size1><data_type><col1>Ell_Major</col1><col2>Ell_Minor</col2></data_type>
            <area>48</area><outline><col1>0.2</col1><col2>0.1</col2><col3>0</col3></outline>
            <outline><col1>0.5</col1><col2>0.2</col2><col3>0.05</col3></outline></size1>""",
            sample="<name>PL29</name><short>1</short><inter>1.3</inter><long>2</long>"
                   "<roundness>0</roundness><fabric>M</fabric><orientation>P</orientation>",
            notes="<li>Units are in mm</li><li>Pixel size = 0.001 cm</li>"
                  "<li>Total measured area estimated from dimensions of the</li>"
                  "<li>image if it is rectangular = 48 cm2</li>",
        )
        data = load_csd(path)
        self.assertEqual(data.name, "PL29")
        self.assertEqual(data.effective_area_mm2, 48)
        self.assertIsNone(data.grains[0].area_mm2)
        self.assertEqual(data.grains[1].area_mm2, 0.05)
        self.assertEqual(data.shape, (1, 1.3, 2))
        self.assertEqual(data.roundness, 0)
        self.assertEqual(data.fabric, "M")
        self.assertEqual(data.orientation, "P")
        self.assertEqual(data.pixel_size_mm, (0.01, 0.01))
        self.assertTrue(any("rectangular image dimensions" in note for note in data.warnings))
        adjusted = load_csd(path, effective_area=30, area_unit="mm2")
        self.assertEqual(adjusted.effective_area_mm2, 30)
        self.assertFalse(adjusted.warnings)

    def test_xml_zero_area_and_missing_units_are_actionable(self):
        path = self.xml("<size1><area>0</area><outline><major>1</major><minor>1</minor></outline></size1>")
        with self.assertRaisesRegex(ValueError, "Effective analysis area"):
            load_csd(path)
        self.assertEqual(load_csd(path, effective_area=4).effective_area_mm2, 4)
        path = self.xml("<size1><area>4</area><outline><major>1</major><minor>1</minor></outline></size1>",
                        notes="")
        with self.assertRaisesRegex(ValueError, "physical length unit is required"):
            load_csd(path)
        self.assertEqual(load_csd(path, unit="mm").effective_area_mm2, 4)

    def test_xml_requires_explicit_selection_for_multiple_data_sets(self):
        path = self.xml("""
            <size1><area>9</area><outline><major>2</major><minor>1</minor></outline></size1>
            <size2><area>4</area><outline><major>1</major><minor>1</minor></outline></size2>""")
        with self.assertRaisesRegex(ValueError, "two populations"):
            load_csd(path)
        data = load_csd(path, dataset=2)
        self.assertEqual(data.effective_area_mm2, 4)
        self.assertEqual(data.grains[0].major_mm, 1)

    def test_non_ellipse_xml_and_document_type_rejected(self):
        path = self.xml("""
            <size1><data_type><col1>Feret</col1><col2>MinFeret</col2></data_type>
            <area>8</area><outline><col1>2</col1><col2>1</col2></outline></size1>""")
        with self.assertRaisesRegex(ValueError, "fitted ellipse"):
            load_csd(path)
        path = self.write("parser.csd", "<!DOCTYPE CSD_data><CSD_data />", "utf-16")
        with self.assertRaisesRegex(ValueError, "document type"):
            load_csd(path)

    def test_binary_mask_uses_true_irregular_roi_and_excludes_boundary(self):
        labels = np.zeros((22, 30), dtype=np.uint8)
        labels[5:9, 9:15] = 255
        labels[9:12, 4:7] = 255
        labels[15:18, 19:21] = 255
        valid = np.zeros_like(labels)
        valid[4:16, 5:25] = 255
        valid[10:12, 19:21] = 0
        data = load_mask(
            self.mask("particle.png", labels), roi_path=self.mask("irregular.png", valid),
            calibration=Calibration(0.25, 0.5, "mm"),
        )
        self.assertEqual(data.effective_area_mm2, 29.5)
        self.assertEqual(len(data.grains), 1)
        self.assertEqual(data.grains[0].area_mm2, 3)
        self.assertAlmostEqual(data.grains[0].major_mm * data.grains[0].minor_mm * math.pi / 4, 3)
        self.assertEqual(data.warnings, ("Excluded 2 edge grain(s).",))

    def test_labelled_16bit_mask_separates_touching_grains(self):
        labels = np.zeros((20, 22), dtype=np.uint16)
        labels[5:10, 2:7] = 411
        labels[5:10, 7:10] = 800
        path = self.mask("labels.png", labels)
        data = load_mask(path, calibration=Calibration(0.02, 0.02, "mm"), whole_frame=True, labelled=True)
        self.assertEqual([record.grain_id for record in data.grains], ["411", "800"])
        self.assertAlmostEqual(data.effective_area_mm2, 0.176)
        self.assertAlmostEqual(data.grains[0].area_mm2, 0.01)
        self.assertAlmostEqual(data.grains[1].area_mm2, 0.006)

    def test_inverted_mask_and_explicit_area(self):
        values = np.full((22, 24), 255, dtype=np.uint8)
        values[3:6, 3:11] = 0
        path = self.mask("imagej-binary.png", values)
        data = load_mask(path, calibration=Calibration(0.1, 0.1), effective_area=3, invert=True)
        self.assertEqual(len(data.grains), 1)
        self.assertAlmostEqual(data.grains[0].area_mm2, 0.24)
        self.assertEqual(data.effective_area_mm2, 3)
        self.assertTrue(any("only frame-edge exclusions" in note for note in data.warnings))

    def test_mask_bad_roi_invalid_binary_and_area_requirements(self):
        values = np.zeros((20, 20), dtype=np.uint8)
        values[5:10, 6:14] = 1
        path = self.mask("binary.png", values)
        calibration = Calibration(0.1, 0.1, "mm")
        with self.assertRaisesRegex(ValueError, "explicitly confirm"):
            load_mask(path, calibration=calibration)
        with self.assertRaisesRegex(ValueError, "dimensions must match"):
            load_mask(path, calibration=calibration, roi_path=self.mask("other.png", values[:15]))
        with self.assertRaisesRegex(ValueError, "disagrees"):
            load_mask(path, calibration=calibration, effective_area=3, whole_frame=True)
        values[10:12, 12:14] = 3
        with self.assertRaisesRegex(ValueError, "two levels"):
            load_mask(self.mask("labels.png", values), calibration=calibration, whole_frame=True)


if __name__ == "__main__":
    unittest.main()
