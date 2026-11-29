"""Offscreen smoke tests for the Qt GUI.

These exercise the window the same way a user would: set widget
values, call the slot a button is connected to, then assert against
the database and the widget state.

QT_QPA_PLATFORM is forced to "offscreen" so the suite runs on a
machine with no display server.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import csv
import json
import sys

import pytest
from PySide6.QtCore import QDate, QRect, QSettings, Qt

# A resize only reaches a visible window; the compact-layout test drives
# update_layout_mode() directly for determinism.
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QMessageBox

import database
from app import FILTER_LABELS, TASK_LIST_HEADER, ImportantTaskManager
from config import APP_VERSION, PROJECT_URL, RED
from database import initialize_database
from tasks import (
    complete_task,
    create_task,
    delete_task,
    get_task,
    list_tasks,
)


@pytest.fixture(scope="session")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def settings_path(tmp_path):
    return tmp_path / "settings.ini"


@pytest.fixture
def make_settings(settings_path):
    def factory():
        return QSettings(
            str(settings_path),
            QSettings.Format.IniFormat,
        )

    return factory


@pytest.fixture
def window(qapp, tmp_path, monkeypatch, make_settings):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "gui.db")
    monkeypatch.setattr("app.create_settings", make_settings)

    win = ImportantTaskManager()
    # Reminders are exercised in their own test; keep the rest of the
    # suite free of timers and subprocesses.
    win.reminder_toggle.setChecked(False)

    yield win

    win.close()


def shown_titles(window):
    """Text of every real row, ignoring the empty-state placeholder."""

    return [
        window.task_list.item(row).text()
        for row in range(window.task_list.count())
        if window.task_list.item(row).flags()
        & Qt.ItemFlag.ItemIsSelectable
    ]


def shown_task_titles(window):
    """Just the title column of every real row."""

    from app import TITLE_WIDTH

    return [
        text[4 : 4 + TITLE_WIDTH].strip()
        for text in shown_titles(window)
    ]


# ----------------------------------------------------------------------
# Construction
# ----------------------------------------------------------------------
def test_window_builds_offscreen(window):
    assert window.filter_list.count() == len(FILTER_LABELS)
    assert window.filter_list.currentRow() == 0

    stats = window.stats.text()
    assert "TASKS:" in stats
    assert "OVERDUE:" in stats
    assert "DONE:" in stats

    assert window.task_list.count() == 1  # empty-state placeholder
    assert window.selected_task() is None

    # Nothing selected, so every selection button is inert.
    assert not window.edit_button.isEnabled()
    assert not window.complete_button.isEnabled()
    assert not window.reopen_button.isEnabled()
    assert not window.delete_button.isEnabled()


# ----------------------------------------------------------------------
# Adding tasks
# ----------------------------------------------------------------------
def test_add_task_without_due_date(window):
    window.due_check.setChecked(False)
    window.task_input.setText("Someday chore")
    window.add_task()

    tasks = list_tasks()

    assert len(tasks) == 1
    assert tasks[0]["due_date"] is None
    assert tasks[0]["due_time"] is None

    row = window.task_list.item(0).text()
    assert "Someday chore" in row
    assert "None" not in row
    assert "1752" not in row

    # The new task is selected and the input is cleared.
    assert window.task_input.text() == ""
    assert window.selected_task()["id"] == tasks[0]["id"]


def test_add_task_with_due_date_and_time(window):
    window.due_check.setChecked(True)
    window.task_input.setText("Dated chore")
    window.add_task()

    task = list_tasks()[0]

    assert task["due_date"] is not None
    assert task["due_time"] is not None
    assert len(task["due_date"]) == 10


def test_add_task_without_time(window):
    window.due_check.setChecked(True)
    window.time_edit.setTime(window.time_edit.minimumTime())
    window.task_input.setText("Date only")
    window.add_task()

    task = list_tasks()[0]

    assert task["due_date"] is not None
    assert task["due_time"] is None


def test_empty_title_is_rejected(window, monkeypatch):
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append(args[2]),
    )

    window.task_input.setText("   ")
    window.add_task()

    assert list_tasks() == []
    assert warnings and "Enter a task first" in warnings[0]


# ----------------------------------------------------------------------
# Searching, sorting and filters
# ----------------------------------------------------------------------
def test_search_narrows_the_list(window):
    create_task("Water the plants")
    create_task("Pay the invoice")
    window.load_tasks()

    assert len(shown_titles(window)) == 2

    window.search_input.setText("water")

    rows = shown_titles(window)

    assert len(rows) == 1
    assert "Water the plants" in rows[0]

    window.search_input.setText("nothing matches")

    # Placeholder row only, and nothing selectable.
    assert shown_titles(window) == []
    assert window.task_list.count() == 1
    assert window.selected_task() is None
    assert not window.edit_button.isEnabled()

    window.search_input.clear()

    assert len(shown_titles(window)) == 2


def test_search_matches_description(window):
    create_task("Vague title", description="renew the passport")
    window.load_tasks()

    window.search_input.setText("passport")

    assert len(shown_titles(window)) == 1


def test_sort_by_due_date(window):
    create_task("No date here")
    create_task("Later", due_date="2099-01-01")
    create_task("Sooner", due_date="2026-01-01")
    window.load_tasks()

    window.sort_combo.setCurrentText("DUE DATE")

    assert shown_task_titles(window) == [
        "Sooner",
        "Later",
        "No date here",
    ]


def test_filter_switching(window):
    create_task("Still open", priority="Critical")
    done = create_task("Finished")
    complete_task(done)

    window.load_tasks()

    def switch(label):
        window.filter_list.setCurrentRow(FILTER_LABELS.index(label))
        return shown_titles(window)

    assert len(switch("ALL TASKS")) == 2

    completed = switch("COMPLETED")
    assert len(completed) == 1
    assert "Finished" in completed[0]

    critical = switch("CRITICAL")
    assert len(critical) == 1
    assert "Still open" in critical[0]

    assert len(switch("ACTIVE")) == 1
    assert len(switch("OVERDUE")) == 0
    assert len(switch("NO DATE")) == 2

    window.filter_list.setCurrentRow(0)
    assert window.selected_task() is None


def test_overdue_filter_selects_past_tasks(window):
    create_task("Old news", due_date="2020-01-01", due_time="09:00")
    create_task("Fresh", due_date="2099-01-01", due_time="09:00")
    window.load_tasks()

    window.filter_list.setCurrentRow(FILTER_LABELS.index("OVERDUE"))

    assert len(shown_titles(window)) == 1
    assert "Old news" in window.task_list.item(0).text()

    assert "OVERDUE" in window.task_list.item(0).text()


# ----------------------------------------------------------------------
# Completing / reopening
# ----------------------------------------------------------------------
def test_completing_recurring_task_rolls_forward(window):
    task_id = create_task(
        "Water the plants",
        due_date="2099-01-10",
        due_time="09:00",
        priority="High",
        recurring=True,
        recurrence="daily",
    )

    window.load_tasks()
    assert window.select_task(task_id)

    window.complete_selected_task()

    tasks = list_tasks()

    assert len(tasks) == 2
    assert get_task(task_id)["completed"] == 1

    created = next(task for task in tasks if task["id"] != task_id)
    assert created["due_date"] == "2099-01-11"
    assert created["due_time"] == "09:00"
    assert created["recurring"] == 1
    assert created["recurrence"] == "daily"
    assert created["priority"] == "High"

    assert "next occurrence" in window.statusBar().currentMessage()


def test_completing_plain_task_creates_no_duplicate(window):
    task_id = create_task("One off", due_date="2099-02-01")

    window.load_tasks()
    window.select_task(task_id)

    window.complete_selected_task()

    tasks = list_tasks()

    assert len(tasks) == 1
    assert tasks[0]["completed"] == 1
    assert window.statusBar().currentMessage() == "Task completed"


def test_buttons_track_completion_state(window):
    task_id = create_task("Toggle me")

    window.load_tasks()
    window.select_task(task_id)

    assert window.complete_button.isEnabled()
    assert not window.reopen_button.isEnabled()

    window.complete_selected_task()

    window.select_task(task_id)

    assert not window.complete_button.isEnabled()
    assert window.reopen_button.isEnabled()


def test_reopen_from_ui(window):
    task_id = create_task("Undo me")
    complete_task(task_id)

    window.load_tasks()
    window.select_task(task_id)

    window.reopen_selected_task()

    task = get_task(task_id)

    assert task["completed"] == 0
    assert task["completed_at"] is None


# ----------------------------------------------------------------------
# Editing
# ----------------------------------------------------------------------
def test_edit_dialog_reads_and_writes_every_field(window):
    from dialogs import EditTaskDialog

    task_id = create_task(
        "Original",
        description="original notes",
        due_date="2099-03-05",
        due_time="14:30",
        priority="Low",
    )
    window.load_tasks()
    task = get_task(task_id)

    dialog = EditTaskDialog(task, parent=window)
    assert dialog.title_input.text() == "Original"
    assert dialog.description_input.toPlainText() == "original notes"
    assert dialog.priority_combo.currentText() == "Low"
    assert dialog.due_check.isChecked()
    assert not dialog.recurrence_check.isChecked()

    dialog.title_input.setText("Renamed")
    dialog.description_input.setPlainText("new notes")
    dialog.priority_combo.setCurrentText("Critical")
    dialog.recurrence_check.setChecked(True)
    dialog.recurrence_combo.setCurrentIndex(
        dialog.recurrence_combo.findData("monthly")
    )

    values = dialog.values()

    assert values == {
        "title": "Renamed",
        "description": "new notes",
        "priority": "Critical",
        "due_date": "2099-03-05",
        "due_time": "14:30",
        "recurring": 1,
        "recurrence": "monthly",
        "is_bill": 0,
        "amount": None,
    }

    dialog.accept()
    assert int(dialog.result()) == 1


def test_edit_dialog_clearing_due_date(window):
    from dialogs import EditTaskDialog

    task = {
        "title": "T",
        "description": "",
        "priority": "Normal",
        "due_date": "2099-03-05",
        "due_time": "14:30",
        "recurring": 0,
        "recurrence": None,
    }

    dialog = EditTaskDialog(task, parent=window)
    dialog.due_check.setChecked(False)

    values = dialog.values()

    assert values["due_date"] is None
    assert values["due_time"] is None


def test_edit_dialog_requires_title(window, monkeypatch):
    from dialogs import EditTaskDialog

    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append(args[2]),
    )

    dialog = EditTaskDialog(
        {"title": "x", "description": "", "priority": "Normal",
         "due_date": None, "due_time": None, "recurring": 0,
         "recurrence": None},
        parent=window,
    )
    dialog.title_input.setText("   ")
    dialog.accept()

    assert int(dialog.result()) == 0
    assert warnings and "title" in warnings[0].lower()


def test_edit_dialog_requires_date_for_recurring(window, monkeypatch):
    from dialogs import EditTaskDialog

    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append(args[2]),
    )

    dialog = EditTaskDialog(
        {"title": "x", "description": "", "priority": "Normal",
         "due_date": None, "due_time": None, "recurring": 0,
         "recurrence": None},
        parent=window,
    )
    dialog.recurrence_check.setChecked(True)
    dialog.due_check.setChecked(False)
    dialog.accept()

    assert int(dialog.result()) == 0
    assert warnings and "due date" in warnings[0].lower()


def test_edit_button_saves_changes(window, monkeypatch):
    task_id = create_task("Before", priority="Normal")
    window.load_tasks()
    window.select_task(task_id)

    class FakeDialog:
        def __init__(self, task, parent=None):
            self.task = task

        def setStyleSheet(self, style):
            pass

        def exec(self):
            return 1

        def values(self):
            return {
                "title": "After",
                "description": "noted",
                "priority": "High",
                "due_date": "2099-05-05",
                "due_time": "08:00",
                "recurring": 0,
                "recurrence": None,
            }

    monkeypatch.setattr("app.EditTaskDialog", FakeDialog)

    window.edit_selected_task()

    task = get_task(task_id)

    assert task["title"] == "After"
    assert task["priority"] == "High"
    assert task["description"] == "noted"
    assert task["due_date"] == "2099-05-05"
    assert window.selected_task()["id"] == task_id
    assert "After" in window.statusBar().currentMessage()


def test_edit_cancel_leaves_task_untouched(window, monkeypatch):
    task_id = create_task("Untouched")
    window.load_tasks()
    window.select_task(task_id)

    class CancelledDialog:
        def __init__(self, task, parent=None):
            pass

        def setStyleSheet(self, style):
            pass

        def exec(self):
            return 0

    monkeypatch.setattr("app.EditTaskDialog", CancelledDialog)

    window.edit_selected_task()

    assert get_task(task_id)["title"] == "Untouched"


# ----------------------------------------------------------------------
# Bulk actions
# ----------------------------------------------------------------------
def test_clear_completed_removes_only_done_tasks(
    window, monkeypatch
):
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )

    create_task("Keep me")
    done_a = create_task("Drop me A")
    done_b = create_task("Drop me B")
    complete_task(done_a)
    complete_task(done_b)

    window.load_tasks()
    window.clear_completed_tasks()

    remaining = list_tasks()

    assert len(remaining) == 1
    assert remaining[0]["title"] == "Keep me"
    assert "Cleared 2" in window.statusBar().currentMessage()


def test_clear_completed_with_nothing_done(
    window, monkeypatch
):
    # No confirmation dialog should appear at all.
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: pytest.fail(
            "should not ask for confirmation"
        ),
    )

    create_task("Only active")

    window.load_tasks()
    window.clear_completed_tasks()

    assert len(list_tasks()) == 1
    assert "No completed tasks" in window.statusBar().currentMessage()


def test_delete_selected_task(window, monkeypatch):
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )

    task_id = create_task("Bye")
    window.load_tasks()
    window.select_task(task_id)

    window.delete_selected_task()

    assert list_tasks() == []
    assert window.selected_task() is None


# ----------------------------------------------------------------------
# Reminders
# ----------------------------------------------------------------------
def test_reminder_toggle_wires_the_timer(
    qapp, tmp_path, monkeypatch, make_settings
):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "gui.db")
    monkeypatch.setattr("app.create_settings", make_settings)

    calls = []
    monkeypatch.setattr(
        "app.check_due_tasks",
        lambda: calls.append(1) or 0,
    )

    win = ImportantTaskManager()

    try:
        # One check runs as soon as the window opens.
        assert calls == [1]
        assert win.reminder_timer.isActive()

        win.reminder_toggle.setChecked(False)
        assert not win.reminder_timer.isActive()
        assert calls == [1]

        win.reminder_toggle.setChecked(True)
        assert win.reminder_timer.isActive()
        assert calls == [1, 1]
        assert "Reminders on" in win.statusBar().currentMessage()
    finally:
        win.close()


def test_reminder_check_survives_a_notification_failure(
    window, monkeypatch
):
    def boom():
        raise RuntimeError("notify-send exploded")

    monkeypatch.setattr("app.check_due_tasks", boom)

    window.run_reminder_check()  # must not raise

    assert "Reminder error" in window.statusBar().currentMessage()


# ----------------------------------------------------------------------
# Persistence
# ----------------------------------------------------------------------
def test_window_state_survives_a_restart(
    qapp, tmp_path, monkeypatch, make_settings
):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "gui.db")
    monkeypatch.setattr("app.create_settings", make_settings)
    initialize_database()

    create_task("Persists too")
    overdue_row = FILTER_LABELS.index("OVERDUE")

    first = ImportantTaskManager()
    first.resize(800, 600)
    first.filter_list.setCurrentRow(overdue_row)
    first.reminder_toggle.setChecked(False)
    first.close()
    first.settings.sync()

    second = ImportantTaskManager()

    try:
        assert second.filter_list.currentRow() == overdue_row
        assert second.reminder_toggle.isChecked() is False
        assert not second.reminder_timer.isActive()
        # restoreGeometry clamps to the screen (the offscreen test
        # display is only 800x800 and adds a small frame margin).
        screen = qapp.primaryScreen().availableGeometry()

        assert abs(second.width() - min(800, screen.width())) <= 4
        assert abs(second.height() - min(600, screen.height())) <= 4

        # The restored view actually applies (nothing is overdue).
        assert len(list_tasks()) == 1
        assert shown_titles(second) == []
    finally:
        second.close()


# ----------------------------------------------------------------------
# Export
# ----------------------------------------------------------------------
def test_export_json_through_the_file_dialog(
    window, monkeypatch, tmp_path
):
    create_task("First", due_date="2099-01-01", due_time="09:00")
    create_task("Second", priority="Critical")
    window.load_tasks()

    target = tmp_path / "out.json"

    monkeypatch.setattr(
        "app.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(target), "JSON Files (*.json)"),
    )

    window.export_tasks()

    assert target.exists()

    data = json.loads(target.read_text(encoding="utf-8"))

    assert len(data) == 2
    assert {entry["title"] for entry in data} == {"First", "Second"}

    by_title = {entry["title"]: entry for entry in data}

    assert by_title["First"]["due_date"] == "2099-01-01"
    assert by_title["First"]["due_time"] == "09:00"
    assert by_title["Second"]["priority"] == "Critical"
    assert "Exported 2" in window.statusBar().currentMessage()


def test_export_csv_through_the_file_dialog(
    window, monkeypatch, tmp_path
):
    from app import EXPORT_FIELDS

    create_task("Alpha", due_date="2099-01-01")
    create_task("Beta", priority="High")
    window.load_tasks()

    target = tmp_path / "out.csv"

    monkeypatch.setattr(
        "app.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(target), "CSV Files (*.csv)"),
    )

    window.export_tasks()

    assert target.exists()

    with open(target, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 2
    assert list(rows[0]) == EXPORT_FIELDS
    assert {row["title"] for row in rows} == {"Alpha", "Beta"}


def test_export_cancel_writes_nothing(window, monkeypatch, tmp_path):
    create_task("Never written")
    window.load_tasks()

    monkeypatch.setattr(
        "app.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: ("", ""),
    )

    before = window.statusBar().currentMessage()

    window.export_tasks()

    # The settings file legitimately lives here; no export file may.
    assert not [
        path for path in tmp_path.iterdir()
        if path.suffix in {".json", ".csv"}
    ]
    assert window.statusBar().currentMessage() == before


def test_export_with_nothing_to_export(window, monkeypatch):
    monkeypatch.setattr(
        "app.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: pytest.fail(
            "the file dialog must not open when there is nothing to export"
        ),
    )

    window.export_tasks()

    assert "Nothing to export" in window.statusBar().currentMessage()


# ----------------------------------------------------------------------
# About
# ----------------------------------------------------------------------
def test_about_dialog_shows_version_and_project_link(window):
    from PySide6.QtWidgets import QLabel

    from dialogs import AboutDialog

    dialog = AboutDialog(parent=window)

    text = "\n".join(
        label.text() for label in dialog.findChildren(QLabel)
    )

    assert APP_VERSION in text
    assert PROJECT_URL in text


def test_about_button_opens_the_dialog(window, monkeypatch):
    opened = []

    class FakeAbout:
        def __init__(self, parent=None):
            opened.append(parent)

        def setStyleSheet(self, style):
            pass

        def exec(self):
            return 1

    monkeypatch.setattr("app.AboutDialog", FakeAbout)

    window.about_button.click()

    assert opened == [window]


# ----------------------------------------------------------------------
# Rendering fidelity
# ----------------------------------------------------------------------
def test_resolved_font_is_monospaced(qapp):
    """Columns rely on a fixed-pitch font being available everywhere."""

    from PySide6.QtGui import QFont, QFontMetrics

    from app import resolve_monospace_font

    metrics = QFontMetrics(QFont(resolve_monospace_font()))

    # QFontInfo.fixedPitch() is unreliable on Windows (it reports
    # False for Consolas), so measure the property that matters.
    assert metrics.horizontalAdvance("i") == metrics.horizontalAdvance("W")


def test_columns_align_in_real_pixels(qapp, window):
    """Header and rows must share column boundaries in device pixels.

    The stylesheet font is only applied once the widget is polished,
    so this measures the window after show() - measuring an unshown
    widget gives the unthemed default font and a false result.
    """

    create_task("Short")
    create_task(
        "X" * 60,
        due_date="2099-01-01",
        due_time="09:00",
        priority="Critical",
    )
    create_task(
        "Recurring one",
        due_date="2099-01-02",
        due_time="08:00",
        recurring=True,
        recurrence="daily",
    )
    create_task("No date at all")
    window.load_tasks()

    window.show()
    qapp.processEvents()

    metrics = QFontMetrics(window.task_list.font())

    # Character offsets where the PRIORITY and DUE columns begin.
    priority_col = TASK_LIST_HEADER.index("PRIORITY") - 1
    due_col = TASK_LIST_HEADER.index("DUE")

    rows = [TASK_LIST_HEADER] + shown_titles(window)

    # Header plus the four tasks, including a truncated title.
    assert len(rows) == 5
    assert any("\u2026" in text for text in rows)

    priority_starts = {
        metrics.horizontalAdvance(text[:priority_col]) for text in rows
    }
    due_starts = {
        metrics.horizontalAdvance(text[:due_col]) for text in rows
    }

    assert len(priority_starts) == 1, f"PRIORITY column misaligned: {priority_starts}"
    assert len(due_starts) == 1, f"DUE column misaligned: {due_starts}"


# ----------------------------------------------------------------------
# Calendar and bills
# ----------------------------------------------------------------------
def today_text():
    return QDate.currentDate().toString("yyyy-MM-dd")


def agenda_titles(window):
    return [
        window.day_agenda.item(row).text()
        for row in range(window.day_agenda.count())
        if window.day_agenda.item(row).flags()
        & Qt.ItemFlag.ItemIsSelectable
    ]


def test_calendar_marks_days_and_lists_the_agenda(window):
    create_task("Plain task", due_date=today_text())
    create_task(
        "Rent",
        due_date=today_text(),
        is_bill=True,
        amount=1200,
    )
    window.load_tasks()

    today = QDate.currentDate()

    # A bill on the same day wins the colour so it is never hidden.
    fmt = window.calendar.dateTextFormat(today)
    assert fmt.foreground().color().name() == RED

    window.calendar.setSelectedDate(today)
    window.refresh_day_agenda()

    rows = agenda_titles(window)

    assert any("Rent" in row and "BILL $1200.00" in row for row in rows)
    assert any("Plain task" in row for row in rows)


def test_calendar_marks_clear_when_a_task_is_deleted(window):
    day = QDate.currentDate()

    task_id = create_task("Only task", due_date=today_text())
    window.load_tasks()

    assert window.calendar.dateTextFormat(day).foreground().style() != (
        Qt.BrushStyle.NoBrush
    )

    delete_task(task_id)
    window.load_tasks()

    assert window.calendar.dateTextFormat(day).foreground().style() == (
        Qt.BrushStyle.NoBrush
    )


def test_agenda_double_click_opens_the_task_in_the_list(window):
    task_id = create_task("Dentist", due_date=today_text())
    window.load_tasks()

    window.calendar.setSelectedDate(QDate.currentDate())
    window.refresh_day_agenda()

    window.open_calendar_task(window.day_agenda.item(0))

    assert window.view_tabs.currentIndex() == 0
    assert window.selected_task()["id"] == task_id


def test_add_bill_from_the_panel(window):
    window.due_check.setChecked(True)
    window.date_edit.setDate(QDate.currentDate())
    window.bill_check.setChecked(True)
    window.bill_amount.setValue(42.5)
    window.task_input.setText("Internet")
    window.add_task()

    task = list_tasks()[0]

    assert task["is_bill"] == 1
    assert task["amount"] == 42.5

    # The bill controls reset so the next task is a plain task.
    assert not window.bill_check.isChecked()
    assert not window.bill_amount.isEnabled()

    assert "BILLS: 1" in window.stats.text()


def test_edit_dialog_round_trips_bill_fields(window):
    from dialogs import EditTaskDialog

    task_id = create_task(
        "Rent",
        due_date=today_text(),
        is_bill=True,
        amount=900,
    )

    dialog = EditTaskDialog(get_task(task_id), parent=window)

    assert dialog.bill_check.isChecked()
    assert dialog.bill_amount.value() == 900

    dialog.bill_amount.setValue(950)

    values = dialog.values()

    assert values["is_bill"] == 1
    assert values["amount"] == 950


def test_add_bill_without_due_date_is_rejected(window, monkeypatch):
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append(args[2]),
    )

    window.due_check.setChecked(False)
    window.bill_check.setChecked(True)
    window.task_input.setText("Rent")
    window.add_task()

    assert warnings and "due date" in warnings[0].lower()
    assert list_tasks() == []


def test_month_summary_follows_the_shown_page(window):
    create_task(
        "Rent",
        due_date=today_text(),
        is_bill=True,
        amount=1200,
    )
    window.load_tasks()

    summary = window.month_summary.text()

    assert "UNPAID" in summary
    assert "$1,200.00" in summary

    today = QDate.currentDate()
    year, month = today.year(), today.month()

    if month == 12:
        year, month = year + 1, 1
    else:
        month += 1

    window.calendar.setCurrentPage(year, month)

    assert "No bills this month" in window.month_summary.text()


def test_monthly_bill_option_requires_a_bill(window):
    assert not window.bill_repeat_check.isEnabled()

    window.bill_check.setChecked(True)
    assert window.bill_repeat_check.isEnabled()

    window.bill_check.setChecked(False)
    assert not window.bill_repeat_check.isEnabled()
    assert not window.bill_repeat_check.isChecked()


def test_monthly_bill_turns_on_the_due_date(window):
    window.due_check.setChecked(False)
    window.bill_check.setChecked(True)
    window.bill_repeat_check.setChecked(True)

    assert window.due_check.isChecked()


def test_add_monthly_bill_from_the_panel(window):
    window.date_edit.setDate(QDate(2099, 1, 31))
    window.bill_check.setChecked(True)
    window.bill_amount.setValue(50)
    window.bill_repeat_check.setChecked(True)
    window.task_input.setText("Rent")
    window.add_task()

    task = list_tasks()[0]

    assert task["is_bill"] == 1
    assert task["amount"] == 50.0
    assert task["due_date"] == "2099-01-31"
    assert task["recurring"] == 1
    assert task["recurrence"] == "monthly"

    assert not window.bill_repeat_check.isChecked()


def test_overdue_monthly_bill_advances_when_tasks_load(window):
    from datetime import date

    task_id = create_task(
        "Rent",
        due_date="2020-01-31",
        is_bill=True,
        amount=1200,
        recurring=True,
        recurrence="monthly",
    )

    window.load_tasks()

    task = get_task(task_id)

    assert task["due_date"] >= date.today().isoformat()
    assert task["is_bill"] == 1
    assert task["amount"] == 1200.0
    assert task["recurrence"] == "monthly"


def select_first_agenda_item(window):
    window.calendar.setSelectedDate(QDate.currentDate())
    window.refresh_day_agenda()
    window.day_agenda.setCurrentRow(0)


def test_mark_bill_paid_from_the_calendar(window):
    task_id = create_task(
        "Rent",
        due_date=today_text(),
        is_bill=True,
        amount=1200,
    )
    window.load_tasks()
    select_first_agenda_item(window)

    assert window.mark_paid_button.isEnabled()

    window.mark_paid_button.click()

    assert get_task(task_id)["completed"] == 1
    # The paid bill now shows as done, so there is nothing to pay.
    assert not window.mark_paid_button.isEnabled()


def test_mark_paid_is_disabled_for_plain_tasks(window):
    create_task("Chore", due_date=today_text())
    window.load_tasks()
    select_first_agenda_item(window)

    assert not window.mark_paid_button.isEnabled()


def test_marking_a_monthly_bill_paid_creates_next_month(window):
    create_task(
        "Rent",
        due_date=today_text(),
        is_bill=True,
        amount=1000,
        recurring=True,
        recurrence="monthly",
    )
    window.load_tasks()
    select_first_agenda_item(window)

    window.mark_paid_button.click()

    tasks = list_tasks()
    unpaid = [task for task in tasks if not task["completed"]]

    assert len(unpaid) == 1
    assert unpaid[0]["amount"] == 1000.0
    assert unpaid[0]["recurrence"] == "monthly"
    assert unpaid[0]["due_date"] > today_text()


def test_undo_reopens_a_paid_bill(window):
    task_id = create_task(
        "Rent",
        due_date=today_text(),
        is_bill=True,
        amount=1200,
    )
    window.load_tasks()
    select_first_agenda_item(window)

    assert not window.undo_paid_button.isEnabled()

    window.mark_paid_button.click()

    assert window.undo_paid_button.isEnabled()

    window.undo_paid_button.click()

    assert get_task(task_id)["completed"] == 0
    assert not window.undo_paid_button.isEnabled()


def test_undo_removes_the_next_month_copy(window):
    create_task(
        "Rent",
        due_date=today_text(),
        is_bill=True,
        amount=1000,
        recurring=True,
        recurrence="monthly",
    )
    window.load_tasks()
    select_first_agenda_item(window)

    window.mark_paid_button.click()
    assert len(list_tasks()) == 2

    window.undo_paid_button.click()

    tasks = list_tasks()

    assert len(tasks) == 1
    assert tasks[0]["completed"] == 0
    assert tasks[0]["due_date"] == today_text()


def test_undo_without_a_payment_does_nothing(window):
    window.undo_paid_button.click()

    assert list_tasks() == []


def test_window_minimum_keeps_every_action_readable(window):
    # The layout minimum is what stops the window shrinking until text
    # is squeezed out of the buttons. Keep it small enough for a
    # 1024x768 laptop, and far below the old 1342px minimum.
    minimum = window.minimumSizeHint()

    if sys.platform != "win32":
        # Windows' offscreen test font reports 96 DPI but renders about
        # 1.5x wider than a real 100% Windows display, so an absolute
        # bound is only meaningful on the other platforms.
        assert minimum.width() <= 900
        assert minimum.height() <= 760

    for button in (
        window.complete_button,
        window.edit_button,
        window.reopen_button,
        window.delete_button,
        window.clear_button,
        window.export_button,
        window.refresh_button,
        window.about_button,
    ):
        # Each label fits inside the width the minimum gives it.
        assert button.minimumSizeHint().width() <= minimum.width()


def test_long_rows_elide_the_title_and_keep_the_marks(window):
    from PySide6.QtWidgets import QStyleOptionViewItem

    from app import TITLE_WIDTH, format_task_row

    create_task(
        "Y" * 70,
        due_date=today_text(),
        is_bill=True,
        amount=42,
    )
    window.load_tasks()

    index = window.task_list.model().index(0, 0)
    option = QStyleOptionViewItem()
    option.rect = QRect(0, 0, 420, 40)

    window.task_list.itemDelegate().initStyleOption(option, index)

    assert "BILL $42.00" in option.text
    assert "\u2026" in option.text
    assert f"[{'Normal':<8}]" in option.text
    assert option.text != format_task_row(list_tasks()[0])
    assert len(option.text) < len(
        format_task_row(list_tasks()[0], title_width=TITLE_WIDTH)
    )


def test_task_list_never_scrolls_sideways(window):
    assert window.task_list.horizontalScrollBarPolicy() == (
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )


def test_sidebar_hides_when_the_window_is_narrow(window):
    # resize events only reach a visible window, so drive the mode
    # directly the same way a real resize would.
    window.resize(1000, 700)
    window.update_layout_mode()
    assert not window.sidebar.isHidden()
    assert window.compact_filter_combo.isHidden()

    window.resize(880, 700)
    window.update_layout_mode()
    assert window.sidebar.isHidden()
    assert not window.compact_filter_combo.isHidden()

    window.resize(1000, 700)
    window.update_layout_mode()
    assert not window.sidebar.isHidden()
    assert window.compact_filter_combo.isHidden()


def test_compact_filter_combo_stays_in_sync(window):
    row = FILTER_LABELS.index("DUE TODAY")

    window.compact_filter_combo.setCurrentIndex(row)
    assert window.filter_list.currentRow() == row

    window.filter_list.setCurrentRow(1)
    assert window.compact_filter_combo.currentIndex() == 1
