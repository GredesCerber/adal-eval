"""Attach ratings given by name to the account of the person, in an older database.

Results used to be merged by full name. They now follow accounts, so a rating typed
before someone registered shows as a separate external row. This links such a rating
only when exactly one participant of the event has that name, the rater is not that
person and has no other rating of them there. Nothing is deleted. Without --apply it
only lists them: check the list, because anyone can put any full name on an account.
To write, run --apply with --ids (the rating numbers you checked) or --all. An SQLite
database is first copied next to itself.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.database import SessionLocal, engine
from backend.migrations import migrate
from backend.models import Evaluation, EventParticipant, User, normalize_full_name


def back_up() -> None:
    if engine.dialect.name != "sqlite" or not engine.url.database:
        sys.exit("Back up the database yourself first: automatic copies are made for SQLite files only.")
    source = Path(engine.url.database)
    target = source.with_name(f"{source.name}.bak-{dt.datetime.now():%Y%m%d-%H%M%S}")
    with sqlite3.connect(source) as original, sqlite3.connect(target) as copy:
        original.backup(copy)
    print(f"Backup: {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write the links chosen by --ids or --all (a backup is made first)")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--ids", type=int, nargs="+", help="link only these rating numbers")
    choice.add_argument("--all", action="store_true", help="link everything the dry run lists")
    args = parser.parse_args()
    if args.apply and not (args.ids or args.all):
        parser.error("read the list first, then pass --ids with the numbers you checked, or --all")
    apply = args.apply
    if apply:
        back_up()
        migrate(engine)

    with SessionLocal() as db:
        accounts: dict[tuple[int, str], list[int]] = {}
        for event_id, user_id, full_name in db.query(EventParticipant.event_id, User.id, User.full_name).join(
                User, User.id == EventParticipant.user_id):
            accounts.setdefault((event_id, normalize_full_name(full_name)), []).append(user_id)
        taken = {tuple(row) for row in db.query(Evaluation.event_id, Evaluation.rater_id, Evaluation.target_id)
                 .filter(Evaluation.target_id.is_not(None))}

        linked = skipped = duplicate = 0
        for rating in db.query(Evaluation).filter(Evaluation.target_id.is_(None)).order_by(Evaluation.id):
            found = accounts.get((rating.event_id, rating.target_name_normalized), [])
            key = (rating.event_id, rating.rater_id, found[0]) if len(found) == 1 else None
            unwanted = args.ids is not None and rating.id not in args.ids
            if key is None or unwanted or rating.rater_id == found[0]:
                skipped += 1
                continue
            if key in taken:
                duplicate += 1
                continue
            taken.add(key)
            linked += 1
            print(f"rating {rating.id} in event {rating.event_id}: '{rating.target_name}' -> @{db.get(User, found[0]).nickname}")
            if apply:
                rating.target_id = found[0]
                rating.target_name = rating.target_name_normalized = None
        if apply:
            db.commit()
    print(f"{'Linked' if apply else 'Would link'}: {linked}. Left as external: {skipped}. "
          f"The rater already rated that account, so both stay: {duplicate}.")


if __name__ == "__main__":
    main()
