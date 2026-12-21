# -*- coding: utf-8 -*-
# PhotoArchiveMax — statistics for a personal photo archive
# Copyright (C) 2026 Sergey Inyutin
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU Affero General Public License, version 3, as published by
# the Free Software Foundation. See LICENSE for the full text.
# Commercial licensing is available — see COMMERCIAL.md.
# SPDX-License-Identifier: AGPL-3.0-only
"""
app.py — the photo archive statistics, viewed in a browser.

Running it:
    python app.py                 (opens http://127.0.0.1:5577)
    python app.py --db photos.db --port 5577 --no-browser
"""

import argparse
import datetime
import io
import ipaddress
import json
import math
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import webbrowser
from array import array
from collections import OrderedDict
from contextlib import closing, contextmanager, nullcontext
from functools import cache
from hashlib import blake2s, md5

from flask import (Flask, Response, abort, g, jsonify, redirect, render_template, request, send_file,
                   send_from_directory, session)
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import HTTPException
from werkzeug.serving import BaseWSGIServer, WSGIRequestHandler

import db_schema
import dupkey
import jobs
import raw_pairs
import tags

try:
    from version import VERSION
except ImportError:          # the file was copied without version.py
    VERSION = "unknown"

APP_DIR = os.path.dirname(os.path.abspath(__file__))


class TimedRequestHandler(WSGIRequestHandler):
    """Include server response time in the log the launcher already displays."""

    def handle_one_request(self):
        # A handler belongs to one connection; reset for every request so that
        # neither concurrent requests nor a reused connection share a timer.
        self._request_started = time.perf_counter()
        return super().handle_one_request()

    def log_request(self, code="-", size="-"):
        # Werkzeug logs when it starts sending the response headers, before
        # transferring the body. Large downloads must not inflate this time.
        elapsed_ms = (time.perf_counter() - self._request_started) * 1000
        super().log_request(code, f"{size} {elapsed_ms:.1f} ms")


def resolve_web_dir():
    """index.html is looked for in web\\, and next to app.py if it was moved."""
    for d in (os.path.join(APP_DIR, "web"), APP_DIR):
        if os.path.isfile(os.path.join(d, "index.html")):
            return d
    return None


WEB_DIR = resolve_web_dir()
CACHE_DIR = os.path.join(APP_DIR, "cache", "thumbs")
THUMB_RECIPE_VERSION = 1
THUMB_IMMUTABLE_AGE = 365 * 24 * 60 * 60
thumbnail_reads = {}
NONE_KEY = tags.UNTAGGED_KEY
NONE_LABEL = "not specified"

app = Flask(__name__, static_folder=None, template_folder=WEB_DIR)
app.config.update(SECRET_KEY=secrets.token_bytes(32), SESSION_COOKIE_NAME="photostats_session",
                  SESSION_COOKIE_SAMESITE="Strict")
DB_PATH = os.path.join(APP_DIR, "photos.db")

# The timeline is built as an unbroken run of months, so one photo with a
# broken date stretches the strip over decades of empty cells. Months outside
# this range stay out of the strip — but the photos themselves are not lost and
# are reachable from a link of their own in the card.
MIN_YEAR = 1990

# Whether the server was started on the loopback address. Set in main(). When it
# was not, the interface is open to the local network, and the file actions
# below are switched off for everyone — see files_here().
LOOPBACK_ONLY = True


@app.errorhandler(HTTPException)
def api_http_error(error):
    if not request.path.startswith("/api/"):
        return error
    response = error.get_response()
    message = error.name if response.status_code >= 500 else error.description
    response.set_data(app.json.dumps({"ok": False, "error": message}))
    response.mimetype = "application/json"
    if request.endpoint == "api_thumb":
        response.cache_control.no_store = True
    return response


def is_loopback(addr):
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return addr == "localhost"


def files_here():
    """May this request open files on the computer the server runs on?

    "Show in explorer" and "Open file" act on this machine, not on the one
    holding the browser: pressed from a tablet on the sofa, they would throw a
    window open on a desk nobody is sitting at — or in front of whoever is. So
    they need both: a server that listens on loopback only, and a request that
    came from loopback. The second alone would do today; the first is there so
    that a server opened to the network never starts a program on request,
    whatever address a request appears to come from.
    """
    return LOOPBACK_ONLY and is_loopback(request.remote_addr or "")


FILES_REFUSED = ("Opening files works only on the computer running PhotoArchiveMax, "
                 "and only while network access is off")


def year_range():
    return MIN_YEAR, datetime.date.today().year + 1

MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]

# ordered by the spectrum, not by count: the card reads as a palette
COLOR_ORDER = ["red", "orange", "brown", "yellow", "green",
               "cyan", "blue", "violet", "white", "gray", "black"]
COLOR_UNKNOWN = "unknown"
COLOR_MIXED = "mixed"
# If the largest colour group holds less than this share of the frame, no colour
# dominates — such a photo counts as mixed. The threshold applies in the query,
# so it can be changed without re-analysing the archive.
MIXED_MAX = 0.25
COLOR_SWATCH = {
    "red": "#C8342E", "orange": "#E08A2B", "brown": "#8A5A3B",
    "yellow": "#DFC732",
    "green": "#4A9E4E", "cyan": "#4FB3C8", "blue": "#3A5BC7",
    "violet": "#8A55B8", "white": "#EFEDE8", "gray": "#8B8598",
    "black": "#242229", COLOR_UNKNOWN: "#3A3745",
    COLOR_MIXED: ("linear-gradient(135deg,#C8342E,#E08A2B,#DFC732,#4A9E4E,"
                  "#4FB3C8,#3A5BC7,#8A55B8)"),
}

MB = 1024 * 1024
BIG = 10 ** 12

FOCAL_BUCKETS = [
    (0, 15, "under 15 mm"), (15, 21, "15–20 mm"), (21, 25, "21–24 mm"),
    (25, 29, "25–28 mm"), (29, 36, "29–35 mm"), (36, 51, "36–50 mm"),
    (51, 71, "51–70 mm"), (71, 86, "71–85 mm"), (86, 106, "86–105 mm"),
    (106, 136, "106–135 mm"), (136, 201, "136–200 mm"), (201, 301, "201–300 mm"),
    (301, 401, "301–400 mm"), (401, 601, "401–600 mm"), (601, BIG, "over 600 mm"),
]

APERTURE_BUCKETS = [
    (0, 1.5, "f/1.4 and faster"), (1.5, 2.1, "f/1.6 – f/2.0"),
    (2.1, 3.0, "f/2.2 – f/2.8"), (3.0, 4.3, "f/3.2 – f/4.0"),
    (4.3, 6.0, "f/4.5 – f/5.6"), (6.0, 8.5, "f/6.3 – f/8.0"),
    (8.5, 12, "f/9 – f/11"), (12, 17, "f/13 – f/16"),
    (17, 24, "f/18 – f/22"), (24, BIG, "f/25 and smaller"),
]

# ranges include the left edge: 1/125 falls into "1/125 – 1/60"
EXPOSURE_BUCKETS = [
    (0, 0.00025, "faster than 1/4000"), (0.00025, 0.001, "1/4000 – 1/1000"),
    (0.001, 0.002, "1/1000 – 1/500"), (0.002, 0.004, "1/500 – 1/250"),
    (0.004, 0.008, "1/250 – 1/125"), (0.008, 0.0167, "1/125 – 1/60"),
    (0.0167, 0.0667, "1/60 – 1/15"), (0.0667, 0.25, "1/15 – 1/4"),
    (0.25, 1, "1/4 – 1 s"), (1, 4, "1 – 4 s"), (4, 30, "4 – 30 s"),
    (30, BIG, "30 s and longer"),
]

ISO_BUCKETS = [
    (0, 125, "up to ISO 100"), (125, 250, "ISO 125 – 200"),
    (250, 500, "ISO 250 – 400"), (500, 1000, "ISO 500 – 800"),
    (1000, 2000, "ISO 1000 – 1600"), (2000, 4000, "ISO 2000 – 3200"),
    (4000, 8000, "ISO 4000 – 6400"), (8000, 25601, "ISO 8000 – 25600"),
    (25601, BIG, "over ISO 25600"),
]

SIZE_BUCKETS = [
    (0, MB // 2, "under 0.5 MB"), (MB // 2, MB, "0.5 – 1 MB"),
    (MB, 2 * MB, "1 – 2 MB"), (2 * MB, 4 * MB, "2 – 4 MB"),
    (4 * MB, 8 * MB, "4 – 8 MB"), (8 * MB, 16 * MB, "8 – 16 MB"),
    (16 * MB, 32 * MB, "16 – 32 MB"), (32 * MB, 64 * MB, "32 – 64 MB"),
    (64 * MB, BIG, "over 64 MB"),
]

BRIGHTNESS_BUCKETS = [
    (0, 0.10, "very dark"), (0.10, 0.22, "dark"),
    (0.22, 0.36, "subdued"), (0.36, 0.52, "medium"),
    (0.52, 0.68, "light"), (0.68, 1.01, "very light"),
]

CONTRAST_BUCKETS = [
    (0, 0.08, "flat"), (0.08, 0.14, "low"), (0.14, 0.20, "moderate"),
    (0.20, 0.27, "pronounced"), (0.27, 1.01, "high"),
]

# Sharpness is the RMS of the Laplacian at 1500 px (scan.py:sharpness()), a
# number with no natural scale. These bounds are the quintiles of the centre
# measure over 400 random frames of a real 130 000-photo archive — 12.5, 22.9,
# 37.2 and 55.5, rounded — so each band started out as a fifth of that archive.
# A starting point to be tuned by eye, and tuning needs no re-scan: the bands
# are applied in the query. The same bounds serve the edges, so that "soft"
# means the same thing on both panels and the two can be compared.
SHARP_BUCKETS = [
    (0, 12, "very soft"), (12, 23, "soft"), (23, 37, "medium"),
    (37, 55, "sharp"), (55, BIG, "very sharp"),
]
SHARP_BANDS = [{"k": f"{lo}-{hi}", "l": label} for lo, hi, label in SHARP_BUCKETS]
SHARP_SOFT = 12       # below this, in both regions, a photo is soft throughout
# One region counts as softer than the other when its measure is under this
# share of the other's. Edges under half the centre was a tenth of the sample
# — a subject in focus against a background that is not.
FOCUS_RATIO = 0.5

# The rule itself is in dupkey.py: the folder check in scan.py uses the same one,
# and those two answers must not drift apart. Only the per-request cache is here.


def sig_ready(con=None):
    """Check once per request, using the caller's snapshot when supplied."""
    cached = g.get("sig_ready")
    if cached is None or cached[0] is not con:
        with (closing(db()) if con is None else nullcontext(con)) as reader:
            cached = con, dupkey.sigs_complete(reader, visible_only=True)
        g.sig_ready = cached
    return cached[1]


def name_key(alias=""):
    return dupkey.name_key(alias)


def dup_key(alias="", *, con=None):
    return dupkey.dup_key(alias, sig_ready(con))


def dup_exists(con=None):
    k = dup_key(con=con)
    return (f"{k} IN (SELECT {k} FROM visible_photos AS photos "
            "GROUP BY 1 HAVING COUNT(*) > 1)")


# One rating, two columns behind it. `rating` is what the scanner read out of
# EXIF and rewrites on every pass; `mark` is what you set here and nothing else
# ever writes. Your mark wins where there is one, so rating a photo in the
# interface replaces what the camera said without destroying it — clear the mark
# and the camera's stars come back.
#
# The two could not be one column. The scanner updates every column it owns from
# the file, so a shared one would lose your marks the first time EXIF_VERSION
# changed and the archive re-read itself.
MARK_BAD = "bad"
MARK_GREAT = "great"
MARKS = {"1", "2", "3", "4", "5", MARK_BAD, MARK_GREAT}
# Best first: this is the order the panel lists them in, not the order of counts.
RATING_ORDER = [MARK_GREAT, "5", "4", "3", "2", "1", MARK_BAD]
RATING_LABELS = {MARK_GREAT: "5+", MARK_BAD: "✗ bad"}


def rating_key():
    return db_schema.rating_key()


def rating_rank():
    """The same rating as a number, so ORDER BY puts 5+ above 5 and bad below 1."""
    k = rating_key()
    return (f"CASE WHEN {k} IS NULL THEN -1 WHEN {k} = '{MARK_GREAT}' THEN 6 "
            f"WHEN {k} = '{MARK_BAD}' THEN 0 ELSE CAST({k} AS INTEGER) END")


def rating_label(v):
    return RATING_LABELS.get(v) or "★" * int(v)


# Tags sit in photo_tags, one row per tag per photo — the rule and the schema are
# in tags.py. The filters below are plain SQL over unqualified column names, so
# they drop into a WHERE built for `photos` without a join or an alias.


def has_tag(n):
    return (f"photos.id IN (SELECT photo_id FROM photo_tags "
            f"WHERE tag IN ({','.join('?' * n)}))")


UNTAGGED = "photos.id NOT IN (SELECT photo_id FROM photo_tags)"

# The tags of one photo, for the list and the card. group_concat has no defined
# order of its own, so the sort happens in a subquery — otherwise the chips
# reshuffle between two requests for no reason the reader can see. A comma is
# safe as the separator because tags cannot contain commas.
TAG_COL = ("(SELECT group_concat(tag) FROM (SELECT tag FROM photo_tags"
           " WHERE photo_id = photos.id ORDER BY tag)) AS tags")


# Derived dimensions: the value is worked out from the numbers in the query
# itself, so the thresholds can be changed here without re-analysing the archive.
DERIVED_DIMS = {
    "tone": ("chroma", [
        ("colour", "chroma >= 0.02"),
        ("black & white", "chroma < 0.02"),
    ]),
    "clipping": ("clip_hi", [
        ("no loss", "clip_hi < 0.005 AND clip_lo < 0.02"),
        ("blown highlights", "clip_hi >= 0.005 AND clip_lo < 0.02"),
        ("crushed shadows", "clip_hi < 0.005 AND clip_lo >= 0.02"),
        ("both ends", "clip_hi >= 0.005 AND clip_lo >= 0.02"),
    ]),
    # The centre against the rest of the frame. Every condition stands on its
    # own — a filter uses one at a time, not in order — so they are written to
    # exclude one another rather than relying on the CASE that counts them.
    # "Edges sharper" is usually a missed focus, but not always: a
    # landscape with plain sky in the middle reads the same way.
    "focus": ("sharp_center", [
        ("soft throughout",
         f"MAX(sharp_center, sharp_edge) < {SHARP_SOFT}"),
        ("centre sharper",
         f"MAX(sharp_center, sharp_edge) >= {SHARP_SOFT}"
         f" AND sharp_edge < sharp_center * {FOCUS_RATIO}"),
        ("edges sharper",
         f"MAX(sharp_center, sharp_edge) >= {SHARP_SOFT}"
         f" AND sharp_center < sharp_edge * {FOCUS_RATIO}"),
        ("evenly sharp",
         f"MAX(sharp_center, sharp_edge) >= {SHARP_SOFT}"
         f" AND sharp_edge >= sharp_center * {FOCUS_RATIO}"
         f" AND sharp_center >= sharp_edge * {FOCUS_RATIO}"),
    ]),
}

# dimension -> (column, ranges). The focal column depends on the 35mm-equivalent toggle.
RANGE_DIMS = {
    "focal": (None, FOCAL_BUCKETS),
    "aperture": ("fnumber", APERTURE_BUCKETS),
    "exposure": ("exposure", EXPOSURE_BUCKETS),
    "iso": ("iso", ISO_BUCKETS),
    "size": ("size", SIZE_BUCKETS),
    "brightness": ("brightness", BRIGHTNESS_BUCKETS),
    "contrast": ("contrast", CONTRAST_BUCKETS),
    "sharp_center": ("sharp_center", SHARP_BUCKETS),
    "sharp_edge": ("sharp_edge", SHARP_BUCKETS),
}


def band_label(col, buckets):
    """The name of the band a value falls in, worked out in the query, so that
    the photo card says what the panels say without knowing the bounds."""
    case = " ".join(f"WHEN {col} < {hi} THEN '{lab}'" for _, hi, lab in buckets)
    return f"CASE WHEN {col} IS NULL THEN NULL {case} END"


def focus_label():
    case = " ".join(f"WHEN {cond} THEN '{name}'"
                    for name, cond in DERIVED_DIMS["focus"][1])
    return f"CASE WHEN sharp_center IS NULL OR sharp_edge IS NULL THEN NULL {case} END"


SHARP_LABEL_COLS = (f"{band_label('sharp_center', SHARP_BUCKETS)} AS sharp_center_l,"
                    f" {band_label('sharp_edge', SHARP_BUCKETS)} AS sharp_edge_l")

# What a photo row carries about sharpness, for the list, the strip and the card.
SHARP_COLS = f"sharp_center, sharp_edge, {SHARP_LABEL_COLS}, {focus_label()} AS focus"


def range_col(key):
    col = RANGE_DIMS[key][0]
    return col or focal_col()


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------


# The server reads the database while the scanner writes to it. Without waiting
# on the lock, nearly half the queries fail with "database is locked" — measured.
BUSY_MS = db_schema.BUSY_MS


def db():
    con = db_schema.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def catalogue_fingerprint(path):
    if path:
        try:
            info = os.stat(path)
        except OSError:
            return None
        if info.st_ino:
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    return None


@contextmanager
def read_snapshot():
    """Read the cache revision and the data in the same SQLite transaction."""
    original_file = catalogue_fingerprint(DB_PATH)
    with closing(db()) as con:
        con.execute("BEGIN")
        try:
            revision, = con.execute("SELECT revision FROM db_state WHERE id = 1").fetchone()
            path = next(row[2] for row in con.execute("PRAGMA database_list") if row[1] == "main")
            # A replacement during open or an unidentified file makes cache reuse unsafe.
            cache_key = ((os.path.normcase(path), original_file, revision)
                         if original_file is not None and original_file == catalogue_fingerprint(path)
                         else None)
            yield con, revision, cache_key
        finally:
            con.rollback()


class LruCache:
    def __init__(self, maxsize):
        self.maxsize = maxsize
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            value = self.entries.get(key)
            if value is not None:
                self.entries.move_to_end(key)
            return value

    def put(self, key, value):
        if key is None:
            return
        with self.lock:
            self.entries[key] = value
            self.entries.move_to_end(key)
            if len(self.entries) > self.maxsize:
                self.entries.popitem(last=False)

    def clear(self):
        with self.lock:
            self.entries.clear()

    def discard(self, key):
        with self.lock:
            self.entries.pop(key, None)


STATS_CACHE = LruCache(64)
INDEPTH_CACHE = LruCache(6)
CATALOGUE_CACHE = LruCache(12)
# Only the last change per browser session. Keep large ID lists off the wire
# and out of the catalogue, and bound storage for closed browser sessions.
TASK_TAG_UNDO = LruCache(16)
TASK_TAG_LOCK = threading.Lock()


def catalogue_count(con, snapshot_key, *, with_geo=False):
    key = (snapshot_key, "with_geo" if with_geo else "all_photos") if snapshot_key else None
    count = CATALOGUE_CACHE.get(key)
    if count is None:
        sql = "SELECT COUNT(*) FROM visible_photos AS photos"
        if with_geo:
            sql += " WHERE lat IS NOT NULL"
        count, = con.execute(sql).fetchone()
        CATALOGUE_CACHE.put(key, count)
    return count


SIMPLE_FILTERS = {
    "year": "year", "ym": "ym", "month": "month", "hour": "hour",
    "brand": "brand", "camera": "camera", "lens": "lens", "ext": "ext",
}


def focal_col():
    return "focal35" if request.args.get("eq") == "1" else "focal"


def day_bounds(value):
    """Half-open timestamp bounds keep day queries on the capture-time index."""
    try:
        day = datetime.date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError
    except (ValueError, TypeError):
        abort(400, description="Expected a date in YYYY-MM-DD format")
    following = ((day + datetime.timedelta(days=1)).isoformat()
                 if day < datetime.date.max else "9999-12-32")
    return value, following


def build_where(skip=None, *, con=None, args=None):
    """Assembles the WHERE from the active filters. skip is the dimension (or
    several) left out, so that a chart does not truncate itself."""
    skips = set()
    if isinstance(skip, str):
        skips = {skip}
    elif skip:
        skips = set(skip)
    if args is None:
        args = request.args

    # Values arrive as repeated parameters (month=9&month=10) rather than a
    # comma-separated list: commas occur in camera and lens names, and in the map
    # bounds a comma separates the coordinates outright.
    clauses, params = [], []
    for key, col in SIMPLE_FILTERS.items():
        vals = args.getlist(key)
        if not vals or key in skips:
            continue
        parts = [f"{col} IS NULL"] if NONE_KEY in vals else []
        present = [v for v in vals if v != NONE_KEY]
        if present:
            parts.append(f"{col} IN ({','.join('?' for _ in present)})")
            params.extend(present)
        clauses.append("(" + " OR ".join(parts) + ")")

    day = args.get("day")
    if day and "day" not in skips:
        lo, hi = day_bounds(day)
        clauses.append("(taken >= ? AND taken < ?)")
        params += [lo, hi]

    for key in RANGE_DIMS:
        vals = args.getlist(key)
        if not vals or key in skips:
            continue
        col = range_col(key)
        parts = []
        for v in vals:
            if v == NONE_KEY:
                parts.append(f"{col} IS NULL")
            else:
                lo, hi = v.split("-")
                parts.append(f"({col} >= ? AND {col} < ?)")
                params += [float(lo), float(hi)]
        clauses.append("(" + " OR ".join(parts) + ")")

    for key in ("color", "color_center"):
        vals = args.getlist(key)
        if vals and key not in skips:
            expr = color_expr(key)
            clauses.append("(" + " OR ".join(f"({expr}) = ?" for _ in vals) + ")")
            params += vals

    for key in list(DERIVED_DIMS) + ["dup"]:
        vals = args.getlist(key)
        if not vals or key in skips:
            continue
        guard, opts = derived_opts(key, con)
        conds = [dict(opts)[v] for v in vals if v in dict(opts)]
        if conds:
            joined = " OR ".join(f"({c})" for c in conds)
            clauses.append(f"({guard} IS NOT NULL AND ({joined}))")

    vals = args.getlist("rating")
    if vals and "rating" not in skips:
        expr = rating_key()
        parts = []
        for v in vals:
            if v == NONE_KEY:
                parts.append(f"{expr} IS NULL")
            else:
                parts.append(f"{expr} = ?")
                params.append(v)
        clauses.append("(" + " OR ".join(parts) + ")")

    vals = args.getlist("tag")
    if vals and "tag" not in skips:
        # Several tags mean "any of these", the way every other panel here reads.
        # Values are normalised on the way in, so a tag typed with a capital or
        # in a decomposed form still matches what is stored. Normalization
        # excludes the reserved untagged key from the IN clause.
        wanted = [t for t in (tags.normalize(v) for v in vals) if t]
        parts = []
        if NONE_KEY in vals:
            parts.append(UNTAGGED)
        if wanted:
            parts.append(has_tag(len(wanted)))
            params += wanted
        if parts:
            clauses.append("(" + " OR ".join(parts) + ")")

    if args.get("baddate") and "baddate" not in skips:
        lo, hi = year_range()
        clauses.append("(year < ? OR year > ?)")
        params += [lo, hi]

    box = args.get("geo")
    if box and "geo" not in skips:
        try:
            s1, w1, n1, e1 = (float(x) for x in box.split(","))
            clauses.append("lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?")
            params += [min(s1, n1), max(s1, n1), min(w1, e1), max(w1, e1)]
        except ValueError:
            pass

    folder = args.get("folder")
    if folder and "folder" not in skips:
        # A directory name can contain SQL wildcards; they must stay literal.
        prefix = os.path.join(folder, "")
        prefix = prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        clauses.append("(folder = ? OR folder LIKE ? ESCAPE '!')")
        params += [folder, prefix + "%"]

    q = args.get("q")
    if q:
        clauses.append("path LIKE ?")
        params.append("%" + q + "%")

    if "xy_rect" in args:
        # All Selection views use the original units, even for zoomed or log axes.
        if "cell" in args or len(args.getlist("xy_rect")) != 1:
            abort(400, description="Choose one In-depth selection")
        try:
            bounds = json.loads(args["xy_rect"])
            if (not isinstance(bounds, list) or len(bounds) != 4
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in bounds)
                    or bounds[0] > bounds[1] or bounds[2] > bounds[3]):
                raise ValueError
        except (ValueError, OverflowError, RecursionError):
            abort(400, description="Invalid XY selection bounds")
        for _, expr in indepth_xy_axes(args)[:2]:
            clauses.append(f"({expr}) BETWEEN ? AND ?")
        params.extend(map(float, bounds))

    if "cell" in args:
        # All Selection views, including the path export, use the very same
        # expressions and typed keys as GROUP BY. IS also matches the NULL bin.
        axes = indepth_axes(args)
        try:
            keys = json.loads(args["cell"])
        except (ValueError, RecursionError):
            abort(400, description="Invalid heatmap cell")
        if not isinstance(keys, list) or len(keys) != 2:
            abort(400, description="Expected two heatmap keys")
        for (_, expr), key in zip(axes, keys):
            if key is not None and not (isinstance(key, str) or
                                        type(key) in (int, float) and -2**63 <= key < 2**63):
                abort(400, description="Invalid heatmap key")
            clauses.append(f"({expr}) IS ?")
            params.append(key)

    return ("WHERE " + " AND ".join(clauses) if clauses else ""), params


def counts(con, col, skip, labeller=None, order="cnt", limit=None):
    where, params = build_where(skip=skip, con=con)
    sql = (f"SELECT {col} AS k, COUNT(*) AS cnt FROM visible_photos AS photos {where} "
           f"GROUP BY {col} ORDER BY " +
           ("cnt DESC" if order == "cnt" else f"{col} ASC"))
    if limit:
        sql += f" LIMIT {int(limit)}"
    out = []
    for r in con.execute(sql, params):
        k = r["k"]
        key = NONE_KEY if k is None else str(k)
        label = NONE_LABEL if k is None else (labeller(k) if labeller else str(k))
        out.append({"k": key, "l": label, "v": r["cnt"]})
    return out


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------


def rating_counts(con):
    """Best first, and only what carries a rating.

    The unrated are left out of the panel. In any archive they are most of it,
    and a bar for them set the scale for the rest: five stars against forty
    thousand unrated is a line a pixel wide, which is the one thing the panel is
    there to show. The selection is still there for anyone who wants it —
    `rating=__none__` asks for it.
    """
    items = [it for it in counts(con, rating_key(), skip="rating",
                                 labeller=rating_label)
             if it["k"] != NONE_KEY]
    rank = {k: i for i, k in enumerate(RATING_ORDER)}
    items.sort(key=lambda it: rank.get(it["k"], len(rank)))
    return items


def tag_counts(con):
    """The tags panel: how many photos of the selection carry each tag.

    The only count in the program that is not a GROUP BY over `photos`: one photo
    can have several tags, so the rows being counted are the tags. Photos with
    no tag are not one of them, for the reason rating_counts() gives — they are
    the bulk of an archive being tagged, and a bar for them leaves every real tag
    too short to compare. `tag=__none__` still selects them.
    """
    where, params = build_where(skip="tag", con=con)
    # Hidden RAW annotations stay on their files, but must not enter either
    # filtered counts or the unfiltered tag vocabulary.
    counted = (f"SELECT t.tag AS k, COUNT(*) AS cnt FROM photo_tags t"
               f" JOIN visible_photos AS photos ON photos.id = t.photo_id {where}")
    rows = con.execute(f"{counted} GROUP BY k ORDER BY cnt DESC, k", params).fetchall()
    return [{"k": r["k"], "l": r["k"], "v": r["cnt"]} for r in rows]


def bucket_counts(con, key):
    """Sorts values into ranges in one query, without pulling the rows out."""
    col = range_col(key)
    buckets = RANGE_DIMS[key][1]
    case = " ".join([f"WHEN {col} IS NULL THEN '{NONE_KEY}'"] +
                    [f"WHEN {col} < {hi} THEN '{lo}-{hi}'" for lo, hi, _ in buckets])
    expr = f"CASE {case} ELSE '{NONE_KEY}' END"
    where, params = build_where(skip=key, con=con)
    got = dict(con.execute(f"SELECT {expr} AS k, COUNT(*) FROM visible_photos AS photos {where} "
                           f"GROUP BY k", params).fetchall())
    out = [{"k": f"{lo}-{hi}", "l": lab, "v": got.get(f"{lo}-{hi}", 0)}
           for lo, hi, lab in buckets]
    out = [b for b in out if b["v"]]
    if got.get(NONE_KEY):
        out.append({"k": NONE_KEY, "l": NONE_LABEL, "v": got[NONE_KEY]})
    return out


def derived_opts(key, con=None):
    """The duplicate rule depends on whether signatures have been computed, so it
    is assembled per request rather than once at startup."""
    if key == "dup":
        exists = dup_exists(con)
        return "filename", [("has duplicates", exists), ("no duplicates", "NOT " + exists)]
    return DERIVED_DIMS[key]


def derived_counts(con, key):
    guard, opts = derived_opts(key, con)
    if key == "dup":
        # One membership test also preserves NULL when the duplicate key is unknown.
        (duplicate_label, has_duplicates), (unique_label, _) = opts
        expr = (f"CASE WHEN {guard} IS NOT NULL THEN CASE ({has_duplicates}) "
                f"WHEN 1 THEN '{duplicate_label}' WHEN 0 THEN '{unique_label}' END END")
    else:
        case = " ".join(f"WHEN {cond} THEN '{name}'" for name, cond in opts)
        expr = f"CASE WHEN {guard} IS NULL THEN NULL {case} END"
    where, params = build_where(skip=key, con=con)
    got = dict(con.execute(f"SELECT {expr} AS k, COUNT(*) FROM visible_photos AS photos {where} "
                           f"GROUP BY k", params).fetchall())
    got.pop(None, None)
    return [{"k": n, "l": n, "v": got[n]} for n, _ in opts if got.get(n)]


def color_expr(col="color"):
    """The colour group, corrected for dominance — one definition serving both the
    counting and the filtering. col: color or color_center."""
    return (f"CASE WHEN {col} IS NULL THEN NULL "
            f"WHEN {col}_share < {MIXED_MAX} THEN '{COLOR_MIXED}' "
            f"ELSE {col} END")


def color_counts(con, col="color"):
    where, params = build_where(skip=col, con=con)
    got = dict(con.execute(f"SELECT {color_expr(col)} AS k, COUNT(*) FROM visible_photos AS photos "
                           f"{where} GROUP BY k", params).fetchall())
    got.pop(None, None)                    # NULL — the photo has not been analysed yet
    order = COLOR_ORDER + [COLOR_MIXED, COLOR_UNKNOWN]
    return [{"k": n, "l": n, "v": got[n], "c": COLOR_SWATCH[n]}
            for n in order if got.get(n)]


# In-depth has its own filters. A dimension maps to a trusted
# expression, with optional Statistics ranges and a natural display order.
INDEPTH_GROUPS = {
    "Time": {"year": "Year", "month": "Month", "hour": "Hour", "weekday": "Day of week"},
    "Equipment": {"brand": "Camera brand", "camera": "Camera model", "lens": "Lens"},
    "Exposure": {"exposure": "Shutter speed", "aperture": "Aperture", "iso": "ISO",
                 "focal": "Focal length", "focal35": "Focal length (35 mm)"},
    "Image": {"color": "Dominant colour", "color_center": "Centre colour",
              "brightness": "Brightness", "contrast": "Contrast", "sharp_center": "Centre sharpness",
              "sharp_edge": "Edge sharpness", "focus": "Focus"},
    "Other": {"rating": "Rating", "size": "File size", "ext": "File format"},
}
INDEPTH_EXACT = tuple(INDEPTH_GROUPS["Exposure"])
INDEPTH_FILTERS = ("year", *INDEPTH_GROUPS["Equipment"])
INDEPTH_COLUMNS = {
    **{key: col for key, col in SIMPLE_FILTERS.items() if key != "ym"},
    **{key: col for key, (col, _) in RANGE_DIMS.items()},
    "focal": "focal", "focal35": "focal35",
    "weekday": "weekday",
    "color": color_expr(), "color_center": color_expr("color_center"),
    "focus": focus_label(), "rating": rating_key(),
}
INDEPTH_RANGES = {key: bands for key, (_, bands) in RANGE_DIMS.items()}
INDEPTH_RANGES["focal35"] = FOCAL_BUCKETS


def indepth_axes(args):
    axes = []
    for axis in ("x", "y"):
        key = args.get(axis)
        exact = args.get(axis + "_exact", "0")
        if (key not in INDEPTH_COLUMNS or exact not in ("0", "1")
                or exact == "1" and key not in INDEPTH_EXACT):
            abort(400, description="Invalid heatmap axis or grouping")
        expr = INDEPTH_COLUMNS[key]
        if key in INDEPTH_RANGES and exact == "0":
            expr = band_label(expr, INDEPTH_RANGES[key])
        axes.append((key, expr))
    if axes[0][0] == axes[1][0]:
        abort(400, description="Choose two different axes")
    return axes


def indepth_labels(key, values):
    order = []
    if key in INDEPTH_RANGES:
        order = [label for _, _, label in INDEPTH_RANGES[key]]
    elif key == "rating":
        order = RATING_ORDER
    elif key in ("color", "color_center"):
        order = COLOR_ORDER + [COLOR_MIXED, COLOR_UNKNOWN]
    ranks = {label: i for i, label in enumerate(order)}

    def label(v):
        if v is None:
            return "Unrated" if key == "rating" else NONE_LABEL
        if key == "rating":
            return rating_label(v)
        if key == "weekday":
            return ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")[v]
        if key == "month" and 1 <= v <= 12:
            return MONTH_NAMES[v - 1]
        if key == "hour":
            return f"{v:02d}:00"
        if key == "ext":
            return v.upper()
        if isinstance(v, (int, float)):
            number = str(int(v)) if int(v) == v else str(v)
            if key == "exposure":
                if 0 < v < 1 and round(1 / v) * v == 1:
                    return f"1/{round(1 / v)} s"
                return number + " s"
            if key == "aperture":
                return "f/" + number
            if key in ("focal", "focal35"):
                return number + " mm"
        return str(v)

    def sort_key(v):
        return (v is None, ranks.get(v, len(order)), str(v).casefold() if isinstance(v, str) else v)

    return [{"key": v, "label": label(v)} for v in sorted(values, key=sort_key)]


# Keep sums and sample counts until the row, column and grand totals have
# been accumulated. Averages of averages would overweight small cells.
INDEPTH_MEANS = {
    "sharpness": "MAX(sharp_center, sharp_edge)", "mean": "(sharp_center + sharp_edge) / 2.0",
    "centre": "sharp_center",
    "edges": "sharp_edge", "brightness": "brightness", "contrast": "contrast", "size": "size",
}

XY_AXES = {
    "brightness": "Brightness", "contrast": "Contrast", "sharpness": "Sharpness",
    "mean": "Sharpness · centre and edges", "sharp_center": "Centre sharpness",
    "sharp_edge": "Edge sharpness", **INDEPTH_GROUPS["Exposure"],
}

# Use the camera clock as recorded. SQLite's numeric timestamp is a scale
# for the plot, with no conversion to the viewer's time zone.
XY_EXTRA_COLOURS = {
    "time_of_day": ("Time of day", "CASE WHEN date_src='exif' AND length(taken)=19 THEN "
                    "strftime('%H', taken)*3600 + strftime('%M', taken)*60 + strftime('%S', taken) END"),
    "taken": ("Capture date and time", "CASE WHEN date_src='exif' AND length(taken)=19 THEN "
              "CAST(strftime('%s', taken) AS INTEGER) END"),
    "color": (INDEPTH_GROUPS["Image"]["color"], "color_hex"),
}
XY_HEX = re.compile(r"#[0-9A-Fa-f]{6}")


def indepth_xy_data(con, axes, filters):
    where, params = build_where(con=con, args=MultiDict(filters))
    columns = ", ".join(expr for _, expr in axes)
    rows = con.execute(f"SELECT {columns} FROM visible_photos {where}", params)
    # Keep duplicate coordinates. They contribute separately to density and trend.
    points = []
    skipped = 0

    def measured(value):
        return isinstance(value, (int, float)) and math.isfinite(value)

    spatial = len(axes) == 4
    direct_colour = axes[-1][0] == "color"
    for row in rows:
        x, y = row[0], row[1]
        if not measured(x) or not measured(y) or (spatial and not measured(row[2])):
            skipped += 1
        elif direct_colour:
            shade = row[-1]
            if not isinstance(shade, str) or not XY_HEX.fullmatch(shade):
                shade = None
            points.append((x, y, row[2], shade) if spatial else (x, y, shade))
        elif len(axes) == 3:
            # Colour is optional even when requested. A missing Z must not
            # change the population used to calculate the XY trend.
            points.append((x, y, row[2] if measured(row[2]) else None))
        else:
            points.append((x, y))
    return dict(points=points, skipped=skipped)


def indepth_data(con, axes, filters):
    (x, x_sql), (y, y_sql) = axes
    where, params = build_where(con=con, args=MultiDict(filters))
    rating = rating_key()
    sums = ", ".join(f"SUM({expr}), COUNT({expr})" for expr in INDEPTH_MEANS.values())
    rows = con.execute(
        f"SELECT {x_sql}, {y_sql}, COUNT(*), COUNT({rating}),"
        f" SUM({rating} IN ('great','5','4')), SUM({rating} = 'great'), SUM({rating} = 'bad'),"
        f" {sums} FROM visible_photos {where} GROUP BY 1, 2", params)
    cells, columns, lines = [], {}, {}
    total = [0] * (5 + 2 * len(INDEPTH_MEANS))

    def metrics(values):
        count, rated, good, great, bad = values[:5]
        result = dict(count=count, rated=rated, good=good, great=great, bad=bad)
        for i, name in enumerate(INDEPTH_MEANS):
            amount, n = values[5 + 2*i:7 + 2*i]
            result[name] = amount / n if n else None
            result[name + "_n"] = n
            if name == "size":
                result["bytes"] = amount if n else None
        return result

    for row in rows:
        a, b = row[:2]
        values = [v or 0 for v in row[2:]]
        cells.append(dict(x=a, y=b, **metrics(values)))
        for target in (columns.setdefault(a, [0]*len(total)), lines.setdefault(b, [0]*len(total)), total):
            for i, v in enumerate(values):
                target[i] += v
    xs, ys = indepth_labels(x, columns), indepth_labels(y, lines)
    for labels, groups in ((xs, columns), (ys, lines)):
        for item in labels:
            item["total"] = metrics(groups[item["key"]])
    return dict(x=xs, y=ys, cells=cells, total=metrics(total))


def indepth_choices(con):
    # One row per observed combination, not per photo. Indices into the
    # sorted menus keep repeated camera and lens names out of the payload.
    columns = ", ".join(SIMPLE_FILTERS[field] for field in INDEPTH_FILTERS)
    rows = con.execute(f"SELECT DISTINCT {columns} FROM visible_photos").fetchall()
    choices, indices = [], []
    for i, field in enumerate(INDEPTH_FILTERS):
        items = indepth_labels(field, {row[i] for row in rows})
        if field == "year":
            items.sort(key=lambda item: item["key"] or 0, reverse=True)
        indices.append({item["key"]: j for j, item in enumerate(items)})
        choices.append(dict(key=field, items=[
            dict(k=NONE_KEY if item["key"] is None else str(item["key"]), l=item["label"])
            for item in items]))
    combinations = [[index[row[i]] for i, index in enumerate(indices)] for row in rows]
    return choices, combinations


@app.get("/api/indepth/options")
def indepth_options():
    with read_snapshot() as (con, _, snapshot_key):
        key = (snapshot_key, "indepth_choices") if snapshot_key else None
        cached = CATALOGUE_CACHE.get(key)
        if cached is None:
            cached = indepth_choices(con)
            CATALOGUE_CACHE.put(key, cached)
    choices, combinations = cached
    return jsonify(groups=[dict(name=name, axes=[dict(key=k, label=v) for k, v in group.items()])
                           for name, group in INDEPTH_GROUPS.items()],
                   filters=choices, combinations=combinations,
                   xy=[dict(key=k, label=v) for k, v in XY_AXES.items()],
                   xyColours=[dict(key=k, label=v[0]) for k, v in XY_EXTRA_COLOURS.items()],
                   exact=INDEPTH_EXACT, sharpness=[lo for lo, _, _ in SHARP_BUCKETS],
                   files=files_here(), mixedMax=MIXED_MAX, version=VERSION)


@app.get("/api/indepth/heatmap")
def indepth_heatmap():
    # One sparse response supports all measures and instant value changes.
    return indepth_response(indepth_data, indepth_axes(request.args))


def indepth_xy_axes(args):
    keys = [args.get(axis) for axis in ("x", "y")]
    if any(k not in XY_AXES for k in keys) or keys[0] == keys[1]:
        abort(400, description="Choose two different numeric axes")
    z = args.get("z")
    if z in XY_AXES:
        keys.append(z)
    elif z is not None and z not in XY_EXTRA_COLOURS:
        abort(400, description="Choose a valid colour measure")
    axes = [(k, INDEPTH_MEANS[k] if k in INDEPTH_MEANS else INDEPTH_COLUMNS[k]) for k in keys]
    if z in XY_EXTRA_COLOURS:
        axes.append((z, XY_EXTRA_COLOURS[z][1]))
    return axes


@app.get("/api/indepth/xy")
def indepth_xy():
    return indepth_response(indepth_xy_data, indepth_xy_axes(request.args))


@app.get("/api/indepth/xyz")
def indepth_xyz():
    axes = indepth_xy_axes(request.args)
    if len({key for key, _ in axes}) != 3 or axes[2][0] == "color":
        abort(400, description="Choose three different measurements for the 3D plot")
    # Keep the optional swatch alongside the three required coordinates so
    # switching colour modes never changes the point cloud.
    axes.append(("color", XY_EXTRA_COLOURS["color"][1]))
    return indepth_response(indepth_xy_data, axes)


def indepth_response(build, axes):
    filters = tuple((name, v) for name in INDEPTH_FILTERS
                    for v in sorted(set(request.args.getlist(name))))
    with read_snapshot() as (con, _, snapshot_key):
        key = (snapshot_key, build, tuple(axes), filters) if snapshot_key else None
        body = INDEPTH_CACHE.get(key)
        if body is None:
            data = build(con, axes, filters)
    if body is None:
        body = jsonify(data).get_data()
        if len(body) <= 4 * MB:
            INDEPTH_CACHE.put(key, body)
    return app.response_class(body, mimetype="application/json")


@app.get("/api/db/diagnostics")
def api_db_diagnostics():
    with closing(db()) as con:
        return jsonify(db_schema.diagnostics(con))


@app.get("/api/stats")
def api_stats():
    # Single-valued filters take the first value, so preserve each name's value order.
    filters = tuple(sorted((name, tuple(values)) for name, values in request.args.lists()))
    years = year_range()
    show_files = files_here()
    with read_snapshot() as (con, revision, snapshot_key):
        key = (snapshot_key, filters, years, show_files) if snapshot_key else None
        cached = STATS_CACHE.get(key)
        if cached is None:
            result = stats_data(con, catalogue_count(con, snapshot_key), years, show_files)
    if cached is None:
        body = jsonify(result).get_data()
        etag = f"{revision:x}-{blake2s(body, digest_size=16).hexdigest()}"
        cached = body, etag
        # build_where can also use the year range for its bad-date filter.
        if year_range() == years:
            STATS_CACHE.put(key, cached)
    body, etag = cached
    response = app.response_class(body, mimetype="application/json")
    response.set_etag(etag)
    response.headers["Cache-Control"] = "private, no-cache"
    return response.make_conditional(request.environ)


def stats_data(con, total_all, years, show_files):
    if not total_all:
        return {"empty": True}
    where, params = build_where(con=con)
    total = total_all
    if where:
        total, = con.execute(f"SELECT COUNT(*) FROM visible_photos AS photos {where}", params).fetchone()
    dup_groups, = con.execute(
        f"SELECT COUNT(*) FROM (SELECT {dup_key(con=con)} FROM visible_photos AS photos "
        f"GROUP BY 1 HAVING COUNT(*) > 1)"
    ).fetchone()
    span = con.execute(
        f"SELECT MIN(taken), MAX(taken), MIN(ym), MAX(ym) FROM visible_photos AS photos {where}",
        params).fetchone()
    sized, = con.execute(f"SELECT COALESCE(SUM(size),0) FROM visible_photos AS photos {where}",
                         params).fetchone()

    # timeline: an unbroken run of months with no gaps
    raw = {i["k"]: i["v"] for i in counts(con, "ym", skip=("ym", "year", "baddate"),
                                          order="key") if i["k"] != NONE_KEY}
    lo_year, hi_year = years
    inside = {k: v for k, v in raw.items() if lo_year <= int(k[:4]) <= hi_year}
    outliers = sum(v for k, v in raw.items() if k not in inside)
    if not inside:                 # the whole archive is outside the range — show it as is
        inside, outliers = raw, 0

    timeline = []
    if inside:
        y0, m0 = (int(x) for x in min(inside).split("-"))
        y1, m1 = (int(x) for x in max(inside).split("-"))
        y, m = y0, m0
        while (y, m) <= (y1, m1):
            key = f"{y:04d}-{m:02d}"
            timeline.append({"k": key, "l": f"{MONTH_NAMES[m-1]} {y}",
                             "v": inside.get(key, 0)})
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)

    # hours: always 0…23
    hours_raw = {int(i["k"]): i["v"] for i in counts(con, "hour", skip="hour", order="key")
                 if i["k"] != NONE_KEY}
    hours = [{"k": str(h), "l": f"{h:02d}:00", "v": hours_raw.get(h, 0)} for h in range(24)]

    # months of the year: always 12
    mon_raw = {int(i["k"]): i["v"] for i in counts(con, "month", skip="month", order="key")
               if i["k"] != NONE_KEY}
    months = [{"k": str(m), "l": MONTH_NAMES[m - 1], "v": mon_raw.get(m, 0)}
              for m in range(1, 13)]

    return {
        "empty": False,
        "total": total,
        "totalAll": total_all,
        "bytes": sized,
        "first": span[0], "last": span[1],
        "outliers": outliers,
        "version": VERSION,
        # the page hides the file buttons by this; the server refuses them anyway
        "files": show_files,
        "mixedMax": MIXED_MAX,
        "dupGroups": dup_groups,
        "dupRule": dupkey.rule_name(sig_ready(con)),
        "yearRange": [lo_year, hi_year],
        "sharpnessBands": SHARP_BANDS,
        "charts": {
            "timeline": timeline,
            "month": months,
            "hour": hours,
            "brand": counts(con, "brand", skip="brand"),
            "camera": counts(con, "camera", skip="camera"),
            "lens": counts(con, "lens", skip="lens"),
            "ext": counts(con, "ext", skip="ext", labeller=lambda v: str(v).upper()),
            "focal": bucket_counts(con, "focal"),
            "aperture": bucket_counts(con, "aperture"),
            "exposure": bucket_counts(con, "exposure"),
            "iso": bucket_counts(con, "iso"),
            "size": bucket_counts(con, "size"),
            "color": color_counts(con),
            "colorCenter": color_counts(con, "color_center"),
            "tone": derived_counts(con, "tone"),
            "brightness": bucket_counts(con, "brightness"),
            "contrast": bucket_counts(con, "contrast"),
            "clipping": derived_counts(con, "clipping"),
            "sharpCenter": bucket_counts(con, "sharp_center"),
            "sharpEdge": bucket_counts(con, "sharp_edge"),
            "focus": derived_counts(con, "focus"),
            "dup": derived_counts(con, "dup"),
            "rating": rating_counts(con),
            "tags": tag_counts(con),
        },
    }


@app.get("/api/timeline")
def api_timeline():
    """The monthly share of the chosen camera or lens.

    The run of months is taken from the whole archive rather than from the years
    the camera itself lived: that shows where it falls in the overall history and
    what came before and after. The share is counted against every photo of that
    month, so a thin month does not look like a lull in use."""
    dim = request.args.get("dim", "camera")
    if dim not in ("camera", "lens", "brand"):
        abort(400)
    top = max(1, min(int(request.args.get("top", 10)), 60))
    span_mode = request.args.get("span", "active")   # active — the period of use only
    lo_year, hi_year = year_range()
    good = lambda ym: ym and lo_year <= int(ym[:4]) <= hi_year

    # denominator: the whole archive under the other filters, the gear itself aside
    where_all, params_all = build_where(skip=(dim, "ym", "year"))
    # numerator: the same, but the gear filter stays — the panel shows the choice
    where_sel, params_sel = build_where(skip=("ym", "year"))
    with closing(db()) as con, con:
        per_month = {ym: c for ym, c in con.execute(
            f"SELECT ym, COUNT(*) FROM visible_photos AS photos {where_all} GROUP BY ym", params_all)
            if good(ym)}
        raw = [(ym, k, c) for ym, k, c in con.execute(
            f"SELECT ym, {dim} AS k, COUNT(*) FROM visible_photos AS photos {where_sel} "
            f"GROUP BY ym, k", params_sel) if good(ym)]
        # exact dates of the first and last frame — by capture date, not by month
        dates = {(k or NONE_LABEL): (a, b) for k, a, b in con.execute(
            f"SELECT {dim} AS k, MIN(taken), MAX(taken) FROM visible_photos AS photos {where_sel} "
            f"WHERE year BETWEEN ? AND ? GROUP BY k"
            if not where_sel else
            f"SELECT {dim} AS k, MIN(taken), MAX(taken) FROM visible_photos AS photos {where_sel} "
            f"AND year BETWEEN ? AND ? GROUP BY k",
            params_sel + [lo_year, hi_year])}

    if not per_month:
        return jsonify({"months": [], "totals": [], "rows": [],
                        "shown": 0, "available": 0})

    y0, m0 = (int(x) for x in min(per_month).split("-"))
    y1, m1 = (int(x) for x in max(per_month).split("-"))
    months, y, m = [], y0, m0
    while (y, m) <= (y1, m1):
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    totals = [per_month.get(ym, 0) for ym in months]

    by_key = {}
    for ym, k, cnt in raw:
        by_key.setdefault(k or NONE_LABEL, {})[ym] = cnt
    ranked = sorted(by_key.items(), key=lambda kv: -sum(kv[1].values()))
    chosen = ranked[:top]
    chosen.sort(key=lambda kv: min(kv[1]))          # by when it first appeared
    rows = []
    for name, hits in chosen:
        first, last = dates.get(name, (None, None))
        days = None
        if first and last:
            d0 = datetime.date.fromisoformat(first[:10])
            d1 = datetime.date.fromisoformat(last[:10])
            days = (d1 - d0).days + 1          # both end days count as days in service
        rows.append({
            "k": name,
            "total": sum(hits.values()),
            "first": min(hits), "last": max(hits),
            "firstDate": first, "lastDate": last, "days": days,
            "activeMonths": len(hits),
            "v": [hits.get(ym, 0) for ym in months],
        })
    # By default the strip is cut down to the period of use: for a camera that
    # lived a year, the other two decades are empty cells with nothing to read in
    # them. Some padding is left so the start and end do not sit against the edge.
    archive_months = len(months)
    if span_mode == "active" and rows:
        used = [i for i in range(len(months))
                if any(r["v"][i] for r in rows)]
        if used:
            a = max(0, used[0] - TIMELINE_PAD)
            b = min(len(months), used[-1] + TIMELINE_PAD + 1)
            months, totals = months[a:b], totals[a:b]
            for r in rows:
                r["v"] = r["v"][a:b]

    return jsonify({"months": months, "totals": totals, "rows": rows,
                    "shown": len(rows), "available": len(ranked),
                    "span": span_mode, "archiveMonths": archive_months})


# Latitude sets the cell size. Each latitude band widens its longitude cells
# toward the poles to keep the width close to the height on the ground.
GEO_CELLS = [10, 4, 2, 1, 0.4, 0.2, 0.08, 0.03, 0.012, 0.005, 0.002]
GEO_UNITS_PER_DEGREE = 1_000_000

TIMELINE_PAD = 6      # how many months of padding to leave at the ends of the period of use


@app.get("/api/geo")
def api_geo():
    """Clusters of coordinates. They are worked out on the server: there is no
    point sending a hundred thousand points to the browser, and it would take
    noticeably longer to draw them."""
    level = max(0, min(int(request.args.get("level", 3)), len(GEO_CELLS) - 1))
    cell = GEO_CELLS[level]
    limit = max(1, min(int(request.args.get("limit", 400)), 2000))
    # Match the scanner's six decimal places so fractional cell boundaries are exact.
    cell_units = round(cell * GEO_UNITS_PER_DEGREE)
    # Shift by whole cells so SQLite can use integer division for latitude.
    max_latitude_units = 90 * GEO_UNITS_PER_DEGREE
    lat_offset = ((max_latitude_units + cell_units - 1) // cell_units) * cell_units

    @cache
    def longitude_cell_units(band):
        center = ((band + 0.5) * cell_units - lat_offset) / GEO_UNITS_PER_DEGREE
        center = max(-90, min(90, center))
        return round(cell_units / max(math.cos(math.radians(center)), 0.1))

    def longitude_index(band, lon_units):
        return lon_units // longitude_cell_units(band)

    cond = "lat IS NOT NULL AND lon IS NOT NULL"
    with read_snapshot() as (con, _, snapshot_key):
        where, params = build_where(skip="geo", con=con)
        where = f"{where} AND {cond}" if where else f"WHERE {cond}"
        total, = con.execute(f"SELECT COUNT(*) FROM visible_photos AS photos {where}", params).fetchone()
        con.create_function("geo_longitude_index", 2, longitude_index, deterministic=True)
        rows = con.execute(
            f"SELECT gy, geo_longitude_index(gy, CAST(ROUND(lon * {GEO_UNITS_PER_DEGREE}) AS INTEGER)) AS gx,"
            " COUNT(*) AS c, AVG(lat), AVG(lon),"
            " MIN(lat), MAX(lat), MIN(lon), MAX(lon),"
            " MIN(taken), MAX(taken)"
            f" FROM (SELECT (CAST(ROUND(lat * {GEO_UNITS_PER_DEGREE}) AS INTEGER) + ?) / ? AS gy,"
            f" lat, lon, taken FROM visible_photos AS photos {where})"
            " GROUP BY gy, gx ORDER BY c DESC LIMIT ?",
            [lat_offset, cell_units] + params + [limit]).fetchall()
        with_geo = catalogue_count(con, snapshot_key, with_geo=True)
        all_photos = catalogue_count(con, snapshot_key)

    clusters = [{
        "n": r[2],
        "lat": round(r[3], 6), "lon": round(r[4], 6),
        "box": [round(r[5], 6), round(r[7], 6), round(r[6], 6), round(r[8], 6)],
        "first": r[9], "last": r[10],
    } for r in rows]
    return jsonify({"clusters": clusters, "cell": cell, "level": level,
                    "shown": sum(c["n"] for c in clusters), "total": total,
                    "withGeo": with_geo, "allPhotos": all_photos,
                    "levels": len(GEO_CELLS)})


# A list, not a string: the direction has to be attached to every column. In
# "ORDER BY filename, path DESC" only the path gets the reverse order, the name
# stays ascending — and the sort silently does not work.
SORTS = {
    "taken": ["taken"],
    "name": ["filename COLLATE NOCASE", "path"],
    "size": ["size"],
    "camera": ["camera", "taken"],
    "folder": ["folder COLLATE NOCASE", "filename COLLATE NOCASE"],
    "rating": [rating_rank(), "taken"],
    # By the sharper of the two regions: a portrait with its background out of
    # focus is not a soft photo, and sorting by the edges would put it among
    # them. Unmeasured photos count as -1, so they gather at one end.
    "sharpness": ["COALESCE(MAX(sharp_center, sharp_edge), -1)", "taken"],
    # each region on its own, for when it is the subject or the background
    # that matters — the softest centres are where missed focus is found
    "sharp_center": ["COALESCE(sharp_center, -1)", "taken"],
    "sharp_edge": ["COALESCE(sharp_edge, -1)", "taken"],
}


def photo_sort_order(field, direction):
    # Only the fixed expressions and direction below enter the SQL.
    order = "DESC" if direction == "desc" else "ASC"
    columns = SORTS.get(field, SORTS["taken"])
    return ", ".join(f"{column} {order}" for column in columns) + ", id"


def thumb_version(path, mtime, file_size):
    if not isinstance(mtime, (int, float)) or not isinstance(file_size, int):
        return None
    # Use the same timestamp precision as the scanner's SQLite REAL column.
    source = f"{THUMB_RECIPE_VERSION}\0{path}\0{float(mtime).hex()}\0{file_size}"
    return blake2s(source.encode("utf-8"), digest_size=16).hexdigest()


def photo_records(con, rows, details=True):
    items = [dict(row) for row in rows]
    for item in items:
        path = item["path"] if details else item.pop("_thumb_path")
        file_size = item["size"] if details else item.pop("_thumb_size")
        item["thumb_version"] = thumb_version(path, item.pop("_thumb_mtime"), file_size)
    if details:
        # Full cards opened from lists and Timeline get the same companions.
        # One indexed batch avoids per-photo lookups and keeps paths off thumbnails.
        companions = raw_pairs.files_for(con, [item["id"] for item in items if item["has_raw"]])
        for item in items:
            item["raw_files"] = companions.get(item["id"], [])
    return items


def timeline_columns(details=False):
    if not details:
        # Tile overlays and tooltips use the same record. Portfolio also uses
        # the whole-frame color and the Statistics sharpness bands for layout.
        return ("id, filename, taken, date_src, width, height, ext, has_raw, rating, mark, camera, lens, focal, focal35, fnumber,"
                " path AS _thumb_path, size AS _thumb_size, mtime AS _thumb_mtime,"
                f" iso, shutter, comment, color_hex, sharp_center, sharp_edge, {SHARP_LABEL_COLS}, {TAG_COL}")
    return (
        "id, path, filename, folder, taken, year, date_src, brand, camera, lens,"
        " focal, focal35, iso, fnumber, shutter, exposure, width, height, size, ext, has_raw, mtime AS _thumb_mtime,"
        f" lat, lon, rating, mark, comment, {TAG_COL},"
        " color, color_hex, color_share, color_center, color_center_hex,"
        " color_center_share, brightness, contrast, chroma, clip_hi, clip_lo,"
        f" {SHARP_COLS}")


TIMELINE_EXTRA_FILTERS = {
    "year": ("year", None), "camera": ("camera", None), "lens": ("lens", None),
    "focal": ("focal35", FOCAL_BUCKETS), "aperture": ("fnumber", APERTURE_BUCKETS),
}
TIME_BOUNDS = {"year": (1, 9999), "month": (1, 12), "hour": (0, 23)}
TASK_TIME_FILTERS = {key: (key, None) for key in TIME_BOUNDS}
TASK_EXTRA_FILTERS = {
    # Keep accepting year in older Tasks links. The UI now sends it as time_type.
    **TIMELINE_EXTRA_FILTERS,
    "focal": ("focal", FOCAL_BUCKETS), "focal35": ("focal35", FOCAL_BUCKETS),
    "iso": ("iso", ISO_BUCKETS), "exposure": ("exposure", EXPOSURE_BUCKETS),
}


def option_selection(filters, group="extra"):
    fields = request.args.getlist(group + "_type")
    values = request.args.getlist(group + "_value")
    if len(fields) > 1 or len(values) > 1:
        abort(400, description=f"Choose one {group} filter and one option")
    field, value = (fields or [""])[0], (values or [""])[0]
    if not field:
        if value:
            abort(400, description=f"Choose the {group} filter before its option")
        return "", ""
    if field not in filters:
        abort(400, description=f"Unknown {group} filter")
    if not value or value == NONE_KEY:
        return field, value
    buckets = filters[field][1]
    if buckets and value not in {f"{lo}-{hi}" for lo, hi, _ in buckets}:
        abort(400, description=f"Unknown {group} range")
    if field in TIME_BOUNDS:
        lo, hi = TIME_BOUNDS[field]
        if not value.isascii() or not value.isdigit() or len(value) > len(str(hi)) or not lo <= int(value) <= hi:
            abort(400, description=f"Invalid {field}")
    if len(value) > 1024 or "\x00" in value:
        abort(400, description=f"Invalid {group} option")
    return field, value


def timeline_filter(default_mode="good", include_extra=True):
    """One predicate for dates, counts, highlights, expanded pages and cards."""
    mode = request.args.get("rating_mode", default_mode)
    unrated = request.args.get("unrated", "1")
    if mode not in ("all", "good", "great") or unrated not in ("0", "1"):
        abort(400, description="Unknown Timeline rating options")
    key = rating_key()
    if mode == "all":
        rating = "1" if unrated == "1" else f"{key} IS NOT NULL"
    else:
        rating = f"{key} IN ('great', '5', '4')" if mode == "good" else f"{key} = 'great'"
        if unrated == "1":
            rating = f"({key} IS NULL OR {rating})"
    raw = request.args.getlist("tag")
    wanted = list(dict.fromkeys(tags.normalize(value) for value in raw))
    if None in wanted or len(wanted) > 100:
        abort(400, description="Invalid Timeline tags")
    predicate = f"({rating})"
    if wanted:
        # A global photo_id IN (...) encourages rowid scans and repeated date
        # sorts for every discovered day. Correlating the small per-photo tag
        # lookup lets the outer query retain its capture-time range search.
        predicate += (" AND EXISTS (SELECT 1 FROM photo_tags AS timeline_tags "
                      "WHERE timeline_tags.photo_id = photos.id "
                      f"AND timeline_tags.tag IN ({','.join('?' for _ in wanted)}))")
    field, value = option_selection(TIMELINE_EXTRA_FILTERS)
    if include_extra and field and value:
        # The correlated lookup keeps the outer Timeline scan in capture order,
        # even for a broad aperture or focal-length range.
        condition, params = extra_photo_filter(TIMELINE_EXTRA_FILTERS, field, value, alias="timeline_extra.")
        predicate += (" AND EXISTS (SELECT 1 FROM visible_photos AS timeline_extra "
                      f"WHERE timeline_extra.id = photos.id AND {condition})")
        return predicate, wanted + params
    return predicate, wanted


def extra_photo_filter(filters, field, value, alias=""):
    column, buckets = filters[field]
    expression = alias + column
    if value == NONE_KEY:
        return f"{expression} IS NULL", []
    if buckets:
        lo, hi = next((lo, hi) for lo, hi, _ in buckets if value == f"{lo}-{hi}")
        return f"{expression} >= ? AND {expression} < ?", [lo, hi]
    return f"{expression} = ?", [int(value) if field in TIME_BOUNDS else value]


def timeline_option_search(value):
    return unicodedata.normalize("NFC", str(value)).casefold().replace("–", "-").replace("—", "-")


@app.get("/api/timeline/options")
@app.get("/api/tasks/options", defaults={"tasks": True})
def api_timeline_options(tasks=False):
    """Count searchable options with every filter except the group being edited."""
    fields = request.args.getlist("field")
    filters = TASK_TIME_FILTERS | TASK_EXTRA_FILTERS if tasks else TIMELINE_EXTRA_FILTERS
    if len(fields) != 1 or fields[0] not in filters:
        abort(400, description="Unknown option list")
    field = fields[0]
    try:
        offset = int(request.args.get("offset", 0))
        limit = int(request.args.get("limit", 30))
        if offset < 0 or not 1 <= limit <= 40:
            raise ValueError
    except ValueError:
        abort(400, description="Invalid option page")
    query = timeline_option_search(request.args.get("q", "").strip())
    if len(query) > 200:
        abort(400, description="Option search is too long")
    if tasks:
        predicate, params = tasks_filter(skip_group="time" if field in TASK_TIME_FILTERS else "extra")
    else:
        predicate, params = timeline_filter(include_extra=False)
    column, buckets = filters[field]
    with closing(db()) as con:
        if buckets or field in ("month", "hour"):
            if buckets:
                case = " ".join(f"WHEN {column} >= {lo} AND {column} < {hi} THEN '{lo}-{hi}'"
                                for lo, hi, _ in buckets)
                expression = f"CASE WHEN {column} IS NULL THEN '{NONE_KEY}' {case} END"
                choices = [(f"{lo}-{hi}", label) for lo, hi, label in buckets]
            else:
                expression = f"COALESCE(CAST({column} AS TEXT), '{NONE_KEY}')"
                choices = ([(str(m), name) for m, name in enumerate(MONTH_NAMES, 1)] if field == "month"
                           else [(str(h), f"{h:02d}:00") for h in range(24)])
            counts = dict(con.execute(f"SELECT {expression} AS k, COUNT(*) FROM visible_photos AS photos "
                                      f"WHERE {predicate} GROUP BY k", params))
            choices.append((NONE_KEY, NONE_LABEL))
            matches = [{"k": key, "l": label, "n": counts[key]} for key, label in choices
                       if counts.get(key) and query in timeline_option_search(label)]
            items = matches[offset:offset + limit + 1]
        else:
            search = ""
            if query:
                # SQLite's lower() does not fold Cyrillic. A bound substring
                # predicate also treats literal %, _ and ! in lens names safely.
                con.create_function("timeline_contains", 1,
                                    lambda value: query in timeline_option_search(value if value is not None else NONE_LABEL),
                                    deterministic=True)
                search = "WHERE timeline_contains(value)"
            order = "value DESC" if field == "year" else "value COLLATE NOCASE, value"
            # Materialise grouped choices before Unicode search, so a long
            # camera list is searched once per model, not once per photograph.
            # The identity CASE avoids grouping via the model/lens index:
            # its random row lookups cost more than a scan under tag filters.
            group = column if field == "year" else f"CASE WHEN {column} IS NULL THEN NULL ELSE {column} END"
            rows = con.execute(f"WITH choices AS MATERIALIZED (SELECT {column} AS value, COUNT(*) AS n "
                               f"FROM visible_photos AS photos WHERE {predicate} GROUP BY {group}) "
                               f"SELECT value, n FROM choices {search} "
                               f"ORDER BY value IS NULL, {order} LIMIT ? OFFSET ?",
                               [*params, limit + 1, offset]).fetchall()
            items = [{"k": NONE_KEY if key is None else str(key),
                      "l": NONE_LABEL if key is None else str(key), "n": count} for key, count in rows]
    more = len(items) > limit
    return jsonify({"items": items[:limit], "next": offset + limit if more else None})


TASK_COLORS = COLOR_ORDER + [COLOR_MIXED, COLOR_UNKNOWN]
TASK_SHARPNESS_MIN = 0
TASK_SHARPNESS_MAX = 100
TASK_BUCKETS = {
    "contrast": CONTRAST_BUCKETS,
    "sharp_center": SHARP_BUCKETS,
    "sharp_edge": SHARP_BUCKETS,
}


def task_sharpness_bound(name):
    values = request.args.getlist(name)
    if not values:
        return None
    try:
        if len(values) == 1:
            value = float(values[0])
            if TASK_SHARPNESS_MIN <= value <= TASK_SHARPNESS_MAX:
                return value
    except ValueError:
        pass
    abort(400, description=f"Invalid Tasks filter: {name}")


def tasks_filter(*, skip_group=None, con=None):
    """Use the same matching rules for the task grid, options, downloads and edits."""
    allowed = {"rating": [*RATING_ORDER, NONE_KEY], "color": TASK_COLORS, "color_center": TASK_COLORS,
               "focus": [name for name, _ in DERIVED_DIMS["focus"][1]]}
    for key, buckets in TASK_BUCKETS.items():
        allowed[key] = [f"{lo}-{hi}" for lo, hi, _ in buckets]
    allowed["contrast"].append(NONE_KEY)
    args = MultiDict()
    for key, choices in allowed.items():
        values = request.args.getlist(key)
        if len(values) > len(choices) or any(value not in choices for value in values):
            abort(400, description=f"Invalid Tasks filter: {key}")
        args.setlist(key, values)
    raw_tags = request.args.getlist("tag")
    wanted = list(dict.fromkeys(tags.normalize(value) for value in raw_tags if value != NONE_KEY))
    if None in wanted or len(wanted) > 100:
        abort(400, description="Invalid Tasks tags")
    if NONE_KEY in raw_tags:
        wanted.append(NONE_KEY)
    args.setlist("tag", wanted)
    if folder := request.args.get("folder"):
        args["folder"] = folder
    where, params = build_where(args=args, con=con)
    predicate = where.removeprefix("WHERE ") or "1"
    for key in ("sharp_center", "sharp_edge"):
        lo = task_sharpness_bound(f"{key}_min")
        hi = task_sharpness_bound(f"{key}_max")
        if lo is not None and hi is not None and lo > hi:
            abort(400, description=f"Invalid Tasks sharpness range: {key}")
        if lo is not None:
            predicate += f" AND {key} >= ?"
            params.append(lo)
        if hi is not None:
            predicate += f" AND {key} <= ?"
            params.append(hi)
    for group, filters in (("time", TASK_TIME_FILTERS), ("extra", TASK_EXTRA_FILTERS)):
        field, value = option_selection(filters, group)
        if not value or group == skip_group or (field == "year" and skip_group == "time"):
            continue
        condition, extra_params = extra_photo_filter(filters, field, value)
        predicate += " AND " + condition
        params.extend(extra_params)
    return predicate, params


@app.get("/api/tasks/filters")
def api_tasks_filters():
    undo = TASK_TAG_UNDO.get((DB_PATH, session.get("tasks")))
    return jsonify(
        undo=undo[0] if undo else None,
        ratings=[{"k": key, "l": RATING_LABELS.get(key, key)} for key in RATING_ORDER]
        + [{"k": NONE_KEY, "l": "Unrated"}],
        colors=[{"k": key, "l": key, "c": COLOR_SWATCH[key]} for key in TASK_COLORS],
        focus=[{"k": name, "l": name} for name, _ in DERIVED_DIMS["focus"][1]],
        contrast=[{"k": f"{lo}-{hi}", "l": label} for lo, hi, label in CONTRAST_BUCKETS]
        + [{"k": NONE_KEY, "l": NONE_LABEL}],
        sharpness=SHARP_BANDS,
        sharpness_range={"min": TASK_SHARPNESS_MIN, "max": TASK_SHARPNESS_MAX},
        files=files_here(),
    )


@app.get("/api/tasks/photos")
def api_tasks_photos():
    try:
        limit, offset = int(request.args.get("limit", 120)), int(request.args.get("offset", 0))
        if not 1 <= limit <= 500 or not 0 <= offset < 2**63:
            raise ValueError
    except ValueError:
        abort(400, description="Invalid Tasks page")
    details = request.args.get("details") == "1"
    order = photo_sort_order(request.args.get("sort"), request.args.get("dir", "desc"))
    with closing(db()) as con, con:
        con.execute("BEGIN")
        predicate, params = tasks_filter(con=con)
        total, = con.execute(f"SELECT COUNT(*) FROM visible_photos AS photos WHERE {predicate}", params).fetchone()
        columns = selection_photo_columns(con) if details else timeline_columns()
        rows = con.execute(
            f"SELECT {columns} FROM visible_photos AS photos WHERE {predicate} "
            f"ORDER BY {order} LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
        items = photo_records(con, rows, details=details)
    next_offset = offset + len(items)
    return jsonify(items=items, total=total, next=next_offset if next_offset < total else None)


def task_tag_action(operation):
    """Classify a photo before editing. A duplicate never counts as full."""
    present = "EXISTS (SELECT 1 FROM photo_tags WHERE photo_id=photos.id AND tag=?)"
    if operation == "remove":
        return f"CASE WHEN {present} THEN 'change' ELSE 'skip' END"
    return (f"CASE WHEN {present} THEN 'skip' "
            f"WHEN (SELECT COUNT(*) FROM photo_tags WHERE photo_id=photos.id) >= {tags.MAX_TAGS} "
            "THEN 'full' ELSE 'change' END")


def task_tag_snapshot(con):
    # Row IDs can be reused after a rescan. Check their paths on Undo while
    # allowing unrelated changes (including other tags) elsewhere in the DB.
    ids, digest = array("q"), blake2s()
    for pid, path in con.execute(
            "SELECT id, path FROM visible_photos WHERE id IN (SELECT photo_id FROM task_tag_targets) ORDER BY id"):
        ids.append(pid)
        digest.update(path.encode("utf-8") + b"\0")
    return ids, digest.digest()


def apply_task_tag(con, operation, tag):
    if operation == "add":
        con.execute("INSERT INTO photo_tags(photo_id, tag) SELECT photo_id, ? FROM task_tag_targets", (tag,))
    else:
        con.execute("DELETE FROM photo_tags WHERE tag=? AND photo_id IN (SELECT photo_id FROM task_tag_targets)",
                    (tag,))


@app.route("/api/tasks/tags", methods=["GET", "POST"])
def api_tasks_tags():
    operation = request.args.get("operation")
    tag = tags.normalize(request.args.get("target_tag"))
    if (operation not in ("add", "remove") or len(request.args.getlist("operation")) != 1
            or len(request.args.getlist("target_tag")) != 1):
        abort(400, description="Choose an operation and one tag.")
    if not tag:
        abort(400, description=tags.rule_text())
    writing = request.method == "POST"
    # Serialize publication of the undo record with the corresponding commit.
    with TASK_TAG_LOCK if writing else nullcontext(), closing(db()) as con, con:
        con.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
        revision, = con.execute("SELECT revision FROM db_state WHERE id=1").fetchone()
        predicate, params = tasks_filter(con=con)
        if writing and request.form.get("revision") != str(revision):
            abort(409, description="The archive changed. Review the counts and try again.")
        if operation == "remove" and not con.execute(
                "SELECT 1 FROM photo_tags JOIN visible_photos ON id=photo_id WHERE tag=? LIMIT 1", (tag,)).fetchone():
            abort(400, description="Choose a tag currently used in the archive.")
        selection = (f"SELECT photos.id, {task_tag_action(operation)} AS action "
                     f"FROM visible_photos AS photos WHERE {predicate}")
        if not writing:
            counts = dict(con.execute(f"SELECT action, COUNT(*) FROM ({selection}) GROUP BY action",
                                      [tag, *params]))
            return jsonify(tag=tag, matched=sum(counts.values()), changed=counts.get("change", 0),
                           full=counts.get("full", 0), max_tags=tags.MAX_TAGS, revision=revision)

        # Freeze the exact delta before removing a tag that may itself be a filter.
        con.execute("CREATE TEMP TABLE task_tag_targets (photo_id INTEGER PRIMARY KEY)")
        con.execute(f"INSERT INTO task_tag_targets SELECT id FROM ({selection}) WHERE action='change'",
                    [tag, *params])
        ids, digest = task_tag_snapshot(con)
        if not ids:
            return jsonify(ok=True, changed=0)
        apply_task_tag(con, operation, tag)
        con.commit()
        summary = dict(operation=operation, tag=tag, changed=len(ids), token=secrets.token_hex(16))
        key = session.setdefault("tasks", secrets.token_hex(16))
        TASK_TAG_UNDO.put((DB_PATH, key), (summary, ids, digest))
        return jsonify(ok=True, **summary)


@app.post("/api/tasks/tags/undo")
def api_tasks_tags_undo():
    key = (DB_PATH, session.get("tasks"))
    with TASK_TAG_LOCK, closing(db()) as con, con:
        undo = TASK_TAG_UNDO.get(key)
        if not undo or request.form.get("token") != undo[0]["token"]:
            return jsonify(ok=False, error="This change is no longer available to undo.",
                           undo=undo[0] if undo else None), 409
        summary, ids, digest = undo
        operation = "remove" if summary["operation"] == "add" else "add"
        tag = summary["tag"]
        con.execute("BEGIN IMMEDIATE")
        con.execute("CREATE TEMP TABLE task_tag_targets (photo_id INTEGER PRIMARY KEY)")
        con.executemany("INSERT INTO task_tag_targets VALUES (?)", ((pid,) for pid in ids))
        conflict = con.execute("SELECT 1 FROM visible_photos AS photos "
                               "WHERE id IN (SELECT photo_id FROM task_tag_targets) "
                               f"AND {task_tag_action(operation)} != 'change' LIMIT 1", (tag,)).fetchone()
        if conflict or task_tag_snapshot(con) != (ids, digest):
            abort(409, description="Photos or tags have changed. Undo would conflict. No photos were changed.")
        apply_task_tag(con, operation, tag)
        con.commit()
        TASK_TAG_UNDO.discard(key)
        return jsonify(ok=True, operation=operation, tag=tag, changed=len(ids))


def timeline_seed(default=None):
    seed = request.args.get("seed") or default or secrets.token_hex(12)
    if len(seed) > 64:
        abort(400, description="Seed is too long")
    return seed


def timeline_order(con, seed):
    con.create_function("timeline_pick", 1, lambda pid: md5(
        f"{seed}:{pid}".encode("utf-8")).hexdigest(), deterministic=True)
    return (f"{rating_rank()} DESC, CASE WHEN {rating_key()} IS NULL "
            "THEN timeline_pick(id) END, taken, id")


def flow_selection():
    """Keep the same dated, visible photos as Timeline, including calendar validation."""
    predicate, params = timeline_filter(default_mode="all")
    return ("FROM visible_photos AS photos WHERE taken >= '0001-01-01' AND taken < '9999-12-32' "
            "AND date(taken) IS NOT NULL AND date(substr(taken,1,10), '+0 days') = substr(taken,1,10) "
            f"AND {predicate}"), params


@app.get("/api/timeline/flow/ids")
def api_flow_ids():
    """The browser shuffles only IDs, without fetching every day or photo card."""
    source, params = flow_selection()
    daily = request.args.get("daily", "0")
    if daily not in ("0", "1"):
        abort(400, description="Invalid daily limit")
    with closing(db()) as con:
        sql = f"SELECT id {source}"
        if daily == "1":
            # Rank only to select the same highlights as Portfolio, before shuffling.
            order = timeline_order(con, timeline_seed())
            sql = (f"SELECT id FROM (SELECT id, ROW_NUMBER() OVER ("
                   f"PARTITION BY substr(taken,1,10) ORDER BY {order}) AS position {source}) "
                   "WHERE position <= 15")
        ids = [row[0] for row in con.execute(sql, params)]
    return jsonify(ids=ids, files=files_here(), version=VERSION)


@app.get("/api/timeline/flow/photos")
def api_flow_photos():
    """Read one bounded batch from a shuffled selection, rechecking active filters."""
    raw = request.args.getlist("id")
    if not 1 <= len(raw) <= 64:
        abort(400, description="Expected 1 to 64 photo IDs")
    try:
        ids = list(dict.fromkeys(int(value) for value in raw))
    except ValueError:
        abort(400, description="Invalid photo ID")
    if any(pid < 1 or pid > 2**63 - 1 for pid in ids):
        abort(400, description="Invalid photo ID")
    source, params = flow_selection()
    with closing(db()) as con:
        rows = con.execute(f"SELECT {timeline_columns(details=True)} {source} "
                           f"AND id IN ({','.join('?' for _ in ids)})", [*params, *ids])
        photos = {item["id"]: item for item in photo_records(con, rows)}
    return jsonify(items=[photos[pid] for pid in ids if pid in photos])


@app.get("/api/timeline/day")
def api_timeline_day():
    """Page matching files in rating order, with a stable seeded unrated order.

    An unparameterised request retains the original all-ratings day API.
    The Timeline UI always sends its independent rating/tag options explicitly.
    """
    day = request.args.get("day")
    lo, hi = day_bounds(day)
    predicate, params = timeline_filter(default_mode="all")
    seed = timeline_seed(default="timeline-day")
    try:
        offset = max(0, int(request.args.get("offset", 0)))
        limit = max(1, min(int(request.args.get("limit", 200)), 500))
        photo = int(request.args["photo"]) if "photo" in request.args else None
    except ValueError:
        abort(400, description="Invalid photo page")
    with closing(db()) as con:
        con.execute("BEGIN")
        order = timeline_order(con, seed)
        where = f"taken >= ? AND taken < ? AND {predicate}"
        values = [lo, hi, *params]
        total = con.execute(f"SELECT COUNT(*) FROM visible_photos AS photos WHERE {where}", values).fetchone()[0]
        columns = timeline_columns(details=photo is not None)
        if photo is not None:
            rows = con.execute(f"SELECT {columns} FROM visible_photos AS photos"
                               f" WHERE {where} AND id = ?", [*values, photo]).fetchall()
            if not rows:
                abort(404, description="No photo for this day")
        else:
            rows = con.execute(f"SELECT {columns} FROM visible_photos AS photos"
                               f" WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                               [*values, limit, offset]).fetchall()
        items = photo_records(con, rows, details=photo is not None)
    following = offset + len(rows)
    return jsonify({"day": day, "total": total, "items": items,
                    "next": following if photo is None and rows and following < total else None})


@app.get("/api/timeline/photos")
def api_timeline_photos():
    """A day cursor with bounded highlight candidates (15 by default).

    Discover days through ix_taken rather than grouping the remaining archive
    on every scroll. A seed gives unrated files a stable random order when a day
    is revisited or its full photo cards are requested later.
    """
    direction = request.args.get("dir", "desc")
    if direction not in ("asc", "desc"):
        abort(400, description="Unknown date order")
    try:
        limit = max(1, min(int(request.args.get("limit", 8)), 20))
        photo_limit = max(15, min(int(request.args.get("photo_limit", 15)), 500))
    except ValueError:
        abort(400, description="Invalid day limit")
    seed = timeline_seed()
    cursor = request.args.get("cursor")
    single = request.args.get("day")
    if cursor and single:
        abort(400, description="Choose a day or a cursor")
    lower, upper = "0001-01-01", "9999-12-32"
    if cursor:
        lo, hi = day_bounds(cursor)
        if direction == "asc":
            lower = hi
        else:
            upper = lo
    if single:
        lower, upper = day_bounds(single)
    eligible, filter_params = timeline_filter()
    order = "ASC" if direction == "asc" else "DESC"
    days = []
    with closing(db()) as con:
        # All queries in a page see the same committed scanner/rating state.
        con.execute("BEGIN")
        photo_order = timeline_order(con, seed)
        dates = []
        while len(dates) <= (1 if single else limit):
            row = con.execute(
                f"SELECT taken FROM visible_photos AS photos WHERE taken >= ? AND taken < ?"
                f" AND date(taken) IS NOT NULL AND {eligible}"
                f" ORDER BY taken {order} LIMIT 1", [lower, upper, *filter_params]).fetchone()
            if not row:
                break
            day = row["taken"][:10]
            try:
                datetime.date.fromisoformat(day)
            except ValueError:
                # Some old EXIF dates pass SQLite's permissive date parser but
                # are not calendar days (for example February 30).
                if direction == "asc":
                    lower = day + "\uffff"
                else:
                    upper = day
                continue
            lo, hi = day_bounds(day)
            dates.append(day)
            if single:
                break
            if direction == "asc":
                lower = hi
            else:
                upper = lo
        more = not single and len(dates) > limit
        for day in dates[:limit]:
            lo, hi = day_bounds(day)
            total, count = con.execute(
                f"SELECT COUNT(*), COALESCE(SUM(CASE WHEN {eligible} THEN 1"
                " ELSE 0 END), 0) FROM visible_photos AS photos WHERE taken >= ? AND taken < ?",
                [*filter_params, lo, hi]).fetchone()
            ids = [r[0] for r in con.execute(
                f"SELECT id FROM visible_photos AS photos WHERE taken >= ? AND taken < ? AND {eligible}"
                f" ORDER BY {photo_order} LIMIT ?", [lo, hi, *filter_params, photo_limit])]
            details = request.args.get("details") == "1"
            columns = timeline_columns(details=details)
            rows = con.execute(
                f"SELECT {columns} FROM visible_photos AS photos WHERE id IN ({','.join('?' for _ in ids)})", ids).fetchall()
            records = {item["id"]: item for item in photo_records(con, rows, details=details)}
            days.append({"day": day, "total": count, "archive_total": total, "eligible": count,
                         "items": [records[pid] for pid in ids]})
            if "photo_limit" in request.args:
                # Selection priority is separate from the client's capture-time
                # display order, including when it fills a row beyond 15 photos.
                days[-1]["highlight_ids"] = ids
    return jsonify({"days": days, "next": days[-1]["day"] if more else None,
                    "seed": seed, "dir": direction, "files": files_here(), "version": VERSION})


@app.route("/api/timeline/day/tags", methods=["GET", "POST"])
def api_timeline_day_tags():
    """Preview or atomically edit tags on the filtered day, beyond display limits."""
    operation = request.args.get("operation", "add")
    if operation not in ("add", "remove"):
        return jsonify({"ok": False, "error": "Choose add or remove."}), 400
    removing = operation == "remove"
    day = request.args.get("day")
    lo, hi = day_bounds(day)
    predicate, params = timeline_filter()
    source = request.form if request.method == "POST" else request.args
    wanted = []
    for raw in source.getlist("remove_tag" if removing else "add_tag"):
        tag = tags.normalize(raw)
        if tag is None:
            return jsonify({"ok": False, "error": tags.rule_text()}), 400
        if tag not in wanted:
            wanted.append(tag)
    if not removing and len(wanted) > tags.MAX_TAGS:
        return jsonify({"ok": False, "error": f"Choose up to {tags.MAX_TAGS} tags."}), 400
    expected_revision = None
    cached_ids = None
    cached_day = False
    if request.method == "POST":
        if not wanted:
            return jsonify({"ok": False, "error": "Choose at least one tag."}), 400
        try:
            expected_revision = int(source["revision"])
            if expected_revision < 0:
                raise ValueError
        except (KeyError, ValueError):
            return jsonify({"ok": False, "error": "Preview the selection before changing tags."}), 400
        cached = source.get("cached_photos")
        cached_day = cached == "*"
        if cached is not None and not cached_day:
            try:
                cached_ids = {int(value) for value in cached.split(",")} if cached else set()
                if any(not 0 < pid < 2**63 for pid in cached_ids):
                    raise ValueError
            except ValueError:
                return jsonify({"ok": False, "error": "Invalid cached photo IDs."}), 400
    with closing(db()) as con, con:
        con.execute("BEGIN IMMEDIATE" if request.method == "POST" else "BEGIN")
        revision = con.execute("SELECT revision FROM db_state WHERE id=1").fetchone()[0]
        total = con.execute("SELECT COUNT(*) FROM visible_photos AS photos WHERE taken >= ? AND taken < ?", (lo, hi)).fetchone()[0]
        # Freeze membership before editing: removing a filter tag must not
        # shrink the set halfway through a multi-tag removal.
        con.execute("CREATE TEMP TABLE timeline_tag_targets (photo_id INTEGER PRIMARY KEY)")
        con.execute("INSERT INTO timeline_tag_targets SELECT id FROM visible_photos AS photos "
                    f"WHERE taken >= ? AND taken < ? AND {predicate}", [lo, hi, *params])
        con.execute("CREATE TEMP TABLE timeline_tag_selection (tag TEXT PRIMARY KEY)")
        con.executemany("INSERT INTO timeline_tag_selection VALUES (?)", [(tag,) for tag in wanted])
        counts = (
            "WITH counts AS (SELECT targets.photo_id, COUNT(pt.tag) AS existing, "
            "COALESCE(SUM(pt.tag IN (SELECT tag FROM timeline_tag_selection)),0) AS retained "
            "FROM timeline_tag_targets AS targets LEFT JOIN photo_tags AS pt "
            "ON pt.photo_id=targets.photo_id GROUP BY targets.photo_id) ")
        if removing:
            matched, changed, removals = con.execute(
                counts + "SELECT COUNT(*), COALESCE(SUM(retained > 0),0), COALESCE(SUM(retained),0) FROM counts"
            ).fetchone()
            additions = conflicts = 0
        else:
            matched, changed, additions, conflicts = con.execute(
                counts + "SELECT COUNT(*), COALESCE(SUM(?-retained > 0),0), COALESCE(SUM(?-retained),0), "
                "COALESCE(SUM(existing+?-retained > ?),0) FROM counts",
                [len(wanted), len(wanted), len(wanted), tags.MAX_TAGS]).fetchone()
            removals = 0
        result = {"day": day, "total": total, "matched": matched, "hidden": total - matched,
                  "changed": changed, "additions": additions, "conflicts": conflicts,
                  "max_tags": tags.MAX_TAGS, "tags": wanted, "revision": revision,
                  "operation": operation, "removals": removals}
        if removing:
            result["available"] = [dict(row) for row in con.execute(
                "SELECT pt.tag, COUNT(*) AS n FROM timeline_tag_targets AS targets "
                "JOIN photo_tags AS pt ON pt.photo_id=targets.photo_id GROUP BY pt.tag ORDER BY n DESC, pt.tag")]
        if request.method == "GET":
            return jsonify({"ok": True, **result})
        if revision != expected_revision:
            return jsonify({"ok": False, **result, "reason": "revision",
                            "error": "The archive changed. Review the updated counts and press OK again."}), 409
        if conflicts:
            return jsonify({"ok": False, **result, "reason": "capacity",
                            "error": f"Adding these tags would exceed {tags.MAX_TAGS} tags on {conflicts} photos. "
                                     "No photos were changed. Choose fewer tags."}), 409
        if not matched:
            return jsonify({"ok": False, **result, "reason": "empty",
                            "error": "No photos match these filters. No photos were changed."}), 409
        if removing:
            con.execute("DELETE FROM photo_tags WHERE photo_id IN (SELECT photo_id FROM timeline_tag_targets) "
                        "AND tag IN (SELECT tag FROM timeline_tag_selection)")
        else:
            for tag in wanted:
                con.execute("INSERT OR IGNORE INTO photo_tags(photo_id,tag) "
                            "SELECT photo_id,? FROM timeline_tag_targets", (tag,))
        if cached_day or cached_ids is not None:
            # Use the frozen membership even when an edited tag was itself a filter.
            cache_join = ""
            if cached_ids is not None:
                con.execute("CREATE TEMP TABLE timeline_tag_cached (photo_id INTEGER PRIMARY KEY)")
                con.executemany("INSERT INTO timeline_tag_cached VALUES (?)", ((pid,) for pid in cached_ids))
                cache_join = " JOIN timeline_tag_cached AS cached USING (photo_id)"
            result["updated_tags"] = [dict(row) for row in con.execute(
                f"SELECT photos.id, {TAG_COL} FROM timeline_tag_targets AS targets{cache_join} "
                "JOIN photos ON photos.id = targets.photo_id")]
        result["revision"] = con.execute("SELECT revision FROM db_state WHERE id=1").fetchone()[0]
        return jsonify({"ok": True, **result})


@app.get("/api/directories")
def api_directories():
    """The whole indexed archive, independent of the statistics filters.

    Group files once, then roll each directory into its ancestors. A flat result
    avoids JSON nesting limits for deep archives and needs no per-folder query.
    """
    with read_snapshot() as (con, _, snapshot_key):
        key = (snapshot_key, "directories") if snapshot_key else None
        body = CATALOGUE_CACHE.get(key)
        if body is None:
            rows = con.execute(
                "SELECT folder, COUNT(*) AS n, COALESCE(SUM(size), 0) AS bytes,"
                " SUM(CASE WHEN color IS NOT NULL AND color != ?"
                " AND brightness IS NOT NULL AND sharp_center IS NOT NULL"
                " AND sharp_edge IS NOT NULL THEN 1 ELSE 0 END) AS analyzed"
                " FROM visible_photos AS photos GROUP BY folder", (COLOR_UNKNOWN,)).fetchall()
    if body is None:
        body = jsonify(directory_data(rows)).get_data()
        CATALOGUE_CACHE.put(key, body)
    return app.response_class(body, mimetype="application/json")


def directory_data(rows):
    nodes = {}
    total = {"n": 0, "analyzed": 0, "bytes": 0}
    for row in rows:
        for key in total:
            total[key] += row[key]
        path = os.path.normpath(row["folder"]) if row["folder"] else ""
        while True:
            parent = os.path.dirname(path)
            parent = parent if parent and parent != path else None
            node = nodes.setdefault(path, {
                "path": path, "parent": parent,
                "name": os.path.basename(path) or path or "Unknown folder",
                "n": 0, "analyzed": 0, "bytes": 0,
            })
            for key in total:
                node[key] += row[key]
            if parent is None:
                break
            path = parent
    return {"total": total, "items": sorted(
        nodes.values(), key=lambda node: (node["path"].casefold(), node["path"]))}


def selection_where(con, tasks):
    if tasks:
        predicate, params = tasks_filter(con=con)
        return "WHERE " + predicate, params
    return build_where(con=con)


@app.get("/api/folders")
@app.get("/api/tasks/folders", defaults={"tasks": True})
def api_folders(tasks=False):
    """The folders the photos of the current selection live in."""
    sorts = {"folder": "folder COLLATE NOCASE", "count": "n", "first": "first", "last": "last"}
    column = sorts.get(request.args.get("sort"), "n")
    direction = request.args.get("dir")
    if direction not in ("asc", "desc"):
        direction = "desc" if column == "n" else "asc"
    limit = max(1, min(request.args.get("limit", 300, type=int), 2000))
    with closing(db()) as con, con:
        con.execute("BEGIN")
        where, params = selection_where(con, tasks)
        rows = con.execute(
            f"SELECT COALESCE(folder, '') AS folder, COUNT(*) AS n,"
            f" MIN(NULLIF(taken, '')) AS first, MAX(NULLIF(taken, '')) AS last"
            f" FROM visible_photos AS photos {where} GROUP BY COALESCE(folder, '')"
            f" ORDER BY {column} {direction.upper()} NULLS LAST, folder LIMIT ?",
            params + [limit]).fetchall()
        total, = con.execute(
            f"SELECT COUNT(DISTINCT COALESCE(folder, '')) FROM visible_photos AS photos {where}",
            params).fetchone()
    return jsonify({"total": total, "items": [dict(row) for row in rows]})


def selection_photo_columns(con):
    return (
        "id, path, filename, folder, taken, date_src, brand, camera, lens,"
        " focal, focal35, iso, fnumber, shutter, exposure, width, height, size, ext, has_raw, mtime AS _thumb_mtime,"
        f" lat, lon, rating, mark, comment, {TAG_COL},"
        " (SELECT COUNT(*) FROM visible_photos AS d"
        f"  WHERE {dup_key('d', con=con)} = {dup_key('photos', con=con)}) AS dup_n,"
        " color, color_hex, color_share, color_center, color_center_hex,"
        " color_center_share, brightness, contrast, chroma,"
        f" clip_hi, clip_lo, {SHARP_COLS}"
    )


@app.get("/api/photos")
@app.get("/api/photos/<int:duplicate_of>/duplicates")
def api_photos(duplicate_of=None):
    if duplicate_of is not None and not 0 < duplicate_of < 2**63:
        abort(400, description="Invalid photo ID.")
    field = request.args.get("sort", "taken")
    # when filtering by duplicates, sort by name by default so copies sit next to
    # each other and can be compared; an explicit choice still overrides this
    if request.args.get("dup") == "has duplicates" and "sort" not in request.args:
        field = "name"
    order = photo_sort_order(field, request.args.get("dir"))
    limit = min(int(request.args.get("limit", 120)), 500)
    offset = int(request.args.get("offset", 0))
    with closing(db()) as con, con:
        con.execute("BEGIN")
        where, params = build_where(con=con)
        if duplicate_of is not None:
            key = dup_key("photos", con=con)
            source_key = dup_key("source", con=con)
            where += " AND " if where else "WHERE "
            where += f"{key} = (SELECT {source_key} FROM visible_photos AS source WHERE source.id = ?)"
            params.append(duplicate_of)
        total, = con.execute(f"SELECT COUNT(*) FROM visible_photos AS photos {where}", params).fetchone()
        rows = con.execute(
            f"SELECT {selection_photo_columns(con)}"
            f" FROM visible_photos AS photos {where} "
            f"ORDER BY {order} LIMIT ? OFFSET ?",
            params + [limit, offset]).fetchall()
        items = photo_records(con, rows)
    return jsonify({"total": total, "offset": offset,
                    "items": items})


@app.get("/api/random")
@app.get("/api/tasks/random", defaults={"tasks": True})
def api_random(tasks=False):
    """A few random photos from the current selection, for the preview strip."""
    n = max(1, min(int(request.args.get("n", 10)), 30))
    with closing(db()) as con, con:
        con.execute("BEGIN")
        where, params = selection_where(con, tasks)
        rows = con.execute(
            f"SELECT id, path, filename, folder, taken, date_src, brand, camera,"
            f" lens, focal, focal35, iso, fnumber, shutter, exposure, width, height,"
            f" size, ext, has_raw, mtime AS _thumb_mtime, lat, lon, rating, mark, comment, {TAG_COL},"
            f" color, color_hex, color_share, color_center,"
            f" color_center_hex, color_center_share, brightness, contrast,"
            f" chroma, clip_hi, clip_lo, {SHARP_COLS}"
            f" FROM visible_photos AS photos {where} ORDER BY RANDOM() LIMIT ?", params + [n]).fetchall()
        items = photo_records(con, rows)
    return jsonify({"items": items})


@app.get("/api/thumb/<int:pid>")
def api_thumb(pid):
    # The ceiling is what the whole-window view in the photo card asks for on a
    # dense display. It used to be 1400, which is plenty for the card itself but
    # visibly soft once the picture fills a 2560-pixel screen.
    size = max(64, min(int(request.args.get("s", 260)), 2800))
    with closing(db()) as con, con:
        row = con.execute("SELECT path, mtime, size FROM visible_photos AS photos "
                          "WHERE id=?", (pid,)).fetchone()
    if not row:
        abort(404)
    path = row["path"]
    catalog_version = thumb_version(path, row["mtime"], row["size"])
    for _ in range(2):
        source = thumb_source_stat(path)
        version = thumb_version(path, source.st_mtime, source.st_size)
        key = f"{version}:{source.st_mtime_ns}:{size}"
        tag = blake2s(key.encode("ascii"), digest_size=16).hexdigest()
        cached = os.path.join(CACHE_DIR, tag[:2], tag + ".jpg")
        if not os.path.isfile(cached):
            # Only generation reads originals. Cache hits can be served even
            # when another request is reading a file on the same volume.
            with thumbnail_reads.setdefault(source.st_dev, threading.Lock()):
                if os.path.isfile(cached):
                    if thumb_source_stamp(source) != thumb_source_stamp(thumb_source_stat(path)):
                        continue
                else:
                    data = (legacy_thumbnail(path, row["mtime"], source, size)
                            if version == catalog_version and THUMB_RECIPE_VERSION == 1 else None)
                    if data is None:
                        data = render_thumbnail(path, size)
                    updated = thumb_source_stat(path)
                    if thumb_source_stamp(source) != thumb_source_stamp(updated):
                        continue
                    if not data:
                        abort(415)
                    publish_thumbnail(cached, data)
        immutable = request.args.get("v") == version == catalog_version
        try:
            return send_thumbnail(cached, tag, immutable)
        except FileNotFoundError:
            continue
    abort(503, description="Thumbnail source changed during generation. Try again.")


def thumb_source_stat(path):
    try:
        source = os.stat(path)
    except OSError:
        abort(404)
    if not stat.S_ISREG(source.st_mode):
        abort(404)
    return source


def thumb_source_stamp(source):
    return source.st_dev, source.st_ino, source.st_mtime_ns, source.st_size


def thumb_source_change_ns(path, source):
    if os.name != "nt":
        return source.st_ctime_ns

    # Windows stat reports creation time. Query the change time using a
    # metadata-only handle so checking the cache never reads the original.
    import ctypes
    from ctypes import wintypes

    class FileBasicInfo(ctypes.Structure):
        _fields_ = [("created", ctypes.c_int64), ("accessed", ctypes.c_int64),
                    ("written", ctypes.c_int64), ("changed", ctypes.c_int64),
                    ("attributes", wintypes.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_file.restype = wintypes.HANDLE
    get_info = kernel.GetFileInformationByHandleEx
    get_info.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    get_info.restype = wintypes.BOOL
    close_handle = kernel.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    handle = open_file(path, 0x80, 0x7, None, 3, 0, None)  # Read attributes, share all, open existing.
    if handle == wintypes.HANDLE(-1).value:
        return None
    try:
        info = FileBasicInfo()
        if get_info(handle, 0, ctypes.byref(info), ctypes.sizeof(info)) and info.changed > 0:
            return max(info.created, info.written, info.changed) * 100 - 11_644_473_600_000_000_000
    finally:
        close_handle(handle)
    return None


def legacy_thumbnail(path, mtime, source, size):
    """Promote an intact preview from the old path/mtime/size cache."""
    key = md5(f"{path}|{mtime}|{size}".encode("utf-8")).hexdigest()
    cached = os.path.join(CACHE_DIR, key[:2], key + ".jpg")
    try:
        with open(cached, "rb") as entry:
            cached_time = os.fstat(entry.fileno()).st_mtime_ns
            if cached_time <= source.st_mtime_ns:
                return None
            source_change = thumb_source_change_ns(path, source)
            if source_change is None or cached_time <= source_change:
                return None
            data = entry.read()
    except OSError:
        return None
    from PIL import Image
    try:
        # The old writer could leave a partial JPEG after an interruption.
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "JPEG" or max(image.size) > size:
                return None
            image.load()
        return data
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def send_thumbnail(path, tag, immutable):
    for wait in (0.01, 0.03, None):
        try:
            response = send_file(path, mimetype="image/jpeg", etag=tag, conditional=False)
        except PermissionError:
            if wait is None:
                raise
            # A freshly published file may briefly be locked on Windows.
            time.sleep(wait)
        else:
            break
    # An HTTP date rounds to seconds and cannot distinguish same-second replacements.
    response.headers.pop("Last-Modified", None)
    response.headers["Cache-Control"] = (f"private, max-age={THUMB_IMMUTABLE_AGE}, immutable"
                                         if immutable else "private, no-cache")
    try:
        return response.make_conditional(request.environ, accept_ranges=True,
                                         complete_length=response.content_length)
    except HTTPException:
        response.close()
        raise


def publish_thumbnail(path, data):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(dir=folder, suffix=".tmp", delete=False)
    try:
        with temp:
            temp.write(data)
        try:
            # On Windows rename leaves an existing winner in place, including while it is open.
            # On POSIX replacement is atomic and any reader keeps its already open file.
            os.rename(temp.name, path)
        except (FileExistsError, PermissionError):
            if not os.path.isfile(path):
                raise
    finally:
        try:
            os.unlink(temp.name)
        except FileNotFoundError:
            pass


def render_thumbnail(path, size):
    try:
        from PIL import Image
        try:
            import pillow_heif  # optional, for HEIC
            pillow_heif.register_heif_opener()
        except Exception:
            pass
        with Image.open(path) as im:
            if size > 800 or im.format not in ("JPEG", "MPO"):
                return encode_thumbnail(im, size)
            encoded = exif_thumbnail(im, size)
            if encoded is not None:
                return encoded
            if im.format != "MPO":
                return encode_thumbnail(im, size)
            encoded = mpo_thumbnail(im, size)
            if encoded is not None:
                return encoded
        # Reopen the primary frame in case a damaged thumbnail left the decoder
        # partway through seeking or decoding the secondary frame.
        with Image.open(path) as im:
            return encode_thumbnail(im, size)
    except Exception:
        return raw_preview(path, size)


def exif_thumbnail(image, size):
    """The IFD1 thumbnail lives in the JPEG header."""
    from PIL import Image

    try:
        data = image.info.get("exif") or b""
        if not data.startswith(b"Exif\0\0"):
            return None
        exif = image.getexif()
        # Pillow uses -1 to identify IFD1, the thumbnail directory.
        directory = exif.get_ifd(-1)
        offset, length = directory.get(513), directory.get(514)
        if not isinstance(offset, int) or not isinstance(length, int):
            return None
        if offset < 8 or length <= 0 or 6 + offset + length > len(data):
            return None
        with Image.open(io.BytesIO(data[6 + offset:6 + offset + length])) as preview:
            if preview.format == "JPEG":
                return encode_embedded_thumbnail(
                    preview, size, image.size, exif.get(274, 1), directory.get(274))
    except (EOFError, IndexError, KeyError, OSError, TypeError, ValueError):
        pass
    return None


def mpo_thumbnail(image, size):
    """Read a camera-marked preview without decoding the primary JPEG."""
    try:
        _, preview = image.mpinfo[0xB002]
        if preview["Attribute"]["MPType"] not in (
                "Large Thumbnail (VGA Equivalent)", "Large Thumbnail (Full HD Equivalent)"):
            return None
        primary_size = image.size
        primary_orientation = image.getexif().get(274, 1)
        image.seek(1)
        orientation = image.getexif().get(274) if image.info.get("exif") else None
        return encode_embedded_thumbnail(image, size, primary_size, primary_orientation, orientation)
    except (AttributeError, EOFError, IndexError, KeyError, OSError, TypeError, ValueError):
        pass
    return None


def encode_embedded_thumbnail(preview, size, primary_size, primary_orientation, orientation):
    from PIL import Image, ImageOps

    if max(preview.size) < size:
        return None
    rotation = (5, 6, 7, 8)
    width, height = primary_size[::-1] if primary_orientation in rotation else primary_size
    # Some cameras rotate the stored preview themselves and omit orientation.
    for candidate in (orientation,) if orientation is not None else (primary_orientation, 1):
        w, h = preview.size[::-1] if candidate in rotation else preview.size
        # Nikon D610 previews are about 1% wider than the primary. Trim only
        # small mismatches so a differently cropped preview falls back.
        if abs(w * height - h * width) > max(w * height, h * width) * 0.02:
            continue
        scale = size / max(width, height)
        target = max(1, round(width * scale)), max(1, round(height * scale))
        if w < target[0] or h < target[1]:
            continue
        draft_width, draft_height = target[::-1] if candidate in rotation else target
        preview.draft("RGB", (draft_width * 2, draft_height * 2))
        preview.getexif()[274] = candidate
        preview = ImageOps.exif_transpose(preview)
        preview = ImageOps.fit(preview, target, method=Image.Resampling.LANCZOS)
        return jpeg_thumbnail_bytes(preview)
    return None


def encode_thumbnail(image, size):
    from PIL import Image, ImageOps

    try:
        image.draft("RGB", (size * 2, size * 2))
    except Exception:
        pass
    image = ImageOps.exif_transpose(image)
    image.thumbnail((size, size), Image.LANCZOS)
    return jpeg_thumbnail_bytes(image)


def jpeg_thumbnail_bytes(image):
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "JPEG", quality=82, optimize=True)
    return buf.getvalue()


def raw_preview(path, size):
    """For RAW, pull the embedded JPEG preview out with ExifTool."""
    import shutil as sh
    exe = sh.which("exiftool") or sh.which("exiftool.exe")
    if not exe:
        local = os.path.join(APP_DIR, "exiftool.exe")
        exe = local if os.path.isfile(local) else None
    if not exe:
        return None
    for tag in ("-JpgFromRaw", "-PreviewImage", "-ThumbnailImage"):
        try:
            out = subprocess.run([exe, "-b", tag, path], capture_output=True,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if out.stdout and len(out.stdout) > 1000:
                from PIL import Image, ImageOps
                with Image.open(io.BytesIO(out.stdout)) as im:
                    im = ImageOps.exif_transpose(im)
                    im.thumbnail((size, size), Image.LANCZOS)
                    buf = io.BytesIO()
                    im.convert("RGB").save(buf, "JPEG", quality=82)
                    return buf.getvalue()
        except Exception:
            continue
    return None


@app.post("/api/mark/<int:pid>")
def api_mark(pid):
    """Set or clear your own rating. The only write the interface ever makes.

    An empty value clears the mark, which is not the same as rating something
    zero: it hands the photo back to whatever EXIF said.
    """
    value = (request.args.get("value") or "").strip()
    if value and value not in MARKS:
        return jsonify({"ok": False, "error": "Unknown rating"}), 400
    with closing(db()) as con, con:
        changed = con.execute("UPDATE photos SET mark = ? WHERE id = ? AND EXISTS "
                              "(SELECT 1 FROM visible_photos AS v WHERE v.id = photos.id)",
                              (value or None, pid)).rowcount
        if not changed:
            return jsonify({"ok": False, "error": "No such photo"}), 404
        row = con.execute("SELECT rating, mark FROM visible_photos AS photos WHERE id = ?",
                          (pid,)).fetchone()
        con.commit()
    return jsonify({"ok": True, "rating": row["rating"], "mark": row["mark"]})


# Short on purpose: a caption, not a diary. Counted in characters as Python
# counts them, after NFC, so "й" typed either way is one character, and an
# emoji is one even though a browser's `maxlength` would count it as two.
COMMENT_MAX = 256


def clean_comment(raw):
    """The comment as stored, or None if there is nothing left of it.

    One line: the field in the card saves on Enter, and a line break pasted in
    from somewhere else would otherwise survive only to be flattened by every
    place that shows the comment in a single row. Other control characters are
    dropped rather than refused — they are invisible, and a comment refused for
    something the user cannot see is a comment that cannot be fixed.
    """
    s = unicodedata.normalize("NFC", raw or "")
    s = "".join(" " if c in "\r\n\t" else c for c in s
                if c in "\r\n\t" or unicodedata.category(c) != "Cc")
    return " ".join(s.split()) or None


@app.post("/api/comment/<int:pid>")
def api_comment(pid):
    """Set or clear the comment on one photo. Empty text clears it.

    The text travels in the body, not the query string like the rating does:
    256 characters of Cyrillic are over four kilobytes once percent-encoded.
    """
    text = clean_comment(request.form.get("text"))
    if text and len(text) > COMMENT_MAX:
        return jsonify({"ok": False, "error": f"A comment is at most "
                        f"{COMMENT_MAX} characters; this one is {len(text)}"}), 400
    with closing(db()) as con, con:
        changed = con.execute("UPDATE photos SET comment = ? WHERE id = ? AND EXISTS "
                              "(SELECT 1 FROM visible_photos AS v WHERE v.id = photos.id)",
                              (text, pid)).rowcount
        con.commit()
    if not changed:
        return jsonify({"ok": False, "error": "No such photo"}), 404
    return jsonify({"ok": True, "comment": text})


@app.post("/api/tags/<int:pid>")
def api_set_tags(pid):
    """Replace the whole set of tags on one photo: tag=sea&tag=kids.

    The whole set rather than one added or removed at a time. Two windows open on
    the same photo cannot then race each other into a half-applied state, and
    sending no tag at all clears them, which needs no verb of its own.
    """
    wanted = []
    for raw in request.args.getlist("tag"):
        tag = tags.normalize(raw)
        if tag is None:
            return jsonify({"ok": False,
                            "error": f"“{raw}” is not a tag. "
                                     f"{tags.rule_text()}."}), 400
        if tag not in wanted:            # the same tag twice is one tag, not an error
            wanted.append(tag)
    if len(wanted) > tags.MAX_TAGS:
        return jsonify({"ok": False,
                        "error": f"Up to {tags.MAX_TAGS} tags per photo."}), 400
    with closing(db()) as con, con:
        if not con.execute("SELECT 1 FROM visible_photos AS photos WHERE id = ?", (pid,)).fetchone():
            return jsonify({"ok": False, "error": "No such photo"}), 404
        con.execute("DELETE FROM photo_tags WHERE photo_id = ?", (pid,))
        con.executemany("INSERT INTO photo_tags (photo_id, tag) VALUES (?, ?)",
                        [(pid, t) for t in wanted])
        con.commit()
    return jsonify({"ok": True, "tags": wanted})


@app.get("/api/job")
def api_job():
    """The last pass started, for the status line at the top of the page.

    Polled every few seconds, so it is one row by primary key and nothing else.
    The scanner writes it (jobs.py); whether a silent "running" means stopped is
    decided there too, so the page never has to guess from a clock of its own —
    a tablet's clock need not agree with this computer's.
    """
    with closing(db()) as con, con:
        try:
            job = jobs.latest(con)
        except sqlite3.OperationalError:     # the table is not there yet
            job = None
    return jsonify({"job": job})


@app.get("/api/tags")
def api_tags():
    """The tags already in use, for the suggestions under the input.

    Over the whole archive, not the current selection. A tag that exists only
    outside the filter would otherwise not be offered, and the same word would be
    typed in a second time as a tag of its own — the one thing a vocabulary is
    there to prevent.
    """
    q = tags.prefix(request.args.get("q"))
    limit = max(1, min(int(request.args.get("limit", 20)), 100))
    with closing(db()) as con, con:
        # Search literally, including underscores, and rank prefix matches first.
        rows = con.execute(
            "SELECT tag, COUNT(*) AS n FROM photo_tags "
            "JOIN visible_photos AS photos ON photos.id = photo_tags.photo_id WHERE instr(tag, ?) > 0"
            " GROUP BY tag ORDER BY (instr(tag, ?) = 1) DESC, n DESC, tag LIMIT ?",
            (q, q, limit)).fetchall()
    return jsonify({"items": [{"tag": r["tag"], "n": r["n"]} for r in rows],
                    "max": tags.MAX_TAGS})


@app.post("/api/reveal/<int:pid>")
def api_reveal(pid):
    """Show the file in the Windows file manager."""
    if not files_here():
        return jsonify({"ok": False, "error": FILES_REFUSED}), 403
    with closing(db()) as con, con:
        row = con.execute("SELECT path FROM visible_photos AS photos WHERE id=?", (pid,)).fetchone()
    return reveal_file(row["path"] if row else None)


@app.post("/api/reveal-raw/<int:pid>/<int:raw_id>")
def api_reveal_raw(pid, raw_id):
    """Resolve the RAW through its JPEG, never through a path from the client."""
    if not files_here():
        return jsonify({"ok": False, "error": FILES_REFUSED}), 403
    with closing(db()) as con:
        companions = raw_pairs.files_for(con, [pid]).get(pid, [])
    path = next((item["path"] for item in companions if item["id"] == raw_id), None)
    return reveal_file(path)


def reveal_file(path):
    if not path or not os.path.isfile(path):
        return jsonify({"ok": False, "error": "File not found on disk"}), 404
    path = os.path.normpath(path)
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", path])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/open/<int:pid>")
def api_open(pid):
    """Open the file with the default program."""
    if not files_here():
        return jsonify({"ok": False, "error": FILES_REFUSED}), 403
    with closing(db()) as con, con:
        row = con.execute("SELECT path FROM visible_photos AS photos WHERE id=?", (pid,)).fetchone()
    if not row or not os.path.isfile(row["path"]):
        return jsonify({"ok": False, "error": "File not found on disk"}), 404
    try:
        if sys.platform == "win32":
            os.startfile(row["path"])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", row["path"]])
        else:
            subprocess.Popen(["xdg-open", row["path"]])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.get("/api/export")
def api_export():
    """Export the current selection to CSV."""
    import csv
    where, params = build_where()
    with closing(db()) as con, con:
        rows = con.execute(
            f"SELECT taken, brand, camera, lens, focal, focal35, iso, fnumber,"
            f" shutter, {TAG_COL}, color, color_hex, color_center, color_center_hex,"
            f" brightness, contrast, chroma, sharp_center, sharp_edge, lat, lon,"
            f" width, height, size, comment, path FROM visible_photos AS photos {where}"
            f" ORDER BY taken", params).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Taken", "Brand", "Camera", "Lens", "Focal, mm", "Equiv, mm",
                "ISO", "Aperture", "Shutter", "Tags", "Colour", "Hex",
                "Centre colour", "Centre hex", "Brightness",
                "Contrast", "Chroma", "Sharpness centre", "Sharpness edges",
                "Latitude", "Longitude",
                "Width", "Height", "Size", "Comment", "Path"])
    w.writerows([list(r) for r in rows])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=photos.csv"})


@app.get("/api/export/paths")
@app.get("/api/tasks/export/paths", defaults={"tasks": True})
def api_export_paths(tasks=False):
    """The paths of the selected files, one per line, and nothing else.

    A list to hand to something that does move files about — copy the frames you
    rated 5+ somewhere, delete the ones marked bad. This program does not do that
    and will not: the moment it deletes a file on the strength of its own guess
    about duplicates, one wrong guess costs a photograph. It hands over the list;
    what happens to those files is the decision of whoever runs the next command.

    The header line is there so that PowerShell's Import-Csv can read it, which
    is what a list like this is for on Windows. Sorted by path rather than by the
    order on screen: a list about to be fed to rm is read folder by folder.

    The separator is a comma, not the semicolon the other export uses. That one
    is a table for a spreadsheet, where a semicolon is what a European Excel
    expects; this one is a single column read by a script, and a comma is the
    only separator Import-Csv assumes. It matters for the paths themselves: a
    folder named "Photos, 2019" is quoted when the comma is the separator and
    left bare when it is not, and left bare it would arrive as two columns.
    """
    import csv
    if tasks:
        predicate, params = tasks_filter()
        where = "WHERE " + predicate
        include_raw = request.args.get("include_raw", "0")
        if include_raw not in ("0", "1"):
            abort(400, description="Invalid paired RAW option")
    else:
        where, params = build_where()
        include_raw = "0"

    if include_raw == "1":
        paths = (
            "WITH selected AS MATERIALIZED (SELECT path, has_raw, pair_stem, taken "
            f"FROM visible_photos AS photos {where}) "
            "SELECT path FROM selected UNION "
            "SELECT raw.path FROM selected AS jpeg JOIN photos AS raw "
            f"ON {raw_pairs.COMPANION_MATCH} WHERE raw.missing = 0 ORDER BY path"
        )
    else:
        paths = f"SELECT path FROM visible_photos AS photos {where} ORDER BY path"
    with closing(db()) as con, con:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Path"])
        w.writerows(con.execute(paths, params))
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition":
                             "attachment; filename=photo-paths.csv"})


NO_UI = r"""<!DOCTYPE html><html lang="en"><meta charset="utf-8">
<title>index.html not found</title>
<body style="background:#16151A;color:#EDE8DF;font:15px/1.6 'Segoe UI',sans-serif;padding:40px">
<h1 style="font-size:20px">Interface file not found</h1>
<p>Expected <code>index.html</code> in one of these places:</p>
<pre style="background:#1E1D24;padding:12px;border-radius:4px">{a}\index.html
{a}\web\index.html</pre>
<p>Put <code>index.html</code> into the <code>web</code> subfolder and reload.</p>
</body></html>"""


@app.get("/favicon.ico")
def favicon():
    # The browser asks for the icon on its own, without consulting the markup,
    # and without this route every tab left a 404 in the log. The file may be
    # missing — the icon is built by tools/make_icon.py — and then we answer with
    # nothing, the way we used to.
    if WEB_DIR and os.path.isfile(os.path.join(WEB_DIR, "favicon.ico")):
        return send_from_directory(WEB_DIR, "favicon.ico")
    return Response(status=204)


@app.get("/")
@app.get("/index.html")
def index():
    if not WEB_DIR:
        return Response(NO_UI.format(a=APP_DIR), mimetype="text/html", status=500)
    return render_template("index.html", max_tags=tags.MAX_TAGS, tag_len=tags.MAX_LEN)


@app.get("/tasks.html")
def tasks_page():
    return redirect("/#tasks")


@app.get("/<path:fn>")
def static_files(fn):
    if not WEB_DIR:
        abort(404)
    return send_from_directory(WEB_DIR, fn)


def initialize_database(path):
    with closing(db_schema.open_database(path)):
        pass


def main():
    global DB_PATH, CACHE_DIR, MIN_YEAR, LOOPBACK_ONLY
    ap = argparse.ArgumentParser(description="Photo archive statistics")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--cache-dir", default=CACHE_DIR, help="folder for cached thumbnails")
    ap.add_argument("--port", type=int, default=5577)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--version", action="version", version=f"PhotoArchiveMax {VERSION}")
    ap.add_argument("--min-year", type=int, default=MIN_YEAR,
                    help=f"earliest year shown on the timeline (default {MIN_YEAR})")
    args = ap.parse_args()

    DB_PATH = os.path.abspath(args.db)
    CACHE_DIR = os.path.abspath(args.cache_dir)
    LOOPBACK_ONLY = is_loopback(args.host)
    MIN_YEAR = args.min_year
    if not os.path.exists(DB_PATH):
        print(f"No database at {DB_PATH}. Run this first:\n"
              f'    python scan.py "D:\\Photos"')
        sys.exit(1)
    os.makedirs(CACHE_DIR, exist_ok=True)
    initialize_database(DB_PATH)
    if not WEB_DIR:
        print("WARNING: index.html not found — neither in " + APP_DIR +
              ",\n         nor in " + os.path.join(APP_DIR, "web") +
              ".\n         Put index.html into the web subfolder and restart.")

    url = f"http://{args.host}:{args.port}/"
    print(f"Database: {DB_PATH}\nThumbnail cache: {CACHE_DIR}\nOpening {url}\nPress Ctrl+C here to stop.")
    if not LOOPBACK_ONLY:
        print("WARNING: open to the local network, with no password. Anyone on it\n"
              "         can see every photo, its path and where it was taken, and\n"
              "         change ratings, tags and comments. Opening files is off.")
    if not args.no_browser:
        opener = threading.Timer(1.0, lambda: webbrowser.open(url))
        opener.daemon = True
        opener.start()
    if os.name == "nt":
        # On Windows SO_REUSEADDR lets a second live server bind the same address.
        BaseWSGIServer.allow_reuse_address = False
    app.run(host=args.host, port=args.port, threaded=True,
            request_handler=TimedRequestHandler)


if __name__ == "__main__":
    main()
