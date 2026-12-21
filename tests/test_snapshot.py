import gzip
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from twquant.snapshot import LiveSnapshot, download, pack, validate
from twquant.store import Store


def put(store, code, day, source):
    store.db.execute(
        "INSERT INTO prices (code,trade_date,volume_shares,source,observed_at) VALUES (?,?,1,?,?)",
        (code, day, source, day),
    )
    store.db.commit()


class Snapshots(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.before = self.root / "before.sqlite3"
        self.after = self.root / "after.sqlite3"
        self.asset = self.root / "asset.gz"
        with Store(self.before) as store:
            put(store, "2330", "2026-12-15", "TWSE/OpenAPI")
            put(store, "6488", "2026-12-15", "TPEX/OpenAPI")
        shutil.copyfile(self.before, self.after)

    def build(self):
        # Keep the writer open to verify that committed WAL data is preserved.
        with Store(self.after) as store:
            for code, source in (("2330","TWSE/OpenAPI"), ("6488","TPEX/OpenAPI")):
                put(store, code, "2026-12-21", source)
            pack(self.after, self.before, self.asset)

    def test_round_trip_and_read_only(self):
        self.build()
        out = self.root / "output.sqlite3"
        with patch("twquant.snapshot.urlopen", side_effect=lambda *a, **kw: self.asset.open("rb")):
            download("snapshot-1-1", out)
        self.assertEqual(validate(out, self.before)["TWSE/OpenAPI"], (2,"2026-12-15","2026-12-21"))
        with Store(out, read_only=True) as store:
            self.assertEqual(store.db.execute("SELECT count(*) FROM prices").fetchone()[0], 4)
            with self.assertRaises(sqlite3.OperationalError):
                store.db.execute("DELETE FROM prices")

    def test_missing_history_blocks_release(self):
        with Store(self.after) as store:
            store.db.execute("UPDATE prices SET trade_date='2026-12-21'")
            store.db.commit()
        with self.assertRaisesRegex(ValueError, "Historical keys lost in prices"):
            pack(self.after, self.before, self.asset)

    def test_personal_source_blocks_release(self):
        with Store(self.after) as store:
            put(store, "1234", "2026-12-21", "FinMind/private")
        with self.assertRaisesRegex(ValueError, "Non-official source"):
            pack(self.after, self.before, self.asset)

    def test_network_failure_keeps_previous(self):
        self.build()
        client = LiveSnapshot(self.before, self.root/"cache", poll_seconds=0)
        with patch("twquant.snapshot.latest_tag", return_value="snapshot-1-1"), patch(
            "twquant.snapshot.urlopen", side_effect=lambda *a, **kw: self.asset.open("rb")
        ):
            good, notice = client.get()
        self.assertIsNone(notice)
        with patch("twquant.snapshot.latest_tag", return_value="snapshot-2-1"), patch(
            "twquant.snapshot.urlopen", side_effect=OSError("offline")
        ):
            self.assertEqual(client.get()[0], good)
            self.assertIn("暫時", client.get()[1])

    def test_bad_asset_never_replaces_destination(self):
        out = self.root / "output.sqlite3"
        shutil.copyfile(self.before, out)
        with gzip.open(self.asset, "wb") as gz:
            gz.write(b"not sqlite")
        with patch("twquant.snapshot.urlopen", side_effect=lambda *a, **kw: self.asset.open("rb")):
            with self.assertRaises(sqlite3.Error):
                download("snapshot-1-1", out)
        self.assertEqual(out.read_bytes(), self.before.read_bytes())
