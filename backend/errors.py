"""API errors carry a stable code; the browser translates it (frontend/i18n)."""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

# code -> (HTTP status, English text for API users)
ERRORS: dict[str, tuple[int, str]] = {
    "auth_required": (401, "Sign in first"),
    "bad_token": (401, "Invalid token, sign in again"),
    "user_disabled": (401, "User not found or disabled"),
    "admin_auth_required": (401, "Administrator sign-in required"),
    "bad_admin_credentials": (401, "Wrong administrator login or password"),
    "bad_credentials": (401, "Wrong nickname or password"),
    "nickname_taken": (400, "This nickname is already taken"),
    "wrong_old_password": (400, "The current password is wrong"),
    "nickname_empty": (400, "Nickname must not be empty"),
    "name_empty": (400, "Full name must not be empty"),
    "group_empty": (400, "Group must not be empty"),
    "user_not_found": (404, "User not found"),
    "student_not_found": (404, "Student not found"),
    "participant_not_found": (404, "Participant not found"),
    "event_not_found": (404, "Event not found"),
    "criterion_not_found": (404, "Criterion not found"),
    "rating_not_found": (404, "Rating not found"),
    "score_not_found": (404, "Score not found"),
    "event_inactive": (400, "The event is not active"),
    "join_first": (403, "Join the event first"),
    "already_joined": (400, "You have already joined this event"),
    "not_joined": (400, "You have not joined this event"),
    "no_scores": (400, "Enter at least one score"),
    "criterion_unavailable": (400, "Criterion not found or switched off"),
    "score_too_high": (400, "The score for '{criterion}' is above the maximum ({max})"),
    "nothing_to_export": (404, "There is nothing to export"),
    "no_criteria": (400, "There are no active criteria"),
    "self_rating": (400, "You cannot rate yourself"),
    "not_a_participant": (400, "This student has not joined the event"),
    "target_name_required": (400, "Enter the participant's name"),
    "in_participant_list": (400, "This person is on the participant list: rate them from the list"),
    "participant_disabled": (400, "This participant's account is disabled: they cannot be rated"),
    "criterion_exists": (400, "A criterion with this name already exists"),
    "max_below_scores": (400, "A score of {score} was already given for this criterion: the maximum must be at least {score}"),
    "join_code_required": (400, "Enter the join code of this event"),
    "join_code_wrong": (400, "Wrong join code"),
    "join_code_invalid": (400, "A join code is 6 to 12 Latin letters or digits"),
    "too_many_attempts": (429, "Too many attempts, try again in {minutes} min"),
}


class ApiError(HTTPException):
    def __init__(self, code: str, params: Optional[dict] = None, status_code: Optional[int] = None):
        status, text = ERRORS[code]
        self.code = code
        self.params = params or {}
        super().__init__(status_code=status_code or status, detail=text.format(**self.params))


def fail(code: str, status_code: Optional[int] = None, **params) -> ApiError:
    return ApiError(code, params, status_code)


def api_error_response(_request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "code": exc.code, "params": exc.params},
        headers=exc.headers,
    )
