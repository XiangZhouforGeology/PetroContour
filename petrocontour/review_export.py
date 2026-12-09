"""Save the working particle review to portable artifacts."""

from PySide6.QtWidgets import QFileDialog

from .review_reports import write_contact_sheet, write_review_queue


class ReviewExportMixin:
    def _add_review_exports(self, menu):
        menu.addSeparator()
        menu.addAction("导出当前复核清单…", self._export_review_queue)
        menu.addAction("导出待复核及跟进图册…", self._export_review_contact_sheet)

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
