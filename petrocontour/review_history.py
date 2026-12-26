"""Undo, redo and grouped rollback for review edits."""

from dataclasses import dataclass

from PySide6.QtWidgets import QDialog, QListWidget

from .core import Calibration, Grain, Polygon
from .project import ResultOptions
from .review_areas import ReviewAreas


@dataclass(frozen=True)
class _Snapshot:
    roi: Polygon | None
    grains: tuple[Grain, ...]
    calibration: Calibration | None
    calibration_line: tuple | None
    next_id: int
    selected: str | None
    options: ResultOptions
    segmentation: dict
    review_areas: ReviewAreas


@dataclass(frozen=True)
class _Revision:
    title: str
    snapshot: _Snapshot
    changed_id: str | None = None


class ReviewHistoryMixin:
    def _snapshot(self):
        p = self.project
        return _Snapshot(p.roi, tuple(p.grains), p.calibration, p.calibration_line, p.next_id, self.selection,
                         p.options, p.segmentation, p.review_areas)

    def _record_revision(self, title="修改轮廓或分析设置", *, analysis_changed=True, changed_id=None):
        if analysis_changed:
            self._last_result = None
            self._update_result_state()
        self.history.append(_Revision(title, self._snapshot(), changed_id))
        del self.history[:-40]
        self.redo_history.clear()
        self.dirty = True
        self._title()
        self._sync_history_controls()

    def _restore_snapshot(self, state):
        p = self.project
        p.roi, p.grains = state.roi, list(state.grains)
        p.calibration, p.calibration_line, p.next_id = state.calibration, state.calibration_line, state.next_id
        self.selection = state.selected
        p.options, p.segmentation = state.options, state.segmentation
        p.review_areas = state.review_areas

    def _sync_history_controls(self):
        self.undo_btn.setEnabled(bool(self.history))
        self.redo_action.setEnabled(bool(self.redo_history))
        self.redo_btn.setEnabled(bool(self.redo_history))
        self.history_action.setEnabled(bool(self.history))

    def _move_history(self, source, target, count, verb):
        if not self.project or not 1 <= count <= len(source):
            return
        areas = self.project.review_areas
        i = self._grain_position(source[-1].changed_id) if count == 1 and source[-1].changed_id else None
        if i is not None:
            before = self.project.grains[i]
        for _ in range(count):
            revision = source.pop()
            target.append(_Revision(revision.title, self._snapshot(), revision.changed_id))
            self._restore_snapshot(revision.snapshot)
        self.dirty = True
        self._title()
        self.set_mode("select")
        changed_area = areas.active != self.project.review_areas.active or areas.regions != self.project.review_areas.regions
        if changed_area or i is None or not self._revise_one(i, before):
            self._refresh_annotations()
        if changed_area:
            self._reset_filters()
            self.update_timer.stop()
            self.recalculate()
            self._locate_area()
        self.notice(f"已{verb} {count} 步操作。")

    def undo(self):
        self._move_history(self.history, self.redo_history, 1, "撤销")

    def redo(self):
        self._move_history(self.redo_history, self.history, 1, "恢复")

    def _open_review_history(self):
        if not self.history:
            return
        dialog, form = self._form("恢复到一次操作之前")
        entries = QListWidget()
        entries.addItems([revision.title for revision in reversed(self.history)])
        entries.setCurrentRow(0)
        form.addRow(entries)
        if dialog.exec() == QDialog.DialogCode.Accepted and entries.currentRow() >= 0:
            self._move_history(self.history, self.redo_history, entries.currentRow() + 1, "撤销")
