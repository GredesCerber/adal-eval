"""The quick start seeds a fresh database; keep that script working."""
from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys

import pytest

from conftest import ROOT


def seed(database, *args):
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{database.as_posix()}", PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, "scripts/init_db.py", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def test_seed_script_fills_an_empty_database_and_can_be_rerun_on_request(tmp_path):
    for args in ((), ("--demo",)):
        proc = seed(tmp_path / "seed.db", *args)
        assert proc.returncode == 0, proc.stderr
        assert "OK: DB initialized and seeded" in proc.stdout


def dump(database):
    connection = sqlite3.connect(database)
    try:
        return list(connection.iterdump())
    finally:
        connection.close()


@pytest.mark.parametrize("script", [
    "CREATE TABLE users (id INTEGER PRIMARY KEY, nickname VARCHAR(64)); INSERT INTO users VALUES (1, 'real');",
    # An older schema: the refusal comes before any column is added.
    "CREATE TABLE events (id INTEGER PRIMARY KEY, name VARCHAR(200)); INSERT INTO events VALUES (1, 'Real event');",
])
def test_seed_script_refuses_a_database_with_data_and_leaves_it_alone(tmp_path, script):
    database = tmp_path / "real.db"
    connection = sqlite3.connect(database)
    connection.executescript(script)
    connection.close()
    before = dump(database)
    proc = seed(database)
    assert proc.returncode != 0
    assert "--demo" in proc.stderr and "Traceback" not in proc.stderr
    assert dump(database) == before


def test_seed_script_can_load_english_demo_data(tmp_path):
    database = tmp_path / "seed-en.db"
    proc = seed(database, "--lang", "en")
    assert proc.returncode == 0, proc.stderr
    connection = sqlite3.connect(database)
    try:
        texts = [value for query in ('SELECT full_name || "group" FROM users', "SELECT name || description FROM events",
                                     "SELECT name || description FROM criteria", "SELECT comment FROM evaluations")
                 for (value,) in connection.execute(query)]
    finally:
        connection.close()
    assert texts and not [value for value in texts if re.search("[А-Яа-яЁё]", value)]
