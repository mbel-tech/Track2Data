"""
Stage 7b — Export screen (issue #24): real export via the exporter
registry.

Widgets:
  • QCheckBox per exporter, built dynamically from
    track2data.exporters.list_exporters() -- registry-driven, so
    entry-point-registered plug-in exporters show up automatically.
  • README is forced checked + disabled whenever any other format is
    checked (it's the run's provenance record, not an optional format).
  • browse_btn / dir_label -- output directory, defaulting to
    <project_dir>/exports/<timestamp>/ (same convention as
    ui/processing_screen.py's start_run()).
  • overwrite_list / overwrite_checkbox -- shown when the resolved
    output directory already exists and is non-empty; the checkbox
    must be ticked before Export enables.
  • export_btn / cancel_btn -- submit/cancel the run via
    ProjectStore.tasks (TaskRunner), mirroring
    ui/processing_screen.py's start_run()/_cancel_run() structure.
  • receipt_table -- File | Size (bytes) | SHA-256, one row per path
    written by the last successful run, plus "Open folder" and
    "Copy CLI equivalent" actions.

In a 3-D project Export follows the run plan built in the background
(ProjectStore.run_plan, ui/store/run_plan.py): it stays off while the plan
is being built or has no unit, with the reason in the status line, and the
export run is handed that plan so the pairs are not fused again.
"""

from __future__ import annotations

import contextlib
import functools
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.icons import set_icon
from track2data.core.hashing import file_sha256
from track2data.core.models import ExportTarget, RunResult
from track2data.exporters import list_exporters
from ui.store.run_plan import PlanState
from ui.widgets.labels import label_for

#: registry name -> pretty label. Anything not listed here falls back
#: to a title-cased version of the raw name (ui/widgets/labels.py), so
#: future entry-point exporters still show up with *some* reasonable
#: label automatically.
_LABELS = {
    "csv_long": "CSV Long",
    "csv_wide": "CSV Wide",
    "excel": "Excel",
    "feather": "Feather",
    "readme": "README",
}

_README_TOOLTIP = (
    "README.md + manifest.json are this run's provenance record, not an "
    "optional export format -- kept on whenever any other format is selected."
)

#: length (hex chars) of the short hash shown in the receipt table.
_SHORT_HASH_LEN = 10


def _label_for(name: str) -> str:
    return label_for(name, _LABELS)


class ExportScreen(QWidget):
    """Stage 7b — select export formats, choose an output directory, and
    run the real pipeline export via the Engine/TaskRunner seam."""

    def __init__(self, store=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = store
        self._output_dir: str = ""
        self._default_dir_cache: Path | None = None
        self._current_task_id: str | None = None
        self._run_analysis_hash: str | None = None
        self._run_project_revision: int | None = None
        self._last_out_dir: Path | None = None
        self._last_selected_exporters: list[str] = []
        self._checks: dict[str, QCheckBox] = {}
        self._shown_reason: str | None = None  # a 3-D block reason the status label shows
        # The shared run plan is created before this page's own store connections, so it
        # hears every change first.
        plan = None if store is None else store.run_plan
        self._build_ui()
        if plan is not None:
            plan.changed.connect(self._update_export_enabled)
        if store is not None:
            store.projectChanged.connect(self._on_project_changed)
            store.modeChanged.connect(self._update_export_enabled)
            store.taskFinished.connect(self._on_task_finished)
            store.tasks.taskCancelled.connect(self._on_task_cancelled)
            self._on_project_changed()

    # ── build ──────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        # The page (formats, receipt, code snippets) is taller than a wizard
        # page; scroll it instead of squeezing every control (which clipped
        # the format names and left the receipt table one row high).
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(scroll.Shape.NoFrame)
        inner = QWidget()
        root = QVBoxLayout(inner)
        root.setContentsMargins(32, 26, 26, 26)
        root.setSpacing(14)

        title = QLabel("Export")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        subtitle = QLabel(
            "Choose export formats and target directory. "
            "Export recomputes metrics using the current settings."
        )
        subtitle.setWordWrap(True)
        subtitle.setObjectName("PageLead")
        root.addWidget(subtitle)

        # ── exporter checkboxes ───────────────────────────────────────────
        fmt_group = QGroupBox("Export formats")
        fmt_layout = QVBoxLayout(fmt_group)
        for name in list_exporters():
            cb = QCheckBox(_label_for(name))
            cb.setChecked(name == "readme")
            if name == "readme":
                cb.setToolTip(_README_TOOLTIP)
            else:
                cb.stateChanged.connect(self._recompute_readme_forced)
            self._checks[name] = cb
            fmt_layout.addWidget(cb)
        root.addWidget(fmt_group)
        self._recompute_readme_forced()

        # ── output directory ──────────────────────────────────────────────
        dir_row = QHBoxLayout()
        browse_btn = QPushButton("Browse output directory…")
        set_icon(browse_btn, "folder_open")
        browse_btn.setProperty("role", "outline")
        browse_btn.clicked.connect(self._browse_dir)
        self._dir_label = QLabel("(defaults to project exports directory)")
        self._dir_label.setProperty("role", "faint")
        dir_row.addWidget(browse_btn)
        dir_row.addWidget(self._dir_label, 1)
        root.addLayout(dir_row)

        # ── overwrite warning + confirmation ────────────────────────────────
        self._overwrite_list = QListWidget()
        self._overwrite_list.setMaximumHeight(90)
        self._overwrite_list.setVisible(False)
        root.addWidget(self._overwrite_list)

        self._overwrite_checkbox = QCheckBox(
            "I understand this will overwrite existing files"
        )
        self._overwrite_checkbox.setVisible(False)
        self._overwrite_checkbox.stateChanged.connect(self._update_export_enabled)
        root.addWidget(self._overwrite_checkbox)

        # ── export / cancel buttons ─────────────────────────────────────────
        btn_row = QHBoxLayout()
        self._export_btn = QPushButton("Export")
        set_icon(self._export_btn, "file_export")
        self._export_btn.setProperty("role", "accent")
        self._export_btn.setEnabled(False)
        self._export_btn.clicked.connect(self._run_export)
        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.setProperty("role", "outline")
        self._cancel_btn.setEnabled(False)
        self._cancel_btn.clicked.connect(self._cancel_export)
        btn_row.addWidget(self._export_btn)
        btn_row.addWidget(self._cancel_btn)
        btn_row.addStretch()
        root.addLayout(btn_row)

        self._status_label = QLabel("")
        self._status_label.setProperty("role", "faint")
        root.addWidget(self._status_label)

        # ── receipt table ────────────────────────────────────────────────
        receipt_group = QGroupBox("Last export receipt")
        receipt_layout = QVBoxLayout(receipt_group)
        self._receipt_table = QTableWidget(0, 3)
        self._receipt_table.setHorizontalHeaderLabels(["File", "Size (bytes)", "SHA-256"])
        self._receipt_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self._receipt_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._receipt_table.setMinimumHeight(140)
        receipt_layout.addWidget(self._receipt_table)

        receipt_btn_row = QHBoxLayout()
        self._open_folder_btn = QPushButton("Open folder")
        set_icon(self._open_folder_btn, "open_in_new")
        self._open_folder_btn.setProperty("role", "outline")
        self._open_folder_btn.setEnabled(False)
        self._open_folder_btn.clicked.connect(self._open_output_folder)
        self._copy_cli_btn = QPushButton("Copy CLI equivalent")
        set_icon(self._copy_cli_btn, "content_copy")
        self._copy_cli_btn.setProperty("role", "outline")
        self._copy_cli_btn.setEnabled(False)
        self._copy_cli_btn.clicked.connect(self._copy_cli_equivalent)
        receipt_btn_row.addWidget(self._open_folder_btn)
        receipt_btn_row.addWidget(self._copy_cli_btn)
        receipt_btn_row.addStretch()
        receipt_layout.addLayout(receipt_btn_row)

        root.addWidget(receipt_group)

        # ── load-this-data snippets ───────────────────────────────────────
        self._snippet_group = QGroupBox("Load this data in R or Python")
        snippet_layout = QVBoxLayout(self._snippet_group)
        snippet_top = QHBoxLayout()
        self._snippet_combo = QComboBox()
        self._snippet_combo.currentIndexChanged.connect(self._show_selected_snippet)
        snippet_top.addWidget(self._snippet_combo)
        self._snippet_copy_btn = QPushButton("Copy code")
        set_icon(self._snippet_copy_btn, "content_copy")
        self._snippet_copy_btn.setProperty("role", "outline")
        self._snippet_copy_btn.clicked.connect(self._copy_snippet)
        snippet_top.addWidget(self._snippet_copy_btn)
        snippet_top.addStretch()
        snippet_layout.addLayout(snippet_top)
        self._snippet_text = QPlainTextEdit()
        self._snippet_text.setReadOnly(True)
        self._snippet_text.setMinimumHeight(130)
        self._snippet_text.setMaximumHeight(200)
        self._snippet_text.setStyleSheet("font-family: monospace;")
        snippet_layout.addWidget(self._snippet_text)
        self._snippet_group.setVisible(False)
        self._snippets: dict[str, str] = {}
        root.addWidget(self._snippet_group)

        root.addStretch()
        scroll.setWidget(inner)
        outer.addWidget(scroll)

    # ── readme forced-on ─────────────────────────────────────────────────────

    def _recompute_readme_forced(self, _state: int | None = None) -> None:
        readme_cb = self._checks.get("readme")
        if readme_cb is None:
            return
        others_checked = any(
            cb.isChecked() for name, cb in self._checks.items() if name != "readme"
        )
        if others_checked:
            readme_cb.setChecked(True)
            readme_cb.setEnabled(False)
        else:
            readme_cb.setEnabled(True)

    # ── output directory / overwrite guard ──────────────────────────────────

    def _browse_dir(self) -> None:
        has_project = self._store is not None and self._store.has_project
        default = str(self._resolved_out_dir()) if has_project else ""
        directory = QFileDialog.getExistingDirectory(
            self, "Select output directory", default
        )
        if directory:
            self._set_output_dir(directory)

    def _set_output_dir(self, directory: str) -> None:
        self._output_dir = directory
        self._dir_label.setText(directory)
        self._dir_label.setProperty("role", "")
        self._check_overwrite()

    def _default_dir(self) -> Path:
        """The timestamped default output directory, computed once and
        cached so the overwrite check and the actual run agree on the
        same path (a fresh datetime.now() on every access could let the
        two drift apart)."""
        if self._default_dir_cache is None:
            project_dir = self._store.project_dir if self._store is not None else None
            project_dir = Path(project_dir) if project_dir is not None else Path(".")
            timestamp = datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%SZ")
            self._default_dir_cache = project_dir / "exports" / timestamp
        return self._default_dir_cache

    def _resolved_out_dir(self) -> Path:
        if self._output_dir:
            return Path(self._output_dir)
        return self._default_dir()

    def _refresh_output_dir_after_run(self) -> None:
        """Re-arm the overwrite guard once a run has (possibly) written into the directory.

        The guard otherwise only ran when the directory was chosen or the project changed, so a
        second Export went to the same, now populated, directory without asking. The default
        timestamped directory moves on to a fresh name; a directory the user chose stays, and
        now lists what the first run wrote and asks before it is replaced.
        """
        if not self._output_dir:
            self._default_dir_cache = None
            has_project = self._store is not None and self._store.has_project
            if has_project:
                self._dir_label.setText(str(self._resolved_out_dir()))
        self._check_overwrite()

    def _check_overwrite(self) -> None:
        out_dir = self._resolved_out_dir()
        existing: list[str] = []
        if out_dir.exists() and out_dir.is_dir():
            existing = sorted(p.name for p in out_dir.iterdir())

        self._overwrite_list.clear()
        if existing:
            self._overwrite_list.addItems(existing)
        self._overwrite_list.setVisible(bool(existing))
        self._overwrite_checkbox.setVisible(bool(existing))
        self._overwrite_checkbox.setChecked(False)
        self._update_export_enabled()

    # ── export / cancel ──────────────────────────────────────────────────────

    def _plan_state(self) -> PlanState:
        if self._store is None:
            return PlanState(applies=False)
        return self._store.run_plan.snapshot()

    def _update_export_enabled(self, _state: int | None = None) -> None:
        has_project = self._store is not None and self._store.has_project
        reason = self._plan_state().blocked_reason if has_project else None
        running = self._current_task_id is not None
        needs_overwrite_ack = (
            self._overwrite_checkbox.isVisible() and not self._overwrite_checkbox.isChecked()
        )
        self._export_btn.setEnabled(
            has_project and not reason and not running and not needs_overwrite_ack
        )
        if reason:
            if not running:
                self._status_label.setText(reason)
                self._shown_reason = reason
        elif self._shown_reason is not None:
            if self._status_label.text() == self._shown_reason:
                self._status_label.setText("")
            self._shown_reason = None
        self._cancel_btn.setEnabled(running)

    def _run_export(self) -> None:
        if self._store is None or self._store.manifest is None:
            QMessageBox.warning(self, "Export", "No project is open.")
            return

        from track2data.api import Engine

        plan = None
        if self._store.manifest.mode.dimension == "3d":
            state = self._plan_state()
            if not state.runnable:
                self._update_export_enabled()
                return
            plan = state.plan

        selected = [name for name, cb in self._checks.items() if cb.isChecked()]
        out_dir = self._resolved_out_dir()

        self._store.update_export_targets(
            [ExportTarget(exporter_name=name) for name in selected]
        )

        self._store.append_log(
            "### Export started\n"
            f"_Output: `{out_dir}`_\n\n"
            "Export re-runs metrics and export for every session. "
            "Preprocessed sessions are reused from the project cache when "
            "the session files and preprocessing/calibration/zone settings "
            "are unchanged; otherwise they are recomputed.\n"
        )

        engine = Engine(self._store.manifest, cache_dir=self._store.cache_dir)
        self._run_analysis_hash = self._store.analysis_hash()
        self._run_project_revision = self._store.project_revision
        if plan is None:
            run_fn = functools.partial(engine.run, out_dir, exporters=selected)
        else:
            run_fn = functools.partial(engine.run, out_dir, exporters=selected, plan=plan)

        self._last_out_dir = out_dir
        self._last_selected_exporters = selected
        self._status_label.setText(f"Exporting… writing to {out_dir}")
        self._current_task_id = self._store.tasks.submit_with_progress(
            run_fn, cancel_check=True
        )
        self._update_export_enabled()

    def _cancel_export(self) -> None:
        if self._store is not None:
            self._store.tasks.cancel_all(lane="run")
        self._status_label.setText("Cancelling…")

    # ── slots ──────────────────────────────────────────────────────────────

    def _on_project_changed(self) -> None:
        self._default_dir_cache = None
        self._output_dir = ""
        has_project = self._store is not None and self._store.has_project
        if has_project:
            self._dir_label.setText(str(self._resolved_out_dir()))
            self._dir_label.setProperty("role", "")
        else:
            self._dir_label.setText("(defaults to project exports directory)")
            self._dir_label.setProperty("role", "faint")
        self._check_overwrite()

    def _on_task_finished(self, task_id: str, result: object) -> None:
        if task_id != self._current_task_id:
            return
        self._current_task_id = None
        self._refresh_output_dir_after_run()

        if isinstance(result, RunResult):
            accepted = self._store.set_run_results(
                result, analysis_hash=self._run_analysis_hash,
                project_revision=self._run_project_revision,
            )
            if not accepted:
                self._status_label.setText("Finished for a previous project.")
                return
            self._populate_receipt_table(result)
            n_failed = sum(1 for s in result.sessions if s.error)
            if n_failed:
                self._status_label.setText(f"Finished with {n_failed} failed session(s).")
            else:
                self._status_label.setText("Finished.")
            self._store.append_log(
                f"### Export finished\n{len(result.sessions)} session(s), "
                f"{n_failed} failed.\n"
            )
            self._open_folder_btn.setEnabled(True)
            self._copy_cli_btn.setEnabled(True)
            self._update_snippets(result)
            self._show_receipt(result)
        elif isinstance(result, Exception):
            self._status_label.setText("Failed — see log for details.")
            self._store.append_log(f"### Export failed\n```\n{result}\n```\n")

    def _on_task_cancelled(self, task_id: str) -> None:
        if task_id != self._current_task_id:
            return
        self._current_task_id = None
        self._refresh_output_dir_after_run()
        self._status_label.setText("Cancelled.")
        if self._store is not None:
            self._store.append_log("### Export cancelled\n")

    # ── receipt ──────────────────────────────────────────────────────────────

    def _show_receipt(self, result: RunResult) -> None:
        """Open the "Dataset exported" receipt (non-blocking) when files were written."""
        if not result.written:
            return
        from ui.dialogs.export_receipt_dialog import ExportReceiptDialog, receipt_rows

        out_dir = self._last_out_dir or self._resolved_out_dir()
        n_ok = sum(1 for s in result.sessions if not s.error)
        dialog = ExportReceiptDialog(
            out_dir, n_ok, receipt_rows(result.written, out_dir), self._cli_equivalent(), self
        )
        dialog.finished.connect(dialog.deleteLater)
        self._receipt_dialog = dialog
        dialog.open()


    def _populate_receipt_table(self, result: RunResult) -> None:
        written = result.written
        self._receipt_table.setRowCount(len(written))
        for row, path in enumerate(written):
            self._receipt_table.setItem(row, 0, QTableWidgetItem(str(path)))

            size_text = "—"
            with contextlib.suppress(OSError):
                size_text = str(path.stat().st_size)
            self._receipt_table.setItem(row, 1, QTableWidgetItem(size_text))

            hash_text = "—"
            with contextlib.suppress(OSError):
                hash_text = file_sha256(path)[:_SHORT_HASH_LEN]
            self._receipt_table.setItem(row, 2, QTableWidgetItem(hash_text))

    def _update_snippets(self, result: RunResult) -> None:
        from ui.store.code_snippets import analysis_snippets

        ok_ids = [s.session_id for s in result.sessions if not s.error]
        out_dir = self._last_out_dir or self._resolved_out_dir()
        project = self._store.manifest.project_name if self._store.manifest else "project"
        self._snippets = analysis_snippets(
            out_dir, ok_ids, self._last_selected_exporters, project_name=project
        )
        self._snippet_combo.blockSignals(True)
        self._snippet_combo.clear()
        self._snippet_combo.addItems(list(self._snippets))
        self._snippet_combo.blockSignals(False)
        self._snippet_group.setVisible(bool(self._snippets))
        self._show_selected_snippet()

    def _show_selected_snippet(self, _index: int = 0) -> None:
        self._snippet_text.setPlainText(self._snippets.get(self._snippet_combo.currentText(), ""))

    def _copy_snippet(self) -> None:
        QApplication.clipboard().setText(self._snippet_text.toPlainText())

    def _open_output_folder(self) -> None:
        if self._last_out_dir is None:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_out_dir)))

    def _cli_equivalent(self) -> str:
        manifest = self._store.manifest
        project_dir = self._store.project_dir or Path(".")
        manifest_path = Path(project_dir) / f"{manifest.project_name}.t2d.json"
        out_dir = self._last_out_dir or self._resolved_out_dir()

        parts = ["track2data", "run", f'"{manifest_path}"', "--out-dir", f'"{out_dir}"']
        for name in self._last_selected_exporters:
            parts += ["--exporter", name]
        return " ".join(parts)

    def _copy_cli_equivalent(self) -> None:
        if self._store is None or self._store.manifest is None:
            return
        QApplication.clipboard().setText(self._cli_equivalent())
