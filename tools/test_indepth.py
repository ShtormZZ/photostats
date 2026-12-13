# PhotoArchiveMax — statistics for a personal photo archive
# Copyright (C) 2026 Sergey Inyutin
# SPDX-License-Identifier: AGPL-3.0-only
"""Heatmap aggregation and Selection parity on a disposable catalogue."""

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
