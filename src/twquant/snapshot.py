"""Versioned, public SQLite snapshots for Actions and Render."""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

ASSET = "twquant.sqlite3.gz"
REPO = "jhes51118-png/taiwan-quant-cloud"
MARKETS = ("TWSE/OpenAPI", "TPEX/OpenAPI")
TAG = re.compile(r"snapshot-[0-9]+-[0-9]+")
LOG = logging.getLogger(__name__)
# Fixed SQL identifiers, including the primary keys of historical tables.
KEYS = {
    "securities": "code", "security_history": "code, market, source_date",
    "delistings": "code, event_date", "prices": "code, trade_date, source",
    "monthly_revenue": "code, period_end",
    "quarterly_financials": "code, period_end, metric",
    "institutional_flows": "code, trade_date, institution",
    "margin_balances": "code, trade_date",
    "corporate_actions": "code, ex_date",
    "price_adjusted": "code, trade_date",
    "official_reports": "feed, retrieved_on",
}
SOURCED = {
    "securities": r"(TWSE|TPEX)/OpenAPI",
    "prices": r"(TWSE|TPEX)/OpenAPI",
    "delistings": r"(TWSE|TPEX)/OpenAPI",
    "corporate_actions": r"(TWSE|TPEX)/OpenAPI",
    "monthly_revenue": r"(TWSE|TPEX)/OpenAPI/monthly_revenue",
    "quarterly_financials": r"(TWSE|TPEX)/OpenAPI/financials/(income|balance)_(basi|bd|ci|fh|ins|mim)|DERIVED/OfficialOpenAPI",
    "institutional_flows": r"TPEX/OpenAPI/three_institutions",
    "margin_balances": r"TWSE/OpenAPI/margin_balance/date_inferred_需驗證|TPEX/OpenAPI/margin_balance",
}
INTERNAL = {"sync_state", "sync_errors", "sqlite_sequence"}


def readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


def coverage(db: sqlite3.Connection) -> dict[str, tuple]:
    return {source: (count, first, last) for source, count, first, last in db.execute(
        "SELECT source, COUNT(*), MIN(trade_date), MAX(trade_date) "
        "FROM prices GROUP BY source"
    )}


def validate(path: Path, baseline: Path | None = None) -> dict[str, tuple]:
    with closing(readonly(path)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        tables = {name for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if tables != set(KEYS) | INTERNAL:
            raise ValueError("Unexpected or missing tables in public SQLite")
        for table, allowed in SOURCED.items():
            sources = db.execute(f"SELECT DISTINCT source FROM {table}").fetchall()
            if any(not source or not re.fullmatch(allowed, source) for source, in sources):
                raise ValueError(f"Non-official source in {table}")
        # This cloud workflow does not write these tables. Fail closed if a
        # personal/local database (or future unreviewed dataset) was selected.
        for table in INTERNAL - {"sqlite_sequence"} | {"price_adjusted", "official_reports", "security_history"}:
            if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                raise ValueError(f"Unreviewed data in {table}")
        current = coverage(db)
        if not all(current.get(m, (0,))[0] for m in MARKETS):
            raise ValueError("A market has no official prices")
        if baseline is not None:
            db.execute("ATTACH DATABASE ? AS prior", (baseline.resolve().as_uri() + "?mode=ro&immutable=1",))
            for table, cols in KEYS.items():
                if db.execute(
                    f"SELECT {cols} FROM prior.{table} EXCEPT SELECT {cols} FROM main.{table} LIMIT 1"
                ).fetchone():
                    raise ValueError(f"Historical keys lost in {table}")
        return current


def pack(updated: Path, baseline: Path, out: Path) -> None:
    with tempfile.TemporaryDirectory() as work:
        staged = Path(work) / "checkpoint.sqlite3"
        # Backup reads committed WAL contents and produces a consistent image.
        # Do not use an immutable connection for this source.
        uri = updated.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as source, closing(sqlite3.connect(staged)) as db:
            source.backup(db)
            db.execute("PRAGMA journal_mode=DELETE")
        print("Verified coverage:", validate(staged, baseline))
        with staged.open("rb") as raw, out.open("wb") as dest, gzip.GzipFile(
            filename="", mode="wb", fileobj=dest, mtime=0
        ) as gz:
            shutil.copyfileobj(raw, gz)


def latest_tag(repo: str = REPO) -> str | None:
    request = Request(f"https://api.github.com/repos/{repo}/releases/latest", headers={
        "Accept": "application/vnd.github+json", "User-Agent": "twquant-snapshot",
    })
    try:
        with urlopen(request, timeout=8) as response:
            release = json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not TAG.fullmatch(tag) or not any(
        a.get("name") == ASSET for a in release.get("assets", [])
    ):
        raise ValueError("Latest release is not a TWQuant snapshot")
    return tag


def latest_public_tag(repo: str = REPO) -> str | None:
    """Resolve the official public release redirect without the shared REST quota."""
    host = "https://github.com"
    prefix = f"/{repo}/releases"
    request = Request(f"{host}{prefix}/latest", headers={
        "User-Agent": "twquant-snapshot", "Cache-Control": "no-cache",
    })
    with urlopen(request, timeout=15) as response:
        final = urlparse(response.geturl())
    if final.hostname != "github.com":
        raise ValueError("Unexpected GitHub release redirect host")
    if final.path.rstrip("/") == prefix:
        return None
    tag = unquote(final.path.removeprefix(f"{prefix}/tag/"))
    if not TAG.fullmatch(tag):
        raise ValueError("Latest public release is not a TWQuant snapshot")
    return tag


def latest_for_web() -> str | None:
    try:
        tag = latest_tag()
        if tag is not None:
            return tag
    except (OSError, ValueError) as exc:
        LOG.warning("Snapshot REST lookup failed: %s (%s)", type(exc).__name__, getattr(exc, "code", "no HTTP status"))
    return latest_public_tag()


def download(tag: str, destination: Path, repo: str = REPO) -> None:
    if not TAG.fullmatch(tag):
        raise ValueError("Invalid snapshot tag")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="incoming-", dir=destination.parent)
    path = Path(tmp)
    try:
        request = Request(f"https://github.com/{repo}/releases/download/{tag}/{ASSET}",
                          headers={"User-Agent": "twquant-snapshot", "Cache-Control": "no-cache"})
        with os.fdopen(fd, "wb") as dest, urlopen(request, timeout=45) as response, gzip.GzipFile(fileobj=response) as gz:
            shutil.copyfileobj(gz, dest)
        validate(path)
        path.replace(destination)
    finally:
        path.unlink(missing_ok=True)


class LiveSnapshot:
    """Keep the last validated read-only image if GitHub is unavailable."""
    def __init__(self, seed: Path, cache: Path, poll_seconds: int = 300):
        self.current = seed
        self.cache = cache
        self.poll_seconds = poll_seconds
        self.next_check = 0.0
        self.warning: str | None = None
        self.lock = threading.Lock()

    def get(self) -> tuple[Path, str | None]:
        with self.lock:
            if time.monotonic() < self.next_check:
                return self.current, self.warning
            try:
                tag = latest_for_web()
                if tag is not None:
                    path = self.cache / f"{tag}.sqlite3"
                    if path != self.current:
                        if path.exists():
                            validate(path)
                        else:
                            download(tag, path)
                        previous = self.current
                        self.current = path
                        for old in self.cache.glob("snapshot-*.sqlite3"):
                            if old not in (self.current, previous):
                                try:
                                    old.unlink()
                                except OSError:
                                    pass
                    self.warning = None
                else:
                    self.warning = "快照尚未發布，目前顯示已保存的資料。"
            except (OSError, ValueError, sqlite3.Error, EOFError) as exc:
                LOG.warning("Snapshot refresh failed: %s (%s)", type(exc).__name__, getattr(exc, "code", "no HTTP status"))
                self.warning = "暫時無法取得最新快照，目前顯示已保存的資料。"
            finally:
                self.next_check = time.monotonic() + self.poll_seconds
            return self.current, self.warning


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("bootstrap")
    seed.add_argument("seed", type=Path)
    seed.add_argument("destination", type=Path)
    build = sub.add_parser("pack")
    build.add_argument("updated", type=Path)
    build.add_argument("baseline", type=Path)
    build.add_argument("asset", type=Path)
    args = parser.parse_args()
    if args.command == "bootstrap":
        tag = latest_tag()
        if tag is None:
            # Only an actual no-release response permits the one-time migration seed.
            print("No release yet; using the verified Git migration seed")
            validate(args.seed)
            shutil.copyfile(args.seed, args.destination)
        else:
            print(f"Seeding from published release {tag}")
            download(tag, args.destination)
    else:
        pack(args.updated, args.baseline, args.asset)


if __name__ == "__main__":
    main()
