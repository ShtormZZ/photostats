# PhotoArchiveMax — statistics for a personal photo archive
# Copyright (C) 2026 Sergey Inyutin
# SPDX-License-Identifier: AGPL-3.0-only
"""Database regressions over disposable fixtures: python tools/test_database.py."""

import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import db_schema as schema
import dupkey
import jobs
import scan
from tools.db_benchmark import DISTRIBUTIONS, synthetic


def structure(con):
    # ALTER TABLE keeps the physical order of legacy columns; the logical
    # definitions, indexes and triggers must still match a fresh database.
    tables = [row[0] for row in con.execute(
        "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    columns = {table: sorted(tuple(row[1:]) for row in con.execute(f"PRAGMA table_info({table})"))
               for table in tables}
    objects = sorted((kind, name, schema._normal_sql(sql)) for kind, name, sql in con.execute(
        "SELECT type, name, sql FROM sqlite_schema WHERE type IN ('index', 'trigger') AND sql IS NOT NULL"))
    return columns, objects


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="PhotoArchiveMax-db-test-")
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "fixture.db"

    def connect(self):
        con = schema.connect(self.path)
        self.addCleanup(con.close)
        return con

    def scan_cli(self, *args, database=None):
        return subprocess.run(
            [sys.executable, "-B", "scan.py", "--db", str(database or self.path), *map(str, args)],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8",
            errors="replace", timeout=30)

    def wait_for(self, condition, message):
        deadline = time.monotonic() + 10
        while not condition():
            if time.monotonic() >= deadline:
                self.fail(message)
            time.sleep(0.02)

    def test_only_one_process_can_start_a_pass(self):
        folder = self.path.parent
        start, entered, release = (folder / name for name in ("start", "entered", "release"))
        ready = [folder / "ready1", folder / "ready2"]
        worker = """
import sys
import time
from pathlib import Path
import jobs

db, ready, start, entered, release = map(Path, sys.argv[1:])
ready.touch()
while not start.exists():
    time.sleep(0.02)
try:
    with jobs.Job(db, "exif"):
        entered.touch()
        while not release.exists():
            time.sleep(0.02)
except jobs.JobConflict as exc:
    print(exc)
    sys.exit(1)
"""
        with ExitStack() as stack:
            try:
                contenders = [
                    stack.enter_context(subprocess.Popen(
                        [sys.executable, "-B", "-c", worker, str(self.path),
                         str(marker), str(start), str(entered), str(release)],
                        cwd=Path(__file__).resolve().parents[1],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8"))
                    for marker in ready
                ]
                self.wait_for(lambda: all(marker.exists() for marker in ready),
                              "both contenders did not reach the starting gate")
                start.touch()
                self.wait_for(lambda: any(proc.poll() is not None for proc in contenders),
                              "neither contender rejected the concurrent launch")
                self.assertCountEqual([proc.poll() for proc in contenders], [None, 1])
                self.wait_for(entered.exists, "winning contender did not register its job")
                with closing(sqlite3.connect(self.path)) as con:
                    self.assertEqual(con.execute("SELECT kind, state FROM jobs").fetchall(),
                                     [("exif", "running")])
                release.touch()
                for proc in contenders:
                    stdout, stderr = proc.communicate(timeout=10)
                    self.assertEqual(stderr, "")
                    if proc.returncode == 1:
                        self.assertIn("already running", stdout)
                self.assertCountEqual([proc.returncode for proc in contenders], [0, 1])
            finally:
                start.touch()
                release.touch()

    def test_stale_live_pass_blocks_writers_but_not_readers_or_other_catalogues(self):
        archive = self.path.parent / "photos"
        archive.mkdir()
        preview = self.path.parent / "preview.json"
        with patch.object(jobs, "HEARTBEAT", 60), jobs.Job(self.path, "exif") as leader:
            con = self.connect()
            initial_revision = con.execute("SELECT revision FROM db_state").fetchone()
            with con:
                con.execute("UPDATE jobs SET beat = ? WHERE id = ?",
                            (time.time() - jobs.STALE - 5, leader.id))
            self.assertEqual(jobs.latest(con)["state"], "stopped")
            for args in (("--check-dups", archive), ("--rescan-plan", preview, archive)):
                result = self.scan_cli(*args)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for args in ((archive,), ("--hash-only",), ("--colors-only",),
                         ("--apply-rescan", preview)):
                with self.subTest(args=args):
                    result = self.scan_cli(*args)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertRegex(result.stdout, r"already running.*Reading EXIF \(started \d{4}-")
                    self.assertEqual(result.stderr, "")
            self.assertEqual(con.execute("SELECT revision FROM db_state").fetchone(), initial_revision)
            self.assertEqual(con.execute("SELECT kind, state FROM jobs").fetchall(),
                             [("exif", "running")])
            other = self.scan_cli(archive, database=self.path.with_name("other.db"))
            self.assertEqual(other.returncode, 0, other.stdout + other.stderr)

    def test_pass_can_resume_after_process_death_and_stale_heartbeat(self):
        ready = self.path.with_suffix(".ready")
        child_ready = self.path.with_suffix(".child")
        worker = """
import os
import sys
from pathlib import Path
import jobs

with jobs.Job(sys.argv[1], "images"):
    if hasattr(os, "fork") and os.fork() == 0:
        Path(sys.argv[3]).touch()
        sys.stdin.read()
        os._exit(0)
    Path(sys.argv[2]).touch()
    sys.stdin.read()
"""
        with subprocess.Popen([sys.executable, "-B", "-c", worker, str(self.path),
                               str(ready), str(child_ready)],
                              cwd=Path(__file__).resolve().parents[1], stdin=subprocess.PIPE) as owner:
            self.wait_for(lambda: ready.exists() or owner.poll() is not None,
                          "owner did not start")
            self.assertTrue(ready.exists())
            if hasattr(os, "fork"):
                self.wait_for(child_ready.exists, "forked worker did not start")
            owner.kill()
            owner.wait(timeout=10)

            def lock_released():
                try:
                    with jobs._lock_catalogue(self.path):
                        return True
                except jobs.JobConflict:
                    return False

            # Windows can finish tearing down file handles just after wait()
            # returns. Check the lock directly before testing the stale row.
            self.wait_for(lock_released, "the killed process still holds the catalogue lock")
            with self.assertRaisesRegex(jobs.JobConflict, "Analysing images"):
                with jobs.Job(self.path, "sign"):
                    self.fail("a new pass started while the old status was fresh")

            con = self.connect()
            beat = time.time() - jobs.STALE - 5
            with con:
                con.execute("UPDATE jobs SET beat = ? WHERE kind = 'images'", (beat,))
            with jobs.Job(self.path, "sign"):
                self.assertEqual(con.execute(
                    "SELECT kind, state, finished FROM jobs ORDER BY id").fetchall(),
                    [("images", "stopped", beat), ("sign", "running", None)])

    def test_combined_scan_keeps_separate_job_statuses(self):
        from PIL import Image

        archive = self.path.parent / "combined"
        archive.mkdir()
        Image.new("RGB", (96, 96), "red").save(archive / "frame.jpg")
        result = self.scan_cli(archive, "--min-size", 0, "--hash", "--colors")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        con = self.connect()
        self.assertEqual(con.execute("SELECT kind, state FROM jobs ORDER BY id").fetchall(),
                         [("exif", "done"), ("sign", "done"), ("images", "done")])
        self.assertEqual(con.execute("SELECT sig IS NOT NULL, color IS NOT NULL FROM photos").fetchall(),
                         [(1, 1)])

    def legacy(self, era):
        con = self.connect()
        if era == "early":
            missing = {"lat", "lon", "sig", "rating", "mark", "comment", "exposure",
                       "color", "color_hex", "color_share", "color_center", "color_center_hex",
                       "color_center_share", "brightness", "contrast", "chroma", "clip_hi", "clip_lo",
                       "sharp_center", "sharp_edge", "sharp_v"}
        elif era == "partial":
            missing = {"exposure", "sharp_center", "sharp_edge", "sharp_v"}
        else:
            missing = set()
        columns = [f"{name} {kind}" + (" PRIMARY KEY" if name == "id" else
                   " UNIQUE NOT NULL" if name == "path" else "")
                   for name, kind in schema.PHOTO_COLUMNS if name not in missing]
        con.execute("CREATE TABLE photos (" + ",".join(columns) + ")")
        con.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
        con.execute("INSERT INTO photos(id,path,shutter,filename,size,taken,date_src) "
                    "VALUES (42, 'fixture/Фото.jpg', '1/125с', 'Фото.jpg', 12345, '2020-01-01 12:00:00', 'exif')")
        if "mark" not in missing:
            con.execute("UPDATE photos SET mark='great', comment='Keep me', rating=2, color='красный'")
            for stmt in schema.TAG_SQL:
                con.execute(stmt)
            con.execute("INSERT INTO photo_tags VALUES (42, 'тест')")
        con.execute("CREATE INDEX ix_dup ON photos(filename)")
        con.execute("CREATE INDEX ix_dupkey ON photos(filename)")
        con.commit()
        return con

    def test_legacy_schemas_and_entry_point_order(self):
        with closing(schema.open_database(":memory:", maintenance=False)) as fresh:
            target = structure(fresh)
        for era in ("early", "partial", "current"):
            for order in (("app", "scan", "jobs"), ("jobs", "scan", "app"), ("scan", "app", "jobs")):
                with self.subTest(era=era, order=order):
                    self.path = Path(self.tmp.name) / (era + "-" + "-".join(order) + ".db")
                    con = self.legacy(era)
                    before = tuple(con.execute("SELECT * FROM photos").fetchone())
                    for entry in order:
                        if entry == "app":
                            app.initialize_database(self.path)
                        elif entry == "scan":
                            scan.open_db(self.path).close()
                        else:
                            with jobs.Job(self.path, "exif"):
                                pass
                    self.assertEqual(structure(con), target)
                    self.assertEqual(con.execute("SELECT id, path FROM photos").fetchone(), (42, 'fixture/Фото.jpg'))
                    if era != "early":
                        self.assertEqual(con.execute("SELECT mark, comment, rating, color FROM photos").fetchone(),
                                         ("great", "Keep me", 2, "red"))
                        self.assertEqual(con.execute("SELECT tag FROM photo_tags").fetchone()[0], "тест")
                    if era != "current":
                        self.assertEqual(con.execute("SELECT exposure FROM photos").fetchone()[0], 1 / 125)
                    backup_path = schema._get(con, "schema_backup")
                    self.assertTrue(backup_path)
                    # Recover into a separate file with all writers closed on that
                    # destination; the restored file is exactly the legacy snapshot.
                    with closing(sqlite3.connect(backup_path)) as backup:
                        self.assertEqual(backup.execute("PRAGMA quick_check").fetchone()[0], "ok")
                        with closing(sqlite3.connect(Path(self.tmp.name) / "restored.db")) as restored:
                            backup.backup(restored)
                            self.assertEqual(tuple(restored.execute("SELECT * FROM photos").fetchone()), before)
                    changes = con.total_changes
                    schema.ensure_schema(con)
                    self.assertEqual(con.total_changes, changes)

    def test_failure_rolls_back_backfill_indexes_and_version(self):
        con = self.legacy("partial")
        before = structure(con)
        def crash(connection):
            schema._indexes(connection)
            raise KeyboardInterrupt("simulated interruption after backfill")
        migrations = ((1, "tables", schema._tables), (2, "interrupt", crash))
        with patch.object(schema, "MIGRATIONS", migrations):
            with self.assertRaises(KeyboardInterrupt):
                schema.ensure_schema(con)
        self.assertEqual(structure(con), before)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 0)
        schema.ensure_schema(con)
        self.assertEqual(con.execute("SELECT exposure FROM photos").fetchone()[0], 1 / 125)

    def test_simultaneous_initialisation(self):
        con = self.legacy("partial")
        def initialise(_):
            schema.open_database(self.path).close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(initialise, range(2)))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0], schema.SCHEMA_VERSION)
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(len(list(Path(str(self.path) + ".backups").glob("*.db"))), 1)

    def test_expression_change_is_rebuilt_and_analyzed(self):
        con = self.connect()
        schema.ensure_schema(con)
        con.execute("INSERT INTO photos(path) VALUES ('fixture.jpg')")
        con.commit()
        schema.maintain_statistics(con)
        with con:
            con.execute("DROP INDEX ix_rating")
            con.execute("CREATE INDEX ix_rating ON photos(rating)")
        schema.ensure_schema(con)
        self.assertEqual(schema._index_changes(con), ([], False))
        self.assertEqual(schema._get(con, "planner_pending"), "indexes")
        self.assertEqual(schema.maintain_statistics(con)["reason"], "indexes")

    def test_revision_is_transactional_and_ignores_jobs_and_maintenance(self):
        con = self.connect()
        schema.ensure_schema(con)
        revision = lambda: schema.diagnostics(con)["revision"]
        self.assertEqual(revision(), 0)
        con.execute("INSERT INTO photos(id,path) VALUES (42,'fixture.jpg')")
        self.assertGreater(revision(), 0)
        con.rollback()
        self.assertEqual(revision(), 0)
        with con:
            con.execute("INSERT INTO photos(id,path) VALUES (42,'fixture.jpg')")
        for sql in ("UPDATE photos SET mark='great'", "UPDATE photos SET comment='note'",
                    "UPDATE photos SET sig='signature'", "INSERT INTO photo_tags VALUES (42,'тег')",
                    "UPDATE photo_tags SET tag='tag'", "INSERT INTO meta VALUES ('sig_mode','full')"):
            previous = revision()
            with con:
                con.execute(sql)
            self.assertGreater(revision(), previous)
        previous = revision()
        con.execute("UPDATE photos SET mark='bad'")
        con.execute("DELETE FROM photo_tags")
        con.rollback()
        self.assertEqual(revision(), previous)
        with con:
            con.execute("UPDATE photos SET mark=mark")
        with jobs.Job(self.path, "images"):
            pass
        schema.maintain_statistics(con)
        self.assertEqual(revision(), previous)
        with con:
            con.execute("DELETE FROM photos")
        self.assertGreater(revision(), previous)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM photo_tags").fetchone()[0], 0)

    def test_statistics_bootstrap_growth_updates_and_read_only_diagnostics(self):
        con = self.connect()
        schema.ensure_schema(con)
        with con:
            con.executemany("INSERT INTO photos(path,taken) VALUES (?,?)",
                            [(f"fixture-{i}.jpg", "2020-01-01 12:00:00") for i in range(1200)])
        con.execute("PRAGMA analysis_limit=17")
        first = schema.maintain_statistics(con)
        self.assertEqual(first["result"], "ok")
        self.assertEqual(con.execute("PRAGMA analysis_limit").fetchone()[0], 17)
        self.assertIsNone(schema.maintain_statistics(con))
        with con:
            con.execute("UPDATE photos SET mark='bad'")
        self.assertEqual(schema.maintain_statistics(con)["reason"], "archive changed")
        with con:
            con.execute("DELETE FROM sqlite_stat1 WHERE tbl='photos'")
        self.assertEqual(schema.maintain_statistics(con)["reason"], "missing statistics")
        with patch.object(app, "DB_PATH", str(self.path)):
            client = app.app.test_client()
            before = schema._get(con, "planner_maintenance")
            with patch.object(schema, "maintain_statistics", side_effect=AssertionError("GET must not maintain")):
                response = client.get("/api/db/diagnostics")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json["maintenance"]["result"], "ok")
            self.assertEqual(schema._get(con, "planner_maintenance"), before)

    def test_maintenance_failure_keeps_previous_statistics_and_retries(self):
        con = self.connect()
        schema.ensure_schema(con)
        with con:
            con.execute("INSERT INTO photos(path) VALUES ('fixture.jpg')")
        schema.maintain_statistics(con)
        before = schema._get(con, "planner_maintenance")
        con.set_authorizer(lambda action, *args: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_ANALYZE else sqlite3.SQLITE_OK)
        try:
            self.assertEqual(schema.maintain_statistics(con, force=True)["result"], "error")
        finally:
            # Python 3.10 cannot disable an authorizer with None (added in 3.11).
            con.set_authorizer(lambda *args: sqlite3.SQLITE_OK)
        self.assertEqual(schema._get(con, "planner_maintenance"), before)
        self.assertIsNotNone(schema._get(con, "planner_error"))
        self.assertEqual(schema.maintain_statistics(con, force=True)["result"], "ok")
        self.assertIsNone(schema._get(con, "planner_error"))

    def test_newer_schema_is_rejected(self):
        con = self.connect()
        con.execute("PRAGMA user_version=999")
        with self.assertRaisesRegex(RuntimeError, "newer"):
            schema.ensure_schema(con)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM sqlite_schema").fetchone()[0], 0)

    def test_backup_failure_prevents_migration(self):
        con = self.legacy("partial")
        before = structure(con)
        with patch.object(schema, "migration_backup", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                schema.ensure_schema(con)
        self.assertEqual(structure(con), before)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 0)

    def test_request_connections_close_on_success_and_abort(self):
        with closing(schema.open_database(self.path)) as con, con:
            con.execute("INSERT INTO photos(path) VALUES ('fixture.jpg')")
        opened = []

        def connect():
            con = schema.connect(self.path)
            con.row_factory = sqlite3.Row
            opened.append(con)
            return con

        with patch.object(app, "db", connect):
            client = app.app.test_client()
            for url, status in (("/api/stats?dup=has+duplicates", 200),
                                ("/api/stats?day=2020-02-30", 400),
                                ("/api/geo?dup=has+duplicates", 200),
                                ("/api/directories", 200), ("/api/db/diagnostics", 200),
                                ("/api/timeline/day?day=2020-01-01&photo=42", 404)):
                with self.subTest(url=url):
                    opened.clear()
                    self.assertEqual(client.get(url).status_code, status)
                    self.assertEqual(len(opened), 1)
                    with self.assertRaises(sqlite3.ProgrammingError):
                        opened[0].execute("SELECT 1")

    def test_stats_and_geo_keep_their_snapshot_during_a_scan_commit(self):
        with closing(schema.open_database(self.path, maintenance=False)) as writer:
            if writer.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                self.skipTest("A writer can commit during a read snapshot in WAL mode")

            def insert(path, sig=None):
                writer.execute(
                    "INSERT INTO photos(path, filename, size, brand, lat, lon, sig)"
                    " VALUES (?, 'copy.jpg', 10, 'Fixture', 55, 37, ?)", (path, sig),
                )

            client = app.app.test_client()
            for endpoint, statement in (("/api/stats", "PRAGMA table_info(photos)"),
                                        ("/api/geo", "GROUP BY gy, gx")):
                with self.subTest(endpoint=endpoint):
                    with writer:
                        writer.execute("DELETE FROM photos")
                        insert("first.jpg")
                        insert("second.jpg")
                    committed = False

                    def commit_during_read(sql):
                        nonlocal committed
                        if not committed and statement in sql:
                            with writer:
                                writer.execute("UPDATE photos SET sig = path")
                                insert("third.jpg", "third.jpg")
                            committed = True

                    def connect():
                        reader = schema.connect(self.path)
                        reader.row_factory = sqlite3.Row
                        reader.set_trace_callback(commit_during_read)
                        return reader

                    url = endpoint + "?dup=has+duplicates"
                    with patch.object(app, "DB_PATH", self.path), patch.object(app, "db", connect):
                        during = client.get(url)
                        after = client.get(url)
                    self.assertTrue(committed)
                    self.assertEqual((during.status_code, after.status_code), (200, 200))
                    self.assertEqual((during.json["total"], after.json["total"]), (2, 0))
                    if endpoint == "/api/stats":
                        self.assertEqual(during.json["charts"]["brand"][0]["v"], 2)
                        self.assertEqual((during.json["dupGroups"], after.json["dupGroups"]), (1, 0))
                        self.assertEqual((during.json["totalAll"], after.json["totalAll"]), (2, 3))
                    else:
                        self.assertEqual((during.json["shown"], after.json["shown"]), (2, 0))
                        self.assertEqual((during.json["allPhotos"], after.json["allPhotos"]), (2, 3))

    def test_duplicate_chart_excludes_unknown_keys(self):
        with closing(schema.open_database(self.path)) as con, con:
            con.executemany("INSERT INTO photos(path, filename, size) VALUES (?, ?, ?)", [
                ("a/copy.jpg", "copy.jpg", 10),
                ("b/copy.jpg", "copy.jpg", 10),
                ("unique.jpg", "unique.jpg", 20),
                ("unknown.jpg", "unknown.jpg", None),
            ])
        with patch.object(app, "DB_PATH", str(self.path)):
            response = app.app.test_client().get("/api/stats")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["total"], 4)
        counts = {item["k"]: item["v"] for item in response.json["charts"]["dup"]}
        self.assertEqual(counts, {"has duplicates": 2, "no duplicates": 1})

    def test_photo_duplicate_group_can_show_copies_outside_the_folder(self):
        with closing(schema.open_database(self.path, maintenance=False)) as con, con:
            con.executemany(
                "INSERT INTO photos(id, path, folder, filename, size, missing) VALUES (?, ?, ?, ?, ?, ?)", [
                    (1, "a/copy.jpg", "a", "copy.jpg", 10, 0),
                    (2, "b/copy.jpg", "b", "copy.jpg", 10, 0),
                    (3, "c/renamed.jpg", "c", "renamed.jpg", 10, 0),
                    (4, "a/solo.jpg", "a", "solo.jpg", 20, 0),
                    (5, "off/copy.jpg", "off", "copy.jpg", 10, 1),
                ])
        client = app.app.test_client()
        with patch.object(app, "DB_PATH", self.path):
            folder = client.get("/api/photos", query_string={"folder": "a", "dup": "has duplicates"})
            self.assertEqual([item["id"] for item in folder.json["items"]], [1])
            group = client.get("/api/photos/1/duplicates?sort=folder")
            self.assertEqual((group.status_code, group.json["total"]), (200, 2))
            self.assertEqual([item["path"] for item in group.json["items"]], ["a/copy.jpg", "b/copy.jpg"])
            page = client.get("/api/photos/1/duplicates?sort=folder&limit=1&offset=1")
            self.assertEqual((page.json["total"], page.json["items"][0]["id"]), (2, 2))
            self.assertEqual(client.get("/api/photos/5/duplicates").json["items"], [])
            self.assertEqual(client.get("/api/photos/9223372036854775808/duplicates").status_code, 400)
            with closing(schema.connect(self.path)) as con, con:
                con.execute("UPDATE photos SET sig = CASE WHEN id IN (1,3,5) THEN 'copy-sig' ELSE 'sig-' || id END")
            signed = client.get("/api/photos/1/duplicates?sort=folder")
            self.assertEqual([item["id"] for item in signed.json["items"]], [1, 3])

    @unittest.skipUnless(sys.platform == "win32", "Windows allows both servers to opt into sharing the port")
    def test_windows_server_rejects_a_port_held_by_an_earlier_server(self):
        with closing(schema.open_database(self.path, maintenance=False)):
            pass
        with socket.socket() as earlier:
            earlier.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            earlier.bind(("127.0.0.1", 0))
            earlier.listen()
            port = earlier.getsockname()[1]
            process = subprocess.run(
                [sys.executable, "-B", "app.py", "--no-browser", "--db", str(self.path), "--port", str(port)],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8", errors="replace",
                timeout=15)
        self.assertNotEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertIn(f"Port {port} is in use", process.stderr)

    def test_signature_rule_supports_legacy_schema_but_requires_photo_table(self):
        with closing(sqlite3.connect(":memory:")) as con:
            with self.assertRaisesRegex(sqlite3.OperationalError, "no such table: photos"):
                dupkey.sigs_complete(con)
            con.execute("CREATE TABLE photos (path TEXT)")
            con.execute("INSERT INTO photos VALUES ('legacy.jpg')")
            self.assertFalse(dupkey.sigs_complete(con))
            con.execute("ALTER TABLE photos ADD COLUMN SIG TEXT")
            self.assertFalse(dupkey.sigs_complete(con))
            con.execute("UPDATE photos SET sig = 'signed'")
            self.assertTrue(dupkey.sigs_complete(con))

    def test_signature_rule_propagates_database_lock(self):
        with closing(sqlite3.connect(self.path, timeout=0)) as writer, \
                closing(sqlite3.connect(self.path, timeout=0)) as reader:
            writer.execute("PRAGMA journal_mode = DELETE")
            with writer:
                writer.execute("CREATE TABLE photos (sig TEXT)")
                writer.execute("INSERT INTO photos VALUES ('signed')")
            self.assertTrue(dupkey.sigs_complete(reader))

            writer.execute("BEGIN EXCLUSIVE")
            try:
                with self.assertRaisesRegex(sqlite3.OperationalError, "database is locked"):
                    dupkey.sigs_complete(reader)
            finally:
                writer.rollback()
            self.assertTrue(dupkey.sigs_complete(reader))

    def test_stats_cache_revalidates_and_refreshes_after_rating_change(self):
        with closing(schema.open_database(self.path, maintenance=False)) as con, con:
            con.execute("INSERT INTO photos(id, path, taken) VALUES (1, 'photo.jpg', '2020-01-01 12:00:00')")
        statements = []

        def connect():
            con = schema.connect(self.path)
            con.row_factory = sqlite3.Row
            con.set_trace_callback(statements.append)
            return con

        revision_query = "SELECT revision FROM db_state WHERE id = 1"
        with patch.object(app, "DB_PATH", self.path), patch.object(app, "db", connect):
            client = app.app.test_client()
            cold = client.get("/api/stats?day=2020-01-01&eq=1")
            self.assertTrue(any("GROUP BY" in sql for sql in statements))
            self.assertEqual(cold.status_code, 200)
            self.assertEqual(cold.headers["Cache-Control"], "private, no-cache")
            etag = cold.headers["ETag"]
            self.assertEqual(cold.json["charts"]["rating"], [])

            url = "/api/stats?eq=1&day=2020-01-01"
            statements.clear()
            warm = client.get(url)
            self.assertEqual((warm.status_code, warm.data, warm.headers["ETag"]), (200, cold.data, etag))
            self.assertEqual([sql for sql in statements if sql.startswith("SELECT")], [revision_query])

            for method, validator in (("GET", etag), ("GET", f'"other", W/{etag}'),
                                      ("GET", "*"), ("HEAD", etag)):
                with self.subTest(method=method, validator=validator):
                    statements.clear()
                    reply = client.open(url, method=method, headers={"If-None-Match": validator})
                    self.assertEqual((reply.status_code, reply.data, reply.headers["ETag"]), (304, b"", etag))
                    self.assertEqual(reply.headers["Cache-Control"], "private, no-cache")
                    self.assertEqual([sql for sql in statements if sql.startswith("SELECT")], [revision_query])

            self.assertEqual(client.post("/api/mark/1?value=great").status_code, 200)
            fresh = client.get(url, headers={"If-None-Match": etag})
            self.assertEqual(fresh.status_code, 200)
            self.assertNotEqual(fresh.headers["ETag"], etag)
            self.assertEqual([item["k"] for item in fresh.json["charts"]["rating"]], ["great"])

    def test_stats_cache_respects_repeated_value_order_and_response_context(self):
        with closing(schema.open_database(self.path, maintenance=False)) as con, con:
            con.executemany("INSERT INTO photos(path, taken) VALUES (?, ?)", [
                ("first.jpg", "2020-01-01 12:00:00"), ("second.jpg", "2020-01-01 13:00:00"),
                ("third.jpg", "2020-01-02 12:00:00"),
            ])
        first = "/api/stats?day=2020-01-01&day=2020-01-02"
        reversed_days = "/api/stats?day=2020-01-02&day=2020-01-01"
        with patch.object(app, "DB_PATH", self.path), patch.object(app, "LOOPBACK_ONLY", True):
            client = app.app.test_client()
            local = client.get(first, environ_overrides={"REMOTE_ADDR": "127.0.0.1"})
            headers = {"If-None-Match": local.headers["ETag"]}
            reversed_reply = client.get(reversed_days, headers=headers)
            self.assertEqual((local.json["total"], reversed_reply.status_code, reversed_reply.json["total"]), (2, 200, 1))
            remote = client.get(first, headers=headers, environ_overrides={"REMOTE_ADDR": "192.168.1.2"})
            self.assertEqual(remote.status_code, 200)
            self.assertTrue(local.json["files"])
            self.assertFalse(remote.json["files"])
            with patch.object(app, "MIN_YEAR", local.json["yearRange"][0] + 1):
                different_years = client.get(first, headers=headers)
            self.assertEqual(different_years.status_code, 200)
            self.assertNotEqual(different_years.json["yearRange"], local.json["yearRange"])
            invalid = client.get("/api/stats?day=bad&day=2020-01-01", headers={"If-None-Match": "*"})
            self.assertEqual(invalid.status_code, 400)

    def test_geo_clusters_use_half_open_cells_on_both_axes(self):
        cases = [
            ("origin", 3, 1, [
                [(-0.2, -0.2), (-0.1, -0.1)],
                [(-0.1, 0), (-0.1, 0.1)],
                [(0, -0.1), (0.1, -0.1)],
                [(0.1, 0.1)],
            ]),
            ("negative degree", 3, 1, [
                [(-1.000001, 12.2)],
                [(-1, 12.2), (-0.999999, 12.2)],
            ]),
            ("positive fraction", 4, 0.4, [
                [(1.199999, 12.2)],
                [(1.2, 12.2), (1.200001, 12.2)],
            ]),
            ("negative fraction", 6, 0.08, [
                [(-0.560001, -180)],
                [(-0.56, -180), (-0.559999, -180)],
            ]),
            ("mixed latitude", 3, 1, [
                [(0.25, 0.05)],
                [(0.25, 1.2)],
                [(-55.25, 0.05), (-55.25, 1.2), (-55.25, 1.76)],
                [(-55.25, 1.77)],
                [(55.25, 0.05), (55.25, 1.2), (55.25, 1.76)],
                [(55.25, 1.77)],
            ]),
            ("polar longitude", 6, 0.08, [
                [(90, -0.800001)],
                [(90, -0.8), (90, -0.799999), (90, -0.000001)],
                [(90, 0), (90, 0.799999)],
                [(90, 0.8)],
            ]),
        ]
        expected = {}
        with closing(schema.open_database(self.path, maintenance=False)) as con, con:
            for camera, _, _, clusters in cases:
                boxes = expected[camera] = {}
                for index, points in enumerate(clusters):
                    latitudes, longitudes = zip(*points)
                    box = (min(latitudes), min(longitudes), max(latitudes), max(longitudes))
                    names = [f"{camera}-{index}-{i}.jpg" for i in range(len(points))]
                    boxes[box] = names
                    con.executemany(
                        "INSERT INTO photos(path, filename, camera, lat, lon) VALUES (?, ?, ?, ?, ?)",
                        [(name, name, camera, lat, lon) for name, (lat, lon) in zip(names, points)],
                    )

        with patch.object(app, "DB_PATH", self.path):
            client = app.app.test_client()
            for camera, level, cell, _ in cases:
                with self.subTest(camera=camera, level=level):
                    filters = {"camera": camera, "level": level}
                    response = client.get("/api/geo", query_string=filters)
                    self.assertEqual(response.status_code, 200)
                    geo = response.json
                    counts = {box: len(names) for box, names in expected[camera].items()}
                    total = sum(counts.values())
                    self.assertEqual((geo["level"], geo["cell"]), (level, cell))
                    self.assertEqual((geo["total"], geo["shown"]), (total, total))
                    self.assertEqual({tuple(c["box"]): c["n"] for c in geo["clusters"]}, counts)
                    for cluster in geo["clusters"]:
                        box = tuple(cluster["box"])
                        photos = client.get("/api/photos", query_string={
                            "camera": camera,
                            "geo": ",".join(map(str, box)),
                        })
                        self.assertEqual(photos.status_code, 200)
                        self.assertCountEqual([p["filename"] for p in photos.json["items"]], expected[camera][box])

            response = client.get("/api/geo", query_string={"camera": "origin", "level": 3, "limit": 1})
            self.assertEqual(response.status_code, 200)
            limited = response.json
            self.assertEqual([c["n"] for c in limited["clusters"]], [2])
            self.assertEqual((limited["total"], limited["shown"]), (7, 2))

            filters = {"camera": "mixed latitude", "level": 3}
            before = client.get("/api/geo", query_string=filters)
            selected = client.get("/api/geo", query_string={**filters, "geo": "55.25,0.05,55.25,1.76"})
            self.assertEqual(selected.status_code, 200)
            self.assertEqual(selected.json, before.json)

    def test_catalogue_caches_share_counts_and_refresh_directories(self):
        with closing(schema.open_database(self.path, maintenance=False)) as con, con:
            con.executemany("INSERT INTO photos(path, folder, camera, lat, lon) VALUES (?, 'archive', 'A', ?, ?)", [
                ("one.jpg", 55, 37), ("two.jpg", 56, None), ("three.jpg", None, None),
            ])
        statements = []

        def connect():
            con = schema.connect(self.path)
            con.row_factory = sqlite3.Row
            con.set_trace_callback(statements.append)
            return con

        all_photos = "SELECT COUNT(*) FROM visible_photos AS photos"
        with_geo = all_photos + " WHERE lat IS NOT NULL"
        with patch.object(app, "DB_PATH", self.path), patch.object(app, "db", connect):
            client = app.app.test_client()
            self.assertEqual(client.get("/api/stats?camera=A").json["totalAll"], 3)
            self.assertIn(all_photos, statements)
            statements.clear()
            geo = client.get("/api/geo?level=1").json
            self.assertEqual((geo["total"], geo["withGeo"], geo["allPhotos"]), (1, 2, 3))
            self.assertIn(with_geo, statements)
            self.assertNotIn(all_photos, statements)
            statements.clear()
            self.assertEqual(client.get("/api/geo?level=3").json["withGeo"], 2)
            self.assertTrue(any("GROUP BY gy, gx" in sql for sql in statements))
            self.assertNotIn(with_geo, statements)
            self.assertNotIn(all_photos, statements)

            statements.clear()
            directories = client.get("/api/directories")
            self.assertTrue(any("GROUP BY folder" in sql for sql in statements))
            statements.clear()
            self.assertEqual(client.get("/api/directories?camera=ignored").data, directories.data)
            self.assertFalse(any("GROUP BY folder" in sql for sql in statements))

            with closing(schema.connect(self.path)) as con, con:
                con.execute("INSERT INTO photos(path, folder, lat, lon) VALUES ('four.jpg', 'new', 55, 37)")
            statements.clear()
            geo = client.get("/api/geo?level=3").json
            self.assertEqual((geo["total"], geo["withGeo"], geo["allPhotos"]), (2, 3, 4))
            self.assertIn(with_geo, statements)
            self.assertIn(all_photos, statements)
            statements.clear()
            self.assertEqual(client.get("/api/stats?camera=A").json["totalAll"], 4)
            self.assertNotIn(all_photos, statements)
            self.assertEqual(client.get("/api/directories").json["total"]["n"], 4)
            self.assertTrue(any("GROUP BY folder" in sql for sql in statements))

    def test_stats_cache_isolates_catalogues_with_equal_revisions(self):
        other_path = self.path.with_name("other.db")
        revisions = []
        for path, camera in ((self.path, "First"), (other_path, "Second")):
            with closing(schema.open_database(path, maintenance=False)) as con:
                with con:
                    con.execute("INSERT INTO photos(path, camera) VALUES ('one.jpg', ?)", (camera,))
                revisions.append(schema.diagnostics(con)["revision"])
        self.assertEqual(*revisions)

        client = app.app.test_client()
        with patch.object(app, "DB_PATH", self.path):
            first = client.get("/api/stats")
            self.assertEqual(first.json["charts"]["camera"][0]["k"], "First")
        headers = {"If-None-Match": first.headers["ETag"]}
        with patch.object(app, "DB_PATH", other_path):
            other = client.get("/api/stats", headers=headers)
            self.assertEqual(other.status_code, 200)
            self.assertEqual(other.json["charts"]["camera"][0]["k"], "Second")

        other_path.replace(self.path)
        with patch.object(app, "DB_PATH", self.path):
            replaced = client.get("/api/stats", headers=headers)
            self.assertEqual((replaced.status_code, replaced.data), (200, other.data))

    def test_lru_cache_keeps_recent_entries(self):
        cache = app.LruCache(2)
        cache.put("first", 0)
        cache.put("second", 1)
        self.assertEqual(cache.get("first"), 0)
        cache.put("third", 2)
        self.assertIsNone(cache.get("second"))
        self.assertEqual((cache.get("first"), cache.get("third")), (0, 2))

    def test_timeline_distributions_preserve_seed_and_date_cursor(self):
        for distribution in DISTRIBUTIONS:
            with self.subTest(distribution=distribution):
                self.path = Path(self.tmp.name) / (distribution + ".db")
                con = self.connect()
                synthetic(con, 3000, distribution, 42)
                with patch.object(app, "DB_PATH", str(self.path)):
                    client = app.app.test_client()
                    urls = [f"/api/timeline/photos?seed=repeatable&dir={direction}" for direction in ("asc", "desc")]
                    before = [client.get(url).json for url in urls]
                    revision = schema.diagnostics(con)["revision"]
                    schema.maintain_statistics(con)
                    self.assertEqual(before, [client.get(url).json for url in urls])
                    self.assertEqual(schema.diagnostics(con)["revision"], revision)
                    for page in before:
                        for day in page["days"]:
                            self.assertLessEqual(len(day["items"]), 15)
                            for photo in day["items"]:
                                self.assertIn(photo["mark"] or str(photo["rating"]),
                                              ("None", "great", "5", "4"))
                    if distribution == "large-day":
                        self.assertGreaterEqual(max(day["archive_total"] for page in before for day in page["days"]), 1500)


if __name__ == "__main__":
    unittest.main(verbosity=2)
