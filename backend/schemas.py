from __future__ import annotations

import datetime as dt
from typing import Annotated, Any, Optional

from pydantic import AfterValidator, BaseModel, Field, StringConstraints


def _no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Пароль содержит недопустимый символ")
    return value


# Surrounding spaces are removed *before* the length checks, so "   " is not a name.
Nickname = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=64)]
FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
Group = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
NewPassword = Annotated[str, Field(min_length=6, max_length=128), AfterValidator(_no_nul)]


# ==================== Events ====================

class EventCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=2000)
    is_active: bool = True
    ratings_public: bool = False
    # Left out: a random code. Empty: anyone may join.
    join_code: Optional[str] = Field(default=None, max_length=32)


class EventUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    is_active: Optional[bool] = None
    ratings_public: Optional[bool] = None
    join_code: Optional[str] = Field(default=None, max_length=32)  # left out: unchanged; empty: removed


class JoinRequest(BaseModel):
    code: str = Field(default="", max_length=64)


class ParticipantAdd(BaseModel):
    user_id: int = Field(ge=1, le=10**12)


class EventPublic(BaseModel):
    id: int
    name: str
    description: str
    is_active: bool
    ratings_public: bool = False
    created_at: dt.datetime
    updated_at: dt.datetime


class EventWithParticipation(BaseModel):
    """Событие с информацией о прикреплении текущего пользователя."""
    id: int
    name: str
    description: str
    is_active: bool
    is_joined: bool  # Прикреплён ли текущий пользователь
    needs_code: bool = False
    participants_count: int  # Количество участников
    created_at: dt.datetime


class EventParticipantPublic(BaseModel):
    id: int
    user_id: int
    full_name: str
    nickname: str
    group: str
    joined_at: dt.datetime


# ==================== Auth ====================

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class RegisterRequest(BaseModel):
    full_name: FullName
    group: Group
    nickname: Nickname
    password: NewPassword


class LoginRequest(BaseModel):
    nickname: Annotated[str, StringConstraints(strip_whitespace=True)]
    password: str


class UserSelfUpdate(BaseModel):
    full_name: Optional[FullName] = None
    group: Optional[Group] = None
    nickname: Optional[Nickname] = None


class UserPublic(BaseModel):
    id: int
    nickname: str
    full_name: str
    group: str
    created_at: dt.datetime


class UserAdminUpdate(BaseModel):
    nickname: Optional[Nickname] = None
    full_name: Optional[FullName] = None
    group: Optional[Group] = None
    is_active: Optional[bool] = None


class UserAdminCreate(BaseModel):
    nickname: Nickname
    full_name: FullName
    group: Group
    password: NewPassword


class PasswordReset(BaseModel):
    new_password: NewPassword


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: NewPassword


class CriterionPublic(BaseModel):
    id: int
    event_id: Optional[int] = None
    name: str
    description: str
    max_score: float
    active: bool


class CriterionCreate(BaseModel):
    event_id: Optional[int] = None
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=500)
    max_score: float = Field(default=10.0, ge=0, allow_inf_nan=False)
    active: bool = True


class CriterionUpdate(BaseModel):
    event_id: Optional[int] = None
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    description: Optional[str] = Field(default=None, max_length=500)
    max_score: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    active: Optional[bool] = None


class ScoreInput(BaseModel):
    criterion_id: int
    score: Optional[int] = Field(ge=0)  # null removes the earlier score


class CreateEvaluationRequest(BaseModel):
    event_id: Optional[int] = None
    target_name: Optional[str] = Field(default=None, max_length=200)  # Для внешних участников
    comment: str = Field(default="", max_length=2000)
    scores: list[ScoreInput]


class EvaluationScorePublic(BaseModel):
    id: int
    criterion_id: int
    criterion_name: str
    max_score: float
    score: float
    mean: Optional[float] = None
    stdev: Optional[float] = None
    z: Optional[float] = None
    delta: Optional[float] = None
    is_anomaly: bool = False


class EvaluationPublic(BaseModel):
    id: int
    rater_id: int
    rater_full_name: str
    comment: str
    created_at: dt.datetime
    scores: list[EvaluationScorePublic]


class ResultsRow(BaseModel):
    """Строка итоговой таблицы — агрегация по нормализованному ФИО."""
    key: str  # "u:<account id>" or "n:<name>" for people without an account
    nickname: Optional[str] = None
    normalized_name: str  # Ключ группировки
    display_name: str  # Отображаемое ФИО
    student_id: Optional[int] = None  # ID пользователя (если это зарег. пользователь)
    student_full_name: str
    group: str
    criteria: dict[str, Optional[float]]
    overall_mean: Optional[float]  # Средний ИТОГО (avg по суммарным баллам)
    raters_count: int  # COUNT DISTINCT оценщиков
    anomaly_count: int


class ResultsDetailRow(BaseModel):
    """Детальная строка — отдельная оценка."""
    evaluation_id: int
    rater_id: int
    rater_full_name: str
    scores: dict[str, float]  # criterion_name -> score
    total_score: float
    comment: str
    created_at: dt.datetime


class AdminScorePatch(BaseModel):
    score: int


class AdminEvaluationPatch(BaseModel):
    comment: Optional[str] = Field(default=None, max_length=2000)


class AuditLogRow(BaseModel):
    id: int
    actor_type: str
    actor_user_id: Optional[int]
    action: str
    entity_type: str
    entity_id: Optional[int]
    before_json: str
    after_json: str
    created_at: dt.datetime
    ip: str


class ListResponse(BaseModel):
    items: list[Any]
    total: int
