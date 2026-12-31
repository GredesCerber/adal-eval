from __future__ import annotations

import re
from collections import defaultdict
from typing import Optional

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, aliased, joinedload

from .anomalies import Stat, compute_stat, zscore
from .config import settings
from .models import Criterion, Evaluation, EvaluationScore, Event, EventParticipant, User


def clamp_score(value: float, *, max_score: float) -> float:
    if value < 0:
        return 0.0
    if value > max_score:
        return float(max_score)
    return float(value)


def safe_cell(value):
    """Stops spreadsheet programs from running user text as a formula."""
    if not isinstance(value, str):
        return value
    value = ILLEGAL_CHARACTERS_RE.sub("", value)  # openpyxl refuses these
    value = re.sub("[\ufffe\uffff]", "", value)  # a workbook cannot hold these
    # Also after a separator: a spreadsheet may split the cell there.
    value = re.sub(r"([;\t\r\n])(?=[=+\-@])", r"\1'", value)
    if value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def visible_to(user_id: int):
    """Condition on Evaluation: the ratings this signed-in user may read."""
    return or_(
        # A rating outside any event has no participants: only the two people in it.
        and_(Evaluation.event_id.is_(None), or_(Evaluation.rater_id == user_id, Evaluation.target_id == user_id)),
        Evaluation.event_id.in_(select(Event.id).where(Event.ratings_public.is_(True))),
        Evaluation.event_id.in_(select(EventParticipant.event_id).where(EventParticipant.user_id == user_id)),
    )


def shares_event_with(user_id: int):
    """Condition on User: people who take part in at least one event together with this user."""
    mine = aliased(EventParticipant)
    return User.id.in_(
        select(EventParticipant.user_id)
        .join(mine, mine.event_id == EventParticipant.event_id)
        .where(mine.user_id == user_id)
    )


def get_stats_for_target(
    db: Session, *, target_id: int, viewer_id: Optional[int] = None, event_id: Optional[int] = None, include_inactive: bool = False
) -> dict[int, Stat]:
    q = (
        db.query(EvaluationScore.criterion_id, EvaluationScore.score)
        .join(Evaluation, Evaluation.id == EvaluationScore.evaluation_id)
        .join(Criterion, Criterion.id == EvaluationScore.criterion_id)
        .filter(Evaluation.target_id == target_id)
    )
    if viewer_id is not None:  # None: the administrator, who reads everything
        q = q.filter(visible_to(viewer_id))
    if event_id is not None:
        q = q.filter(Evaluation.event_id == event_id)
    if not include_inactive:
        q = q.filter(Criterion.active.is_(True))

    buckets: dict[int, list[float]] = defaultdict(list)
    for criterion_id, score in q.all():
        buckets[int(criterion_id)].append(float(score))

    return {cid: compute_stat(values) for cid, values in buckets.items()}


def evaluation_to_dict(e: Evaluation, *, stats: dict[int, Stat]) -> dict:
    z_thresh = settings.anomaly_zscore
    min_n = settings.anomaly_min_samples

    out_scores: list[dict] = []
    for s in e.scores:
        if s.criterion is None:  # left over from a criterion that an earlier version deleted
            continue
        stat = stats.get(int(s.criterion_id))
        z = zscore(float(s.score), stat) if stat else None
        is_anomaly = bool(stat and stat.n >= min_n and z is not None and abs(z) >= z_thresh)
        out_scores.append(
            {
                "id": int(s.id),
                "criterion_id": int(s.criterion_id),
                "criterion_name": s.criterion.name,
                "max_score": float(s.criterion.max_score),
                "score": float(s.score),
                "mean": float(stat.mean) if stat else None,
                "stdev": float(stat.stdev) if stat else None,
                "z": float(z) if z is not None else None,
                "delta": float(s.score - stat.mean) if stat else None,
                "is_anomaly": is_anomaly,
            }
        )

    return {
        "id": int(e.id),
        "rater_id": int(e.rater_id),
        "rater_full_name": e.rater.full_name,
        "comment": e.comment or "",
        "created_at": e.created_at,
        "scores": out_scores,
    }


def load_evaluation(db: Session, evaluation_id: int) -> Optional[Evaluation]:
    return (
        db.query(Evaluation)
        .options(joinedload(Evaluation.rater), joinedload(Evaluation.scores).joinedload(EvaluationScore.criterion))
        .filter(Evaluation.id == evaluation_id)
        .first()
    )
