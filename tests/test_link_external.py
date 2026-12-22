"""Older databases: attach ratings by name to accounts, only when there is no doubt."""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys

from conftest import DB_PATH, ROOT


def run(database, *args, expect=0):
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{database.as_posix()}", PYTHONIOENCODING="utf-8")
    proc = subprocess.run([sys.executable, "scripts/link_external_ratings.py", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == expect, proc.stderr
    return proc.stdout + proc.stderr


def targets(database):
    connection = sqlite3.connect(database)
    try:
        ratings = connection.execute("SELECT target_id, target_name FROM evaluations ORDER BY id").fetchall()
        scores = connection.execute("SELECT id, evaluation_id, score FROM evaluation_scores ORDER BY id").fetchall()
    finally:
        connection.close()
    return ratings, scores


def test_only_unambiguous_names_are_linked_and_no_score_is_lost(tmp_path, client, api, room):
    event = room["event"]
    api.evaluate_name(room["alice"], "Carol Example", event, 4)
    api.evaluate_name(room["alice"], "Twin Example", event, 5)
    carol = api.register("carol", "Carol Example")
    api.join(event, carol, api.register("twin1", "Twin Example"), api.register("twin2", "Twin Example"))
    copy = tmp_path / "copy.db"
    shutil.copy(DB_PATH, copy)
    before = targets(copy)

    report = run(copy)
    assert "Carol Example" in report and "@carol" in report and targets(copy) == before  # a dry run changes nothing
    run(copy, "--apply", "--ids", "999")
    assert targets(copy) == before
    refused = run(copy, "--apply", expect=2)
    assert "--ids" in refused and targets(copy) == before  # applying needs a choice
    run(copy, "--apply", "--all")
    ratings, scores = targets(copy)
    assert ratings == [(carol["id"], None), (None, "Twin Example")]
    assert scores == before[1]
    backup = next(tmp_path.glob("copy.db.bak-*"))
    # The copy holds names and password hashes: git must not offer to commit one made next to app.db.
    ignored = subprocess.run(["git", "check-ignore", "--quiet", backup.name.replace("copy.db", "app.db")], cwd=ROOT)
    assert ignored.returncode == 0
