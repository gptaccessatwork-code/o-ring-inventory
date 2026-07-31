"""Logic tests for the O-ring inventory repository."""

import unittest
from datetime import date
from pathlib import Path

from oring_inventory import InventoryError, InventoryRepository


class InventoryRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = Path(__file__).resolve().parent / ".inventory-test.db"
        self.database.unlink(missing_ok=True)
        self.repository = InventoryRepository(self.database)

    def tearDown(self) -> None:
        self.database.unlink(missing_ok=True)

    def test_default_stock_and_issue_return_cycle(self) -> None:
        self.assertEqual(self.repository.total_stock(), 250)
        issue_id = self.repository.issue("Alex", 10, date(2026, 7, 27), "Line 1")
        self.assertEqual(self.repository.available_quantity(), 240)
        self.assertEqual(len(self.repository.active_issues()), 1)

        self.repository.return_issue(issue_id)

        self.assertEqual(self.repository.available_quantity(), 250)
        self.assertEqual(len(self.repository.active_issues()), 0)
        self.assertIsNotNone(self.repository.history()[0]["returned_at"])

    def test_cannot_issue_more_than_available(self) -> None:
        with self.assertRaises(InventoryError):
            self.repository.issue("Alex", 251, date.today())

    def test_total_must_cover_outstanding_quantity(self) -> None:
        self.repository.issue("Alex", 20, date.today())
        with self.assertRaises(InventoryError):
            self.repository.set_total_stock(19)

    def test_staff_name_is_required(self) -> None:
        with self.assertRaises(InventoryError):
            self.repository.issue("  ", 1, date.today())


if __name__ == "__main__":
    unittest.main()
