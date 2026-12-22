"""Remove score rows whose evaluation no longer exists.

Older versions could leave such rows behind when an admin bulk-deleted
evaluations by rater. SQLite reuses row ids, so they can attach themselves to a
new evaluation. Back up the database first.

    python scripts/cleanup_orphan_scores.py          # only count them
    python scripts/cleanup_orphan_scores.py --apply  # delete them
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.database import SessionLocal  # noqa: E402
from backend.models import Evaluation, EvaluationScore  # noqa: E402


def cleanup(*, apply: bool) -> int:
    with SessionLocal() as db:
        orphans = db.query(EvaluationScore).filter(
            EvaluationScore.evaluation_id.not_in(db.query(Evaluation.id).scalar_subquery())
        )
        count = orphans.count()
        if apply and count:
            orphans.delete(synchronize_session=False)
            db.commit()
        return count


if __name__ == "__main__":
    do_apply = "--apply" in sys.argv[1:]
    found = cleanup(apply=do_apply)
    print(f"Orphan score rows {'deleted' if do_apply else 'found'}: {found}")
