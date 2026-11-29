import csv
import json
import sys
from datetime import date, datetime

from PySide6.QtCore import QDate, QSettings, Qt, QTime, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QKeySequence,
    QShortcut,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from config import (
    AMBER,
    APP_NAME,
    APP_VERSION,
    BLACK,
    COMPACT_LAYOUT_WIDTH,
    CYAN,
    DEFAULT_WINDOW_HEIGHT,
    DEFAULT_WINDOW_WIDTH,
    GREEN,
    GREEN_DARK,
    GREEN_DIM,
    MONOSPACE_FONTS,
    MUTED,
    RED,
    REMINDER_INTERVAL_SECONDS,
    SETTINGS_APP,
    SETTINGS_ORG,
)
from database import initialize_database
from dialogs import (
    AboutDialog,
    EditTaskDialog,
    setup_due_widgets,
    widget_due_values,
)
from scheduler import check_due_tasks
from tasks import (
    advance_overdue_monthly_bills,
    complete_recurring_task,
    create_task,
    delete_completed_tasks,
    delete_task,
    get_overdue_tasks,
    get_task,
    list_tasks,
    reopen_task,
    update_task,
)

# Sidebar filters. Labels and predicates are kept together so the
# sidebar and the filtering logic can never drift apart.
FILTER_LABELS = [
    "ALL TASKS",
    "ACTIVE",
    "COMPLETED",
    "OVERDUE",
    "DUE TODAY",
    "HIGH PRIORITY",
    "CRITICAL",
    "RECURRING",
    "BILLS",
    "NO DATE",
]

SORT_ORDERS = ["PRIORITY", "DUE DATE", "TITLE", "NEWEST"]

EXPORT_FIELDS = [
    "id",
    "title",
    "description",
    "due_date",
    "due_time",
    "priority",
    "completed",
    "recurring",
    "recurrence",
    "is_bill",
    "amount",
    "created_at",
    "completed_at",
]

TITLE_WIDTH = 32

AGENDA_TITLE_WIDTH = 34

# Item role holding the task dict, so the delegate can re-format it.
TASK_DATA_ROLE = Qt.ItemDataRole.UserRole.value + 1

TASK_LIST_HEADER = (
    f"{'ST':<2}  {'TASK':<{TITLE_WIDTH}}  "
    f"[{'PRIORITY':<8}]  {'DUE':<16} MARKS"
)


def build_filters(overdue_ids, today):
    """Return ``(label, predicate)`` pairs for the sidebar."""

    predicates = {
        "ALL TASKS": lambda task: True,
        "ACTIVE": lambda task: not task["completed"],
        "COMPLETED": lambda task: task["completed"],
        "OVERDUE": lambda task: task["id"] in overdue_ids,
        "DUE TODAY": lambda task: task["due_date"] == today,
        "HIGH PRIORITY": lambda task: (
            task["priority"] == "High" and not task["completed"]
        ),
        "CRITICAL": lambda task: (
            task["priority"] == "Critical" and not task["completed"]
        ),
        "RECURRING": lambda task: (
            task["recurring"] and not task["completed"]
        ),
        "BILLS": lambda task: (
            task.get("is_bill") and not task["completed"]
        ),
        "NO DATE": lambda task: not task["due_date"],
    }

    return [(label, predicates[label]) for label in FILTER_LABELS]


def format_task_row(task, overdue_ids=frozenset(), title_width=TITLE_WIDTH):
    """Render one task as a fixed-width row for the list widget."""

    status = "\u2713" if task["completed"] else "\u25a1"

    title = task["title"]
    if len(title) > title_width:
        title = title[: max(title_width - 1, 0)] + "\u2026"

    if task["due_date"]:
        due = task["due_date"]
        if task["due_time"]:
            due += f" {task['due_time']}"
    else:
        due = "-"

    marks = []
    if task["id"] in overdue_ids and not task["completed"]:
        marks.append("OVERDUE")
    if task["recurring"]:
        marks.append("\u21bb")
    if task.get("is_bill"):
        amount = task.get("amount")
        marks.append(
            f"BILL ${amount:.2f}"
            if amount is not None
            else "BILL"
        )

    suffix = f" {' '.join(marks)}" if marks else ""

    return (
        f"{status:<2}  {title:<{title_width}}  "
        f"[{task['priority']:<8}]  {due:<16}{suffix}"
    )


def fit_task_row(task, overdue_ids, max_width, metrics):
    """Shorten the title until the row fits ``max_width`` pixels.

    Priority, due date and marks keep their space; only the title shrinks
    (with an ellipsis), so no column disappears in a narrow window.
    """

    for width in range(TITLE_WIDTH, 7, -1):
        row = format_task_row(task, overdue_ids, width)

        if metrics.horizontalAdvance(row) <= max_width:
            return row

    return format_task_row(task, overdue_ids, 8)


class TaskRowDelegate(QStyledItemDelegate):
    """Paint task rows at the width the view actually has."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.overdue_ids = frozenset()

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)

        task = index.data(TASK_DATA_ROLE)

        if not isinstance(task, dict) or option.rect.width() <= 0:
            return

        option.text = fit_task_row(
            task,
            self.overdue_ids,
            option.rect.width() - 24,
            option.fontMetrics,
        )


def month_bill_summary(tasks, year, month):
    """Return ``(unpaid_count, unpaid_total, paid_count)`` for a month."""

    prefix = f"{year:04d}-{month:02d}"

    unpaid = []
    paid = 0

    for task in tasks:
        if not task.get("is_bill"):
            continue

        if (task["due_date"] or "")[:7] != prefix:
            continue

        if task["completed"]:
            paid += 1
        else:
            unpaid.append(task)

    total = sum(float(task["amount"] or 0) for task in unpaid)

    return len(unpaid), total, paid


def format_agenda_row(task):
    """Render one row for the calendar's selected-day agenda."""

    status = "\u2713" if task["completed"] else "\u25a1"
    when = task["due_time"] or "--:--"

    title = task["title"]
    if len(title) > AGENDA_TITLE_WIDTH:
        title = title[: AGENDA_TITLE_WIDTH - 1] + "\u2026"

    marks = []
    if task.get("is_bill"):
        amount = task.get("amount")
        marks.append(
            f"BILL ${amount:.2f}"
            if amount is not None
            else "BILL"
        )

    suffix = f"  {' '.join(marks)}" if marks else ""

    return f"{status}  {when}  {title}{suffix}"


def sort_tasks(tasks, order):
    """Sort a copy of ``tasks`` for display."""

    if order == "DUE DATE":
        return sorted(
            tasks,
            key=lambda task: (
                task["due_date"] is None,
                task["due_date"] or "",
                task["due_time"] or "",
            ),
        )

    if order == "TITLE":
        return sorted(tasks, key=lambda task: task["title"].lower())

    if order == "NEWEST":
        return sorted(
            tasks,
            key=lambda task: task["created_at"] or "",
            reverse=True,
        )

    # PRIORITY keeps the database order, which already sorts by
    # priority, then due date, then id.
    return list(tasks)


def export_json(tasks, path):
    """Write ``tasks`` to ``path`` as pretty-printed JSON."""

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            [{field: task.get(field) for field in EXPORT_FIELDS} for task in tasks],
            handle,
            indent=2,
            ensure_ascii=False,
        )


def export_csv(tasks, path):
    """Write ``tasks`` to ``path`` as CSV."""

    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXPORT_FIELDS)
        writer.writeheader()

        for task in tasks:
            writer.writerow({field: task.get(field) for field in EXPORT_FIELDS})


def create_settings():
    """Build the QSettings object used to persist window state."""

    return QSettings(SETTINGS_ORG, SETTINGS_APP)


def resolve_monospace_font():
    """Return the first installed monospaced family from config.

    Fixed-pitch text is what keeps the task rows aligned, and DejaVu
    Sans Mono only ships on Linux. Fall back to the platform's fixed
    font when none of the preferred families are installed.
    """

    available = set(QFontDatabase.families())

    for family in MONOSPACE_FONTS:
        if family in available:
            return family

    return QFontDatabase.systemFont(
        QFontDatabase.SystemFont.FixedFont
    ).family()


class ImportantTaskManager(QMainWindow):
    def __init__(self):
        super().__init__()

        initialize_database()

        self.mono_family = resolve_monospace_font()
        self.settings = create_settings()
        self.all_tasks = []
        self.overdue_ids = set()
        self.marked_dates = set()
        self.last_bill_payment = None
        self.compact_mode = None
        self.current_day = datetime.now().strftime("%Y-%m-%d")

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")

        # Open no larger than the screen, or the bottom buttons end up
        # off-screen on small laptops.
        width, height = DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT
        screen = QApplication.primaryScreen()

        if screen is not None:
            area = screen.availableGeometry()
            width = min(width, area.width() - 60)
            height = min(height, area.height() - 90)

        self.resize(width, height)

        self.setStyleSheet(f"""
            QMainWindow, QWidget {{
                background-color: {BLACK};
                color: {GREEN};
                font-family: "{self.mono_family}";
            }}

            QLabel {{
                color: {GREEN};
            }}

            QLineEdit, QComboBox, QDateEdit, QTimeEdit, QPlainTextEdit,
            QDoubleSpinBox {{
                background-color: #00140a;
                border: 1px solid {GREEN_DIM};
                border-radius: 4px;
                padding: 10px;
                color: {GREEN};
                selection-background-color: {GREEN};
                selection-color: black;
            }}

            QLineEdit:disabled, QComboBox:disabled,
            QDateEdit:disabled, QTimeEdit:disabled,
            QDoubleSpinBox:disabled {{
                color: {MUTED};
                border-color: #07351c;
            }}

            QComboBox QAbstractItemView {{
                background-color: #00140a;
                color: {GREEN};
                selection-background-color: {GREEN_DARK};
            }}

            QPushButton {{
                background-color: #00140a;
                border: 1px solid {GREEN};
                border-radius: 4px;
                padding: 9px 14px;
                color: {GREEN};
                font-weight: bold;
            }}

            QPushButton:hover {{
                background-color: {GREEN};
                color: black;
            }}

            QPushButton:disabled {{
                border-color: #07351c;
                color: #275c3d;
                background-color: {BLACK};
            }}

            QPushButton:disabled:hover {{
                background-color: {BLACK};
                color: #275c3d;
            }}

            QCheckBox {{
                color: {GREEN};
                spacing: 8px;
                padding: 6px;
            }}

            QCheckBox::indicator {{
                width: 16px;
                height: 16px;
                border: 1px solid {GREEN_DIM};
                background-color: #00140a;
                border-radius: 3px;
            }}

            QCheckBox::indicator:checked {{
                background-color: {GREEN};
                border-color: {GREEN};
            }}

            QListWidget {{
                background-color: #010b05;
                border: 1px solid {GREEN_DIM};
                color: {GREEN};
                font-size: 13px;
                outline: none;
            }}

            QListWidget::item {{
                padding: 9px 10px;
                border-bottom: 1px solid #07351c;
            }}

            QListWidget::item:selected {{
                background-color: #06351c;
                border: 1px solid {GREEN};
            }}

            QFrame#panel {{
                background-color: #010b05;
                border: 1px solid {GREEN_DIM};
                border-radius: 6px;
            }}

            QTabWidget::pane {{
                border: 1px solid {GREEN_DIM};
                border-radius: 6px;
                top: -1px;
            }}

            QTabBar::tab {{
                background-color: #010b05;
                color: {GREEN_DIM};
                border: 1px solid {GREEN_DIM};
                border-bottom: none;
                border-top-left-radius: 4px;
                border-top-right-radius: 4px;
                padding: 8px 18px;
                margin-right: 4px;
                font-weight: bold;
            }}

            QTabBar::tab:selected {{
                color: {GREEN};
                background-color: #00140a;
            }}

            QTabBar::tab:hover {{
                color: {GREEN};
            }}

            QCalendarWidget QWidget {{
                background-color: #010b05;
                color: {GREEN};
            }}

            QCalendarWidget QWidget#qt_calendar_navigationbar {{
                background-color: #00140a;
            }}

            QCalendarWidget QToolButton {{
                background-color: transparent;
                border: none;
                color: {GREEN};
                padding: 4px;
            }}

            QCalendarWidget QToolButton:hover {{
                background-color: {GREEN_DARK};
            }}

            QCalendarWidget QMenu {{
                background-color: #00140a;
                color: {GREEN};
            }}

            QCalendarWidget QSpinBox {{
                background-color: #00140a;
                color: {GREEN};
                border: 1px solid {GREEN_DIM};
            }}

            QCalendarWidget QHeaderView::section {{
                background-color: #00140a;
                color: {CYAN};
                border: none;
                padding: 6px 0px;
            }}

            QCalendarWidget QAbstractItemView:enabled {{
                background-color: #010b05;
                color: {GREEN};
                selection-background-color: {GREEN_DARK};
                selection-color: {GREEN};
            }}

            QCalendarWidget QAbstractItemView:disabled {{
                color: #275c3d;
            }}

            QStatusBar {{
                background-color: #010b05;
                color: {CYAN};
                border-top: 1px solid #07351c;
            }}

            QToolTip {{
                background-color: #010b05;
                color: {GREEN};
                border: 1px solid {GREEN_DIM};
            }}
        """)

        self.build_ui()

        self.reminder_timer = QTimer(self)
        self.reminder_timer.setInterval(REMINDER_INTERVAL_SECONDS * 1000)
        self.reminder_timer.timeout.connect(self.run_reminder_check)

        self.reminder_toggle.toggled.connect(self.set_reminders_enabled)

        self.restore_settings()
        self.load_tasks()

        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self.update_clock)
        self.clock_timer.start(1000)
        self.update_clock()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(10)

        # HEADER
        header = QHBoxLayout()

        title = QLabel("IMPORTANT TASK MANAGER")
        title.setFont(
            QFont(self.mono_family, 26, QFont.Weight.Bold)
        )
        title.setStyleSheet(f"color: {GREEN}; padding: 6px;")

        self.reminder_toggle = QCheckBox("REMINDERS")
        self.reminder_toggle.setToolTip(
            "Send a desktop notification when a task with a "
            f"time becomes due (checked every "
            f"{REMINDER_INTERVAL_SECONDS}s)."
        )
        self.reminder_toggle.setChecked(True)

        self.clock = QLabel()
        self.clock.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.clock.setStyleSheet(
            f"color: {CYAN}; font-size: 16px; padding: 8px;"
        )

        header.addWidget(title)
        header.addStretch()

        root.addLayout(header)

        # Reminders and the clock share the subtitle row so the header
        # never needs more width than the title itself.
        subtitle = QLabel(
            "> SYSTEM READY  //  PLAN > EXECUTE > COMPLETE"
        )
        subtitle.setStyleSheet(
            f"color: {GREEN_DIM}; font-size: 13px;"
        )

        status_row = QHBoxLayout()
        status_row.addWidget(subtitle)
        status_row.addStretch()
        status_row.addWidget(self.reminder_toggle)
        status_row.addWidget(self.clock)

        root.addLayout(status_row)

        # ADD TASK PANEL
        add_panel = QFrame()
        add_panel.setObjectName("panel")

        add_layout = QVBoxLayout(add_panel)
        add_layout.setSpacing(8)

        primary_row = QHBoxLayout()
        options_row = QHBoxLayout()
        options_row.setSpacing(8)

        self.task_input = QLineEdit()
        self.task_input.setPlaceholderText(
            "Enter a new task, then press Enter..."
        )
        self.task_input.setToolTip("Press Enter to add the task")

        self.priority_combo = QComboBox()
        self.priority_combo.addItems(["Low", "Normal", "High", "Critical"])

        self.due_check = QCheckBox("DUE")
        self.due_check.setToolTip(
            "Uncheck for a task with no due date at all"
        )

        self.date_edit = QDateEdit()
        self.date_edit.setFixedWidth(132)

        self.time_edit = QTimeEdit()
        self.time_edit.setFixedWidth(96)

        now = datetime.now()
        setup_due_widgets(
            self.due_check,
            self.date_edit,
            self.time_edit,
            QDate(now.year, now.month, now.day),
            True,
        )
        # Default the picker to the current time rather than the
        # --:-- sentinel used for "no time".
        self.time_edit.setTime(QTime(now.hour, now.minute))

        add_button = QPushButton("+ ADD TASK")
        add_button.clicked.connect(self.add_task)

        self.bill_check = QCheckBox("BILL")
        self.bill_check.setToolTip(
            "Track this as a bill and remind you before it is due"
        )

        self.bill_amount = QDoubleSpinBox()
        self.bill_amount.setPrefix("$")
        self.bill_amount.setDecimals(2)
        self.bill_amount.setMaximum(1_000_000.00)
        self.bill_amount.setEnabled(False)
        self.bill_amount.setToolTip("Bill amount")
        self.bill_amount.setFixedWidth(110)

        self.bill_repeat_check = QCheckBox("MONTHLY")
        self.bill_repeat_check.setEnabled(False)
        self.bill_repeat_check.setToolTip(
            "Repeat this bill every month on the due day"
        )

        self.bill_check.toggled.connect(self._sync_bill_controls)
        self.bill_repeat_check.toggled.connect(self._sync_bill_repeat)

        primary_row.addWidget(self.task_input, 1)
        primary_row.addWidget(self.priority_combo)
        primary_row.addWidget(add_button)

        options_row.addWidget(self.due_check)
        options_row.addWidget(self.date_edit)
        options_row.addWidget(self.time_edit)
        options_row.addSpacing(12)
        options_row.addWidget(self.bill_check)
        options_row.addWidget(self.bill_amount)
        options_row.addWidget(self.bill_repeat_check)
        options_row.addStretch()

        add_layout.addLayout(primary_row)
        add_layout.addLayout(options_row)

        root.addWidget(add_panel)

        # MAIN AREA
        body = QHBoxLayout()

        # SIDEBAR
        self.sidebar = QFrame()
        self.sidebar.setObjectName("panel")
        self.sidebar.setFixedWidth(235)

        side = QVBoxLayout(self.sidebar)

        side_title = QLabel("TASK FILTERS")
        side_title.setStyleSheet(f"font-weight: bold; color: {CYAN};")
        side.addWidget(side_title)

        self.filter_list = QListWidget()
        # Ten filters need to fit without a scrollbar eating the width.
        self.filter_list.setStyleSheet(
            "QListWidget::item { padding: 7px 8px; }"
        )
        self.filter_list.addItems(FILTER_LABELS)
        self.filter_list.setCurrentRow(0)
        side.addWidget(self.filter_list, 1)

        self.stats = QLabel()
        self.stats.setStyleSheet(f"color: {GREEN_DIM}; padding: 8px;")
        side.addWidget(self.stats)

        body.addWidget(self.sidebar)

        # TASK LIST
        task_panel = QFrame()
        task_panel.setObjectName("panel")

        task_layout = QVBoxLayout(task_panel)

        # Search + sort row
        search_row = QHBoxLayout()

        search_label = QLabel("SEARCH:")
        search_label.setStyleSheet(f"color: {CYAN}; font-weight: bold;")

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Filter by title or notes..."
        )
        self.search_input.setClearButtonEnabled(True)

        self.sort_combo = QComboBox()
        self.sort_combo.addItems(SORT_ORDERS)
        self.sort_combo.setToolTip("Sort the current view")

        # Mirrors the sidebar filters and only appears in compact mode.
        self.compact_filter_combo = QComboBox()
        self.compact_filter_combo.addItems(FILTER_LABELS)
        self.compact_filter_combo.setToolTip(
            "Filter (the sidebar is hidden in compact mode)"
        )
        self.compact_filter_combo.hide()

        search_row.addWidget(search_label)
        search_row.addWidget(self.search_input, 1)
        search_row.addWidget(self.compact_filter_combo)
        search_row.addWidget(self.sort_combo)

        task_layout.addLayout(search_row)

        table_header = QLabel(TASK_LIST_HEADER)
        table_header.setStyleSheet(
            f"color: {CYAN}; font-weight: bold; padding: 8px;"
        )
        # The fixed-width header must not force the window to stay
        # wider than a small screen; it clips instead.
        table_header.setMinimumWidth(1)
        table_header.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        task_layout.addWidget(table_header)

        self.task_list = QListWidget()
        self.task_list.setUniformItemSizes(True)
        self.task_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.task_list.setTextElideMode(Qt.TextElideMode.ElideRight)

        self.task_row_delegate = TaskRowDelegate(self.task_list)
        self.task_list.setItemDelegate(self.task_row_delegate)

        task_layout.addWidget(self.task_list, 1)

        self.detail_label = QLabel()
        self.detail_label.setWordWrap(True)
        self.detail_label.setMaximumHeight(46)
        self.detail_label.setStyleSheet(
            f"color: {GREEN_DIM}; font-size: 12px; padding: 6px;"
        )
        task_layout.addWidget(self.detail_label)

        self.view_tabs = QTabWidget()
        self.view_tabs.setDocumentMode(True)
        self.view_tabs.addTab(task_panel, "TASKS")
        self.view_tabs.addTab(self.build_calendar_panel(), "CALENDAR")

        body.addWidget(self.view_tabs, 1)

        root.addLayout(body, 1)

        # BOTTOM BUTTONS
        self.complete_button = QPushButton("✓ COMPLETE")
        self.complete_button.clicked.connect(self.complete_selected_task)
        self.complete_button.setToolTip(
            "Recurring tasks automatically roll forward"
        )

        self.edit_button = QPushButton("EDIT")
        self.edit_button.clicked.connect(self.edit_selected_task)
        self.edit_button.setToolTip("Double-click a task or press F2")

        self.reopen_button = QPushButton("REOPEN")
        self.reopen_button.clicked.connect(self.reopen_selected_task)

        self.delete_button = QPushButton("✕ DELETE")
        self.delete_button.setStyleSheet(f"""
            QPushButton {{
                background-color: #100303;
                border: 1px solid {RED};
                color: {RED};
                padding: 10px 18px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: {RED};
                color: black;
            }}
            QPushButton:disabled {{
                background-color: {BLACK};
                border-color: #4a1010;
                color: #6b2020;
            }}
        """)
        self.delete_button.clicked.connect(self.delete_selected_task)

        self.clear_button = QPushButton("CLEAR COMPLETED")
        self.clear_button.clicked.connect(self.clear_completed_tasks)
        self.clear_button.setToolTip(
            "Delete every completed task at once"
        )

        self.export_button = QPushButton("EXPORT...")
        self.export_button.clicked.connect(self.export_tasks)
        self.export_button.setToolTip("Save a JSON or CSV backup")

        self.refresh_button = QPushButton("↻ REFRESH")
        self.refresh_button.clicked.connect(self.load_tasks)
        self.refresh_button.setToolTip("Reload from the database (F5)")

        self.about_button = QPushButton("ABOUT")
        self.about_button.clicked.connect(self.show_about)
        self.about_button.setToolTip("Version and project link")

        # Two rows: nine buttons in one row forced the whole window to
        # stay wider than a small laptop screen.
        primary_buttons = QHBoxLayout()
        primary_buttons.addWidget(self.complete_button)
        primary_buttons.addWidget(self.edit_button)
        primary_buttons.addWidget(self.reopen_button)
        primary_buttons.addWidget(self.delete_button)
        primary_buttons.addStretch()

        secondary_buttons = QHBoxLayout()
        secondary_buttons.addWidget(self.clear_button)
        secondary_buttons.addWidget(self.export_button)
        secondary_buttons.addWidget(self.refresh_button)
        secondary_buttons.addWidget(self.about_button)
        secondary_buttons.addStretch()

        button_rows = QVBoxLayout()
        button_rows.setSpacing(8)
        button_rows.addLayout(primary_buttons)
        button_rows.addLayout(secondary_buttons)

        root.addLayout(button_rows)

        self.setCentralWidget(central)

        # Signals are wired after every widget exists so the
        # initial widget population above cannot trigger a filter
        # run against a half-built UI.
        self.task_input.returnPressed.connect(self.add_task)
        self.filter_list.currentRowChanged.connect(self.apply_filter)
        self.compact_filter_combo.currentIndexChanged.connect(
            self.filter_list.setCurrentRow
        )
        self.search_input.textChanged.connect(self.apply_filter)
        self.sort_combo.currentTextChanged.connect(self.apply_filter)
        self.task_list.currentRowChanged.connect(self.on_selection_changed)
        self.task_list.itemDoubleClicked.connect(self.edit_selected_task)

        shortcut_search = QShortcut(QKeySequence("Ctrl+F"), self)
        shortcut_search.activated.connect(self.focus_search)

        shortcut_new = QShortcut(QKeySequence("Ctrl+N"), self)
        shortcut_new.activated.connect(self.focus_new_task)

        shortcut_delete = QShortcut(
            QKeySequence("Delete"), self.task_list
        )
        shortcut_delete.activated.connect(self.delete_selected_task)

        shortcut_edit = QShortcut(QKeySequence("F2"), self.task_list)
        shortcut_edit.activated.connect(self.edit_selected_task)

        shortcut_refresh = QShortcut(QKeySequence("F5"), self)
        shortcut_refresh.activated.connect(self.load_tasks)

        self.statusBar().showMessage(
            "Ctrl+F search  ·  Ctrl+N new task  ·  F2 edit  ·  "
            "Del delete  ·  F5 refresh  ·  double-click to edit"
        )

    def build_calendar_panel(self):
        """Build the calendar tab: a month view plus a day agenda."""

        panel = QFrame()
        panel.setObjectName("panel")

        layout = QHBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(12)

        calendar_side = QVBoxLayout()
        calendar_side.setSpacing(8)

        self.calendar = QCalendarWidget()
        self.calendar.setGridVisible(True)
        # Allow a compact minimum; at normal sizes it still expands.
        self.calendar.setMinimumSize(230, 215)
        self.calendar.setVerticalHeaderFormat(
            QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader
        )
        self.calendar.setHorizontalHeaderFormat(
            QCalendarWidget.HorizontalHeaderFormat.ShortDayNames
        )
        self.calendar.setSelectedDate(QDate.currentDate())
        self.calendar.selectionChanged.connect(self.refresh_day_agenda)
        self.calendar.currentPageChanged.connect(
            self.apply_calendar_marks
        )
        self.calendar.currentPageChanged.connect(
            self.refresh_month_summary
        )

        today_button = QPushButton("TODAY")
        today_button.clicked.connect(self.show_today)

        calendar_side.addWidget(self.calendar, 1)
        calendar_side.addWidget(today_button)

        layout.addLayout(calendar_side, 3)

        agenda_side = QVBoxLayout()
        agenda_side.setSpacing(8)

        self.day_label = QLabel()
        self.day_label.setStyleSheet(
            f"color: {CYAN}; font-weight: bold; padding: 4px;"
        )

        self.day_agenda = QListWidget()
        # Wrap long titles instead of clipping them in a narrow agenda.
        self.day_agenda.setWordWrap(True)
        self.day_agenda.setUniformItemSizes(False)
        self.day_agenda.setToolTip(
            "Double-click a task to open it in the task list"
        )
        self.day_agenda.itemDoubleClicked.connect(
            self.open_calendar_task
        )
        self.day_agenda.currentRowChanged.connect(
            self.update_mark_paid_state
        )

        self.mark_paid_button = QPushButton("\u2713 PAID")
        self.mark_paid_button.setEnabled(False)
        self.mark_paid_button.setToolTip(
            "Mark the selected bill paid; a monthly bill creates "
            "next month's"
        )
        self.mark_paid_button.clicked.connect(
            self.mark_selected_bill_paid
        )

        self.undo_paid_button = QPushButton("\u21ba UNDO")
        self.undo_paid_button.setEnabled(False)
        self.undo_paid_button.setToolTip(
            "Reopen the last bill marked paid and remove next month's "
            "copy"
        )
        self.undo_paid_button.clicked.connect(
            self.undo_last_bill_payment
        )

        # Short labels keep both buttons on one row in a narrow window.
        paid_row = QHBoxLayout()
        paid_row.setSpacing(6)
        paid_row.addWidget(self.mark_paid_button, 1)
        paid_row.addWidget(self.undo_paid_button)

        self.calendar.setToolTip(
            "Red = bills due, green = tasks due. "
            "Double-click an agenda item to open it"
        )

        self.month_summary = QLabel()
        self.month_summary.setWordWrap(True)
        self.month_summary.setStyleSheet(
            f"color: {CYAN}; background-color: #00140a; "
            f"border: 1px solid {GREEN_DIM}; border-radius: 4px; "
            f"padding: 8px; font-weight: bold;"
        )

        agenda_side.addWidget(self.day_label)
        agenda_side.addWidget(self.day_agenda, 1)
        agenda_side.addLayout(paid_row)
        agenda_side.addWidget(self.month_summary)

        layout.addLayout(agenda_side, 2)

        return panel

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def restore_settings(self):
        geometry = self.settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

        row = self.settings.value("filter_row", 0)
        try:
            row = int(row)
        except (TypeError, ValueError):
            row = 0

        if 0 <= row < self.filter_list.count():
            self.filter_list.setCurrentRow(row)

        reminders_on = self.settings.value("reminders", True, type=bool)

        self.reminder_toggle.blockSignals(True)
        self.reminder_toggle.setChecked(reminders_on)
        self.reminder_toggle.blockSignals(False)

        self.set_reminders_enabled(reminders_on)

    def showEvent(self, event):
        super().showEvent(event)
        self.update_layout_mode()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_layout_mode()

    def update_layout_mode(self):
        """Hide the sidebar and show the filter dropdown when narrow."""

        if not hasattr(self, "sidebar"):
            return

        compact = self.width() < COMPACT_LAYOUT_WIDTH

        if compact == self.compact_mode:
            return

        self.compact_mode = compact
        self.sidebar.setVisible(not compact)
        self.compact_filter_combo.setVisible(compact)

    def closeEvent(self, event):
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("filter_row", self.filter_list.currentRow())
        self.settings.setValue(
            "reminders",
            self.reminder_toggle.isChecked(),
        )

        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Reminders
    # ------------------------------------------------------------------
    def set_reminders_enabled(self, enabled):
        if enabled:
            self.reminder_timer.start()
            self.run_reminder_check()
            message = (
                f"Reminders on - checking every "
                f"{REMINDER_INTERVAL_SECONDS}s"
            )
        else:
            self.reminder_timer.stop()
            message = "Reminders off"

        self.settings.setValue("reminders", enabled)
        self.statusBar().showMessage(message, 4000)

    def run_reminder_check(self):
        try:
            sent = check_due_tasks()
        except Exception as exc:
            # A reminder failure must never take the window down.
            self.statusBar().showMessage(f"Reminder error: {exc}", 6000)
            return

        if sent:
            self.statusBar().showMessage(
                f"Sent {sent} task reminder(s)", 5000
            )

    # ------------------------------------------------------------------
    # Display
    # ------------------------------------------------------------------
    def update_clock(self):
        now = datetime.now()
        self.clock.setText(now.strftime("%a %b %d %Y   %I:%M:%S %p"))

        today = now.strftime("%Y-%m-%d")

        # Crossing midnight changes what counts as overdue and what
        # the calendar highlights, so refresh once when the day flips.
        if today != self.current_day:
            self.current_day = today
            self.load_tasks()

    # ------------------------------------------------------------------
    # Calendar
    # ------------------------------------------------------------------
    def refresh_calendar(self):
        self.apply_calendar_marks()
        self.refresh_day_agenda()
        self.refresh_month_summary()

    def refresh_month_summary(self, *_):
        """Show the unpaid bills and their total for the shown month."""

        if not hasattr(self, "month_summary"):
            return

        year = self.calendar.yearShown()
        month = self.calendar.monthShown()

        unpaid, total, paid = month_bill_summary(
            self.all_tasks, year, month
        )

        month_name = date(year, month, 1).strftime("%B %Y").upper()

        if unpaid:
            detail = f"{unpaid} UNPAID  ·  ${total:,.2f}"
        elif paid:
            detail = "All bills paid"
        else:
            detail = "No bills this month"

        if paid and unpaid:
            detail += f"  ·  {paid} PAID"

        self.month_summary.setText(
            f"{month_name} BILLS\n{detail}"
        )

    def apply_calendar_marks(self, *_):
        """Colour every day that has tasks or bills due."""

        for day in self.marked_dates:
            self.calendar.setDateTextFormat(
                QDate(day.year, day.month, day.day),
                QTextCharFormat(),
            )

        self.marked_dates = set()

        days = {}

        for task in self.all_tasks:
            if not task["due_date"]:
                continue

            try:
                day = datetime.strptime(
                    task["due_date"], "%Y-%m-%d"
                ).date()
            except ValueError:
                continue

            counts = days.setdefault(
                day, {"bills": 0, "tasks": 0, "done": 0}
            )

            if task["completed"]:
                counts["done"] += 1
            elif task.get("is_bill"):
                counts["bills"] += 1
            else:
                counts["tasks"] += 1

        for day, counts in days.items():
            fmt = QTextCharFormat()
            fmt.setFontWeight(QFont.Weight.Bold)

            if counts["bills"]:
                fmt.setForeground(QBrush(QColor(RED)))
            elif counts["tasks"]:
                fmt.setForeground(QBrush(QColor(GREEN)))
            else:
                fmt.setForeground(QBrush(QColor(MUTED)))

            self.calendar.setDateTextFormat(
                QDate(day.year, day.month, day.day), fmt
            )
            self.marked_dates.add(day)

    def refresh_day_agenda(self, *_):
        if not hasattr(self, "day_agenda"):
            return

        selected = self.calendar.selectedDate().toString("yyyy-MM-dd")
        self.day_label.setText(f"AGENDA  //  {selected}")

        tasks = [
            task
            for task in self.all_tasks
            if task["due_date"] == selected
        ]
        tasks = sort_tasks(tasks, "DUE DATE")

        self.day_agenda.clear()

        for task in tasks:
            item = QListWidgetItem(format_agenda_row(task))
            item.setData(Qt.ItemDataRole.UserRole, task["id"])
            item.setToolTip(self.describe_task(task))

            if task["completed"]:
                item.setForeground(QColor(MUTED))
            elif task.get("is_bill"):
                item.setForeground(QColor(AMBER))
            elif task["priority"] == "Critical":
                item.setForeground(QColor(RED))

            self.day_agenda.addItem(item)

        if not tasks:
            empty = QListWidgetItem("   - nothing due this day -")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.day_agenda.addItem(empty)

        self.update_mark_paid_state()

    def selected_agenda_task(self):
        item = self.day_agenda.currentItem()

        if item is None:
            return None

        task_id = item.data(Qt.ItemDataRole.UserRole)

        if task_id is None:
            return None

        for task in self.all_tasks:
            if task["id"] == task_id:
                return task

        return None

    def update_mark_paid_state(self, *_):
        if not hasattr(self, "mark_paid_button"):
            return

        task = self.selected_agenda_task()

        self.mark_paid_button.setEnabled(
            task is not None
            and bool(task.get("is_bill"))
            and not task["completed"]
        )

    def mark_selected_bill_paid(self):
        """Mark the bill selected in the agenda as paid."""

        task = self.selected_agenda_task()

        if task is None or not task.get("is_bill") or task["completed"]:
            self.update_mark_paid_state()
            return

        try:
            result = complete_recurring_task(task["id"])
        except Exception as exc:
            QMessageBox.critical(self, "Bill Error", str(exc))
            return

        self.load_tasks()

        message = f"Bill paid: {task['title']}"
        next_task_id = None
        next_due_date = None

        if isinstance(result, dict) and "next_task" in result:
            next_task = result["next_task"]
            next_task_id = next_task["id"]
            next_due_date = next_task["due_date"]

            due = (
                f"{next_task['due_date']} "
                f"{next_task['due_time'] or ''}"
            ).strip()
            message += f" - next due {due}"

        self.last_bill_payment = {
            "task_id": task["id"],
            "title": task["title"],
            "next_task_id": next_task_id,
            "next_due_date": next_due_date,
        }
        self.undo_paid_button.setEnabled(True)

        self.statusBar().showMessage(message, 6000)

    def undo_last_bill_payment(self):
        """Reopen the last paid bill and drop next month's copy."""

        payment = self.last_bill_payment

        if not payment:
            return

        reopen_task(payment["task_id"])

        next_task_id = payment.get("next_task_id")

        if next_task_id is not None:
            next_task = get_task(next_task_id)

            # Only remove the copy this action created, and only while
            # it is still unpaid and unchanged.
            if (
                next_task is not None
                and not next_task["completed"]
                and next_task["due_date"] == payment["next_due_date"]
            ):
                delete_task(next_task_id)

        self.last_bill_payment = None
        self.undo_paid_button.setEnabled(False)

        self.load_tasks()

        self.statusBar().showMessage(
            f"Undid payment: {payment['title']}", 6000
        )

    def show_today(self):
        self.calendar.setSelectedDate(QDate.currentDate())
        self.refresh_day_agenda()

    def open_calendar_task(self, item):
        task_id = item.data(Qt.ItemDataRole.UserRole)

        if task_id is None:
            return

        self.view_tabs.setCurrentIndex(0)

        if not self.select_task(task_id):
            # The active filter hides the task; fall back to ALL TASKS.
            self.search_input.clear()
            self.filter_list.setCurrentRow(0)
            self.apply_filter()
            self.select_task(task_id)

    def load_tasks(self):
        moved = advance_overdue_monthly_bills()

        self.all_tasks = list_tasks(include_completed=True)
        self.apply_filter()

        if hasattr(self, "calendar"):
            self.refresh_calendar()

        if moved:
            self.statusBar().showMessage(
                f"Advanced {moved} monthly bill(s) to the next date",
                5000,
            )

    def apply_filter(self, *_):
        previous_id = self.selected_id()

        today = datetime.now().strftime("%Y-%m-%d")
        self.overdue_ids = {task["id"] for task in get_overdue_tasks()}

        row = self.filter_list.currentRow()
        row = max(row, 0)

        filters = build_filters(self.overdue_ids, today)
        row = min(row, len(filters) - 1)

        label, predicate = filters[row]

        if self.compact_filter_combo.currentIndex() != row:
            self.compact_filter_combo.blockSignals(True)
            self.compact_filter_combo.setCurrentIndex(row)
            self.compact_filter_combo.blockSignals(False)

        tasks = [task for task in self.all_tasks if predicate(task)]

        query = self.search_input.text().strip().lower()
        if query:
            tasks = [
                task
                for task in tasks
                if query in task["title"].lower()
                or query in (task["description"] or "").lower()
            ]

        tasks = sort_tasks(tasks, self.sort_combo.currentText())

        self.task_row_delegate.overdue_ids = self.overdue_ids
        self.task_list.clear()

        for task in tasks:
            item = QListWidgetItem(format_task_row(task, self.overdue_ids))
            item.setData(Qt.ItemDataRole.UserRole, task["id"])
            item.setData(TASK_DATA_ROLE, task)
            item.setToolTip(self.describe_task(task))

            if task["completed"]:
                item.setForeground(QColor(MUTED))
            elif task["priority"] == "Critical":
                item.setForeground(QColor(RED))
            elif task["priority"] == "High":
                item.setForeground(QColor(AMBER))

            self.task_list.addItem(item)

        if not tasks:
            empty = QListWidgetItem("   - no tasks in this view -")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.task_list.addItem(empty)

        if previous_id is not None:
            self.select_task(previous_id)

        self.stats.setText(self.build_stats(label))
        self.update_button_states()
        self.update_detail()

    def build_stats(self, filter_label):
        total = len(self.all_tasks)
        completed = sum(1 for task in self.all_tasks if task["completed"])
        active = total - completed
        percent = int(completed * 100 / total) if total else 0

        unpaid_bills = [
            task
            for task in self.all_tasks
            if task.get("is_bill") and not task["completed"]
        ]
        bill_total = sum(
            float(task["amount"] or 0) for task in unpaid_bills
        )

        # Compact so the filter list keeps its room in a short window.
        return (
            f"VIEW: {filter_label}\n"
            f"TASKS: {total}  ACTIVE: {active}\n"
            f"DONE: {percent}%  OVERDUE: {len(self.overdue_ids)}\n"
            f"BILLS: {len(unpaid_bills)}  ${bill_total:,.2f}"
        )

    @staticmethod
    def describe_task(task):
        parts = []

        if task.get("is_bill"):
            amount = task.get("amount")
            parts.append(
                f"Bill ${amount:.2f}"
                if amount is not None
                else "Bill"
            )

        if task["description"]:
            parts.append(task["description"])

        if task["recurring"] and task["recurrence"]:
            parts.append(f"Repeats {task['recurrence']}")
        else:
            parts.append("One-time task")

        if task["created_at"]:
            parts.append(f"Created {task['created_at']}")

        if task["completed"] and task["completed_at"]:
            parts.append(f"Completed {task['completed_at']}")

        return "  ·  ".join(parts)

    def update_detail(self):
        task = self.selected_task()

        if task is None:
            self.detail_label.setText(
                "Select a task to see its details."
            )
            return

        self.detail_label.setText(self.describe_task(task))

    def update_button_states(self):
        task = self.selected_task()
        selected = task is not None

        self.edit_button.setEnabled(selected)
        self.delete_button.setEnabled(selected)

        self.complete_button.setEnabled(
            selected and not task["completed"]
        )
        self.reopen_button.setEnabled(
            selected and task["completed"]
        )

    def on_selection_changed(self, *_):
        self.update_button_states()
        self.update_detail()

    # ------------------------------------------------------------------
    # Selection helpers
    # ------------------------------------------------------------------
    def selected_id(self):
        item = self.task_list.currentItem()

        if item is None:
            return None

        return item.data(Qt.ItemDataRole.UserRole)

    def selected_task(self):
        task_id = self.selected_id()

        if task_id is None:
            return None

        for task in self.all_tasks:
            if task["id"] == task_id:
                return task

        return None

    def select_task(self, task_id):
        for row in range(self.task_list.count()):
            item = self.task_list.item(row)

            if item.data(Qt.ItemDataRole.UserRole) == task_id:
                self.task_list.setCurrentRow(row)
                return True

        return False

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _sync_bill_controls(self, enabled):
        self.bill_amount.setEnabled(enabled)
        self.bill_repeat_check.setEnabled(enabled)

        if not enabled:
            self.bill_repeat_check.setChecked(False)

    def _sync_bill_repeat(self, enabled):
        if enabled:
            # A monthly bill needs a date to repeat from.
            self.due_check.setChecked(True)

    def add_task(self):
        title = self.task_input.text().strip()

        if not title:
            QMessageBox.warning(
                self,
                "Missing Task",
                "Enter a task first."
            )
            return

        try:
            due_date, due_time = widget_due_values(
                self.due_check,
                self.date_edit,
                self.time_edit,
            )

            is_bill = self.bill_check.isChecked()
            amount = self.bill_amount.value() if is_bill else None
            monthly = is_bill and self.bill_repeat_check.isChecked()

            if is_bill and due_date is None:
                QMessageBox.warning(
                    self,
                    "Due Date Required",
                    "Bills need a due date so reminders and the "
                    "calendar can show them.",
                )
                return

            task_id = create_task(
                title=title,
                priority=self.priority_combo.currentText(),
                due_date=due_date,
                due_time=due_time,
                recurring=monthly,
                recurrence="monthly" if monthly else None,
                is_bill=is_bill,
                amount=amount,
            )

        except Exception as exc:
            QMessageBox.critical(
                self,
                "Task Error",
                str(exc)
            )
            return

        self.task_input.clear()
        self.bill_check.setChecked(False)
        self.bill_amount.setValue(0)
        self.bill_repeat_check.setChecked(False)
        self.load_tasks()
        self.select_task(task_id)

        if is_bill:
            due_note = f" (bill ${amount:.2f}"
            due_note += ", monthly)" if monthly else ")"
        elif due_date is None:
            due_note = " (no due date)"
        else:
            due_note = ""

        self.statusBar().showMessage(
            f"Added: {title}{due_note}", 4000
        )

    def complete_selected_task(self):
        task = self.selected_task()

        if task is None:
            QMessageBox.information(
                self,
                "No Selection",
                "Select a task first."
            )
            return

        try:
            result = complete_recurring_task(task["id"])
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Task Error",
                str(exc)
            )
            return

        self.load_tasks()
        self.select_task(task["id"])

        if isinstance(result, dict) and "next_task" in result:
            next_task = result["next_task"]
            self.statusBar().showMessage(
                f"Completed - next occurrence: "
                f"{next_task['due_date']} {next_task['due_time'] or ''}",
                6000,
            )
        else:
            self.statusBar().showMessage("Task completed", 4000)

    def reopen_selected_task(self):
        task = self.selected_task()

        if task is None:
            QMessageBox.information(
                self,
                "No Selection",
                "Select a task first."
            )
            return

        reopen_task(task["id"])
        self.load_tasks()
        self.select_task(task["id"])

        self.statusBar().showMessage("Task reopened", 4000)

    def edit_selected_task(self, *_):
        task = self.selected_task()

        if task is None:
            QMessageBox.information(
                self,
                "No Selection",
                "Select a task first."
            )
            return

        dialog = EditTaskDialog(task, parent=self)
        dialog.setStyleSheet(self.styleSheet())

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        try:
            update_task(task["id"], **dialog.values())
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Task Error",
                str(exc)
            )
            return

        self.load_tasks()
        self.select_task(task["id"])

        updated = self.selected_task() or task

        self.statusBar().showMessage(
            f"Updated: {updated['title']}", 4000
        )

    def delete_selected_task(self):
        task = self.selected_task()

        if task is None:
            QMessageBox.information(
                self,
                "No Selection",
                "Select a task first."
            )
            return

        answer = QMessageBox.question(
            self,
            "Delete Task",
            f"Delete '{task['title']}'?"
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        delete_task(task["id"])
        self.load_tasks()

        self.statusBar().showMessage(
            f"Deleted: {task['title']}", 4000
        )

    def clear_completed_tasks(self):
        completed = [
            task for task in self.all_tasks if task["completed"]
        ]

        if not completed:
            self.statusBar().showMessage(
                "No completed tasks to clear", 4000
            )
            return

        answer = QMessageBox.question(
            self,
            "Clear Completed",
            f"Delete {len(completed)} completed task(s)?"
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        removed = delete_completed_tasks()
        self.load_tasks()

        self.statusBar().showMessage(
            f"Cleared {removed} completed task(s)", 4000
        )

    def export_tasks(self):
        if not self.all_tasks:
            self.statusBar().showMessage(
                "Nothing to export", 4000
            )
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Tasks",
            "tasks.json",
            "JSON Files (*.json);;CSV Files (*.csv)",
        )

        if not path:
            return

        try:
            if path.lower().endswith(".csv"):
                export_csv(self.all_tasks, path)
            else:
                export_json(self.all_tasks, path)
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Export Failed",
                str(exc)
            )
            return

        self.statusBar().showMessage(
            f"Exported {len(self.all_tasks)} task(s) to {path}", 6000
        )

    def show_about(self):
        dialog = AboutDialog(parent=self)
        dialog.setStyleSheet(self.styleSheet())
        dialog.exec()

    # ------------------------------------------------------------------
    # Focus helpers for shortcuts
    # ------------------------------------------------------------------
    def focus_search(self):
        self.search_input.setFocus()
        self.search_input.selectAll()

    def focus_new_task(self):
        self.task_input.setFocus()


def main(argv=None):
    """Start the GUI. Also the ``important-task-manager`` entry point."""

    argv = list(sys.argv if argv is None else argv)

    if "--version" in argv[1:]:
        print(f"{APP_NAME} {APP_VERSION}")
        return 0

    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    # Lets Wayland/GNOME match the window to its .desktop file and icon.
    app.setDesktopFileName("important-task-manager")

    window = ImportantTaskManager()
    window.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
