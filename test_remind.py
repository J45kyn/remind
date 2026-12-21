"""Run: .venv\\Scripts\\python.exe -m unittest"""
import tempfile
import unittest
import zipfile
from pathlib import Path

import remind


class RemindTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        remind.DB = Path(self.folder.name) / "r.db"
        remind.DOWNLOADS = Path(self.folder.name)
        remind.OTHER_FOLDERS = []
        self.db = remind.connect()
        self.shown = []

    def tearDown(self):
        self.db.close()
        self.folder.cleanup()

    def check(self):
        self.shown.clear()
        remind.check(self.db, lambda title, lines: self.shown.append((title, lines)))
        return self.shown

    def test_file_is_announced_once_when_complete(self):
        remind.add(self.db, "import it", pattern="takeout-*.zip", days=5)
        self.assertEqual(self.check(), [])
        (remind.DOWNLOADS / "Compressed").mkdir()
        path = remind.DOWNLOADS / "Compressed" / "takeout-1.zip"
        path.write_bytes(b"half a download")
        self.assertEqual(self.check(), [])
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("a", "b")
        self.assertEqual(self.check()[0][0], "It arrived: takeout-1.zip")
        self.assertEqual(self.check(), [])

    def test_one_grouped_popup_a_day(self):
        for n in range(5):
            remind.add(self.db, f"thing {n}", days=0)
        title, lines = self.check()[0]
        self.assertEqual((title, len(lines), lines[3][:10]), ("5 unfinished things", 4, "and 2 more"))
        remind.add(self.db, "later today", days=0)
        self.assertEqual(self.check(), [])

    def test_finished_items_stay_quiet(self):
        number = remind.add(self.db, "x", days=0)
        self.assertTrue(remind.finish(self.db, number))
        self.assertFalse(remind.finish(self.db, number))
        self.assertEqual(self.check(), [])

    def test_failed_popup_is_retried(self):
        remind.add(self.db, "x", days=0)

        def broken(title, lines):
            raise RuntimeError("no popup")
        with self.assertRaises(RuntimeError):
            remind.check(self.db, broken)
        self.assertEqual(len(self.check()), 1)

    def test_paths_are_not_patterns(self):
        with self.assertRaises(ValueError):
            remind.add(self.db, "x", pattern="..\\*.zip")


if __name__ == "__main__":
    unittest.main()
