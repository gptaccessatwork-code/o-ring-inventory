"""Friendly desktop inventory tracker for production-line O-rings."""

from __future__ import annotations

import csv
import logging
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from collections.abc import Iterator

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap, QResizeEvent, QTextCharFormat
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCalendarWidget,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


APP_NAME = "O-Ring Inventory"
APP_VERSION = "1.0"
DEFAULT_TOTAL = 250

NAVY = "#D5E8F7"
TEAL = "#32C7B8"
PALE_TEAL = "#163D3B"
BACKGROUND = "#0E151D"
TEXT = "#E6EDF3"
MUTED = "#9BAAB8"
BORDER = "#334352"
WHITE = "#17212B"
RED = "#FF7181"


def application_directory() -> Path:
    """Return the source/executable folder so the app remains portable."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = application_directory()
DATABASE_PATH = APP_DIR / "oring_inventory.db"
LOG_PATH = APP_DIR / "oring_inventory.log"
LOGO_PATH = APP_DIR / "logo.png"
CHEVRON_UP_PATH = (APP_DIR / "icons" / "chevron-up.svg").as_posix()
CHEVRON_DOWN_PATH = (APP_DIR / "icons" / "chevron-down.svg").as_posix()


def configure_logging() -> None:
    handler = RotatingFileHandler(
        LOG_PATH, maxBytes=500_000, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    logging.basicConfig(level=logging.INFO, handlers=[handler])


logger = logging.getLogger(__name__)


def configure_calendar_theme(calendar: QCalendarWidget) -> None:
    """Apply the app palette to calendar text that Qt styles separately."""
    calendar.setGridVisible(False)
    calendar.setHorizontalHeaderFormat(
        QCalendarWidget.HorizontalHeaderFormat.ShortDayNames
    )
    calendar.setVerticalHeaderFormat(
        QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader
    )

    header_format = QTextCharFormat()
    header_format.setForeground(QColor("#8CE7DE"))
    header_format.setFontWeight(600)
    calendar.setHeaderTextFormat(header_format)

    weekend_format = QTextCharFormat()
    weekend_format.setForeground(QColor("#4FD1C5"))
    weekend_format.setFontWeight(600)
    calendar.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, weekend_format)
    calendar.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, weekend_format)


class InventoryError(Exception):
    """An expected inventory validation or state error."""


class InventoryRepository:
    """Owns all SQLite access and inventory rules."""

    def __init__(self, database_path: Path = DATABASE_PATH) -> None:
        self.database_path = database_path
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        try:
            yield connection
        except Exception:
            connection.rollback()
            raise
        else:
            connection.commit()
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS issues (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    staff_name TEXT NOT NULL,
                    quantity INTEGER NOT NULL CHECK (quantity > 0),
                    issued_on TEXT NOT NULL,
                    issued_at TEXT NOT NULL,
                    returned_at TEXT,
                    notes TEXT NOT NULL DEFAULT ''
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_issues_returned_at "
                "ON issues(returned_at)"
            )
            connection.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES('total_stock', ?)",
                (str(DEFAULT_TOTAL),),
            )
        logger.info("Inventory database ready")

    def total_stock(self) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = 'total_stock'"
            ).fetchone()
        return int(row["value"]) if row else DEFAULT_TOTAL

    def outstanding_quantity(self) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(SUM(quantity), 0) AS quantity "
                "FROM issues WHERE returned_at IS NULL"
            ).fetchone()
        return int(row["quantity"])

    def available_quantity(self) -> int:
        return self.total_stock() - self.outstanding_quantity()

    def set_total_stock(self, total: int) -> None:
        if total < 1:
            raise InventoryError("Total stock must be at least 1.")
        outstanding = self.outstanding_quantity()
        if total < outstanding:
            raise InventoryError(
                f"Total stock cannot be below the {outstanding} O-rings "
                "currently issued."
            )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO settings(key, value) VALUES('total_stock', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(total),),
            )
        logger.info("Total stock updated to %s", total)

    def issue(
        self, staff_name: str, quantity: int, issued_on: date, notes: str = ""
    ) -> int:
        clean_name = staff_name.strip()
        clean_notes = notes.strip()
        if not clean_name:
            raise InventoryError("Enter the staff member's name.")
        if quantity < 1:
            raise InventoryError("Quantity must be at least 1.")

        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            total_row = connection.execute(
                "SELECT value FROM settings WHERE key = 'total_stock'"
            ).fetchone()
            total = int(total_row["value"]) if total_row else DEFAULT_TOTAL
            issued_row = connection.execute(
                "SELECT COALESCE(SUM(quantity), 0) AS quantity "
                "FROM issues WHERE returned_at IS NULL"
            ).fetchone()
            available = total - int(issued_row["quantity"])
            if quantity > available:
                raise InventoryError(
                    f"Only {available} O-rings are currently available."
                )
            cursor = connection.execute(
                """
                INSERT INTO issues(
                    staff_name, quantity, issued_on, issued_at, notes
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (clean_name, quantity, issued_on.isoformat(), now, clean_notes),
            )
            issue_id = int(cursor.lastrowid)
        logger.info("Issued %s O-rings (record %s)", quantity, issue_id)
        return issue_id

    def return_issue(self, issue_id: int) -> None:
        returned_at = datetime.now().isoformat(timespec="seconds")
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE issues SET returned_at = ?
                WHERE id = ? AND returned_at IS NULL
                """,
                (returned_at, issue_id),
            )
            if cursor.rowcount != 1:
                raise InventoryError(
                    "This issue is no longer open. Refresh and try again."
                )
        logger.info("Closed issue record %s", issue_id)

    def active_issues(self) -> list[sqlite3.Row]:
        with self._connect() as connection:
            return list(
                connection.execute(
                    """
                    SELECT id, staff_name, quantity, issued_on, notes
                    FROM issues
                    WHERE returned_at IS NULL
                    ORDER BY issued_on ASC, id ASC
                    """
                )
            )

    def history(self) -> list[sqlite3.Row]:
        with self._connect() as connection:
            return list(
                connection.execute(
                    """
                    SELECT id, staff_name, quantity, issued_on, issued_at,
                           returned_at, notes
                    FROM issues
                    ORDER BY issued_at DESC, id DESC
                    """
                )
            )


class SummaryCard(QFrame):
    def __init__(self, title: str, accent: str) -> None:
        super().__init__()
        self.setObjectName("summaryCard")
        self.setMinimumWidth(170)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        title_label = QLabel(title)
        title_label.setObjectName("cardTitle")
        self.value_label = QLabel("0")
        self.value_label.setStyleSheet(
            f"font-size: 30px; font-weight: 700; color: {accent};"
        )
        layout.addWidget(title_label)
        layout.addWidget(self.value_label)

    def set_value(self, value: int) -> None:
        self.value_label.setText(f"{value:,}")


class ProportionalTableWidget(QTableWidget):
    """A table whose columns keep useful proportions as the window resizes."""

    def __init__(self, rows: int, columns: int) -> None:
        super().__init__(rows, columns)
        self._column_weights = [1.0] * columns
        self._column_minimums = [60] * columns

    def set_column_layout(
        self, weights: list[float], minimums: list[int]
    ) -> None:
        if len(weights) != self.columnCount() or len(minimums) != self.columnCount():
            raise ValueError("Column layout must describe every table column.")
        self._column_weights = weights
        self._column_minimums = minimums
        for column in range(self.columnCount()):
            self.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.Fixed
            )
        self._resize_columns()

    def set_column_minimum(self, column: int, minimum: int) -> None:
        self._column_minimums[column] = max(
            self._column_minimums[column], minimum
        )
        self._resize_columns()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._resize_columns()

    def _resize_columns(self) -> None:
        if not self._column_weights:
            return
        available = max(0, self.viewport().width())
        minimum_total = sum(self._column_minimums)
        extra = max(0, available - minimum_total)
        total_weight = sum(self._column_weights)
        widths = [
            minimum + int(extra * weight / total_weight)
            for minimum, weight in zip(
                self._column_minimums, self._column_weights, strict=True
            )
        ]
        if available >= minimum_total:
            widths[-1] += available - sum(widths)
        for column, width in enumerate(widths):
            self.horizontalHeader().resizeSection(column, width)


class StockSettingsDialog(QDialog):
    def __init__(self, current_total: int, outstanding: int, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Stock settings")
        self.setModal(True)
        self.setMinimumWidth(410)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        title = QLabel("Adjust total O-ring stock")
        title.setObjectName("sectionTitle")
        explanation = QLabel(
            f"{outstanding} O-rings are currently issued. The total cannot be "
            "set below that amount."
        )
        explanation.setWordWrap(True)
        explanation.setObjectName("mutedLabel")
        self.total_spin = QSpinBox()
        self.total_spin.setRange(max(1, outstanding), 1_000_000)
        self.total_spin.setValue(current_total)
        self.total_spin.setSuffix(" O-rings")

        form = QFormLayout()
        form.addRow("Total controlled stock", self.total_spin)
        layout.addWidget(title)
        layout.addWidget(explanation)
        layout.addSpacing(8)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondaryButton")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save total")
        save.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)


class MainWindow(QMainWindow):
    def __init__(self, repository: InventoryRepository) -> None:
        super().__init__()
        self.repository = repository
        self.history_rows: list[sqlite3.Row] = []
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.setMinimumSize(930, 680)
        self.resize(1120, 780)
        if LOGO_PATH.exists():
            self.setWindowIcon(QIcon(str(LOGO_PATH)))

        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(26, 20, 26, 14)
        root_layout.setSpacing(14)
        root_layout.addLayout(self._build_header())

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_dashboard(), "  Dashboard  ")
        self.tabs.addTab(self._build_history_tab(), "  History  ")
        self.tabs.currentChanged.connect(self._tab_changed)
        root_layout.addWidget(self.tabs, 1)

        footer = QLabel("Made By Sankar  |  v1.0")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setObjectName("footer")
        root_layout.addWidget(footer)
        self.setCentralWidget(root)
        self.refresh_all()

    def _build_header(self) -> QHBoxLayout:
        layout = QHBoxLayout()
        logo = QLabel()
        logo.setFixedSize(128, 58)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if LOGO_PATH.exists():
            pixmap = QPixmap(str(LOGO_PATH))
            logo.setPixmap(
                pixmap.scaled(
                    128,
                    58,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            logo.setText("O")
            logo.setObjectName("logoFallback")

        titles = QVBoxLayout()
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        subtitle = QLabel("Simple issue-and-return tracking for O-rings used in Cell 1 & 2")
        subtitle.setObjectName("mutedLabel")
        titles.addWidget(title)
        titles.addWidget(subtitle)

        settings_button = QPushButton("⚙  Adjust total stock")
        settings_button.setObjectName("secondaryButton")
        settings_button.clicked.connect(self.open_stock_settings)
        layout.addWidget(logo)
        layout.addSpacing(8)
        layout.addLayout(titles)
        layout.addStretch()
        layout.addWidget(settings_button)
        return layout

    def _build_dashboard(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 18, 4, 8)
        layout.setSpacing(0)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(16)
        self.total_card = SummaryCard("Total stock", NAVY)
        self.available_card = SummaryCard("Available now", TEAL)
        self.issued_card = SummaryCard("Currently issued", RED)
        grid.addWidget(self.total_card, 0, 0)
        grid.addWidget(self.available_card, 0, 1)
        grid.addWidget(self.issued_card, 0, 2)
        grid.addWidget(self._build_issue_form(), 1, 0)
        grid.addWidget(self._build_active_panel(), 1, 1, 1, 2)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        grid.setRowStretch(1, 1)
        layout.addLayout(grid)
        return page

    def _build_issue_form(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(22, 20, 22, 20)
        title = QLabel("Issue O-rings")
        title.setObjectName("sectionTitle")
        hint = QLabel("Record who receives them and how many.")
        hint.setObjectName("mutedLabel")
        hint.setWordWrap(True)

        self.staff_input = QLineEdit()
        self.staff_input.setPlaceholderText("e.g. John Doe")
        self.staff_input.setClearButtonEnabled(True)
        self.quantity_input = QSpinBox()
        self.quantity_input.setRange(1, DEFAULT_TOTAL)
        self.quantity_input.setValue(10)
        self.quantity_input.setSuffix(" O-rings")
        self.issued_date_input = QDateEdit(QDate.currentDate())
        self.issued_date_input.setCalendarPopup(True)
        self.issued_date_input.setDisplayFormat("dd MMM yyyy")
        self.issued_date_input.setMaximumDate(QDate.currentDate())
        configure_calendar_theme(self.issued_date_input.calendarWidget())
        self.notes_input = QTextEdit()
        self.notes_input.setPlaceholderText("Optional note, system number, or WO")
        self.notes_input.setMaximumHeight(82)

        form = QFormLayout()
        form.setVerticalSpacing(12)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow("Staff name *", self.staff_input)
        form.addRow("Quantity *", self.quantity_input)
        form.addRow("Issue date *", self.issued_date_input)
        form.addRow("Notes", self.notes_input)

        self.issue_button = QPushButton("Issue O-rings")
        self.issue_button.setMinimumHeight(42)
        self.issue_button.clicked.connect(self.issue_o_rings)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addSpacing(8)
        layout.addLayout(form)
        layout.addStretch()
        layout.addWidget(self.issue_button)
        return panel

    def _build_active_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(22, 20, 22, 20)

        heading = QHBoxLayout()
        title = QLabel("Awaiting return")
        title.setObjectName("sectionTitle")
        self.active_count_label = QLabel()
        self.active_count_label.setObjectName("statusPill")
        heading.addWidget(title)
        heading.addStretch()
        heading.addWidget(self.active_count_label)

        self.active_table = ProportionalTableWidget(0, 6)
        self.active_table.setHorizontalHeaderLabels(
            ["Staff member", "Qty", "Issued", "Days out", "Notes", ""]
        )
        self._configure_table(self.active_table)
        active_header = self.active_table.horizontalHeader()
        active_header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.active_table.set_column_layout(
            weights=[1.25, 0.65, 1.0, 0.75, 1.35, 1.2],
            minimums=[130, 65, 105, 75, 120, 160],
        )
        layout.addLayout(heading)
        layout.addWidget(self.active_table)
        return panel

    def _build_history_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 18, 4, 8)
        layout.setSpacing(12)

        tools = QHBoxLayout()
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText("Search staff name or notes…")
        self.history_search.setClearButtonEnabled(True)
        self.history_search.textChanged.connect(self.apply_history_filters)
        self.history_filter = QComboBox()
        self.history_filter.addItems(["All records", "Awaiting return", "Returned"])
        self.history_filter.currentIndexChanged.connect(self.apply_history_filters)
        export_button = QPushButton("Export CSV")
        export_button.setObjectName("secondaryButton")
        export_button.clicked.connect(self.export_history)
        tools.addWidget(self.history_search, 1)
        tools.addWidget(self.history_filter)
        tools.addWidget(export_button)

        self.history_table = ProportionalTableWidget(0, 7)
        self.history_table.setHorizontalHeaderLabels(
            ["Record", "Staff member", "Qty", "Issued", "Returned", "Notes", "Status"]
        )
        self._configure_table(self.history_table)
        history_header = self.history_table.horizontalHeader()
        history_header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_table.set_column_layout(
            weights=[0.6, 1.3, 0.6, 1.0, 1.1, 1.6, 1.0],
            minimums=[65, 130, 65, 105, 115, 130, 110],
        )

        self.history_count_label = QLabel()
        self.history_count_label.setObjectName("mutedLabel")
        layout.addLayout(tools)
        layout.addWidget(self.history_table, 1)
        layout.addWidget(self.history_count_label)
        return page

    @staticmethod
    def _configure_table(table: QTableWidget) -> None:
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(45)

    def refresh_all(self) -> None:
        try:
            total = self.repository.total_stock()
            outstanding = self.repository.outstanding_quantity()
            available = total - outstanding
            self.total_card.set_value(total)
            self.available_card.set_value(available)
            self.issued_card.set_value(outstanding)
            self.quantity_input.setMaximum(max(1, available))
            self.issue_button.setEnabled(available > 0)
            self.issue_button.setText(
                "Issue O-rings" if available > 0 else "No stock available"
            )
            self._populate_active_table()
            self.history_rows = self.repository.history()
            self.apply_history_filters()
        except sqlite3.Error as error:
            logger.exception("Unable to refresh inventory")
            self._show_error("Could not load inventory data.", error)

    def _populate_active_table(self) -> None:
        rows = self.repository.active_issues()
        self.active_table.setRowCount(0)
        self.active_count_label.setText(f"{len(rows)} open")
        today = date.today()
        for row_data in rows:
            row = self.active_table.rowCount()
            self.active_table.insertRow(row)
            issued_on = date.fromisoformat(row_data["issued_on"])
            values = [
                row_data["staff_name"],
                str(row_data["quantity"]),
                issued_on.strftime("%d %b %Y"),
                str(max(0, (today - issued_on).days)),
                row_data["notes"] or "—",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if column == 0:
                    item.setToolTip(value)
                self.active_table.setItem(row, column, item)
            return_button = QPushButton("✓  Mark returned")
            return_button.setObjectName("returnButton")
            return_button.setCursor(Qt.CursorShape.PointingHandCursor)
            return_button.setToolTip(
                "Mark these O-rings as returned and restore them to available stock"
            )
            return_button.ensurePolished()
            return_button.setMinimumWidth(
                max(
                    145,
                    return_button.fontMetrics().horizontalAdvance(
                        return_button.text()
                    )
                    + 34,
                )
            )
            return_button.clicked.connect(
                lambda _checked=False, issue_id=row_data["id"],
                staff=row_data["staff_name"], qty=row_data["quantity"]:
                self.confirm_return(issue_id, staff, qty)
            )
            button_container = QWidget()
            button_container.setStyleSheet("background: transparent;")
            button_layout = QHBoxLayout(button_container)
            button_layout.setContentsMargins(4, 3, 4, 3)
            button_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
            button_layout.addWidget(return_button)
            self.active_table.set_column_minimum(
                5, return_button.minimumWidth() + 20
            )
            self.active_table.setCellWidget(row, 5, button_container)

    def apply_history_filters(self) -> None:
        search = self.history_search.text().strip().casefold()
        selected_filter = self.history_filter.currentText()
        filtered: list[sqlite3.Row] = []
        for row in self.history_rows:
            is_returned = row["returned_at"] is not None
            if selected_filter == "Awaiting return" and is_returned:
                continue
            if selected_filter == "Returned" and not is_returned:
                continue
            searchable = f"{row['staff_name']} {row['notes']}".casefold()
            if search and search not in searchable:
                continue
            filtered.append(row)

        self.history_table.setRowCount(0)
        for row_data in filtered:
            row = self.history_table.rowCount()
            self.history_table.insertRow(row)
            returned_at = row_data["returned_at"]
            returned_display = (
                datetime.fromisoformat(returned_at).strftime("%d %b %Y")
                if returned_at
                else "—"
            )
            values = [
                f"#{row_data['id']}",
                row_data["staff_name"],
                str(row_data["quantity"]),
                date.fromisoformat(row_data["issued_on"]).strftime("%d %b %Y"),
                returned_display,
                row_data["notes"] or "—",
                "Returned" if returned_at else "Awaiting return",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 6:
                    item.setForeground(QColor(TEAL if returned_at else RED))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if column == 1:
                    item.setToolTip(value)
                self.history_table.setItem(row, column, item)
        self.history_count_label.setText(
            f"Showing {len(filtered)} of {len(self.history_rows)} records"
        )

    def issue_o_rings(self) -> None:
        try:
            selected_date = self.issued_date_input.date().toPython()
            self.repository.issue(
                self.staff_input.text(),
                self.quantity_input.value(),
                selected_date,
                self.notes_input.toPlainText(),
            )
            staff = self.staff_input.text().strip()
            quantity = self.quantity_input.value()
            self.staff_input.clear()
            self.notes_input.clear()
            self.quantity_input.setValue(
                min(10, max(1, self.repository.available_quantity()))
            )
            self.refresh_all()
            self.statusBar().showMessage(
                f"Issued {quantity} O-rings to {staff}.", 5000
            )
            self.staff_input.setFocus()
        except InventoryError as error:
            QMessageBox.warning(self, "Check issue details", str(error))
        except sqlite3.Error as error:
            logger.exception("Unable to issue O-rings")
            self._show_error("The issue could not be saved.", error)

    def confirm_return(self, issue_id: int, staff: str, quantity: int) -> None:
        answer = QMessageBox.question(
            self,
            "Confirm return",
            f"Mark {quantity} O-rings issued to {staff} as returned?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.repository.return_issue(issue_id)
            self.refresh_all()
            self.statusBar().showMessage(
                f"Return recorded for {staff}. Stock is available again.", 5000
            )
        except InventoryError as error:
            QMessageBox.warning(self, "Unable to return", str(error))
        except sqlite3.Error as error:
            logger.exception("Unable to return O-rings")
            self._show_error("The return could not be saved.", error)

    def open_stock_settings(self) -> None:
        try:
            dialog = StockSettingsDialog(
                self.repository.total_stock(),
                self.repository.outstanding_quantity(),
                self,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            self.repository.set_total_stock(dialog.total_spin.value())
            self.refresh_all()
            self.statusBar().showMessage("Total stock updated.", 4000)
        except InventoryError as error:
            QMessageBox.warning(self, "Invalid total stock", str(error))
        except sqlite3.Error as error:
            logger.exception("Unable to update stock")
            self._show_error("The stock total could not be saved.", error)

    def export_history(self) -> None:
        default_name = APP_DIR / f"oring_history_{date.today().isoformat()}.csv"
        path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export O-ring history",
            str(default_name),
            "CSV files (*.csv)",
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as output:
                writer = csv.writer(output)
                writer.writerow(
                    [
                        "Record",
                        "Status",
                        "Staff member",
                        "Quantity",
                        "Issued date",
                        "Issued timestamp",
                        "Returned timestamp",
                        "Notes",
                    ]
                )
                for row in self.history_rows:
                    writer.writerow(
                        [
                            row["id"],
                            "Returned" if row["returned_at"] else "Awaiting return",
                            row["staff_name"],
                            row["quantity"],
                            row["issued_on"],
                            row["issued_at"],
                            row["returned_at"] or "",
                            row["notes"],
                        ]
                    )
            logger.info("History exported")
            QMessageBox.information(
                self, "Export complete", f"History saved to:\n{path}"
            )
        except OSError as error:
            logger.exception("Unable to export history")
            self._show_error("The history file could not be written.", error)

    def _tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is not None:
            self.refresh_all()

    def _show_error(self, message: str, error: Exception) -> None:
        QMessageBox.critical(
            self,
            "Something went wrong",
            f"{message}\n\nDetails: {error}",
        )


STYLE_SHEET = f"""
QMainWindow, QWidget {{
    background: {BACKGROUND};
    color: {TEXT};
    font-family: "Segoe UI";
    font-size: 10pt;
}}
QLabel {{
    background: transparent;
}}
QLabel#appTitle {{
    color: {NAVY};
    font-size: 22pt;
    font-weight: 700;
}}
QLabel#sectionTitle {{
    color: {NAVY};
    font-size: 14pt;
    font-weight: 650;
}}
QLabel#mutedLabel, QLabel#footer {{
    color: {MUTED};
}}
QLabel#footer {{
    font-size: 9pt;
}}
QLabel#cardTitle {{
    color: {MUTED};
    font-weight: 600;
}}
QLabel#statusPill {{
    background: {PALE_TEAL};
    color: {TEAL};
    border-radius: 11px;
    padding: 4px 10px;
    font-weight: 600;
}}
QLabel#logoFallback {{
    background: {NAVY};
    color: white;
    border-radius: 12px;
    font-size: 28pt;
    font-weight: 700;
}}
QFrame#summaryCard, QFrame#panel {{
    background: {WHITE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QPushButton {{
    background: {TEAL};
    color: white;
    border: none;
    border-radius: 7px;
    padding: 9px 15px;
    font-weight: 600;
}}
QPushButton:hover {{
    background: #269F94;
}}
QPushButton:pressed {{
    background: #1E8178;
}}
QPushButton:disabled {{
    background: #43515E;
    color: #8996A3;
}}
QPushButton#secondaryButton {{
    background: {WHITE};
    color: {NAVY};
    border: 1px solid {BORDER};
}}
QPushButton#secondaryButton:hover {{
    background: #22303D;
}}
QPushButton#returnButton {{
    background: {PALE_TEAL};
    color: #6DE0D3;
    border: 1px solid #28635E;
    padding: 6px 10px;
}}
QPushButton#returnButton:hover {{
    background: #287C74;
    color: #FFFFFF;
    border: 1px solid #5EEAD4;
}}
QPushButton#returnButton:focus {{
    background: #205E59;
    color: #FFFFFF;
    border: 2px solid #5EEAD4;
}}
QPushButton#returnButton:pressed {{
    background: #0F766E;
    color: #FFFFFF;
    border: 1px solid #2DD4BF;
    padding-top: 7px;
    padding-bottom: 5px;
}}
QToolTip {{
    background: #22303D;
    color: {TEXT};
    border: 1px solid {TEAL};
    padding: 5px;
}}
QLineEdit, QSpinBox, QDateEdit, QComboBox, QTextEdit {{
    background: #111B24;
    color: {TEXT};
    border: 1px solid #40515F;
    border-radius: 6px;
    padding: 7px;
    selection-background-color: {TEAL};
    selection-color: #07110F;
}}
QSpinBox, QDateEdit, QComboBox {{
    padding-right: 36px;
}}
QSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 30px;
    background: #1C2A35;
    border-left: 1px solid #40515F;
    border-bottom: 1px solid #2E3E4B;
    border-top-right-radius: 6px;
}}
QSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 30px;
    background: #1C2A35;
    border-left: 1px solid #40515F;
    border-top: 1px solid #2E3E4B;
    border-bottom-right-radius: 6px;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDateEdit::drop-down:hover, QComboBox::drop-down:hover {{
    background: #20514E;
    border-color: {TEAL};
}}
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed,
QDateEdit::drop-down:pressed, QComboBox::drop-down:pressed {{
    background: #0F766E;
}}
QSpinBox::up-arrow {{
    image: url("{CHEVRON_UP_PATH}");
    width: 12px;
    height: 8px;
}}
QSpinBox::down-arrow {{
    image: url("{CHEVRON_DOWN_PATH}");
    width: 12px;
    height: 8px;
}}
QDateEdit::drop-down, QComboBox::drop-down {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 32px;
    background: #1C2A35;
    border-left: 1px solid #40515F;
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
}}
QDateEdit::down-arrow, QComboBox::down-arrow {{
    image: url("{CHEVRON_DOWN_PATH}");
    width: 12px;
    height: 8px;
}}
QLineEdit:focus, QSpinBox:focus, QDateEdit:focus, QComboBox:focus,
QTextEdit:focus {{
    border: 2px solid {TEAL};
}}
QCalendarWidget {{
    background: {WHITE};
    color: {TEXT};
    border: 1px solid {BORDER};
}}
QCalendarWidget QWidget#qt_calendar_navigationbar {{
    background: #111B24;
    border-bottom: 1px solid {BORDER};
}}
QCalendarWidget QToolButton {{
    background: transparent;
    color: #8CE7DE;
    border: none;
    border-radius: 5px;
    padding: 5px 8px;
    font-weight: 650;
}}
QCalendarWidget QToolButton:hover {{
    background: #20514E;
    color: #FFFFFF;
}}
QCalendarWidget QToolButton:pressed {{
    background: #0F766E;
}}
QCalendarWidget QToolButton::menu-indicator {{
    image: none;
}}
QCalendarWidget QMenu {{
    background: #17212B;
    color: {TEXT};
    border: 1px solid {BORDER};
}}
QCalendarWidget QMenu::item:selected {{
    background: #20514E;
    color: #FFFFFF;
}}
QCalendarWidget QSpinBox {{
    background: #111B24;
    color: #8CE7DE;
    border: 1px solid #40515F;
    selection-background-color: {TEAL};
    selection-color: #07110F;
}}
QCalendarWidget QAbstractItemView:enabled {{
    background: #111B24;
    color: {TEXT};
    border: none;
    outline: none;
    selection-background-color: {TEAL};
    selection-color: #07110F;
}}
QCalendarWidget QAbstractItemView:disabled {{
    color: #607180;
}}
QTabWidget::pane {{
    border: none;
}}
QTabBar::tab {{
    background: transparent;
    color: {MUTED};
    padding: 9px 18px;
    font-weight: 600;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:selected {{
    color: {TEAL};
    border-bottom: 2px solid {TEAL};
}}
QTableWidget {{
    background: {WHITE};
    alternate-background-color: #1B2732;
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    gridline-color: transparent;
}}
QTableWidget::item {{
    padding: 6px;
}}
QTableWidget::item:selected {{
    background: #24514F;
    color: {TEXT};
}}
QHeaderView::section {{
    background: #202D39;
    color: {NAVY};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 9px 6px;
    font-weight: 650;
}}
QStatusBar {{
    color: {MUTED};
    background: {BACKGROUND};
}}
"""


def main() -> int:
    configure_logging()
    logger.info("Starting %s v%s", APP_NAME, APP_VERSION)
    try:
        repository = InventoryRepository()
        app = QApplication(sys.argv)
        app.setApplicationName(APP_NAME)
        app.setApplicationVersion(APP_VERSION)
        app.setStyle("Fusion")
        app.setStyleSheet(STYLE_SHEET)
        window = MainWindow(repository)
        window.show()
        return app.exec()
    except Exception:
        logger.exception("Application failed to start")
        raise


if __name__ == "__main__":
    sys.exit(main())
