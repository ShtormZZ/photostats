# -*- coding: utf-8 -*-
# PhotoArchiveMax — statistics for a personal photo archive
# Copyright (C) 2026 Sergey Inyutin
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU Affero General Public License, version 3, as published by
# the Free Software Foundation. See LICENSE for the full text.
# Commercial licensing is available — see COMMERCIAL.md.
# SPDX-License-Identifier: AGPL-3.0-only
"""What the scanner is doing, told through the database; scan.py writes it,
app.py reads it for the status line at the top of the page.

Through the database because it is the one thing both programs already share.
The scanner may be started by the launcher, from a terminal, or on a schedule,
and the server has no way of knowing which — but whichever it is, it writes to
the same file the server reads.

A pass that ends cleanly says so. A pass that does not — the launcher's Stop
button ends the process outright (see `scan.py:stop_on_break()`), a crash, a
closed terminal — cannot say anything, so a pass also writes a heartbeat every
few seconds from a thread of its own, and a "running" row whose heartbeat has
gone quiet is read as stopped. The heartbeat is a thread rather than a write in
the progress loop because the loop can go quiet for minutes on end while still
working: walking a large archive on a network drive, or a hundred RAW files in
one batch.
"""

import errno
import os
import sqlite3
import threading
import time
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

import db_schema

HEARTBEAT = 3        # seconds between the writes of a running pass
# Silence after which "running" is taken to mean stopped. Several heartbeats,
# because one can be held up for a while waiting on the pass's own write lock.
STALE = 20
KEEP = 50            # rows kept; this is a status line, not a log
LOCK_SUFFIX = ".scan-lock"
_catalogue_locks = set()

KINDS = {"exif": "Reading EXIF", "images": "Analysing images",
         "sign": "Signing files", "rescan": "Applying folder rescan"}


class JobConflict(RuntimeError):
    def __init__(self, active=None):
        message = "Another pass is already running for this catalogue"
        if active is not None:
            kind, started = active
            message += (f": {KINDS.get(kind, kind)} "
                        f"(started {datetime.fromtimestamp(started):%Y-%m-%d %H:%M:%S})")
        super().__init__(message + ".")


def _running_job(path):
    """Read conflict details without waiting for a catalogue writer."""
    uri = Path(path).as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=0)) as con:
            return con.execute("SELECT kind, started FROM jobs WHERE state = 'running' "
                               "ORDER BY id DESC LIMIT 1").fetchone()
    except sqlite3.Error:
        return None


def _close_inherited_locks():
    # On Unix the image pool can fork. A worker must not keep the parent's
    # open file description locked if the scanner is killed.
    for lock in _catalogue_locks:
        lock.close()
    _catalogue_locks.clear()


if os.name != "nt":
    os.register_at_fork(after_in_child=_close_inherited_locks)


@contextmanager
def _lock_catalogue(path):
    path = os.path.realpath(path)
    lock = open(path + LOCK_SUFFIX, "ab")
    _catalogue_locks.add(lock)
    try:
        try:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                raise JobConflict(_running_job(path)) from exc
            raise
        yield
    finally:
        # Keep the file. Removing it could let two processes lock different files.
        lock.close()
        _catalogue_locks.discard(lock)


def ensure_schema(con):
    return db_schema.ensure_schema(con)


def latest(con):
    """The row the status line shows: the last pass started, with a running
    one that has gone silent reported as stopped. None if nothing has ever run."""
    row = con.execute("SELECT id, kind, state, phase, done, total, started, beat,"
                      " finished, note FROM jobs ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return None
    job = dict(zip(("id", "kind", "state", "phase", "done", "total", "started",
                    "beat", "finished", "note"), row))
    now = time.time()
    if job["state"] == "running" and now - job["beat"] > STALE:
        job["state"] = "stopped"
        job["finished"] = job["beat"]
    job["label"] = KINDS.get(job["kind"], job["kind"])
    job["now"] = now
    return job


class Job:
    """One pass, as the status line sees it. Used as a context manager:

        with Job(db_path, "images") as job:
            job.total = len(todo)
            ...
            job.done += 1

    The pass only sets attributes; the heartbeat thread writes them, so the
    loop doing the work never waits on a write of its own status. Leaving the
    block writes the end state — done, stopped on Ctrl+C, failed on anything
    else — unless the pass already settled it with `stop()`.
    """

    def __init__(self, db_path, kind, phase=None, *, _parent=None):
        self.kind = kind
        self.phase = phase
        self.done = 0
        self.total = None
        self.state = "running"
        self.note = None
        self._path = db_path
        self._parent = _parent
        self._resources = None
        self._halt = threading.Event()
        self._lock = threading.Lock()

    def __enter__(self):
        with ExitStack() as resources:
            if self._parent is None:
                resources.enter_context(_lock_catalogue(self._path))
            elif self._parent._resources is None:
                raise RuntimeError("A child pass requires a running parent pass")
            # Progress has its own connection, separate from catalogue writes.
            self._con = resources.enter_context(closing(db_schema.open_database(
                self._path, maintenance=False, check_same_thread=False)))
            with self._con:
                self._con.execute("BEGIN IMMEDIATE")
                now = time.time()
                if self._parent is None:
                    cutoff = now - STALE
                    active = self._con.execute(
                        "SELECT kind, started FROM jobs WHERE state = 'running' AND beat >= ? "
                        "ORDER BY id DESC LIMIT 1", (cutoff,)).fetchone()
                    if active is not None:
                        raise JobConflict(active)
                    self._con.execute(
                        "UPDATE jobs SET state = 'stopped', finished = beat "
                        "WHERE state = 'running' AND beat < ?", (cutoff,))
                self.id = self._con.execute(
                    "INSERT INTO jobs (kind, state, phase, started, beat)"
                    " VALUES (?, 'running', ?, ?, ?)",
                    (self.kind, self.phase, now, now)).lastrowid
                self._con.execute("DELETE FROM jobs WHERE id <= ?", (self.id - KEEP,))
            self._thread = threading.Thread(target=self._beat, daemon=True)
            self._thread.start()
            self._resources = resources.pop_all()
        return self

    def child(self, kind, phase=None):
        """Report an inner pass using this run's catalogue lock."""
        return Job(self._path, kind, phase, _parent=self)

    def stop(self, note=None):
        """A pass that catches Ctrl+C itself and carries on to its summary says
        here that it was stopped, rather than letting it read as finished."""
        self.state = "stopped"
        self.note = note

    def _write(self, final=False):
        now = time.time()
        with self._lock:
            try:
                with self._con:
                    self._con.execute(
                        "UPDATE jobs SET state = ?, phase = ?, done = ?, total = ?,"
                        " beat = ?, finished = ?, note = ? WHERE id = ?",
                        (self.state if final else "running", self.phase, self.done,
                         self.total, now, now if final else None, self.note, self.id))
            except sqlite3.Error:
                # The status line is not worth stopping a pass over. A missed
                # beat is the next one's job; a missed final write reads as
                # stopped once the silence runs out.
                pass

    def _beat(self):
        while not self._halt.wait(HEARTBEAT):
            self._write()

    def __exit__(self, kind, exc, tb):
        try:
            self._halt.set()
            self._thread.join()
            if kind is not None:
                if issubclass(kind, KeyboardInterrupt):
                    self.state = "stopped"
                else:
                    self.state, self.note = "failed", f"{kind.__name__}: {exc}"
            elif self.state == "running":
                self.state = "done"
            self._write(final=True)
        finally:
            with self._lock:
                resources, self._resources = self._resources, None
                resources.close()
        return False
