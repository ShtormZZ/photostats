# PhotoArchiveMax — statistics for a personal photo archive
# Copyright (C) 2026 Sergey Inyutin
# SPDX-License-Identifier: AGPL-3.0-only

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app
import db_schema
import rescan
import scan


class RescanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.archive = self.base / "archive"
        self.archive.mkdir()
        self.db = self.base / "archive #1.db"
        self.sequence = 0

    def file(self, path, color="red"):
        path = self.archive / path
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (12, 12), color).save(path)
        return path

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-B", str(ROOT / "scan.py"), "--db", str(self.db),
                                 "--min-size", "0", *map(str, args)], cwd=self.base,
                                capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result.stdout

    def sql(self, sql, params=()):
        with closing(sqlite3.connect(self.db)) as con, con:
            return con.execute(sql, params).fetchall()

    def preview(self, *roots, in_process=False):
        self.sequence += 1
        path = self.base / f"plan{self.sequence}.json"
        args = ("--rescan-plan", path, *(roots or [self.archive]))
        if in_process:
            argv = ["scan.py", "--db", str(self.db), "--min-size", "0", *map(str, args)]
            output = StringIO()
            with patch.object(sys, "argv", argv), redirect_stdout(output):
                self.assertEqual(scan.main(), 0, output.getvalue())
        else:
            self.cli(*args)
        return path, json.loads(path.read_text(encoding="utf-8"))

    def preview_without_reading(self, path):
        real_open = open

        def fail_open(file, *args, **kwargs):
            if file == str(path):
                raise PermissionError("injected open failure")
            return real_open(file, *args, **kwargs)

        with patch("builtins.open", side_effect=fail_open):
            return self.preview(in_process=True)

    def annotate(self, path):
        pid, = self.sql("SELECT id FROM photos WHERE path=?", (str(path),))[0]
        self.sql("UPDATE photos SET mark='great', comment='keep this' WHERE id=?", (pid,))
        self.sql("INSERT INTO photo_tags VALUES (?, 'review')", (pid,))
        return pid

    def test_move_retains_annotations_and_new_copy_has_own_record(self):
        source = self.file("a/Move.JPG")
        original = self.file("a/Copy.JPG")
        self.cli(self.archive)
        pid = self.annotate(source)
        target = original.parent.parent / "Move.JPG"
        source.rename(target)
        copy = shutil.copy2(original, self.archive)
        before = self.sql("SELECT revision, (SELECT COUNT(*) FROM jobs) FROM db_state")
        path, plan = self.preview(self.archive, target.parent / "a")
        self.assertEqual(self.sql("SELECT revision, (SELECT COUNT(*) FROM jobs) FROM db_state"), before)
        self.assertEqual([(x["kind"], x["path"]) for x in plan["actions"]],
                         [("add", str(copy)), ("move", str(target))])
        self.cli("--apply-rescan", path)
        self.assertEqual(self.sql("SELECT id, path, folder, mark, comment FROM photos WHERE id=?", (pid,)),
                         [(pid, str(target), str(target.parent), "great", "keep this")])
        self.assertEqual(self.sql("SELECT tag FROM photo_tags WHERE photo_id=?", (pid,)), [("review",)])
        self.assertFalse(self.preview()[1]["actions"])

    def test_unsigned_conflicts_do_not_consume_or_relabel_candidates(self):
        a, b = self.file("a/twin.jpg"), self.file("b/twin.jpg")
        self.cli(self.archive)
        a_id, b_id = self.annotate(a), self.annotate(b)
        c = self.archive / "twin.jpg"
        a.rename(c)
        b.unlink()
        path, plan = self.preview()
        self.assertEqual(len(plan["conflicts"]), 1)
        self.assertEqual(set(plan["conflicts"][0]["old"]), {str(a), str(b)})
        self.assertEqual(plan["conflicts"][0]["new"], [str(c)])
        self.assertFalse(plan["actions"])
        self.cli("--apply-rescan", path)
        self.assertEqual(dict(self.sql("SELECT id, missing FROM photos")), {a_id: 0, b_id: 0})

    def test_unreadable_new_file_does_not_block_other_additions(self):
        kept = self.file("healthy/indexed.jpg")
        self.cli(self.archive)
        unreadable = self.file("locked/new.jpg")
        added = self.file("healthy/new.jpg")

        path, plan = self.preview_without_reading(unreadable)
        self.assertEqual([(x["kind"], x["path"]) for x in plan["actions"]], [("add", str(added))])
        self.assertTrue(any(str(unreadable) in error for error in plan["errors"]))
        self.cli("--apply-rescan", path)
        self.assertEqual({p for p, in self.sql("SELECT path FROM photos")}, {str(kept), str(added)})

    def test_unreadable_unsigned_candidate_defers_only_its_move_group(self):
        source = self.file("old/Twin.JPG")
        independent = source.with_name("move.jpg")
        gone = source.with_name("gone.jpg")
        shutil.copy2(source, independent)
        shutil.copy2(source, gone)
        self.cli(self.archive)
        source_id = self.annotate(source)
        independent_id = self.annotate(independent)
        added = self.file("healthy/new.jpg")
        candidate = added.with_name(source.name)
        moved = added.with_name("move.jpg")
        source.rename(candidate)
        independent.rename(moved)
        gone.unlink()
        locked = self.archive / "locked" / "twin.jpg"
        locked.parent.mkdir()
        shutil.copy2(candidate, locked)

        path, plan = self.preview_without_reading(locked)
        self.assertEqual([(x["kind"], x.get("path") or x["old"]) for x in plan["actions"]],
                         [("add", str(added)), ("missing", str(gone)), ("move", str(moved))])
        self.assertFalse(plan["conflicts"])
        self.assertTrue(any(str(locked) in error for error in plan["errors"]))
        self.cli("--apply-rescan", path)
        self.assertEqual(self.sql("SELECT path, missing FROM photos WHERE id=?", (source_id,)),
                         [(str(source), 0)])
        self.assertEqual(self.sql("SELECT path, mark, comment FROM photos WHERE id=?", (independent_id,)),
                         [(str(moved), "great", "keep this")])
        self.assertEqual(self.sql("SELECT tag FROM photo_tags WHERE photo_id=?", (independent_id,)),
                         [("review",)])
        locked.unlink()
        path, plan = self.preview()
        self.assertEqual([(x["kind"], x["id"], x["path"]) for x in plan["actions"]],
                         [("move", source_id, str(candidate))])
        self.cli("--apply-rescan", path)
        self.assertEqual(self.sql("SELECT path, mark, comment FROM photos WHERE id=?", (source_id,)),
                         [(str(candidate), "great", "keep this")])

    def test_signature_failures_defer_matching_sizes_only_for_new_paths(self):
        source = self.file("old/ambiguous.jpg")
        independent = self.file("old/unique.jpg")
        independent.write_bytes(independent.read_bytes() + b"larger file" * 10)
        known = self.file("known/update.jpg")
        shutil.copyfile(independent, known)
        self.cli(self.archive)
        source.write_bytes(source.read_bytes() + b"one")
        self.cli("--hash-only", "--hash-full")
        self.assertNotEqual(self.sql("SELECT size FROM photos WHERE path=?", (str(source),)),
                            [(source.stat().st_size,)])
        known_stat = known.stat()
        os.utime(known, ns=(known_stat.st_atime_ns, known_stat.st_mtime_ns + 2_000_000_000))
        new_dir = self.archive / "new"
        new_dir.mkdir()
        candidate = new_dir / "candidate.jpg"
        moved = new_dir / "moved.jpg"
        source.rename(candidate)
        independent.rename(moved)
        unreadable = new_dir / "unsigned.jpg"
        shutil.copyfile(candidate, unreadable)
        added = new_dir / "same-size-different-content.jpg"
        added.write_bytes(candidate.read_bytes()[:-3] + b"two")
        real_sign = scan.file_sig

        def fail_sign(job):
            if job[1] in (str(unreadable), str(known)):
                return job[0], None
            return real_sign(job)

        with patch.object(scan, "file_sig", side_effect=fail_sign):
            path, plan = self.preview(in_process=True)
        self.assertEqual(plan["rule"], "content signature")
        self.assertEqual([(x["kind"], x["path"]) for x in plan["actions"]],
                         [("add", str(added)), ("move", str(moved))])
        for failed in (unreadable, known):
            self.assertTrue(any(str(failed) in error and "signature" in error for error in plan["errors"]))
        self.cli("--apply-rescan", path)
        self.assertEqual(dict(self.sql("SELECT path, missing FROM photos")),
                         {str(source): 0, str(known): 0, str(added): 0, str(moved): 0})

    def test_file_stat_failure_excludes_its_branch_from_additions_and_missing_checks(self):
        skipped = self.file("blocked/nested/deleted.jpg")
        known = self.file("blocked/updated.jpg")
        gone = self.file("blocked-sibling/deleted.jpg")
        self.cli(self.archive)
        skipped.unlink()
        gone.unlink()
        known.write_bytes(known.read_bytes() + b"updated")
        unreadable = self.file("blocked/unreadable.jpg")
        new_in_failed_dir = self.file("blocked/nested/new.jpg")
        new_in_sibling = self.file("blocked-sibling/new.jpg")
        real_stat = os.stat

        def fail_stat(path, *args, **kwargs):
            if path == str(unreadable):
                raise PermissionError("injected stat failure")
            return real_stat(path, *args, **kwargs)

        with patch.object(os, "stat", side_effect=fail_stat):
            path, plan = self.preview(new_in_failed_dir.parent, self.archive, in_process=True)
        self.assertTrue(any(str(unreadable) in error for error in plan["errors"]))
        self.assertNotIn(str(unreadable.parent), plan["directories"])
        self.assertNotIn(str(new_in_failed_dir.parent), plan["directories"])
        self.assertEqual([(x["kind"], x.get("path") or x["old"]) for x in plan["actions"]],
                         [("add", str(new_in_sibling)), ("missing", str(gone)), ("update", str(known))])
        self.file("blocked/another.jpg")
        self.cli("--apply-rescan", path)
        self.assertEqual(dict(self.sql("SELECT path, missing FROM photos")),
                         {str(skipped): 0, str(known): 0, str(gone): 1, str(new_in_sibling): 0})

    def test_directory_failures_keep_other_folders_in_scope(self):
        not_walked = self.file("no-walk/deleted.jpg")
        no_snapshot = self.file("no-state/deleted.jpg")
        healthy = self.file("healthy/deleted.jpg")
        self.cli(self.archive)
        for file in (not_walked, no_snapshot, healthy):
            file.unlink()
        real_scandir = os.scandir
        real_directory_state = rescan.directory_state

        def fail_scandir(path):
            if path == str(not_walked.parent):
                raise PermissionError(13, "injected traversal failure", path)
            return real_scandir(path)

        def fail_directory_state(folder, db):
            if folder == str(no_snapshot.parent):
                raise PermissionError("injected snapshot failure")
            return real_directory_state(folder, db)

        with (patch.object(os, "scandir", side_effect=fail_scandir),
              patch.object(rescan, "directory_state", side_effect=fail_directory_state)):
            path, plan = self.preview(in_process=True)
        for folder in (not_walked.parent, no_snapshot.parent):
            self.assertTrue(any(str(folder) in error for error in plan["errors"]))
            self.assertNotIn(str(folder), plan["directories"])
        self.assertEqual([(x["kind"], x["old"]) for x in plan["actions"]], [("missing", str(healthy))])
        self.cli("--apply-rescan", path)
        self.assertEqual(dict(self.sql("SELECT path, missing FROM photos")),
                         {str(not_walked): 0, str(no_snapshot): 0, str(healthy): 1})

    def test_missing_records_and_restore_are_scoped_to_accessible_folders(self):
        a = self.file("on/twin.jpg")
        b = self.file("off/twin.jpg")
        kept = self.file("on/sub/twin.jpg")
        self.cli(a.parent, b.parent)
        aid, bid = self.annotate(a), self.annotate(b)
        a.unlink()
        b.parent.rename(self.base / "offline")
        path, plan = self.preview(a.parent, b.parent)
        self.assertTrue(plan["errors"])
        self.assertEqual([x["id"] for x in plan["actions"]], [aid])
        self.cli("--apply-rescan", path)
        self.assertEqual(self.sql("SELECT id, missing FROM photos WHERE id IN (?, ?) ORDER BY id", (aid, bid)),
                         [(pid, int(pid == aid)) for pid in sorted((aid, bid))])
        with patch.object(app, "DB_PATH", str(self.db)):
            client = app.app.test_client()
            self.assertEqual(client.get("/api/photos").get_json()["total"], 2)
            active = client.get("/api/photos?dup=has+duplicates").get_json()["items"]
            self.assertEqual({item["path"] for item in active}, {str(b), str(kept)})
        shutil.copy2(kept, a)
        path, plan = self.preview(a.parent)
        self.assertEqual(len(plan["actions"]), 1)
        self.assertEqual(plan["actions"][0]["id"], aid)
        self.cli("--apply-rescan", path)
        self.assertEqual(self.sql("SELECT mark, comment, missing FROM photos WHERE id=?", (aid,)),
                         [("great", "keep this", 0)])

    def test_web_visibility_follows_applied_rescans(self):
        kept = self.file("keep/frame.jpg")
        deleted = self.archive / "remove/frame.jpg"
        deleted.parent.mkdir()
        shutil.copy2(kept, deleted)
        self.cli(self.archive)
        pid = self.annotate(deleted)
        self.sql("UPDATE photos SET lat=55, lon=37, taken='2020-01-02 12:00:00', "
                 "year=2020, ym='2020-01', date_src='exif'")
        with (patch.object(app, "DB_PATH", str(self.db)),
              patch.object(app, "CACHE_DIR", str(self.base / "thumbs")), app.app.test_client() as client):
            self.assertEqual(client.get("/api/photos?dup=has+duplicates").get_json()["total"], 2)
            thumb = f"/api/thumb/{pid}?s=120"
            with client.get(thumb) as response:
                self.assertEqual(response.status_code, 200)
            deleted.unlink()
            with client.get(thumb) as response:
                self.assertEqual(response.status_code, 404)
            for endpoint in ("/api/open", "/api/reveal"):
                self.assertEqual(client.post(f"{endpoint}/{pid}").status_code, 404)
            with client.get("/") as response:
                self.assertEqual(response.status_code, 200)
            self.assertEqual(client.get("/api/job").status_code, 200)
            self.assertEqual(client.get("/api/photos?sort=rating").get_json()["total"], 2)
            self.assertIn(str(deleted), client.get("/api/export/paths").get_data(as_text=True))
            mark = client.post(f"/api/mark/{pid}?value=5")
            self.assertEqual((mark.status_code, mark.get_json()["mark"]), (200, "5"))

            plan_path, plan = self.preview()
            self.assertEqual([(x["kind"], x["id"]) for x in plan["actions"]], [("missing", pid)])
            self.assertEqual(self.sql("SELECT missing FROM photos WHERE id=?", (pid,)), [(0,)])
            self.cli("--apply-rescan", plan_path)
            stats = client.get("/api/stats").get_json()
            self.assertEqual((stats["totalAll"], stats["total"], stats["bytes"], stats["dupGroups"]),
                             (1, 1, kept.stat().st_size, 0))
            self.assertNotIn("availability", stats["charts"])
            for endpoint in ("/api/photos", "/api/random", "/api/timeline/day?day=2020-01-02"):
                items = client.get(endpoint).get_json()["items"]
                self.assertEqual(len(items), 1, endpoint)
                self.assertNotEqual(items[0]["id"], pid, endpoint)
            day, = client.get("/api/timeline/photos?day=2020-01-02").get_json()["days"]
            self.assertEqual(day["archive_total"], 1)
            self.assertEqual(client.get("/api/geo").get_json()["withGeo"], 1)
            self.assertEqual(client.get("/api/folders").get_json()["total"], 1)
            tree = client.get("/api/directories").get_json()
            self.assertEqual(tree["total"]["n"], 1)
            self.assertNotIn(str(deleted.parent), {node["path"] for node in tree["items"]})
            self.assertEqual(client.get("/api/tags?q=review").get_json()["items"], [])
            for endpoint in ("/api/export", "/api/export/paths"):
                csv = client.get(endpoint).get_data(as_text=True)
                self.assertIn(str(kept), csv)
                self.assertNotIn(str(deleted), csv)
            self.assertEqual(client.post(f"/api/comment/{pid}", data={"text": "changed"}).status_code, 404)

            shutil.copy2(kept, deleted)
            self.assertEqual(client.get("/api/photos").get_json()["total"], 1)
            plan_path, plan = self.preview()
            self.assertEqual([(x["kind"], x["id"]) for x in plan["actions"]], [("restore", pid)])
            self.cli("--apply-rescan", plan_path)
            restored = next(item for item in client.get("/api/photos").get_json()["items"] if item["id"] == pid)
            self.assertEqual((restored["mark"], restored["comment"], restored["tags"]),
                             ("5", "keep this", "review"))

    def test_signed_rename_and_replacement_invalidate_the_right_results(self):
        a, b = self.file("a.jpg"), self.file("b.jpg", "green")
        self.cli(self.archive, "--hash", "--hash-full")
        aid, bid = self.annotate(a), self.annotate(b)
        self.sql("UPDATE photos SET color='red'")
        target = self.archive / "renamed.jpg"
        a.rename(target)
        b.write_bytes(b.read_bytes() + b"new bytes")
        path, plan = self.preview()
        self.assertEqual(plan["rule"], "content signature")
        self.assertEqual({(x["id"], x["kind"]) for x in plan["actions"]}, {(aid, "move"), (bid, "update")})
        self.cli("--apply-rescan", path)
        self.assertEqual(self.sql("SELECT path, color, mark FROM photos WHERE id=?", (aid,)),
                         [(str(target), "red", "great")])
        self.assertEqual(self.sql("SELECT color, mark, sig LIKE 'f1:%' FROM photos WHERE id=?", (bid,)),
                         [(None, "great", 1)])
        b.write_bytes(b.read_bytes() + b"another edit")
        self.cli(self.archive)
        self.assertEqual(self.sql("SELECT sig, mark FROM photos WHERE id=?", (bid,)), [(None, "great")])

    def test_apply_refuses_stale_preview_and_rolls_back_failed_batch(self):
        a = self.file("a.jpg")
        self.cli(self.archive)
        x = self.file("x.jpg")
        y = self.file("y.jpg")
        path, _ = self.preview()
        self.annotate(a)
        self.assertIn("catalogue changed", self.cli("--apply-rescan", path, ok=False))
        path, _ = self.preview()
        x.write_bytes(x.read_bytes() + b"changed")
        self.assertIn("File changed", self.cli("--apply-rescan", path, ok=False))
        path, _ = self.preview()
        self.sql("CREATE TRIGGER injected_failure BEFORE INSERT ON photos "
                 "WHEN NEW.filename='y.jpg' BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        self.assertIn("test failure", self.cli("--apply-rescan", path, ok=False))
        self.assertEqual(self.sql("SELECT path FROM photos"), [(str(a),)])
        self.assertTrue(y.exists())

    def test_database_can_live_in_a_scanned_folder(self):
        self.db = self.archive / "catalogue.db"
        self.file("first.jpg")
        self.cli(self.archive)
        new = self.file("second.jpg")
        path, plan = self.preview()
        self.assertEqual([item["path"] for item in plan["actions"]], [str(new)])
        self.cli("--apply-rescan", path)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM photos"), [(2,)])

    def test_first_rescan_can_create_its_lock_in_the_scanned_folder(self):
        self.db = self.archive / "catalogue.db"
        with closing(db_schema.open_database(self.db)):
            pass
        new = self.file("first.jpg")
        path, plan = self.preview()
        self.assertEqual([item["path"] for item in plan["actions"]], [str(new)])
        self.cli("--apply-rescan", path)
        self.assertEqual(self.sql("SELECT path FROM photos"), [(str(new),)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
