"""The quick start seeds a fresh database; keep that script working."""
from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys

from conftest import ROOT


def test_seed_script_fills_an_empty_database_and_can_be_rerun(tmp_path):
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{(tmp_path / 'seed.db').as_posix()}", PYTHONIOENCODING="utf-8")
    for _ in range(2):
        proc = subprocess.run([sys.executable, "scripts/init_db.py"], cwd=ROOT, env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert proc.returncode == 0, proc.stderr
        assert "OK: DB initialized and seeded" in proc.stdout


def test_seed_script_can_load_english_demo_data(tmp_path):
    database = tmp_path / "seed-en.db"
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{database.as_posix()}", PYTHONIOENCODING="utf-8")
    proc = subprocess.run([sys.executable, "scripts/init_db.py", "--lang", "en"], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr
    connection = sqlite3.connect(database)
    try:
        texts = [value for query in ('SELECT full_name || "group" FROM users', "SELECT name || description FROM events",
                                     "SELECT name || description FROM criteria", "SELECT comment FROM evaluations")
                 for (value,) in connection.execute(query)]
    finally:
        connection.close()
    assert texts and not [value for value in texts if re.search("[А-Яа-яЁё]", value)]
