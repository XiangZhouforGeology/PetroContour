"""Editable review notes and follow-up flags for individual grains."""

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit


class ReviewMarksMixin:
    def _add_review_mark_filters(self, menu):
        self.review_flag_filter = menu.addAction("只看待跟进颗粒")
        self.review_note_search = menu.addAction("同时搜索复核备注")
        for action in (self.review_flag_filter, self.review_note_search):
            action.setCheckable(True)
            action.toggled.connect(self._render_table)

    def _build_review_marks(self, layout):
        self.review_mark_summary = QLabel(objectName="subtle")
        self.review_mark_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.review_mark_summary.setWordWrap(True)
        layout.addWidget(self.review_mark_summary)
        self.review_menu.addSeparator()
        self.review_menu.addAction("编辑复核备注…", self._edit_review_note)
        self.review_flag_action = self.review_menu.addAction("标记待跟进", self._toggle_review_flag)
        self.review_menu.aboutToShow.connect(self._sync_review_marks)

    def _sync_review_marks(self):
        grain = self._review_grain()
        self.review_flag_action.setText("取消跟进标记" if grain and grain.review_flagged else "标记待跟进")
        if not grain or not (grain.review_flagged or grain.review_note):
            self.review_mark_summary.hide()
            return
        note = " ".join(grain.review_note.split())
        brief = note[:72] + ("…" if len(note) > 72 else "")
        self.review_mark_summary.setText(" · ".join(part for part in (
            "待跟进" if grain.review_flagged else "", brief,
        ) if part))
        self.review_mark_summary.setToolTip(grain.review_note)
        self.review_mark_summary.show()

    def _update_review_mark(self, grain, title, **metadata):
        updated = replace(grain, **metadata)
        if updated == grain:
            return
        self._record_revision(title)
        self.project.grains = [updated if item.id == grain.id else item for item in self.project.grains]
        self._render_table()
        self.notice(title)

    def _edit_review_note(self):
        grain = self._review_grain()
        if grain is None:
            return
        dialog, form = self._form(f"{grain.id} 复核备注")
        editor = QPlainTextEdit(plainText=grain.review_note)
        editor.setPlaceholderText("记录分界依据、争议或后续核对事项")
        form.addRow(editor)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._update_review_mark(grain, f"更新 {grain.id} 复核备注", review_note=editor.toPlainText().strip())

    def _toggle_review_flag(self):
        grain = self._review_grain()
        if grain is not None:
            title = f"{'取消' if grain.review_flagged else '设置'} {grain.id} 跟进标记"
            self._update_review_mark(grain, title, review_flagged=not grain.review_flagged)
