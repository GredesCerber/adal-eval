from __future__ import annotations

import secrets
from typing import Optional

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..database import get_db
from ..errors import fail
from ..deps import get_current_user, require_admin
from ..joincode import new_code, normalize_code, valid_code
from ..limiter import clear, register_attempt
from ..models import Criterion, EvaluationScore, Event, EventParticipant, User
from ..schemas import (
    CriterionCreate,
    CriterionPublic,
    EventCreate,
    EventParticipantPublic,
    EventPublic,
    EventUpdate,
    JoinRequest,
    ParticipantAdd,
    EventWithParticipation,
)


router = APIRouter(prefix="/api/events", tags=["events"])


# ==================== Пользовательские эндпоинты ====================

@router.get("", response_model=list[EventWithParticipation])
def list_events(
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
    active_only: bool = True,
):
    """Получить список событий с информацией о прикреплении текущего пользователя."""
    q = db.query(Event)
    if active_only:
        q = q.filter(Event.is_active.is_(True))
    q = q.order_by(Event.created_at.desc())
    
    events = q.all()
    
    # Получаем ID событий, к которым прикреплён пользователь
    joined_ids = set(
        ep.event_id for ep in db.query(EventParticipant)
        .filter(EventParticipant.user_id == current.id)
        .all()
    )
    
    # Подсчёт участников для каждого события
    counts = dict(
        db.query(EventParticipant.event_id, func.count(EventParticipant.id))
        .group_by(EventParticipant.event_id)
        .all()
    )
    
    return [
        EventWithParticipation(
            id=e.id,
            name=e.name,
            description=e.description or "",
            is_active=e.is_active,
            is_joined=e.id in joined_ids,
            needs_code=e.join_code is not None,
            participants_count=counts.get(e.id, 0),
            created_at=e.created_at,
        )
        for e in events
    ]


@router.get("/{event_id}", response_model=EventPublic)
def get_event(
    event_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Получить событие по ID."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    return EventPublic(
        id=event.id,
        name=event.name,
        description=event.description or "",
        is_active=event.is_active,
        ratings_public=event.ratings_public,
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


@router.post("/{event_id}/join", response_model=dict)
def join_event(
    event_id: int,
    request: Request,
    payload: Optional[JoinRequest] = Body(default=None),
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    """Прикрепиться к событию."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    if not event.is_active:
        raise fail("event_inactive")
    
    existing = db.query(EventParticipant).filter(
        EventParticipant.event_id == event_id,
        EventParticipant.user_id == current.id
    ).first()
    if existing:
        raise fail("already_joined")

    if event.join_code:
        code = normalize_code(payload.code if payload else "")
        if not code:
            raise fail("join_code_required")
        account = f"join:{event.id}:{current.id}"
        register_attempt(account, request)
        if not secrets.compare_digest(code.encode(), event.join_code.encode()):
            raise fail("join_code_wrong")
        clear(account, request)

    participant = EventParticipant(event_id=event_id, user_id=current.id)
    db.add(participant)
    try:
        db.commit()
    except IntegrityError:  # a second click got here first
        db.rollback()
        raise fail("already_joined")
    
    return {"ok": True, "message": "Вы успешно прикреплены к событию"}


@router.post("/{event_id}/leave", response_model=dict)
def leave_event(
    event_id: int,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    """Открепиться от события."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    
    participant = db.query(EventParticipant).filter(
        EventParticipant.event_id == event_id,
        EventParticipant.user_id == current.id
    ).first()
    if not participant:
        raise fail("not_joined")
    
    db.delete(participant)
    db.commit()
    
    return {"ok": True, "message": "Вы успешно откреплены от события"}


@router.get("/{event_id}/participants", response_model=list[EventParticipantPublic])
def get_event_participants(
    event_id: int,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    """The participant list, for participants of the event."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    if not db.query(EventParticipant.id).filter_by(event_id=event_id, user_id=current.id).first():
        raise fail("join_first")
    
    # A disabled account cannot be rated, so students do not see it.
    participants = db.query(EventParticipant).join(EventParticipant.user).filter(
        EventParticipant.event_id == event_id, User.is_active.is_(True)
    ).all()
    
    return [
        EventParticipantPublic(
            id=p.id,
            user_id=p.user.id,
            full_name=p.user.full_name,
            nickname=p.user.nickname,
            group=p.user.group,
            joined_at=p.created_at,
        )
        for p in participants
    ]


@router.get("/{event_id}/criteria", response_model=list[CriterionPublic])
def get_event_criteria(
    event_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
    active_only: bool = True,
):
    """Получить критерии для события."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    
    q = db.query(Criterion).filter(Criterion.event_id == event_id)
    if active_only:
        q = q.filter(Criterion.active.is_(True))
    q = q.order_by(Criterion.id.asc())
    
    return [
        CriterionPublic(
            id=c.id,
            event_id=c.event_id,
            name=c.name,
            description=c.description or "",
            max_score=float(c.max_score),
            active=bool(c.active),
        )
        for c in q.all()
    ]


# ==================== Админские эндпоинты ====================

admin_router = APIRouter(prefix="/api/admin/events", tags=["admin-events"])


@admin_router.get("", response_model=list[dict])
def admin_list_events(
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Админ: получить все события с подсчётом участников."""
    events = db.query(Event).order_by(Event.created_at.desc()).all()
    
    # Подсчёт участников
    counts = dict(
        db.query(EventParticipant.event_id, func.count(EventParticipant.id))
        .group_by(EventParticipant.event_id)
        .all()
    )
    
    return [
        {
            "id": e.id,
            "name": e.name,
            "description": e.description or "",
            "is_active": e.is_active,
            "ratings_public": e.ratings_public,
            "join_code": e.join_code,
            "join_code_from_upgrade": bool(e.join_code and e.join_code_auto),
            "participants_count": counts.get(e.id, 0),
            "created_at": e.created_at,
            "updated_at": e.updated_at,
        }
        for e in events
    ]


def _chosen_code(text: str) -> Optional[str]:
    """What the administrator typed: empty removes the code."""
    code = normalize_code(text)
    if not code:
        return None
    if not valid_code(code):
        raise fail("join_code_invalid")
    return code


@admin_router.get("/new-join-code", response_model=dict)
def admin_new_join_code(ip: str = Depends(require_admin)):
    """A random code to put into the form; nothing is saved."""
    return {"join_code": new_code()}


@admin_router.post("", response_model=dict)
def admin_create_event(
    payload: EventCreate = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Админ: создать событие."""
    event = Event(
        name=payload.name.strip(),
        description=(payload.description or "").strip(),
        is_active=payload.is_active,
        ratings_public=payload.ratings_public,
        join_code=new_code() if payload.join_code is None else _chosen_code(payload.join_code),
    )
    db.add(event)
    db.flush()
    
    write_audit(
        db,
        actor_type="admin",
        actor_user_id=None,
        action="create",
        entity_type="event",
        entity_id=event.id,
        after={"name": event.name, "is_active": event.is_active, "ratings_public": event.ratings_public,
               "has_join_code": event.join_code is not None},
        ip=ip,
    )
    db.commit()
    db.refresh(event)
    return {"id": event.id}


@admin_router.patch("/{event_id}", response_model=dict)
def admin_update_event(
    event_id: int,
    payload: EventUpdate = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Админ: обновить событие."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    
    before = {"name": event.name, "description": event.description, "is_active": event.is_active, "ratings_public": event.ratings_public,
              "has_join_code": event.join_code is not None}
    old_code = event.join_code
    was_active = event.is_active

    if payload.name is not None:
        event.name = payload.name.strip()
    if payload.description is not None:
        event.description = payload.description.strip()
    if payload.is_active is not None:
        event.is_active = payload.is_active
    if payload.ratings_public is not None:
        event.ratings_public = payload.ratings_public
    if payload.join_code is not None:
        event.join_code = _chosen_code(payload.join_code)
        if event.join_code != old_code:
            event.join_code_auto = False

    code_created = False
    code_taken_away = event.join_code is None and old_code is not None
    # Back from the archive: no event is left without a code, unless this very save took it away.
    if event.is_active and not was_active and not code_taken_away:
        code = new_code()
        db.flush()
        # Only into an empty field, as it is now: another administrator may have changed the code meanwhile.
        code_created = db.query(Event).filter(Event.id == event_id, Event.join_code.is_(None)).update(
            {"join_code": code, "join_code_auto": False}, synchronize_session=False) == 1
        db.refresh(event)

    write_audit(
        db,
        actor_type="admin",
        actor_user_id=None,
        action="update",
        entity_type="event",
        entity_id=event.id,
        before=before,
        after={"name": event.name, "description": event.description, "is_active": event.is_active, "ratings_public": event.ratings_public,
               "has_join_code": event.join_code is not None, "join_code_changed": event.join_code != old_code},
        ip=ip,
    )
    db.add(event)
    db.commit()
    return {"ok": True, "join_code_created": code_created}


@admin_router.delete("/{event_id}", response_model=dict)
def admin_delete_event(
    event_id: int,
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Админ: удалить событие."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    
    before = {"name": event.name}
    # Scores without a rating are out of reach of the cascade and would keep the criteria from being deleted.
    criteria = db.query(Criterion.id).filter(Criterion.event_id == event_id)
    db.query(EvaluationScore).filter(EvaluationScore.criterion_id.in_(criteria.scalar_subquery())).delete(synchronize_session=False)
    db.delete(event)
    write_audit(
        db,
        actor_type="admin",
        actor_user_id=None,
        action="delete",
        entity_type="event",
        entity_id=event_id,
        before=before,
        after=None,
        ip=ip,
    )
    db.commit()
    return {"ok": True}


@admin_router.post("/{event_id}/participants", response_model=dict)
def admin_add_participant(
    event_id: int,
    payload: ParticipantAdd = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Add a student to an event without the join code."""
    if not db.get(Event, event_id):
        raise fail("event_not_found")
    if not db.get(User, payload.user_id):
        raise fail("user_not_found")
    if db.query(EventParticipant.id).filter_by(event_id=event_id, user_id=payload.user_id).first():
        raise fail("already_joined")
    db.add(EventParticipant(event_id=event_id, user_id=payload.user_id))
    write_audit(db, actor_type="admin", actor_user_id=None, action="add_participant", entity_type="event",
                entity_id=event_id, after={"user_id": payload.user_id}, ip=ip)
    db.commit()
    return {"ok": True}


@admin_router.get("/{event_id}/participants", response_model=list[EventParticipantPublic])
def admin_get_event_participants(
    event_id: int,
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Админ: получить участников события."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    
    participants = db.query(EventParticipant).filter(
        EventParticipant.event_id == event_id
    ).all()
    
    return [
        EventParticipantPublic(
            id=p.id,
            user_id=p.user.id,
            full_name=p.user.full_name,
            nickname=p.user.nickname,
            group=p.user.group,
            joined_at=p.created_at,
        )
        for p in participants
    ]


@admin_router.delete("/{event_id}/participants/{user_id}", response_model=dict)
def admin_remove_participant(
    event_id: int,
    user_id: int,
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Админ: удалить участника из события."""
    participant = db.query(EventParticipant).filter(
        EventParticipant.event_id == event_id,
        EventParticipant.user_id == user_id
    ).first()
    if not participant:
        raise fail("participant_not_found")
    
    db.delete(participant)
    write_audit(
        db,
        actor_type="admin",
        actor_user_id=None,
        action="remove_participant",
        entity_type="event_participant",
        entity_id=participant.id,
        before={"event_id": event_id, "user_id": user_id},
        after=None,
        ip=ip,
    )
    db.commit()
    return {"ok": True}


@admin_router.post("/{event_id}/criteria", response_model=dict)
def admin_create_event_criterion(
    event_id: int,
    payload: CriterionCreate = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Админ: добавить критерий к событию."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    duplicate = db.query(Criterion).filter(Criterion.event_id == event_id, Criterion.name == payload.name.strip()).first()
    if duplicate:
        raise fail("criterion_exists")

    criterion = Criterion(
        event_id=event_id,
        name=payload.name.strip(),
        description=(payload.description or "").strip(),
        max_score=float(payload.max_score),
        active=bool(payload.active),
    )
    db.add(criterion)
    db.flush()
    
    write_audit(
        db,
        actor_type="admin",
        actor_user_id=None,
        action="create",
        entity_type="criterion",
        entity_id=criterion.id,
        after={"event_id": event_id, "name": criterion.name, "max_score": float(criterion.max_score)},
        ip=ip,
    )
    db.commit()
    return {"id": criterion.id}
