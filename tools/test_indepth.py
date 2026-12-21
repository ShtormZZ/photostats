# PhotoArchiveMax — statistics for a personal photo archive
# Copyright (C) 2026 Sergey Inyutin
# SPDX-License-Identifier: AGPL-3.0-only
"""In-depth charts and Selection parity on a disposable catalogue."""

import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import db_schema


class HeatmapTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(Path(tmp.name) / "indepth.db")
        config = patch.object(app, "DB_PATH", path)
        config.start()
        self.addCleanup(config.stop)
        self.client = app.app.test_client()
        with closing(db_schema.open_database(path)) as con, con:
            con.executemany(
                "INSERT INTO photos(id,path,filename,folder,ext,year,month,weekday,exposure,focal,"
                "sharp_center,sharp_edge,rating,mark,size) VALUES(?,?,?,'archive','jpg',2025,2,6,?,?,?,?,?,?,?)",
                [(i, f"{i}.jpg", f"{i}.jpg", *row) for i, row in enumerate([
                    (.008, 50, 0, 0, 5, "bad", 10),
                    (.009, 50, 10, 20, 4, None, 20),
                    (.009, 50, None, None, None, None, 30),
                    (.004, 35, 40, 10, None, "great", 40),
                    (None, None, None, None, None, None, 50),
                ], 1)])
            con.execute("UPDATE photos SET color='red', color_share=.1, camera='Фото % _' WHERE id=2")
            con.execute("INSERT INTO photos(path,missing) VALUES('gone',1)")
            con.execute("INSERT INTO photos(path,filename,ext,pair_stem,taken,date_src) "
                        "VALUES('1.raw','1.raw','nef','1','2025-02-02 12:00:00','exif')")
            con.execute("UPDATE photos SET pair_stem='1',taken='2025-02-02 12:00:00',date_src='exif' WHERE id=1")

    def get(self, endpoint="/api/indepth/heatmap", **args):
        r = self.client.get(endpoint, query_string=args)
        self.assertEqual(r.status_code, 200, r.data[:200])
        return r.get_json()

    def test_xy_axes_and_filters(self):
        axes = {a["key"] for a in self.get("/api/indepth/options")["xy"]}
        expected = dict(brightness=.4231, contrast=.1932, sharpness=20, mean=15,
                        sharp_center=10, sharp_edge=20, iso=400, exposure=.009,
                        aperture=2.8, focal=50, focal35=75)
        self.assertEqual(axes, set(expected))
        with closing(db_schema.connect(app.DB_PATH)) as con, con:
            con.execute("UPDATE photos SET brightness=.4231, contrast=.1932, iso=400, "
                        "fnumber=2.8, focal35=75 WHERE id=2")
        for key in axes:
            other = "contrast" if key == "brightness" else "brightness"
            for x, y in ((key, other), (other, key)):
                with self.subTest(x=x, y=y):
                    data = self.get("/api/indepth/xy", x=x, y=y, year=[2024, 2025],
                                    camera=["Фото % _", "other"])
                    self.assertEqual(data, dict(points=[[expected[x], expected[y]]], skipped=0))

    def test_xy_missing_duplicate_boundaries_and_cache(self):
        with closing(db_schema.connect(app.DB_PATH)) as con, con:
            con.execute("UPDATE photos SET brightness=0 WHERE id=1")
            con.execute("UPDATE photos SET brightness=1 WHERE id IN (2,3,4)")
            con.execute("UPDATE photos SET sharp_center=20 WHERE id=4")
            con.execute("UPDATE photos SET sharp_center=99 WHERE id=3")
        query = dict(x="brightness", y="sharpness")
        data = self.get("/api/indepth/xy", **query)
        self.assertCountEqual(data["points"], [[0, 0], [1, 20], [1, 20]])
        self.assertEqual(data["skipped"], 2)
        self.assertEqual(self.get("/api/indepth/xy", **query), data)
        self.assertEqual(self.get("/api/indepth/xy", **query, year=2024),
                         dict(points=[], skipped=0))
        with closing(db_schema.connect(app.DB_PATH)) as con, con:
            con.execute("UPDATE photos SET sharp_edge=0 WHERE id=3")
        self.assertIn([1, 99], self.get("/api/indepth/xy", **query)["points"])
        # Exact EXIF axes map to the same SQL expressions in both modes.
        self.get(x="focal", y="exposure", x_exact=1, y_exact=1)
        self.assertEqual(len(self.get("/api/indepth/xy", x="focal", y="exposure")["points"]), 4)

    def test_xy_colour_keeps_missing_and_zero(self):
        with closing(db_schema.connect(app.DB_PATH)) as con, con:
            con.execute("UPDATE photos SET contrast=0 WHERE id=1")
            con.execute("UPDATE photos SET contrast=.125 WHERE id=2")
        axes = dict(x="exposure", y="focal", year=2025)
        plain = self.get("/api/indepth/xy", **axes)
        colour = self.get("/api/indepth/xy", **axes, z="contrast")
        self.assertEqual(colour["skipped"], plain["skipped"])
        self.assertCountEqual([row[:2] for row in colour["points"]], plain["points"])
        self.assertCountEqual(colour["points"], [[.008, 50, 0], [.009, 50, .125],
                                                 [.009, 50, None], [.004, 35, None]])
        sharp = self.get("/api/indepth/xy", **axes, z="sharpness")
        self.assertCountEqual([row[2] for row in sharp["points"]], [0, 20, None, 40])
        self.assertEqual(self.get("/api/indepth/xy", **axes), plain)

    def test_xy_invalid_axes(self):
        for query in ("x=iso", "x=iso&y=iso", "x=path&y=iso", "x=year&y=brightness",
                      "x=iso&y=brightness&z=filename", "x=taken&y=brightness",
                      "x=iso&y=time_of_day&z=contrast", "x=color&y=iso", "x=iso&y=color"):
            self.assertEqual(self.client.get("/api/indepth/xy?" + query).status_code, 400)

    def test_xy_time_colours_only_use_camera_clock(self):
        options = self.get("/api/indepth/options")
        self.assertEqual({o["key"] for o in options["xyColours"]}, {"time_of_day", "taken", "color"})
        with closing(db_schema.connect(app.DB_PATH)) as con, con:
            con.execute("UPDATE photos SET taken='1970-01-01 00:00:00' WHERE path='1.raw'")
            con.executemany("UPDATE photos SET taken=?,date_src=? WHERE id=?", [
                ("1970-01-01 00:00:00", "exif", 1),
                ("1970-01-02 00:00:00", "exif", 2),
                ("1970-01-02 23:59:59", "exif", 3),
                ("1970-01-02 12:34:56", "file", 4),
            ])
        for key, expected in (("time_of_day", [0, 0, 86399, None]),
                              ("taken", [0, 86400, 172799, None])):
            data = self.get("/api/indepth/xy", x="exposure", y="focal", z=key)
            self.assertCountEqual([row[2] for row in data["points"]], expected)
            self.assertEqual(data["skipped"], 1)

    def test_xy_dominant_colour_uses_measured_swatch(self):
        with closing(db_schema.connect(app.DB_PATH)) as con, con:
            con.executemany("UPDATE photos SET color_hex=? WHERE id=?",
                            [("#000000", 1), ("#eF315B", 2), ("invalid", 3)])
        query = dict(x="exposure", y="focal", z="color")
        data = self.get("/api/indepth/xy", **query)
        self.assertCountEqual(data["points"], [[.008, 50, "#000000"], [.009, 50, "#eF315B"],
                                               [.009, 50, None], [.004, 35, None]])
        self.assertEqual(data["skipped"], 1)
        query["xy_rect"] = "[0.009,0.009,50,50]"
        self.assertEqual(self.get("/api/photos", **query)["total"], 2)

    def test_xyz_requires_three_coordinates_but_not_colour(self):
        with closing(db_schema.connect(app.DB_PATH)) as con, con:
            con.execute("UPDATE photos SET color_hex='#075AA9' WHERE id=2")
        query = dict(x="exposure", y="focal", z="sharpness")
        result = self.get("/api/indepth/xyz", **query)
        self.assertCountEqual(result["points"], [[.008,50,0,None], [.009,50,20,"#075AA9"], [.004,35,40,None]])
        self.assertEqual(result["skipped"], 2)
        self.assertEqual(self.get("/api/indepth/xyz", **query, camera=["Фото % _"])["points"],
                         [[.009,50,20,"#075AA9"]])
        self.assertEqual(len(self.get("/api/indepth/xy", **query)["points"]), 4)
        query["z"] = "time_of_day"
        self.assertEqual(self.get("/api/indepth/xyz", **query)["points"], [[.008,50,43200,None]])
        for z in ("color", "path", "exposure", "focal", None):
            query["z"] = z
            self.assertEqual(self.client.get("/api/indepth/xyz", query_string=query).status_code, 400)

    def test_xy_rectangle_selection(self):
        with closing(db_schema.connect(app.DB_PATH)) as con, con:
            con.execute("UPDATE photos SET brightness=.4231 WHERE id IN (1,2,3,4)")
            con.execute("UPDATE photos SET sharp_center=20 WHERE id=4")
            con.execute("UPDATE photos SET folder='other', year=2024 WHERE id=4")
        query = dict(x="brightness", y="sharpness", xy_rect="[0.4231,0.5,0,20]",
                     year=[2024, 2025])
        photos = self.get("/api/photos", **query, limit=1)
        self.assertEqual(photos["total"], 3)
        self.assertEqual(len(photos["items"]), 1)
        self.assertCountEqual([p["id"] for p in self.get("/api/random", **query)["items"]], [1, 2, 4])
        folders = self.get("/api/folders", **query)["items"]
        self.assertEqual({f["folder"]: f["n"] for f in folders}, {"archive": 2, "other": 1})
        self.assertEqual(self.get("/api/photos", **query, folder="other")["total"], 1)
        self.assertEqual(self.get("/api/photos", **query, camera=["Фото % _"])["total"], 1)
        paths = self.client.get("/api/export/paths", query_string=query)
        self.assertEqual(paths.data.decode("utf-8-sig").splitlines(), ["Path", "1.jpg", "2.jpg", "4.jpg"])
        # Both overlapping points count even when Z is missing. A NULL axis never matches.
        query.update(xy_rect="[0.4231,0.4231,20,20]", z="contrast")
        self.assertCountEqual([p["id"] for p in self.get("/api/photos", **query)["items"]], [2, 4])
        query.update(x="mean", y="exposure", xy_rect="[15,15,0.009,0.009]")
        self.assertEqual([p["id"] for p in self.get("/api/photos", **query)["items"]], [2])
        query.update(xy_rect="[15,15,0.009000001,0.01]")
        self.assertEqual(self.get("/api/photos", **query)["total"], 0)

    def test_invalid_xy_rectangle(self):
        query = dict(x="brightness", y="sharpness")
        for rect in ("bad", "null", "[]", "[0,1,2]", "[0,1,2,3,4]", "[0,1,2,true]",
                     '[0,1,2,"3"]', "[0,1,2,NaN]", "[0,1,2,1e999]", "[1,0,2,3]", "[0,1,3,2]"):
            self.assertEqual(self.client.get("/api/photos", query_string=dict(query, xy_rect=rect)).status_code, 400)
        for extra in (dict(x="path"), dict(y="brightness"), dict(cell="[0,0]")):
            args = dict(query, xy_rect="[0,1,2,3]", **extra)
            self.assertEqual(self.client.get("/api/export/paths", query_string=args).status_code, 400)

    def test_metrics_and_revision(self):
        args = dict(x="exposure", y="focal")
        data = self.get(**args)
        self.assertEqual(len(data["cells"]), 3)
        d = next(c for c in data["cells"] if c["count"] == 3)
        self.assertEqual((d["good"], d["bad"], d["rated"]), (1, 1, 2))
        self.assertEqual((d["sharpness"], d["centre"], d["edges"], d["sharpness_n"]), (10, 5, 10, 2))
        self.assertEqual((d["mean"], d["mean_n"]), (7.5, 2))
        self.assertEqual(data["total"]["count"], 5)
        self.assertEqual(data["total"]["sharpness"], 20)
        self.assertEqual(data["total"]["bytes"], 150)
        self.assertEqual(data["total"]["size"], 30)
        self.assertEqual(data["total"]["great"], 1)
        self.assertIsNone(data["x"][-1]["total"]["sharpness"])
        self.assertEqual(self.get(**args), data)
        self.assertEqual(self.client.post("/api/mark/1?value=5").status_code, 200)
        self.assertEqual(self.get(**args)["total"]["good"], 3)

    def test_every_axis_matches_selection(self):
        options = self.get("/api/indepth/options")
        axes = [item["key"] for group in options["groups"] for item in group["axes"]]
        self.assertEqual(len(axes), 22)
        self.assertEqual(set(axes), set(app.INDEPTH_COLUMNS))
        for key in axes:
            with self.subTest(key=key):
                query = dict(x=key, y="year" if key != "year" else "month")
                data = self.get(**query)
                found = []
                for item in data["cells"]:
                    cell = json.dumps([item["x"], item["y"]])
                    photos = self.get("/api/photos", **query, cell=cell)
                    self.assertEqual(item["count"], photos["total"])
                    found.extend(p["id"] for p in photos["items"])
                self.assertEqual(sorted(found), [1, 2, 3, 4, 5])

    def test_exact_and_export(self):
        query = dict(x="exposure", y="focal", x_exact=1, y_exact=1)
        data = self.get(**query)
        self.assertEqual([item["key"] for item in data["x"]], [.004, .008, .009, None])
        self.assertEqual(data["x"][1]["label"], "1/125 s")
        self.assertEqual(data["x"][1]["total"]["sharpness"], 0)
        query["cell"] = json.dumps([.009, 50])
        self.assertEqual(self.get("/api/folders", **query)["items"][0]["n"], 2)
        self.assertEqual(sorted(p["id"] for p in self.get("/api/random", **query)["items"]), [2, 3])
        self.assertEqual(self.get("/api/photos", **query, folder="elsewhere")["total"], 0)
        response = self.client.get("/api/export/paths", query_string=query)
        paths = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(paths, [["Path"], ["2.jpg"], ["3.jpg"]])

    def test_multiselect_filters_and_selection(self):
        axes = dict(x="year", y="month")
        self.get("/api/indepth/options")
        with closing(db_schema.connect(app.DB_PATH)) as con, con:
            con.executemany("UPDATE photos SET year=?,brand=?,camera=?,lens=? WHERE id=?", [
                (2021, "A", "A1", "Wide, 24", 1),
                (2022, "B", "Фото % _", "Prime", 2),
                (2021, "A", "A1", "Tele", 3),
                (2023, "B", "B1", "Prime", 4),
            ])
        options = self.get("/api/indepth/options")
        choices = options["filters"]
        keys = {group["key"]: [item["k"] for item in group["items"]] for group in choices}
        combinations = [tuple(group["items"][index]["k"] for group, index in zip(choices, row))
                        for row in options["combinations"]]
        self.assertCountEqual(combinations, [
            ("2021", "A", "A1", "Wide, 24"), ("2021", "A", "A1", "Tele"),
            ("2022", "B", "Фото % _", "Prime"), ("2023", "B", "B1", "Prime"),
            ("2025", app.NONE_KEY, app.NONE_KEY, app.NONE_KEY),
        ])
        self.assertEqual(keys["year"], ["2025", "2023", "2022", "2021"])
        self.assertEqual(keys["brand"], ["A", "B", app.NONE_KEY])
        self.assertIn("Фото % _", keys["camera"])
        self.assertIn("Wide, 24", keys["lens"])
        self.assertEqual(self.get(**axes)["total"]["count"], 5)
        q = dict(**axes, year=[2021, 2022], brand=["A", "B"], camera=["A1", "Фото % _"],
                 lens=["Wide, 24", "Prime"])
        data = self.get(**q)
        self.assertEqual([x["key"] for x in data["x"]], [2021, 2022])
        self.assertEqual(data["total"]["count"], 2)
        self.assertEqual(data["total"]["sharpness"], 10)
        cell = dict(**q, cell="[2021,2]")
        self.assertEqual(self.get("/api/photos", **cell)["total"], 1)
        self.assertEqual(self.get("/api/folders", **cell)["items"][0]["n"], 1)
        self.assertEqual(self.get("/api/random", **cell)["items"][0]["id"], 1)
        export = self.client.get("/api/export/paths", query_string=cell)
        self.assertEqual(export.data.decode("utf-8-sig").splitlines(), ["Path", "1.jpg"])
        self.assertEqual(self.get(**axes, brand="A", lens="Prime")["total"]["count"], 0)
        self.assertEqual(self.get(**axes, camera=[app.NONE_KEY, "A1"])["total"]["count"], 3)
        self.assertEqual(self.get(**axes)["total"]["count"], 5)

    def test_invalid_queries(self):
        for q in ["x=year", "x=year&y=year", "x=filename&y=lens", "x=year&y=lens&x_exact=1"]:
            self.assertEqual(self.client.get("/api/indepth/heatmap?" + q).status_code, 400)
        for cell in ["bad", "[]", "[1,{}]", "[true,1]", "[1,1e99]"]:
            r = self.client.get("/api/photos", query_string=dict(x="iso", y="month", cell=cell))
            self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
