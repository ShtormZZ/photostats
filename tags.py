# -*- coding: utf-8 -*-
# PhotoArchiveMax — statistics for a personal photo archive
# Copyright (C) 2026 Sergey Inyutin
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU Affero General Public License, version 3, as published by
# the Free Software Foundation. See LICENSE for the full text.
# Commercial licensing is available — see COMMERCIAL.md.
# SPDX-License-Identifier: AGPL-3.0-only
"""The single place the tag rule lives; app.py writes tags, scan.py only keeps
the table in step with the photos.

Tags are yours, like the `mark` rating: the scanner never writes one. With the
rating that had to be arranged by hand, by keeping `mark` out of `scan.py:COLUMNS`
— here it follows from the shape of the data. The scanner rewrites columns of
`photos` and knows nothing of this table, so there is no pass that could wipe
what you typed.
"""

import re
import unicodedata

import db_schema

# Shared by the API and the rendered photo and bulk editors.
MAX_TAGS = 5
MAX_LEN = 24

# Unicode letters and numbers, underscore and ASCII hyphen.
VALID = re.compile(r"\A[\w-]+\Z")
UNTAGGED_KEY = "__none__"  # Reserved by the Statistics filter for untagged photos.

# The shared schema installs photo_tags and its delete trigger before either
# program writes photos. Tag normalisation stays independent of storage.
def ensure_schema(con):
    return db_schema.ensure_schema(con)


def normalize(raw):
    """One tag as it is stored, or None if it is not a tag at all.

    Two things happen here that must not happen anywhere else. Case is folded in
    Python, with casefold rather than lower — SQLite's own `lower()` folds ASCII
    and leaves every other alphabet alone, which is the same trap `dupkey` walked
    into over Cyrillic file names. Because the stored form is already folded,
    every comparison in SQL is a plain `=` and the trap does not arise.

    The other is NFC. "й" is either one code point or "и" with a combining breve
    after it; the two look identical and are different strings, so without
    composing them one tag would quietly become two.
    """
    s = unicodedata.normalize("NFC", (raw or "").strip().casefold())
    if not s or s == UNTAGGED_KEY or len(s) > MAX_LEN or not VALID.match(s):
        return None
    return s


def prefix(raw):
    """What the suggestion list searches for.

    The same folding as a tag, but characters a tag may not hold are dropped
    so suggestions still work while the user is typing.
    """
    s = unicodedata.normalize("NFC", (raw or "").strip().casefold())
    return "".join(c for c in s if VALID.match(c))[:MAX_LEN]


def rule_text():
    """How the rule is worded for whoever typed something that is not a tag."""
    return (f"Use up to {MAX_LEN} letters, digits, underscores (_) or hyphens (-) per tag. "
            f"Choose up to {MAX_TAGS} tags per photo. “{UNTAGGED_KEY}” is reserved")
