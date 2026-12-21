# PhotoArchiveMax — statistics for a personal photo archive
# Copyright (C) 2026 Sergey Inyutin
# SPDX-License-Identifier: AGPL-3.0-only
"""Timeline filters and paging over temporary catalogues, with no original photos."""

import csv
import hashlib
import io
import os
import sqlite3
import struct
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch

from PIL import Image, TiffImagePlugin

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import db_schema
import tags


def make_fixture(path):
    con = db_schema.open_database(path)
    records = []
    for i in range(1030):
        day = "2020-01-01" if i < 20 else "2020-01-03"
        mark = ("great", "5", "4", "3", "2", "1", "bad", None)[i % 8]
        rating = 5 if i % 11 == 0 else None
        selected = {"море"} if i % 2 == 0 else {"kids"}
        if i % 5 == 0:
            selected = {"море", "kids"}
        if i % 7 == 0:
            selected = set()
        records.append({"id": i + 1, "day": day, "mark": mark, "rating": rating, "tags": selected})
    records += [{"id": 2001, "day": "2020-01-02", "mark": "bad", "rating": 5, "tags": {"море"}},
                {"id": 2002, "day": "2020-01-04", "mark": None, "rating": None, "tags": {"kids"}},
                {"id": 2003, "day": "2020-01-05", "mark": "great", "rating": 1, "tags": {"other"}}]
    for record in records:
        number = record["id"]
        record.update(year=2020,
                      camera=None if number % 13 == 0 else f"Camera {number % 75:02d}",
                      lens=None if number % 11 == 0 else f"Lens {number % 83:02d}",
                      focal=(None, 14.9, 15, 20.99, 21, 24.99, 25, 28.99, 29, 35.9,
                             36, 50.9, 51, 71, 106, 201, 601, 700)[number % 18],
                      focal35=(None, 14.9, 15, 20.99, 21, 24.99, 25, 28.99, 29, 35.9,
                               36, 50.9, 51, 71, 106, 201, 601, 700)[(number + 5) % 18],
                      aperture=(None, 1.4, 1.5, 2, 2.1, 2.8, 3, 4, 4.3, 5.6, 6, 8,
                                8.5, 11, 12, 16, 17, 22, 24, 32)[number % 20])
        if number % 83 == 82 and record["lens"] is not None:
            record["lens"] = "Юпитер ' %_! 50 mm"
    with con:
        con.executemany("INSERT INTO photos(id,path,filename,ext,size,taken,year,month,ym,rating,mark,camera,lens,focal,focal35,fnumber) "
                        "VALUES (?,?,?,'jpg',100000,?,2020,1,'2020-01',?,?,?,?,?,?,?)",
                        [(r["id"], f"fixture/{r['id']}.jpg", f"fixture-{r['id']}.jpg",
                          r["day"] + " 12:00:00", r["rating"], r["mark"], r["camera"], r["lens"],
                          r["focal"], r["focal35"], r["aperture"]) for r in records])
        con.executemany("INSERT INTO photo_tags VALUES (?,?)",
                        [(r["id"], tag) for r in records for tag in sorted(r["tags"])])
    db_schema.maintain_statistics(con)
    con.close()
    return records


class TimelineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="PhotoArchiveMax-timeline-")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "timeline.db"
        self.records = make_fixture(self.path)
        self.patch = patch.object(app, "DB_PATH", str(self.path))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.client = app.app.test_client()

    def get(self, endpoint, **params):
        response = self.client.get(endpoint, query_string=params)
        self.assertEqual(response.status_code, 200, response.data[:200])
        return response.get_json()

    def test_tasks_grid_options_and_complete_path_export_share_filters(self):
        jpg1 = str(self.path.parent / "Фото, 2020" / "кадр.jpg")
        jpg2 = str(self.path.parent / "другой каталог" / "кадр.jpg")
        raw = str(self.path.parent / "Raw архив" / "кадр.nef")
        with closing(sqlite3.connect(self.path)) as con, con:
            con.executemany(
                "UPDATE photos SET path=?, folder=?, taken='2020-01-02 12:00:00', date_src='exif', "
                "pair_stem='frame', camera='Tasks camera', color='red', color_share=?, "
                "contrast=?, sharp_center=11.99, sharp_edge=? WHERE id=?",
                [(jpg1, str(Path(jpg1).parent), .8, .14, 55, 2001),
                 (jpg2, str(Path(jpg2).parent), .24, .27, 12, 2003)],
            )
            con.execute(
                "INSERT INTO photos (path, filename, ext, taken, date_src, pair_stem) "
                "VALUES (?, 'кадр.nef', 'nef', '2020-01-02 12:00:00', 'exif', 'frame')",
                (raw,),
            )
            con.execute(
                "INSERT INTO photos (path, filename, ext, taken, date_src, pair_stem, missing) "
                "VALUES ('missing.nef', 'missing.nef', 'nef', '2020-01-02 12:00:00', 'exif', 'frame', 1)"
            )

        filters = self.get("/api/tasks/filters")
        self.assertEqual([item["k"] for item in filters["ratings"]], app.RATING_ORDER + [app.NONE_KEY])
        self.assertEqual(filters["sharpness_range"], {"min": 0, "max": 100})
        soft = filters["sharpness"][0]["k"]
        sharp = filters["sharpness"][-1]["k"]
        contrast = {item["l"]: item["k"] for item in filters["contrast"]}
        query = dict(rating=["bad", "great"], tag=["МОРЕ", "other"], color=["red", "mixed"],
                     contrast=[contrast["moderate"], contrast["high"]], sharp_center=soft,
                     extra_type="camera", extra_value="Tasks camera")
        result = self.get("/api/tasks/photos", **query, limit=1)
        self.assertEqual((result["total"], result["next"]), (2, 1))
        self.assertEqual([item["id"] for item in result["items"]], [2001])
        self.assertNotIn("path", result["items"][0])
        tail = self.get("/api/tasks/photos", **query, limit=1, offset=result["next"])
        self.assertEqual([item["id"] for item in tail["items"]], [2003])
        self.assertIsNone(tail["next"])

        folder = str(Path(jpg1).parent)
        folders = self.get("/api/tasks/folders", **query)
        self.assertEqual(folders["total"], 2)
        self.assertEqual({item["folder"]: item["n"] for item in folders["items"]},
                         {folder: 1, str(Path(jpg2).parent): 1})
        folder_query = {**query, "folder": folder}
        details = self.get("/api/tasks/photos", **folder_query, details=1)["items"]
        self.assertEqual([item["path"] for item in details], [jpg1])
        self.assertEqual([item["path"] for item in details[0]["raw_files"]], [raw])
        self.assertEqual([item["path"] for item in self.get("/api/tasks/random", **folder_query)["items"]], [jpg1])

        options = self.get("/api/tasks/options", **query, field="camera", q="TASKS")
        self.assertEqual(options["items"], [{"k": "Tasks camera", "l": "Tasks camera", "n": 2}])
        edge_query = {**query, "sharp_edge": sharp}
        self.assertEqual([item["id"] for item in self.get("/api/tasks/photos", **edge_query)["items"]], [2001])
        numeric_query = {**query, "sharp_center_min": 11.5, "sharp_center_max": 11.99,
                         "sharp_edge_min": 55, "sharp_edge_max": 55}
        del numeric_query["sharp_center"]
        for endpoint in ("/api/tasks/photos", "/api/tasks/random"):
            self.assertEqual([item["id"] for item in self.get(endpoint, **numeric_query)["items"]], [2001])
        self.assertEqual(self.get("/api/tasks/folders", **numeric_query)["total"], 1)
        self.assertEqual(self.get("/api/tasks/options", **numeric_query, field="camera")["items"],
                         [{"k": "Tasks camera", "l": "Tasks camera", "n": 1}])
        self.assertEqual(self.get("/api/tasks/photos", rating=app.NONE_KEY, tag="kids",
                                  extra_type="year", extra_value="2020")["total"],
                         sum(r["mark"] is None and r["rating"] is None and "kids" in r["tags"]
                             for r in self.records))

        for scope, include_raw, expected in [
            (query, "0", [jpg1, jpg2]),
            (query, "1", [jpg1, jpg2, raw]),
            (edge_query, "1", [jpg1, raw]),
            (numeric_query, "1", [jpg1, raw]),
            (folder_query, "1", [jpg1, raw]),
            ({**query, "color": "green"}, "1", []),
        ]:
            response = self.client.get("/api/tasks/export/paths",
                                       query_string={**scope, "limit": 1, "include_raw": include_raw})
            self.assertEqual(response.status_code, 200)
            self.assertIn("photo-paths.csv", response.headers["Content-Disposition"])
            rows = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"), newline="")))
            self.assertEqual(rows, [["Path"]] + [[path] for path in sorted(expected)])

        for endpoint in ("/api/tasks/photos", "/api/tasks/export/paths"):
            self.assertEqual(self.client.get(endpoint, query_string={"sharp_edge": "invalid"}).status_code, 400)
            for bounds in ({"sharp_center_min": 101}, {"sharp_edge_max": "NaN"},
                           {"sharp_edge_min": 55, "sharp_edge_max": 54},
                           {"sharp_center_min": [0, 1]}):
                self.assertEqual(self.client.get(endpoint, query_string=bounds).status_code, 400)

    def test_tasks_untagged_colour_focus_and_time_apply_to_every_action(self):
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("UPDATE photos SET folder='chosen', color='red', color_share=.8, "
                        "color_center='blue', color_center_share=.7, month=3, hour=0, iso=400, "
                        "sharp_center=60, sharp_edge=15 WHERE id<=8")
            con.execute("UPDATE photos SET color_center_share=.2 WHERE id=2")
            con.execute("UPDATE photos SET color='blue' WHERE id=3")
            con.execute("UPDATE photos SET sharp_center=5, sharp_edge=5 WHERE id=4")
            con.execute("UPDATE photos SET sharp_center=10, sharp_edge=50 WHERE id=5")
            con.execute("UPDATE photos SET sharp_edge=30 WHERE id=6")
            con.execute("UPDATE photos SET sharp_edge=NULL WHERE id=7")
            con.execute("UPDATE photos SET hour=23 WHERE id=8")
        query = dict(folder="chosen", color="red", color_center="blue", focus="centre sharper",
                     tag=app.NONE_KEY, time_type="hour", time_value="0", extra_type="iso", extra_value="250-500")
        def ids(**changes):
            return {item["id"] for item in self.get("/api/tasks/photos", **{**query, **changes})["items"]}
        self.assertEqual(ids(), {1})
        self.assertEqual(ids(tag=[app.NONE_KEY, "kids"], color_center=["mixed", "blue"]), {1, 2})
        self.assertEqual(ids(tag="kids", focus="soft throughout"), {4})
        self.assertEqual(ids(tag="море", focus=["edges sharper", "evenly sharp"]), {5, 6})
        self.assertEqual(ids(time_value="23"), {8})
        self.assertEqual(self.get("/api/tasks/folders", **query)["items"][0]["n"], 1)
        self.assertEqual([x["id"] for x in self.get("/api/tasks/random", **query)["items"]], [1])
        csv_paths = self.client.get("/api/tasks/export/paths", query_string=query).data.decode("utf-8-sig")
        self.assertEqual(csv_paths.splitlines(), ["Path", "fixture/1.jpg"])
        change = self.run_tag_task(**query, operation="add", target_tag="Selected")
        self.assertEqual(change["changed"], 1)
        self.assertFalse(ids())
        self.assertEqual(ids(tag="selected"), {1})
        self.assertEqual(self.client.post("/api/tasks/tags/undo", data={"token": change["token"]}).status_code, 200)
        self.assertEqual(ids(), {1})

    def test_tasks_time_and_extra_options_exclude_only_their_own_group(self):
        with closing(sqlite3.connect(self.path)) as con, con:
            con.executemany("UPDATE photos SET folder='timed', year=?, month=?, hour=?, iso=?, exposure=?, "
                            "focal=?, focal35=? WHERE id=?", [
                (2022, 1, 0, 125, .008, 15, 35, 1),
                (2022, 1, 23, 250, .004, 35, 15, 2),
                (2023, 12, 23, 125, .0167, 15, None, 3),
                (None, None, None, None, None, None, None, 4),
            ])
        query = dict(folder="timed", time_type="month", time_value="1", extra_type="iso", extra_value="125-250")
        def choices(field, **changes):
            return self.get("/api/tasks/options", field=field, **{**query, **changes})["items"]
        self.assertEqual([row["l"] for row in choices("month")], ["January", "December"])
        self.assertEqual(choices("month", q="dec"), [{"k": "12", "l": "December", "n": 1}])
        self.assertEqual([row["k"] for row in choices("year")], ["2023", "2022"])
        self.assertEqual([row["l"] for row in choices("hour")], ["00:00", "23:00"])
        self.assertEqual([row["k"] for row in choices("iso")], ["125-250", "250-500"])
        self.assertEqual([row["k"] for row in choices("exposure")], ["0.004-0.008", "0.008-0.0167"])
        cases = [
            ("month", "1", "iso", "125-250", {1}),
            ("month", "1", "exposure", "0.008-0.0167", {1}),
            ("year", "2022", "focal", "15-21", {1}),
            ("year", "2022", "focal35", "15-21", {2}),
            ("hour", "23", "focal35", app.NONE_KEY, {3}),
            ("year", app.NONE_KEY, "iso", app.NONE_KEY, {4}),
        ]
        for time_type, time_value, field, value, expected in cases:
            scope = dict(folder="timed", time_type=time_type, time_value=time_value, extra_type=field,
                         extra_value=value)
            self.assertEqual({row["id"] for row in self.get("/api/tasks/photos", **scope)["items"]}, expected)
            self.assertEqual(next(row["n"] for row in choices(field, **scope) if row["k"] == value), len(expected))
        self.assertEqual(self.client.get("/api/timeline/options?field=iso").status_code, 400)
        timeline = self.get("/api/timeline/day", day="2020-01-01", rating_mode="all",
                            extra_type="focal", extra_value="15-21")
        self.assertEqual({row["id"] for row in timeline["items"] if row["id"] <= 4}, {2})

    def test_tasks_reject_invalid_new_filters_before_any_edits(self):
        for query in [dict(time_type="hour", time_value="24"), dict(time_type="month", time_value="0"),
                      dict(time_type="year", time_value="10000"), dict(time_value="0"), dict(time_type="iso"),
                      dict(extra_type="iso", extra_value="125-251"), dict(extra_type="exposure", extra_value="bad"),
                      dict(extra_type="focal35", extra_value="35"), dict(color_center="purple"), dict(focus="bad")]:
            with self.subTest(query=query):
                self.assertEqual(self.client.get("/api/tasks/photos", query_string=query).status_code, 400)
                self.assertEqual(self.client.get("/api/tasks/tags", query_string={
                    **query, "operation": "add", "target_tag": "new"}).status_code, 400)

    def run_tag_task(self, **query):
        preview = self.get("/api/tasks/tags", **query)
        result = self.client.post("/api/tasks/tags", query_string=query, data={"revision": preview["revision"]})
        self.assertEqual(result.status_code, 200, result.data[:200])
        self.assertEqual(result.json["changed"], preview["changed"])
        return result.json

    def test_tasks_add_existing_tag_and_undo_only_new_assignments(self):
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("UPDATE photos SET folder='chosen', sharp_center=60 WHERE id<=6")
            con.execute("UPDATE photos SET missing=1 WHERE id=4")
            con.execute("UPDATE photos SET raw_hidden=1 WHERE id=5")
            con.execute("DELETE FROM photo_tags WHERE photo_id IN (5,6) AND tag='море'")
            con.executemany("INSERT INTO photo_tags VALUES (2,?)", [(t,) for t in "abcd"])
            con.executemany("INSERT INTO photo_tags VALUES (6,?)", [(t,) for t in "abc"])
        query = dict(operation="add", target_tag="МОРЕ", folder="chosen", sharp_center_min=60,
                     extra_type="year", extra_value="2020")
        preview = self.get("/api/tasks/tags", **query)
        self.assertEqual((preview["matched"], preview["changed"], preview["full"]), (4, 2, 1))
        def assigned():
            with closing(sqlite3.connect(self.path)) as con:
                return [r[0] for r in con.execute("SELECT photo_id FROM photo_tags "
                                                  "WHERE tag='море' AND photo_id<=7 ORDER BY photo_id")]
        before = assigned()
        result = self.run_tag_task(**query)
        self.assertEqual(assigned(), sorted(before + [1, 6]))
        self.assertEqual(preview["max_tags"], 5)
        self.assertEqual(self.get("/api/tasks/photos", tag="море", folder="chosen")["total"], 3)
        self.assertEqual(self.run_tag_task(**query)["changed"], 0)
        token = {"token": result["token"]}
        self.assertEqual(self.get("/api/tasks/filters")["undo"]["token"], token["token"])
        other = app.app.test_client()
        self.assertIsNone(other.get("/api/tasks/filters").json["undo"])
        self.assertEqual(other.post("/api/tasks/tags/undo", data=token).status_code, 409)
        self.client.post("/api/tags/1?tag=море&tag=keep")
        self.assertEqual(self.client.post("/api/tasks/tags/undo", data=token).json["changed"], 2)
        self.assertEqual(assigned(), before)
        self.assertEqual(self.get("/api/tasks/photos", tag="keep")["total"], 1)
        self.assertIsNone(self.get("/api/tasks/filters")["undo"])
        self.assertEqual(self.client.post("/api/tasks/tags/undo", data=token).status_code, 409)

    def test_five_tags_in_timeline_tasks_undo_and_csv(self):
        names = ["a1", "b2", "c3", "d4", "e5"]
        endpoint = "/api/timeline/day/tags"
        query = dict(day="2020-01-02", rating_mode="all")
        self.client.post("/api/tags/2001")
        preview = self.get(endpoint, **query, add_tag=names)
        self.assertEqual((preview["max_tags"], preview["conflicts"]), (5, 0))
        saved = self.client.post(endpoint, query_string=query,
                                 data={"add_tag": names, "revision": preview["revision"]})
        self.assertEqual(saved.json["additions"], 5)
        self.assertEqual(self.client.post("/api/tags/2001", query_string={"tag": names + ["f6"]}).status_code, 400)
        result = self.run_tag_task(operation="remove", target_tag="e5", tag="a1")
        self.assertEqual(self.get("/api/photos", tag="a1")["items"][0]["tags"], ",".join(names[:-1]))
        self.assertEqual(self.client.post("/api/tasks/tags/undo", data={"token": result["token"]}).json["changed"], 1)
        exported = self.client.get("/api/export?tag=e5").data.decode("utf-8-sig")
        self.assertEqual(next(csv.DictReader(io.StringIO(exported), delimiter=";"))["Tags"], ",".join(names))
        with patch.object(tags, "MAX_TAGS", 7):
            self.assertIn("const TAG_MAX = 7;", self.client.get("/").get_data(as_text=True))
            self.assertEqual(self.get("/api/tags")["max"], 7)

    def test_tag_separators_in_search_filters_and_bulk_edits(self):
        names = ["Море_Север-1", "Море-Север-1", "_Север-1"]
        response = self.client.post("/api/tags/1", query_string={"tag": names})
        self.assertEqual(response.json["tags"], [s.lower() for s in names])
        self.assertEqual([item["tag"] for item in self.get("/api/tags", q="_СЕВЕР")["items"]],
                         ["_север-1", "море_север-1"])
        self.assertEqual(self.get("/api/tasks/photos", tag=names[0])["total"], 1)
        query = dict(day="2020-01-01", rating_mode="all", tag=names[0], operation="remove")
        endpoint = "/api/timeline/day/tags"
        preview = self.get(endpoint, **query, remove_tag=names[0])
        self.assertEqual(preview["matched"], 1)
        saved = self.client.post(endpoint, query_string=query,
                                 data={"remove_tag": names[0], "revision": preview["revision"]})
        self.assertEqual(saved.json["removals"], 1)
        self.assertEqual(self.get("/api/photos", tag=names[0])["total"], 0)
        self.assertEqual(self.get("/api/photos", tag=names[1])["total"], 1)
        result = self.run_tag_task(operation="add", target_tag=names[0], tag=names[1])
        self.assertEqual(result["changed"], 1)
        self.assertEqual(self.get("/api/photos", tag=names[0])["total"], 1)
        self.assertEqual(self.client.post("/api/tags/1?tag=__NONE__").status_code, 400)
        self.assertEqual(self.get("/api/photos", tag=app.NONE_KEY)["total"],
                         sum(not r["tags"] for r in self.records if r["id"] != 1))

    def test_tasks_create_first_tag_only_on_run_and_undo(self):
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("DELETE FROM photo_tags")
        query = dict(operation="add", target_tag="  МАИ\u03062026  ", extra_type="camera", extra_value="Camera 00")
        for invalid in ("", "two words", "a" * (tags.MAX_LEN + 1), "bad!"):
            bad = {**query, "target_tag": invalid}
            for method in (self.client.get, self.client.post):
                self.assertEqual(method("/api/tasks/tags", query_string=bad).status_code, 400)
        preview = self.get("/api/tasks/tags", **query)
        self.assertEqual(preview["tag"], "май2026")
        self.assertEqual(self.get("/api/tags")["items"], [])
        result = self.run_tag_task(**query)
        count = self.get("/api/tasks/photos", extra_type="camera", extra_value="Camera 00")["total"]
        self.assertGreater(count, 0)
        self.assertEqual(self.get("/api/tags")["items"], [{"tag": "май2026", "n": count}])
        self.assertEqual(self.run_tag_task(**{**query, "target_tag": "май2026"})["changed"], 0)
        undo = self.client.post("/api/tasks/tags/undo", data={"token": result["token"]})
        self.assertEqual(undo.json["changed"], count)
        self.assertEqual(self.get("/api/tags")["items"], [])

    def test_tasks_remove_filter_tag_across_pages_and_restore_last_occurrence(self):
        query = dict(operation="remove", target_tag="kids", tag="kids")
        count = self.get("/api/tasks/photos", tag="kids", limit=1)["total"]
        self.assertGreater(count, 500)
        result = self.run_tag_task(**query)
        self.assertEqual(result["changed"], count)
        self.assertEqual(self.get("/api/tasks/photos", tag="kids")["total"], 0)
        restored = self.client.post("/api/tasks/tags/undo", data={"token": result["token"]})
        self.assertEqual(restored.json["changed"], count)
        self.assertEqual(self.get("/api/tasks/photos", tag="kids")["total"], count)

    def test_tasks_invalid_or_stale_edits_and_conflicting_undo_are_atomic(self):
        query = dict(operation="remove", target_tag="kids", tag="kids")
        for invalid in [dict(operation="reset"), dict(target_tag="unknown"), dict(target_tag="!"),
                        dict(rating="invalid"), dict(target_tag=["kids", "other"])]:
            self.assertEqual(self.client.get("/api/tasks/tags", query_string={**query, **invalid}).status_code, 400)
        preview = self.get("/api/tasks/tags", **query)
        self.client.post("/api/tags/1?tag=other")
        stale = self.client.post("/api/tasks/tags", query_string=query, data={"revision": preview["revision"]})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.get("/api/tasks/tags", **query)["changed"], preview["changed"])
        old = self.run_tag_task(operation="add", target_tag="other", tag="kids")
        result = self.run_tag_task(**query)
        self.assertEqual(self.client.post("/api/tasks/tags/undo", data={"token": old["token"]}).status_code, 409)
        self.client.post("/api/tags/2?tag=a&tag=b&tag=c&tag=d&tag=e")
        undo = self.client.post("/api/tasks/tags/undo", data={"token": result["token"]})
        self.assertEqual(undo.status_code, 409)
        self.assertEqual(self.get("/api/tasks/photos", tag="kids")["total"], 0)

    def test_tasks_numeric_sharpness_bounds_include_zero_and_one_hundred(self):
        with closing(sqlite3.connect(self.path)) as con, con:
            con.executemany("UPDATE photos SET camera='Sharpness limits', sharp_center=? WHERE id=?",
                            [(0, 1), (100, 2), (100.01, 3), (None, 4)])
        query = {"extra_type": "camera", "extra_value": "Sharpness limits"}
        self.assertEqual(self.get("/api/tasks/photos", **query)["total"], 4)
        result = self.get("/api/tasks/photos", **query, sharp_center_min=0, sharp_center_max=100)
        self.assertEqual({item["id"] for item in result["items"]}, {1, 2})

    def test_tasks_pages_match_selection_sort_in_both_directions(self):
        with closing(sqlite3.connect(self.path)) as con, con:
            con.executemany("INSERT INTO photo_tags VALUES (?,'tasksort')", [(pid,) for pid in range(1, 7)])
            con.execute(
                "UPDATE photos SET filename=printf('photo-%d.jpg', 7-id), size=1000*(id%3), "
                "folder=printf('folder-%d', id%2), sharp_center=id*2, sharp_edge=60-id "
                "WHERE id BETWEEN 1 AND 6"
            )
        for field in app.SORTS:
            for direction in ("asc", "desc"):
                with self.subTest(field=field, direction=direction):
                    query = dict(sort=field, dir=direction, tag="tasksort")
                    selection = self.get("/api/photos", **query)["items"]
                    expected = [item["id"] for item in selection]
                    seen = []
                    for offset, next_offset in [(0, 2), (2, 4), (4, None)]:
                        page = self.get("/api/tasks/photos", **query, limit=2, offset=offset)
                        self.assertEqual(page["total"], len(expected))
                        seen.extend(item["id"] for item in page["items"])
                        self.assertEqual(page["next"], next_offset)
                    self.assertEqual(seen, expected)
        for direction, expected in [("asc", list(range(6, 0, -1))), ("desc", list(range(1, 7)))]:
            page = self.get("/api/tasks/photos", sort="name", dir=direction, tag="tasksort")
            self.assertEqual([item["id"] for item in page["items"]], expected)

    def test_api_errors_use_json_and_preserve_http_status_and_headers(self):
        good_image = self.path.with_name("good.jpg")
        bad_image = self.path.with_name("bad.jpg")
        Image.new("RGB", (32, 32)).save(good_image)
        bad_image.write_bytes(b"Unsupported image")
        with closing(sqlite3.connect(self.path)) as con, con:
            con.executemany("UPDATE photos SET path=? WHERE id=?",
                            [(str(good_image), 1), (str(bad_image), 2)])
        with patch.object(app, "CACHE_DIR", str(self.path.with_name("thumbs"))):
            with self.client.get("/api/thumb/1") as supported:
                self.assertEqual(supported.mimetype, "image/jpeg")
            with patch.object(app, "raw_preview", return_value=None):
                unsupported = self.client.get("/api/thumb/2")
                self.assertTrue(unsupported.cache_control.no_store)

        with patch.object(app, "db", side_effect=RuntimeError("private database detail")):
            with self.assertLogs(app.app.logger, "ERROR") as log:
                failure = self.client.get("/api/stats")
        self.assertIn("private database detail", "\n".join(log.output))
        self.assertNotIn("private database detail", failure.get_data(as_text=True))
        method_error = self.client.post("/api/stats")
        self.assertIn("GET", method_error.headers["Allow"].split(", "))
        bad_day = self.client.get("/api/timeline/day?day=invalid")
        cases = [(400, bad_day), (404, self.client.get("/api/missing-route")),
                 (405, method_error), (415, unsupported), (500, failure)]
        for status, response in cases:
            with self.subTest(status=status):
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.content_type, "application/json")
                data = response.get_json()
                self.assertIs(data["ok"], False)
                self.assertTrue(data["error"])
        self.assertIn("YYYY-MM-DD", bad_day.get_json()["error"])
        self.assertEqual(self.client.get("/missing-static-file").mimetype, "text/html")

    def thumbnail_source(self):
        path = self.path.with_name("source.jpg")
        Image.new("RGB", (180, 90), "red").save(path)
        self.record_thumbnail_source(path)
        return path

    def record_thumbnail_source(self, path):
        source = path.stat()
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("UPDATE photos SET path=?, mtime=?, size=? WHERE id=1",
                        (str(path), source.st_mtime, source.st_size))

    def mpo_source(self, preview_size=(900, 600), preview_type=0x010002, *, truncated=False):
        first, second = io.BytesIO(), io.BytesIO()
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (1600, 1066), "red").save(first, "JPEG", exif=exif)
        Image.new("RGB", preview_size, "green").save(second, "JPEG")
        primary, preview = first.getvalue(), second.getvalue()
        if truncated:
            preview = preview[:-40]
        index = TiffImagePlugin.ImageFileDirectory_v2()
        index[0xB000] = b"0100"
        index[0xB001] = 2
        index[0xB002] = bytes(32)
        # Insert an MPF APP2 segment after SOI. MP entry offsets are relative
        # to the TIFF header at byte 10 of the resulting file.
        second_start = len(primary) + 16 + len(index.tobytes(8))
        index[0xB002] = struct.pack("<IIIHHIIIHH", 0x030000, second_start, 0, 0, 0,
                                    preview_type, len(preview), second_start - 10, 0, 0)
        payload = b"MPF\0II\x2a\0\x08\0\0\0" + index.tobytes(8)
        path = self.path.with_name("multi-picture.jpg")
        path.write_bytes(primary[:2] + b"\xff\xe2" + struct.pack(">H", len(payload) + 2)
                         + payload + primary[2:] + preview)
        return path

    def test_small_thumbnail_uses_the_embedded_jpeg_with_primary_orientation(self):
        cache_dir = self.path.with_name("thumbs")
        path = self.mpo_source(preview_size=(816, 540))
        self.record_thumbnail_source(path)
        with patch.object(app, "CACHE_DIR", str(cache_dir)), \
                patch.object(app, "raw_preview", side_effect=AssertionError("Consulted RAW")):
            with self.client.get("/api/thumb/1?s=200") as result:
                self.assertEqual(result.status_code, 200)
                with Image.open(io.BytesIO(result.data)) as image:
                    self.assertEqual(image.size, (133, 200))
                    red, green, blue = image.getpixel((50, 50))
                    self.assertGreater(green, max(red, blue))
        # Some previews have already been rotated and omit EXIF orientation.
        path = self.mpo_source(preview_size=(600, 900))
        with Image.open(io.BytesIO(app.render_thumbnail(path, 200))) as image:
            self.assertEqual(image.size, (133, 200))
            self.assertGreater(image.getpixel((50, 50))[1], 100)

    def test_thumbnail_uses_primary_for_large_size_or_unsuitable_embedded_image(self):
        for desc, options, size in (
                ("detail", {}, 1400),
                ("too small", {"preview_size": (180, 120)}, 200),
                ("cropped", {"preview_size": (850, 600)}, 200),
                ("alternate view", {"preview_type": 0x020002}, 200),
                ("truncated", {"truncated": True}, 200)):
            with self.subTest(desc=desc):
                path = self.mpo_source(**options)
                with Image.open(io.BytesIO(app.render_thumbnail(path, size))) as image:
                    self.assertEqual(max(image.size), size)
                    self.assertLess(image.width, image.height)
                    red, green, blue = image.getpixel((50, 50))
                    self.assertGreater(red, max(green, blue))

    def test_exif_thumbnail_is_used_only_when_large_enough_and_intact(self):
        embedded = io.BytesIO()
        Image.new("RGB", (320, 240), "green").save(embedded, "JPEG")
        preview = embedded.getvalue()
        path = self.path.with_name("inline-exif.jpg")
        primary_ifd = struct.pack("<HHHIII", 1, 274, 3, 1, 6, 26)
        header = b"Exif\0\0II\x2a\0\x08\0\0\0"
        for size, offset, green in ((200, 56, True), (800, 56, False), (200, 65535, False)):
            with self.subTest(size=size, offset=offset):
                thumbnail_ifd = struct.pack("<HHHIIHHIII", 2, 513, 4, 1, offset,
                                            514, 4, 1, len(preview), 0)
                Image.new("RGB", (1600, 1200), "red").save(
                    path, "JPEG", exif=header + primary_ifd + thumbnail_ifd + preview)
                with Image.open(io.BytesIO(app.render_thumbnail(path, size))) as result:
                    self.assertEqual(result.size, (size * 3 // 4, size))
                    red, actual_green, _ = result.getpixel((50, 50))
                    self.assertEqual(actual_green > red, green)

    def test_one_volume_serializes_cache_misses_and_serves_hits_during_generation(self):
        first = self.thumbnail_source()
        second = first.with_name("second.jpg")
        Image.new("RGB", (180, 90), "blue").save(second)
        stat = second.stat()
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("UPDATE photos SET path=?, mtime=?, size=? WHERE id=2",
                        (str(second), stat.st_mtime, stat.st_size))
        started, release, attempted, other_decoded = (Event() for _ in range(4))
        actual_render = app.render_thumbnail

        def render(path, size):
            if Path(path) == first:
                started.set()
                self.assertTrue(release.wait(5))
            else:
                other_decoded.set()
            return actual_render(path, size)

        def read(pid, size, arrival=None):
            if arrival is not None:
                arrival.set()
            with app.app.test_client().get(f"/api/thumb/{pid}?s={size}") as response:
                return response.status_code

        with patch.object(app, "CACHE_DIR", str(self.path.with_name("thumbs"))):
            self.assertEqual(read(2, 64), 200)
            with patch.object(app, "render_thumbnail", side_effect=render), \
                    ThreadPoolExecutor(max_workers=3) as pool:
                first_result = pool.submit(read, 1, 100)
                try:
                    self.assertTrue(started.wait(5))
                    second_result = pool.submit(read, 2, 100, attempted)
                    self.assertTrue(attempted.wait(5))
                    self.assertEqual(pool.submit(read, 2, 64).result(timeout=2), 200)
                    self.assertFalse(other_decoded.is_set())
                finally:
                    release.set()
                self.assertEqual(first_result.result(), 200)
                self.assertEqual(second_result.result(), 200)
                self.assertTrue(other_decoded.is_set())

    def test_thumbnail_version_and_http_cache_policy(self):
        self.thumbnail_source()
        query = {"day": "2020-01-01", "rating_mode": "all", "unrated": 1, "seed": "thumb-cache"}
        responses = (self.get("/api/photos", **query)["items"],
                     self.get("/api/random", n=30, **query)["items"],
                     self.get("/api/timeline/photos", photo_limit=30, **query)["days"][0]["items"],
                     self.get("/api/timeline/photos", details=1, photo_limit=30, **query)["days"][0]["items"],
                     self.get("/api/timeline/day", **query)["items"],
                     self.get("/api/timeline/day", photo=1, **query)["items"])
        records = [next(row for row in items if row["id"] == 1) for items in responses]
        version = records[0]["thumb_version"]
        self.assertRegex(version, r"^[a-f0-9]{32}$")
        self.assertTrue(all(record["thumb_version"] == version for record in records))
        self.assertTrue(all("mtime" not in record and not any(key.startswith("_thumb_") for key in record)
                            for record in records))
        for light in (records[2], records[4]):
            self.assertNotIn("path", light)
            self.assertNotIn("size", light)

        url = f"/api/thumb/1?s=100&v={version}"
        cache_dir = self.path.with_name("thumbs")
        with patch.object(app, "CACHE_DIR", str(cache_dir)):
            with self.client.get(url) as fresh:
                self.assertEqual(fresh.status_code, 200)
                self.assertEqual(fresh.mimetype, "image/jpeg")
                self.assertTrue(fresh.cache_control.private)
                self.assertEqual(fresh.cache_control.max_age, 31536000)
                self.assertIn("immutable", fresh.cache_control)
                self.assertNotIn("Last-Modified", fresh.headers)
                etag, jpeg = fresh.headers["ETag"], fresh.data
            with patch.object(app, "render_thumbnail", side_effect=AssertionError("Re-rendered disk cache")):
                with self.client.get(url) as cached:
                    self.assertEqual((cached.headers["ETag"], cached.data), (etag, jpeg))
                with self.client.get(url, headers={"If-None-Match": f"W/{etag}"}) as unchanged:
                    self.assertEqual((unchanged.status_code, unchanged.data, unchanged.headers["ETag"]), (304, b"", etag))
                    self.assertIn("immutable", unchanged.cache_control)
                with self.client.get(url, headers={"Range": "bytes=0-1"}) as partial:
                    self.assertEqual((partial.status_code, partial.data), (206, b"\xff\xd8"))
                for legacy in ("/api/thumb/1?s=100", "/api/thumb/1?s=100&v=stale"):
                    with self.client.get(legacy, headers={"If-None-Match": etag}) as response:
                        self.assertEqual(response.status_code, 304)
                        self.assertTrue(response.cache_control.private and response.cache_control.no_cache)
                        self.assertNotIn("immutable", response.cache_control)
            next(cache_dir.rglob("*.jpg")).unlink()
            with self.client.get(url) as regenerated:
                self.assertEqual((regenerated.headers["ETag"], regenerated.data), (etag, jpeg))

    def test_thumbnail_replacement_revalidates_until_catalogue_refresh(self):
        path = self.thumbnail_source()

        def current_version():
            return self.get("/api/timeline/day", day="2020-01-01", photo=1)["items"][0]["thumb_version"]

        old_version = current_version()
        url = f"/api/thumb/1?s=120&v={old_version}"
        with patch.object(app, "CACHE_DIR", str(self.path.with_name("thumbs"))):
            with self.client.get(url) as before:
                old_etag, old_data = before.headers["ETag"], before.data
            previous = path.stat()
            Image.new("RGB", (105, 905), "blue").save(path)
            os.utime(path, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            self.assertNotEqual(path.stat().st_size, previous.st_size)
            with self.client.get(url, headers={"If-None-Match": old_etag}) as changed:
                self.assertEqual(changed.status_code, 200)
                self.assertTrue(changed.cache_control.no_cache)
                self.assertNotIn("immutable", changed.cache_control)
                self.assertNotEqual(changed.data, old_data)
                new_etag = changed.headers["ETag"]
            self.assertEqual(current_version(), old_version)
            self.record_thumbnail_source(path)
            new_version = current_version()
            self.assertNotEqual(new_version, old_version)
            with closing(sqlite3.connect(self.path)) as con, con:
                con.execute("UPDATE photos SET mark='5', comment='Edited' WHERE id=1")
                con.execute("INSERT OR IGNORE INTO photo_tags VALUES (1, 'cache')")
            self.assertEqual(current_version(), new_version)
            new_url = f"/api/thumb/1?s=120&v={new_version}"
            with self.client.get(new_url) as changed:
                self.assertIn("immutable", changed.cache_control)
                self.assertEqual(changed.headers["ETag"], new_etag)
            path.unlink()
            with self.client.get(new_url, headers={"If-None-Match": new_etag}) as missing:
                self.assertEqual(missing.status_code, 404)
                self.assertTrue(missing.cache_control.no_store)

    def test_legacy_thumbnail_promotes_a_complete_current_preview(self):
        path = self.thumbnail_source()
        source = path.stat()
        version = app.thumb_version(str(path), source.st_mtime, source.st_size)
        cache_dir = self.path.with_name("thumbs")
        key = hashlib.md5(f"{path}|{source.st_mtime}|120".encode()).hexdigest()
        legacy = cache_dir / key[:2] / (key + ".jpg")
        legacy.parent.mkdir(parents=True)
        Image.new("RGB", (120, 60), "red").save(legacy)
        data = legacy.read_bytes()
        recent = app.thumb_source_change_ns(str(path), source) + 2_000_000_000
        os.utime(legacy, ns=(recent, recent))

        with patch.object(app, "CACHE_DIR", str(cache_dir)), \
                patch.object(app, "render_thumbnail", side_effect=AssertionError("Decoded the original")):
            with self.client.get(f"/api/thumb/1?s=120&v={version}") as migrated:
                self.assertEqual((migrated.status_code, migrated.data), (200, data))
                self.assertIn("immutable", migrated.cache_control)
                etag = migrated.headers["ETag"]
            legacy.unlink()
            with self.client.get(f"/api/thumb/1?s=120&v={version}",
                                 headers={"If-None-Match": etag}) as cached:
                self.assertEqual(cached.status_code, 304)

    def test_legacy_thumbnail_regenerates_if_incomplete_or_source_changed(self):
        path = self.thumbnail_source()
        original = path.stat()
        old_mtime = original.st_mtime_ns - 60_000_000_000
        os.utime(path, ns=(original.st_atime_ns, old_mtime))
        Image.new("RGB", (105, 905), "blue").save(path)
        os.utime(path, ns=(original.st_atime_ns, old_mtime))
        self.record_thumbnail_source(path)
        source = path.stat()
        changed = app.thumb_source_change_ns(str(path), source)
        cache_dir = self.path.with_name("thumbs")
        with patch.object(app, "CACHE_DIR", str(cache_dir)):
            for size, stale in ((120, True), (100, False)):
                with self.subTest(stale=stale):
                    key = hashlib.md5(f"{path}|{source.st_mtime}|{size}".encode()).hexdigest()
                    legacy = cache_dir / key[:2] / (key + ".jpg")
                    legacy.parent.mkdir(parents=True, exist_ok=True)
                    Image.new("RGB", (size, size // 2), "red").save(legacy)
                    if not stale:
                        legacy.write_bytes(legacy.read_bytes()[:-30])
                    stamp = changed + (-1 if stale else 1) * 2_000_000_000
                    os.utime(legacy, ns=(stamp, stamp))
                    with self.client.get(f"/api/thumb/1?s={size}") as regenerated:
                        self.assertEqual(regenerated.status_code, 200)
                        with Image.open(io.BytesIO(regenerated.data)) as image:
                            self.assertEqual(max(image.size), size)
                            self.assertLess(image.width, image.height)

    def test_thumbnail_generation_during_source_change_retries(self):
        path = self.thumbnail_source()
        render = app.render_thumbnail
        cache_dir = self.path.with_name("thumbs")
        replaced = False

        def replace_after_render(path_name, size):
            nonlocal replaced
            data = render(path_name, size)
            if not replaced:
                Image.new("RGB", (100, 500), "blue").save(path)
                replaced = True
            return data

        with patch.object(app, "CACHE_DIR", str(cache_dir)), patch.object(app, "render_thumbnail", side_effect=replace_after_render) as generator:
            with self.client.get("/api/thumb/1?s=120") as response:
                self.assertEqual(response.status_code, 200)
                with Image.open(io.BytesIO(response.data)) as image:
                    self.assertEqual(image.size, (24, 120))
        self.assertEqual(generator.call_count, 2)
        self.assertEqual(len(list(cache_dir.rglob("*.jpg"))), 1)

    def test_concurrent_thumbnail_writes_publish_one_complete_file(self):
        self.thumbnail_source()
        cache_dir = self.path.with_name("thumbs")
        workers = 6
        barrier = Barrier(workers, timeout=10)
        render = app.render_thumbnail

        def get_thumbnail(_):
            barrier.wait()
            with app.app.test_client().get("/api/thumb/1?s=100") as response:
                self.assertEqual(response.status_code, 200)
                with Image.open(io.BytesIO(response.data)) as image:
                    self.assertEqual(image.size, (100, 50))
                    image.load()
                return response.headers["ETag"], response.data

        with patch.object(app, "CACHE_DIR", str(cache_dir)), patch.object(app, "render_thumbnail", wraps=render) as generate:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                self.assertEqual(len(set(pool.map(get_thumbnail, range(workers)))), 1)
        self.assertEqual(generate.call_count, 1)
        self.assertEqual(len(list(cache_dir.rglob("*.jpg"))), 1)
        self.assertEqual(list(cache_dir.rglob("*.tmp")), [])
        self.assertEqual(self.client.get("/api/export").mimetype, "text/csv")

    def test_thumbnail_retries_reading_a_briefly_locked_preview(self):
        self.thumbnail_source()
        actual_send_file = app.send_file
        attempts = 0

        def send_file(*args, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise PermissionError("Sharing violation")
            return actual_send_file(*args, **kwargs)

        with patch.object(app, "CACHE_DIR", str(self.path.with_name("thumbs"))), \
                patch.object(app, "send_file", side_effect=send_file), \
                patch.object(app, "render_thumbnail", wraps=app.render_thumbnail) as generate:
            with self.client.get("/api/thumb/1?s=100") as response:
                self.assertEqual(response.status_code, 200)
        self.assertEqual(attempts, 2)
        self.assertEqual(generate.call_count, 1)

    def expected(self, day, mode, unrated, selected, seed):
        allowed = {"all": {"great", "5", "4", "3", "2", "1", "bad"},
                   "good": {"great", "5", "4"}, "great": {"great"}}[mode]
        ranks = {"great": 6, "5": 5, "4": 4, "3": 3, "2": 2, "1": 1, "bad": 0, None: -1}
        def effective(record):
            return record["mark"] if record["mark"] is not None else (
                str(record["rating"]) if record["rating"] is not None else None)
        matches = [r for r in self.records if r["day"] == day and
                   (effective(r) in allowed or (effective(r) is None and unrated)) and
                   (not selected or r["tags"] & set(selected))]
        return sorted(matches, key=lambda r: (-ranks[effective(r)],
                      hashlib.md5(f"{seed}:{r['id']}".encode()).hexdigest() if effective(r) is None else "",
                      r["id"]))

    def test_all_combinations_match_reference_and_page_without_duplicates(self):
        for mode in ("all", "good", "great"):
            for unrated in (0, 1):
                for selected in ([], ["kids"], ["море"], ["kids", "море"]):
                    with self.subTest(mode=mode, unrated=unrated, tags=selected):
                        query = dict(day="2020-01-03", rating_mode=mode, unrated=unrated, tag=selected, seed="fixed")
                        expected = [r["id"] for r in self.expected(query["day"], mode, unrated, selected, "fixed")]
                        preview = self.get("/api/timeline/photos", **query)["days"][0]
                        self.assertEqual([r["id"] for r in preview["items"]], expected[:15])
                        self.assertEqual(preview["total"], len(expected))
                        self.assertEqual(preview["archive_total"], 1010)
                        result, offset = [], 0
                        while True:
                            page = self.get("/api/timeline/day", **query, offset=offset, limit=137)
                            self.assertEqual(page["total"], len(expected))
                            result.extend(r["id"] for r in page["items"])
                            if page["next"] is None:
                                break
                            self.assertGreater(page["next"], offset)
                            offset = page["next"]
                        self.assertEqual(result, expected)
                        self.assertEqual(len(result), len(set(result)))
                        details = self.get("/api/timeline/photos", **query, details=1)["days"][0]["items"]
                        self.assertEqual([r["id"] for r in details], expected[:15])
                        card = self.get("/api/timeline/day", **query, photo=expected[-1])["items"][0]
                        self.assertEqual(card["id"], expected[-1])
                        self.assertIn("tags", card)

    def test_tags_match_any_and_normalise_case_and_unicode(self):
        query = dict(day="2020-01-03", rating_mode="all", unrated=1, seed="fixed", limit=500)
        combined = self.get("/api/timeline/day", **query, tag=["KIDS", "МОРЕ", "море"])
        normal = self.get("/api/timeline/day", **query, tag=["kids", "море"])
        self.assertEqual(combined, normal)
        self.assertEqual(combined["total"], len(self.expected(query["day"], "all", True, ["kids", "море"], "fixed")))
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("INSERT INTO photo_tags VALUES (2003,'й')")
        a = self.get("/api/timeline/photos", tag="Й", seed="fixed")
        b = self.get("/api/timeline/photos", tag="и\u0306", seed="fixed")
        self.assertEqual(a, b)

    def test_flow_selection_covers_all_days_and_limits_after_filters(self):
        endpoint = "/api/timeline/flow/ids"
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("UPDATE photos SET taken=NULL WHERE id=2")
            con.execute("UPDATE photos SET taken='2020-02-30 12:00:00' WHERE id=3")
        self.assertCountEqual(self.get(endpoint)["ids"], [r["id"] for r in self.records if r["id"] not in (2, 3)])
        for options in (dict(rating_mode="all", unrated=1), dict(rating_mode="good", unrated=0, tag="kids"),
                        dict(rating_mode="great", unrated=1, extra_type="camera", extra_value="Camera 01")):
            query = dict(seed="flow", **options)
            days = self.get("/api/timeline/photos", **query)["days"]
            highlights = [p["id"] for day in days for p in day["items"]]
            self.assertCountEqual(self.get(endpoint, daily=1, **query)["ids"], highlights)
            self.assertEqual(len(self.get(endpoint, daily=0, **query)["ids"]), sum(day["total"] for day in days))
        self.assertEqual(self.get(endpoint, tag="absent")["ids"], [])
        self.assertEqual(self.client.get(endpoint, query_string={"daily": 2}).status_code, 400)

    def test_flow_batches_preserve_request_order_and_recheck_filters(self):
        endpoint = "/api/timeline/flow/photos"
        ids = [2003, 10, 2001, 2002, 1]
        items = self.get(endpoint, id=ids)["items"]
        self.assertEqual([it["id"] for it in items], ids)
        self.assertTrue(all("thumb_version" in it and "path" in it for it in items))
        self.assertEqual([it["id"] for it in self.get(endpoint, id=ids, tag="other")["items"]], [2003])
        for invalid in ([], ["bad"], [-1], [2**63], list(range(1, 66))):
            self.assertEqual(self.client.get(endpoint, query_string={"id": invalid}).status_code, 400)

    def test_portfolio_candidates_keep_highlight_priority_filters_and_bounds(self):
        query = dict(day="2020-01-03", rating_mode="all", unrated=1, tag="kids", seed="portfolio")
        expected = [r["id"] for r in self.expected(query["day"], "all", True, ["kids"], "portfolio")]
        normal = self.get("/api/timeline/photos", **query)["days"][0]
        self.assertNotIn("highlight_ids", normal)
        for requested, count in ((1, 15), (37, 37), (10000, 500)):
            result = self.get("/api/timeline/photos", **query, photo_limit=requested)["days"][0]
            self.assertEqual(result["highlight_ids"], expected[:count])
            self.assertEqual([it["id"] for it in result["items"]], expected[:count])
            self.assertEqual(result["total"], len(expected))
            details = self.get("/api/timeline/photos", **query, photo_limit=requested, details=1)["days"][0]
            self.assertEqual(details["highlight_ids"], result["highlight_ids"])
        self.assertEqual(self.client.get("/api/timeline/photos", query_string={**query, "photo_limit":"bad"}).status_code, 400)

    def test_date_cursors_skip_nonmatching_days_in_both_directions(self):
        for mode, unrated, selected in (("all", 0, ["море"]), ("good", 0, ["kids"]),
                                       ("great", 1, ["kids"]), ("good", 1, ["other"])):
            expected = sorted({r["day"] for r in self.records if
                self.expected(r["day"], mode, unrated, selected, "fixed")})
            for direction in ("asc", "desc"):
                found, cursor = [], None
                for _ in range(10):
                    extra = {"cursor": cursor} if cursor else {}
                    result = self.get("/api/timeline/photos", rating_mode=mode, unrated=unrated,
                                      tag=selected, seed="fixed", limit=1, dir=direction, **extra)
                    found.extend(day["day"] for day in result["days"])
                    cursor = result["next"]
                    if cursor is None:
                        break
                self.assertEqual(found, expected if direction == "asc" else expected[::-1])

    def test_filtered_cards_cannot_escape_filters_and_analyser_gets_whole_day(self):
        query = dict(day="2020-01-02", rating_mode="great", unrated=0, tag="море", seed="fixed")
        self.assertEqual(self.get("/api/timeline/photos", **query)["days"], [])
        self.assertEqual(self.get("/api/timeline/day", **query)["total"], 0)
        self.assertEqual(self.client.get("/api/timeline/day", query_string={**query, "photo": 2001}).status_code, 404)
        self.assertEqual(self.get("/api/stats", day="2020-01-02")["total"], 1)
        self.assertEqual(self.get("/api/photos", day="2020-01-02")["items"][0]["mark"], "bad")

    def test_editing_ratings_and_tags_changes_membership(self):
        query = dict(day="2020-01-05", rating_mode="great", unrated=0, tag="other", seed="fixed")
        self.assertEqual(self.get("/api/timeline/photos", **query)["days"][0]["total"], 1)
        self.assertEqual(self.client.post("/api/mark/2003?value=bad").status_code, 200)
        self.assertEqual(self.get("/api/timeline/photos", **query)["days"], [])
        self.client.post("/api/mark/2003?value=great")
        self.client.post("/api/tags/2003?tag=kids")
        self.assertEqual(self.get("/api/timeline/photos", **query)["days"], [])
        query["tag"] = "kids"
        self.assertEqual(self.get("/api/timeline/photos", **query)["days"][0]["total"], 1)

    def test_invalid_options_and_statistics_independence(self):
        for endpoint in ("/api/timeline/photos", "/api/timeline/day"):
            for extra in ({"rating_mode": "bad"}, {"unrated": "yes"}, {"tag": "bad tag"},
                          {"tag": "' OR 1=1"}, {"tag": [f"tag{i}" for i in range(101)]},
                          {"seed": "x" * 65}):
                with self.subTest(endpoint=endpoint, extra=extra):
                    response = self.client.get(endpoint, query_string={"day": "2020-01-03", **extra})
                    self.assertEqual(response.status_code, 400)
        query = dict(day="2020-01-03", seed="fixed", rating_mode="great", unrated=0, tag="kids")
        self.assertEqual(self.get("/api/timeline/photos", **query), self.get("/api/timeline/photos", **query,
                         camera="missing", rating="1", folder="missing", q="missing"))

    def test_extra_filters_apply_to_dates_counts_highlights_pages_and_cards(self):
        selections = [("year", "2020"), ("camera", "Camera 02"), ("lens", "Lens 02"),
                      ("lens", "Юпитер ' %_! 50 mm")]
        selections += [(field, f"{lo}-{hi}") for field, buckets in
                       (("focal", app.FOCAL_BUCKETS), ("aperture", app.APERTURE_BUCKETS)) for lo, hi, _ in buckets]
        selections += [(field, app.NONE_KEY) for field in ("camera", "lens", "focal", "aperture")]
        for field, value in selections:
            with self.subTest(field=field, value=value):
                query = dict(extra_type=field, extra_value=value, rating_mode="all", unrated=1,
                             tag=["kids", "море"], seed="extra", day="2020-01-03")
                source = self.expected(query["day"], "all", True, query["tag"], "extra")
                column = "focal35" if field == "focal" else field
                if value == app.NONE_KEY:
                    expected = [r["id"] for r in source if r[column] is None]
                elif field in ("focal", "aperture"):
                    lo, hi = map(float, value.split("-"))
                    expected = [r["id"] for r in source if r[column] is not None and lo <= r[column] < hi]
                else:
                    expected = [r["id"] for r in source if str(r[field]) == value]
                result = self.get("/api/timeline/photos", **query)
                self.assertEqual(bool(result["days"]), bool(expected))
                if expected:
                    self.assertEqual(result["days"][0]["total"], len(expected))
                    self.assertEqual([r["id"] for r in result["days"][0]["items"]], expected[:15])
                    result_ids, offset = [], 0
                    while True:
                        page = self.get("/api/timeline/day", **query, offset=offset, limit=7)
                        result_ids.extend(r["id"] for r in page["items"])
                        if page["next"] is None:
                            break
                        offset = page["next"]
                    self.assertEqual(result_ids, expected)
                    card = self.get("/api/timeline/day", **query, photo=expected[-1])["items"][0]
                    self.assertEqual(card["id"], expected[-1])
                excluded = next(r["id"] for r in source if r["id"] not in expected) if len(expected) < len(source) else None
                if excluded:
                    self.assertEqual(self.client.get("/api/timeline/day", query_string={**query, "photo": excluded}).status_code, 404)
        self.assertEqual(self.get("/api/timeline/photos", extra_type="camera", extra_value="missing")["days"], [])

    def test_focal_filter_uses_equivalent_values_in_lists_cards_and_bulk_tags(self):
        # Equivalent and actual values deliberately disagree, including missing
        # metadata on either side and both half-open range boundaries.
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("UPDATE photos SET focal35=NULL WHERE id <= 20")
            con.executemany("UPDATE photos SET focal=?, focal35=? WHERE id=?",
                            [(24, 36, 1), (50, 75, 2), (200, 50.999, 3), (50, None, 4),
                             (None, 40, 5), (40, 51, 6), (100, 35.999, 7)])
            con.executemany("INSERT INTO photo_tags VALUES (?,'focaltest')", [(pid,) for pid in range(1, 21)])
        scope = dict(rating_mode="all", unrated=1, tag="focaltest", seed="equivalent")
        options = self.get("/api/timeline/options", **scope, field="focal")
        self.assertEqual({item["k"]: item["n"] for item in options["items"]},
                         {"29-36": 1, "36-51": 3, "51-71": 1, "71-86": 1, app.NONE_KEY: 14})
        self.assertEqual(options, self.get("/api/timeline/options", **scope, field="focal", eq=0))
        self.assertEqual(options, self.get("/api/timeline/options", **scope, field="focal", eq=1))
        query = dict(**scope, extra_type="focal", extra_value="36-51")
        discovery = self.get("/api/timeline/photos", **query)
        self.assertEqual([day["day"] for day in discovery["days"]], ["2020-01-01"])
        day = discovery["days"][0]
        self.assertEqual(day["total"], 3)
        self.assertEqual(day["archive_total"], 20)
        self.assertEqual({item["id"] for item in day["items"]}, {1, 3, 5})
        self.assertTrue(all(36 <= item["focal35"] < 51 for item in day["items"]))
        query["day"] = day["day"]
        self.assertEqual(self.get("/api/timeline/photos", **query, eq=0),
                         self.get("/api/timeline/photos", **query, eq=1))
        result, offset = [], 0
        while True:
            page = self.get("/api/timeline/day", **query, limit=1, offset=offset)
            result.extend(item["id"] for item in page["items"])
            if page["next"] is None:
                break
            offset = page["next"]
        self.assertEqual(set(result), {1, 3, 5})
        self.assertEqual(len(result), 3)
        card = self.get("/api/timeline/day", **query, photo=5)["items"][0]
        self.assertIsNone(card["focal"])
        self.assertEqual(card["focal35"], 40)
        for excluded in (2, 4, 6, 7):
            self.assertEqual(self.client.get("/api/timeline/day", query_string={**query, "photo": excluded}).status_code, 404)
        missing = self.get("/api/timeline/day", **{**query, "extra_value": app.NONE_KEY})
        self.assertEqual(missing["total"], 14)
        self.assertIn(4, {item["id"] for item in missing["items"]})
        self.assertNotIn(5, {item["id"] for item in missing["items"]})
        for operation, field in (("add", "add_tag"), ("remove", "remove_tag")):
            endpoint = "/api/timeline/day/tags"
            preview = self.get(endpoint, **query, operation=operation, **{field: "selected"})
            self.assertEqual(preview["matched"], 3)
            self.assertEqual(preview["hidden"], 17)
            self.assertEqual(preview["changed"], 3)
            response = self.client.post(endpoint, query_string={**query, "operation": operation},
                                        data={field: "selected", "revision": preview["revision"]})
            self.assertEqual(response.status_code, 200, response.data)
            with closing(sqlite3.connect(self.path)) as con:
                actual = {pid for pid, in con.execute("SELECT photo_id FROM photo_tags WHERE tag='selected'")}
            self.assertEqual(actual, {1, 3, 5} if operation == "add" else set())

    def test_extra_option_search_paging_and_single_selection(self):
        query = dict(field="camera", rating_mode="all", unrated=1, limit=7)
        options, offset = [], 0
        while True:
            page = self.get("/api/timeline/options", **query, offset=offset)
            self.assertLessEqual(len(page["items"]), 7)
            options.extend(page["items"])
            if page["next"] is None:
                break
            offset = page["next"]
        expected = {r["camera"] if r["camera"] is not None else app.NONE_KEY for r in self.records}
        self.assertEqual({r["k"] for r in options}, expected)
        self.assertEqual(len(options), len(expected))
        selected = self.get("/api/timeline/options", **query, extra_type="camera", extra_value="Camera 02")
        self.assertEqual(selected, self.get("/api/timeline/options", **query))
        for item in options:
            count = sum(1 for record in self.records if (record["camera"] or app.NONE_KEY) == item["k"])
            self.assertEqual(item["n"], count)
        for needle in ("ЮПИТЕР", "%_!", "'"):
            items = self.get("/api/timeline/options", field="lens", rating_mode="all", q=needle)["items"]
            self.assertEqual([item["k"] for item in items], ["Юпитер ' %_! 50 mm"])
        self.assertEqual(self.get("/api/timeline/options", **query, q="does not exist")["items"], [])
        self.assertEqual(self.get("/api/timeline/options", **query, q="02")["items"][0]["k"], "Camera 02")
        # Choices follow rating and tag filters, but ignore the current extra value.
        other = self.get("/api/timeline/options", field="camera", rating_mode="great", unrated=0, tag="other")["items"]
        self.assertEqual(len(other), 1)
        self.assertEqual(other[0]["k"], self.records[-1]["camera"])
        self.assertEqual(other[0]["n"], 1)

    def test_extra_ranges_match_statistics_and_years_sort_newest_first(self):
        for field, buckets in (("focal", app.FOCAL_BUCKETS), ("aperture", app.APERTURE_BUCKETS)):
            options = self.get("/api/timeline/options", field=field, rating_mode="all")["items"]
            column = "focal35" if field == "focal" else field
            expected = [{"k": f"{lo}-{hi}", "l": label,
                         "n": sum(1 for r in self.records if r[column] is not None and lo <= r[column] < hi)}
                        for lo, hi, label in buckets]
            expected = [item for item in expected if item["n"]]
            missing = sum(1 for r in self.records if r[column] is None)
            if missing:
                expected.append({"k": app.NONE_KEY, "l": app.NONE_LABEL, "n": missing})
            self.assertEqual(options, expected)
            if field == "aperture":
                self.assertTrue(self.get("/api/timeline/options", field=field, q="f/2.2 - f/2.8")["items"])
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("UPDATE photos SET year = 2019 WHERE id = 1")
            con.execute("UPDATE photos SET year = 2021 WHERE id = 2")
            con.execute("UPDATE photos SET year = NULL WHERE id = 3")
        self.assertEqual([r["k"] for r in self.get("/api/timeline/options", field="year", rating_mode="all")["items"]],
                         ["2021", "2020", "2019", app.NONE_KEY])
        page = self.get("/api/timeline/day", day="2020-01-01", rating_mode="all", extra_type="year", extra_value="2019")
        self.assertEqual([r["id"] for r in page["items"]], [1])

    def test_extra_filter_validation_and_no_unintended_statistics_filtering(self):
        invalid = [{"extra_type": "path", "extra_value": "anything"}, {"extra_value": "2020"},
                   {"extra_type": ["year", "camera"], "extra_value": "2020"},
                   {"extra_type": "camera", "extra_value": ["Camera 01", "Camera 02"]},
                   {"extra_type": "focal", "extra_value": "0-999999"},
                   {"extra_type": "aperture", "extra_value": "NaN"},
                   {"extra_type": "year", "extra_value": "2020 OR 1=1"}]
        for endpoint in ("/api/timeline/photos", "/api/timeline/day"):
            for query in invalid:
                self.assertEqual(self.client.get(endpoint, query_string={"day": "2020-01-03", **query}).status_code, 400)
        for query in ({}, {"field": "path"}, {"field": ["camera", "year"]},
                      {"field": "lens", "limit": 1000}, {"field": "lens", "offset": -1}):
            self.assertEqual(self.client.get("/api/timeline/options", query_string=query).status_code, 400)
        query = dict(day="2020-01-03", seed="fixed", extra_type="camera", extra_value="Camera 02")
        self.assertEqual(self.get("/api/timeline/photos", **query),
                         self.get("/api/timeline/photos", **query, camera="missing", year="1900", eq=1))
        self.assertEqual(self.get("/api/photos", day="2020-01-03")["total"], 1010)

    def test_thumbnail_metadata_in_highlights_and_day_pages(self):
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("UPDATE photos SET camera=?, lens=?, focal=50, fnumber=2.8, iso=800, width=4000, height=6000, "
                        "taken='2020-01-01 12:34:56', date_src='file', shutter='1/125', comment=?, "
                        "color_hex='#135a7c', sharp_center=55, sharp_edge=12 WHERE id=1",
                        ("Camera <model>", "Lens '50' & 85", "Заметка <b> & \"text\""))
            con.execute("UPDATE photos SET sharp_center=54.9, sharp_edge=23 WHERE id=2")
            con.execute("UPDATE photos SET sharp_center=60 WHERE id=9")
            con.executemany("INSERT INTO photo_tags VALUES (1,?)", [("море",), ("тест",)])
        query = dict(day="2020-01-01", seed="metadata", rating_mode="all", unrated=1)
        highlights = self.get("/api/timeline/photos", **query)["days"][0]["items"]
        page = self.get("/api/timeline/day", **query, limit=500)["items"]
        for records in (highlights, page):
            record = next(record for record in records if record["id"] == 1)
            self.assertEqual((record["width"], record["height"]), (4000, 6000))
            self.assertEqual((record["taken"], record["date_src"]), ("2020-01-01 12:34:56", "file"))
            self.assertEqual({key: record[key] for key in ("camera", "lens", "focal", "fnumber", "iso", "shutter", "tags", "comment")},
                             {"camera": "Camera <model>", "lens": "Lens '50' & 85", "focal": 50,
                              "fnumber": 2.8, "iso": 800, "shutter": "1/125", "tags": "море,тест",
                              "comment": "Заметка <b> & \"text\""})
            self.assertEqual(record["color_hex"], "#135a7c")
            self.assertEqual((record["sharp_center_l"], record["sharp_edge_l"]), ("very sharp", "soft"))
            by_id = {photo["id"]: photo for photo in records}
            self.assertEqual((record["sharp_center"], record["sharp_edge"]), (55, 12))
            self.assertEqual((by_id[2]["sharp_center"], by_id[2]["sharp_edge"]), (54.9, 23))
            self.assertEqual((by_id[9]["sharp_center"], by_id[9]["sharp_edge"]), (60, None))
            self.assertEqual((by_id[2]["sharp_center_l"], by_id[2]["sharp_edge_l"]), ("sharp", "medium"))
            self.assertEqual((by_id[9]["sharp_center_l"], by_id[9]["sharp_edge_l"]), ("very sharp", None))
            self.assertTrue(any(other["color_hex"] is None for other in records))
            self.assertTrue(all(key not in record for key in
                                ("path", "folder", "lat", "lon", "color", "color_center_hex")))
        self.client.post("/api/tags/1")
        self.client.post("/api/comment/1", data={"text": ""})
        cleared = next(record for record in self.get("/api/timeline/photos", **query)["days"][0]["items"] if record["id"] == 1)
        self.assertIsNone(cleared["tags"])
        self.assertFalse(cleared["comment"])

    def test_bulk_tags_include_hidden_matches_keep_existing_and_ignore_duplicates(self):
        endpoint = "/api/timeline/day/tags"
        query = dict(day="2020-01-03", rating_mode="all", unrated=1, tag=["kids", "море"])
        expected = {r["id"] for r in self.expected(query["day"], "all", True, query["tag"], "bulk")}
        preview = self.get(endpoint, **query, add_tag=["BULK", "bulk"])
        self.assertGreater(preview["matched"], 500)
        self.assertEqual(preview["matched"], len(expected))
        self.assertEqual(preview["hidden"], 1010 - len(expected))
        self.assertEqual(preview["tags"], ["bulk"])
        self.assertEqual(preview["conflicts"], 0)
        with closing(sqlite3.connect(self.path)) as con:
            before = set(con.execute("SELECT photo_id, tag FROM photo_tags"))
        response = self.client.post(endpoint, query_string={**query, "limit": 15},
                                    data={"add_tag": ["BULK", "bulk"], "revision": preview["revision"]})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json["changed"], len(expected))
        self.assertEqual(response.json["additions"], len(expected))
        with closing(sqlite3.connect(self.path)) as con:
            after = set(con.execute("SELECT photo_id, tag FROM photo_tags"))
        self.assertEqual(after - before, {(pid, "bulk") for pid in expected})
        self.assertTrue(before <= after)
        repeated = self.get(endpoint, **query, add_tag="bulk")
        self.assertEqual(repeated["changed"], 0)
        response = self.client.post(endpoint, query_string=query,
                                    data={"add_tag": "bulk", "revision": repeated["revision"], "cached_photos": "*"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["revision"], repeated["revision"])
        self.assertEqual({row["id"] for row in response.json["updated_tags"]}, expected)
        self.assertTrue(all("bulk" in row["tags"].split(",") for row in response.json["updated_tags"]))

    def test_bulk_tags_use_rating_unrated_and_every_extra_filter(self):
        endpoint = "/api/timeline/day/tags"
        for field, value in (("year", "2020"), ("camera", "Camera 02"), ("lens", "Lens 03"),
                             ("focal", "36-51"), ("aperture", "2.1-3")):
            query = dict(day="2020-01-03", rating_mode="good", unrated=0,
                         tag="kids", extra_type=field, extra_value=value)
            # Use actual whitelist keys rather than assuming bucket boundaries.
            if field in ("focal", "aperture"):
                buckets = app.FOCAL_BUCKETS if field == "focal" else app.APERTURE_BUCKETS
                query["extra_value"] = f"{buckets[2][0]}-{buckets[2][1]}"
            expected = {r["id"] for r in self.get("/api/timeline/day", **query, limit=500)["items"]}
            preview = self.get(endpoint, **query, add_tag="bulk")
            self.assertEqual(preview["matched"], len(expected))
            self.assertEqual(preview["total"], 1010)
            response = self.client.post(endpoint, query_string=query,
                                        data={"add_tag": "bulk", "revision": preview["revision"]})
            self.assertEqual(response.status_code, 200, response.data)
            with closing(sqlite3.connect(self.path)) as con, con:
                actual = {r[0] for r in con.execute("SELECT photo_id FROM photo_tags WHERE tag='bulk'")}
                self.assertEqual(actual, expected)
                con.execute("DELETE FROM photo_tags WHERE tag='bulk'")

    def test_bulk_remove_lists_all_scoped_tags_and_freezes_filter_membership(self):
        endpoint = "/api/timeline/day/tags"
        query = dict(day="2020-01-03", operation="remove", rating_mode="all", unrated=1, tag="kids")
        targets = {r["id"] for r in self.expected(query["day"], "all", True, ["kids"], "remove")}
        self.assertGreater(len(targets), 500)
        extras = [(pid, f"extra{number}") for number, pid in enumerate(sorted(targets)[-6:])]
        excluded = next(r["id"] for r in self.records if r["day"] == query["day"] and r["id"] not in targets)
        with closing(sqlite3.connect(self.path)) as con, con:
            con.executemany("INSERT INTO photo_tags VALUES (?,?)", extras + [(excluded, "excluded")])
            before = set(con.execute("SELECT photo_id,tag FROM photo_tags"))
            revision = con.execute("SELECT revision FROM db_state WHERE id=1").fetchone()[0]
        preview = self.get(endpoint, **query)
        expected_options = {}
        for pid, tag in before:
            if pid in targets:
                expected_options[tag] = expected_options.get(tag, 0) + 1
        self.assertEqual({item["tag"]: item["n"] for item in preview["available"]}, expected_options)
        self.assertGreater(len(preview["available"]), 3)
        self.assertNotIn("excluded", expected_options)
        self.assertNotIn("other", expected_options)
        self.assertEqual(preview["revision"], revision)  # Preview is read-only.
        self.assertEqual(preview["matched"], len(targets))
        self.assertEqual(preview["hidden"], 1010 - len(targets))
        chosen = ["KIDS", "kids", "МОРЕ", *[tag for _, tag in extras[:4]]]
        normal = {tags.normalize(tag) for tag in chosen}
        preview = self.get(endpoint, **query, remove_tag=chosen)
        expected_deleted = {(pid, tag) for pid, tag in before if pid in targets and tag in normal}
        self.assertEqual(preview["changed"], len(targets))
        self.assertEqual(preview["removals"], len(expected_deleted))
        cached = {min(targets), *(pid for pid, _ in extras), excluded, 2001}
        response = self.client.post(endpoint, query_string={**query, "limit": 15},
                                    data={"remove_tag": chosen, "revision": preview["revision"],
                                          "cached_photos": ",".join(map(str, cached))})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json["removals"], len(expected_deleted))
        retained = before - expected_deleted
        self.assertEqual({row["id"]: row["tags"] for row in response.json["updated_tags"]}, {
            pid: ",".join(sorted(tag for photo_id, tag in retained if photo_id == pid)) or None
            for pid in cached & targets
        })
        with closing(sqlite3.connect(self.path)) as con:
            self.assertEqual(set(con.execute("SELECT photo_id,tag FROM photo_tags")), retained)
        # All matching kids photos disappeared only after both kids and море
        # had been removed; unrelated tags on those same photos survived.
        self.assertEqual(self.get("/api/timeline/photos", **query)["days"], [])

    def test_bulk_remove_respects_ratings_unrated_and_extra_filters(self):
        endpoint = "/api/timeline/day/tags"
        for mode, unrated in (("all", 1), ("good", 0), ("great", 1)):
            for field, value in (("year", "2020"), ("camera", "Camera 02"), ("lens", "Lens 03"),
                                 ("focal", "36-51"), ("aperture", "2.1-3.0")):
                with self.subTest(mode=mode, unrated=unrated, field=field):
                    query = dict(day="2020-01-03", operation="remove", rating_mode=mode, unrated=unrated,
                                 tag="kids", extra_type=field, extra_value=value)
                    expected = set()
                    offset = 0
                    while True:
                        page = self.get("/api/timeline/day", **query, limit=500, offset=offset)
                        expected.update(it["id"] for it in page["items"])
                        if page["next"] is None:
                            break
                        offset = page["next"]
                    with closing(sqlite3.connect(self.path)) as con:
                        before = set(con.execute("SELECT photo_id,tag FROM photo_tags"))
                    preview = self.get(endpoint, **query, remove_tag=["kids", "море"])
                    self.assertEqual(preview["matched"], len(expected))
                    self.assertEqual({item["tag"]: item["n"] for item in preview["available"]},
                                     {tag: sum(1 for pid, t in before if pid in expected and t == tag)
                                      for tag in {t for pid, t in before if pid in expected}})
                    response = self.client.post(endpoint, query_string=query,
                                                data={"remove_tag": ["kids", "море"], "revision": preview["revision"]})
                    self.assertEqual(response.status_code, 200 if expected else 409, response.data)
                    with closing(sqlite3.connect(self.path)) as con, con:
                        self.assertEqual(set(con.execute("SELECT photo_id,tag FROM photo_tags")),
                                         {(pid, tag) for pid, tag in before if pid not in expected})
                        con.executemany("INSERT OR IGNORE INTO photo_tags VALUES (?,?)", list(before))

    def test_bulk_remove_revision_rollback_empty_and_invalid_requests(self):
        endpoint = "/api/timeline/day/tags"
        query = dict(day="2020-01-01", operation="remove", rating_mode="all", unrated=1)
        preview = self.get(endpoint, **query, remove_tag="kids")
        self.client.post("/api/mark/1?value=bad")
        response = self.client.post(endpoint, query_string=query,
                                    data={"remove_tag": "kids", "revision": preview["revision"]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["reason"], "revision")
        with closing(sqlite3.connect(self.path)) as con, con:
            before = set(con.execute("SELECT photo_id,tag FROM photo_tags"))
            con.execute("CREATE TRIGGER reject_remove BEFORE DELETE ON photo_tags WHEN OLD.photo_id=20 "
                        "BEGIN SELECT RAISE(ABORT,'fixture failure'); END")
        preview = self.get(endpoint, **query, remove_tag=["kids", "море"])
        with patch.dict(app.app.config, TESTING=True), self.assertRaises(sqlite3.IntegrityError):
            self.client.post(endpoint, query_string=query,
                             data={"remove_tag": ["kids", "море"], "revision": preview["revision"]})
        with closing(sqlite3.connect(self.path)) as con:
            self.assertEqual(set(con.execute("SELECT photo_id,tag FROM photo_tags")), before)
            self.assertEqual(con.execute("SELECT revision FROM db_state WHERE id=1").fetchone()[0], preview["revision"])
        # Removing an absent tag is an idempotent no-op, with no revision bump.
        preview = self.get(endpoint, **query, remove_tag="absent")
        response = self.client.post(endpoint, query_string=query,
                                    data={"remove_tag": "absent", "revision": preview["revision"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["changed"], 0)
        self.assertEqual(response.json["revision"], preview["revision"])
        for body in ({}, {"remove_tag": "bad tag", "revision": 0}, {"remove_tag": "kids"},
                     {"remove_tag": "kids", "revision": -1}, {"add_tag": "kids", "revision": 0}):
            self.assertEqual(self.client.post(endpoint, query_string=query, data=body).status_code, 400)
        self.assertEqual(self.client.get(endpoint, query_string={**query, "operation": "invalid"}).status_code, 400)
        self.client.post("/api/tags/2003")
        untagged = self.get(endpoint, **{**query, "day": "2020-01-05"})
        self.assertEqual(untagged["matched"], 1)
        self.assertEqual(untagged["available"], [])
        empty = self.get(endpoint, **{**query, "day": "1900-01-01"})
        self.assertEqual(empty["matched"], 0)
        self.assertEqual(empty["available"], [])

    def test_bulk_tags_capacity_revision_validation_and_transaction_rollback(self):
        endpoint = "/api/timeline/day/tags"
        query = dict(day="2020-01-01", rating_mode="all", unrated=1)
        with closing(sqlite3.connect(self.path)) as con:
            before = set(con.execute("SELECT photo_id,tag FROM photo_tags"))
        additions = ["first", "second", "third", "fourth"]
        preview = self.get(endpoint, **query, add_tag=additions)
        self.assertGreater(preview["conflicts"], 0)
        response = self.client.post(endpoint, query_string=query,
                                    data={"add_tag": additions, "revision": preview["revision"]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["reason"], "capacity")
        with closing(sqlite3.connect(self.path)) as con:
            self.assertEqual(set(con.execute("SELECT photo_id,tag FROM photo_tags")), before)
        preview = self.get(endpoint, **query, add_tag="first")
        self.client.post("/api/mark/1?value=bad")
        response = self.client.post(endpoint, query_string=query,
                                    data={"add_tag": "first", "revision": preview["revision"]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["reason"], "revision")
        # A late SQLite error rolls back earlier target inserts and revision bumps.
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("CREATE TRIGGER reject_bulk BEFORE INSERT ON photo_tags WHEN NEW.photo_id=20 "
                        "AND NEW.tag='first' BEGIN SELECT RAISE(ABORT,'fixture failure'); END")
        preview = self.get(endpoint, **query, add_tag="first")
        with patch.dict(app.app.config, TESTING=True), self.assertRaises(sqlite3.IntegrityError):
            self.client.post(endpoint, query_string=query,
                             data={"add_tag": "first", "revision": preview["revision"]})
        with closing(sqlite3.connect(self.path)) as con:
            self.assertEqual(set(con.execute("SELECT photo_id,tag FROM photo_tags")), before)
            self.assertEqual(con.execute("SELECT revision FROM db_state WHERE id=1").fetchone()[0], preview["revision"])
        for data in ({}, {"add_tag": "bad tag", "revision": 0}, {"add_tag": "ok"},
                     {"add_tag": "ok", "revision": "invalid"},
                     {"add_tag": ["one", "two", "three", "four", "five", "six"], "revision": 0}):
            self.assertEqual(self.client.post(endpoint, query_string=query, data=data).status_code, 400)
        self.assertEqual(self.client.get(endpoint, query_string={"day": "invalid"}).status_code, 400)
        self.assertEqual(self.client.get(endpoint, query_string={**query, "extra_type": "path"}).status_code, 400)
        empty = dict(day="1900-01-01", rating_mode="all")
        preview = self.get(endpoint, **empty, add_tag="bulk")
        self.assertEqual(preview["matched"], 0)
        response = self.client.post(endpoint, query_string=empty,
                                    data={"add_tag": "bulk", "revision": preview["revision"]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["reason"], "empty")


if __name__ == "__main__":
    unittest.main(verbosity=2)
