"""Save the working particle review to portable artifacts."""

from PySide6.QtWidgets import QFileDialog


class ReviewExportMixin:
    def _add_review_exports(self, menu):
        menu.addSeparator()
        menu.addAction("导出当前复核清单…", self._export_review_queue)
        menu.addAction("导出待复核及跟进图册…", self._export_review_contact_sheet)
        menu.addAction("导出已确认颗粒标签包…", self._export_review_labels)
        menu.addAction("导出有效区掩膜…", self._export_review_roi)

    def _review_export_target(self, title, stem, suffix):
        name, _ = QFileDialog.getSaveFileName(
            self, title, f"{self.project.specimen or 'petrocontour'}-{stem}{suffix}",
            f"{suffix[1:].upper()} (*{suffix})",
        )
        return self._destination(name, suffix) if name else None

    def _review_export_rows(self):
        self.update_timer.stop()
        self.recalculate()
        by_id = {grain.id: grain for grain in self.project.grains}
        return [(by_id[row.grain_id], row) for row in self._review_measurements()]

    def _export_review_queue(self):
        from .review_reports import write_review_queue

        if not self.project:
            return
        rows = self._review_export_rows()
        if not rows:
            self.notice("当前筛选没有可导出的颗粒。")
            return
        output = self._review_export_target("导出当前复核清单", "复核清单", ".csv")
        if output is None:
            return
        try:
            grains, measurements = zip(*rows)
            write_review_queue(output, grains, measurements, self.analysis.summary.unit)
        except (OSError, ValueError) as error:
            self.fail("无法导出复核清单", error)
            return
        self.notice(f"已导出 {len(rows)} 颗粒的复核清单。")

    def _export_review_contact_sheet(self):
        from .review_reports import write_contact_sheet

        if not self.project:
            return
        grains = [grain for grain, _ in self._review_export_rows() if not grain.confirmed or grain.review_flagged]
        if not grains:
            self.notice("当前筛选没有待复核或待跟进的颗粒。")
            return
        output = self._review_export_target("导出复核图册", "复核图册", ".zip")
        if output is None:
            return
        try:
            pages = write_contact_sheet(output, self.photo.image, grains)
        except (OSError, ValueError) as error:
            self.fail("无法导出复核图册", error)
            return
        self.notice(f"已导出 {len(grains)} 颗粒的复核图册，共 {pages} 页。")

    def _export_review_labels(self):
        from .review_masks import grain_label_mask, review_roi_mask, write_review_label_bundle

        if not self.project:
            return
        output = self._review_export_target("导出已确认颗粒标签包", "已确认颗粒标签", ".zip")
        if output is None:
            return
        dimensions = self.photo.width, self.photo.height
        try:
            labels, index = grain_label_mask(*dimensions, self.project.grains, self.project.roi)
            valid = review_roi_mask(*dimensions, self.project.roi)
            write_review_label_bundle(output, labels, index, roi_mask=valid, calibration=self.project.calibration)
        except (OSError, ValueError) as error:
            self.fail("无法导出颗粒标签", error)
            return
        self.notice(f"已导出 {len(index)} 个颗粒标签、有效区与标定记录。")

    def _export_review_roi(self):
        from .review_masks import review_roi_mask, write_review_roi_mask

        if not self.project:
            return
        output = self._review_export_target("导出有效区掩膜", "有效区掩膜", ".png")
        if output is None:
            return
        if output.resolve() == self.photo.path.resolve():
            self.fail("无法导出有效区掩膜", "请选择和原图不同的文件名。")
            return
        try:
            valid = review_roi_mask(self.photo.width, self.photo.height, self.project.roi)
            write_review_roi_mask(output, valid)
        except (OSError, ValueError) as error:
            self.fail("无法导出有效区掩膜", error)
            return
        self.notice(f"已导出原分辨率有效区掩膜 · {output.name}")
