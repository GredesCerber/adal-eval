# Status

Updated: 2027-01-01.

## Goal
A finished product for a reviewer: three languages, clear UI on a phone, and the three functional gaps closed.

## Done
PR #2 (languages, UI, results by account, sign-in limit, score visibility), PR #3 (join codes), PR #4 (names and ratings only for people who share an event), PR #5 (codes for older active events), PR #6 (a code for an event that comes back from the archive) and PR #7 (PyJWT replaces python-jose) are merged. Nothing was deployed.

PR #13 is merged: fixes for issues #8 and #10, switched-off criteria in the admin report (#9) and most of #12.

PR #14 is merged: the rest of issues #9, #11 and #12.
- #11: the "Excel" button downloads an `.xlsx` that the server builds (`GET /api/admin/evaluations/export/table`): numeric cells, dates in UTC, headers in the interface language. `_report_rows` in `backend/routes/admin.py` repeats the calculation of `renderEvalsReport` in `frontend/js/admin.js`: change both together, also the order on equal averages (`tests/test_frontend.py` compares the two).
- #12: the maximum of a criterion cannot go below a score that was already given; score rows left without a rating do not count. The question before deleting a criterion mentions its scores.
- #9: the README explains how the two tables treat skipped criteria; the calculation is unchanged.

Last round, 2027-01-01 (each fix has a regression test; the pages were not opened in a browser):
- The rating form of a typed name opens with the earlier rating, so its comment stays and "Not rated" works (`GET /api/events/{id}/evaluations?target_name=`, readable by those who may see the event's ratings). The form of an account also opens with the reader's own rating by name when saving takes it over.
- "Confirm" works while an earlier action is still running.
- A late answer no longer replaces a newer choice of event, person, search or tab, on the student pages and in the admin panel; a rating is saved to the event its form was opened for.
- An event with leftover score rows can be deleted; those rows go with it.

UX problems found in the old interface, by weight, all addressed in PR #2: Russian only; wide tables scrolled sideways on phones; rating meant typing numbers into small fields with no field errors; emoji as the only label of admin actions; blue button and muted text contrast below AA; dialogs without keyboard handling; no loading, empty or retry states.

Left: a native speaker has not checked the Kazakh; admin delete and password reset still use the browser's own confirm and prompt boxes; `.env.example` was not opened, so `TRUSTED_PROXIES` is documented in the README only.

## Audit findings (all fixed here, each with a regression test)

| Severity | Finding |
|---|---|
| Critical | "Delete all" for one event sent `event_id`, the server ignored it and wiped every event |
| Critical | Stored XSS in the admin report through an external participant's name |
| High | Token carried the nickname: a freed nickname handed the account to someone else; password change or reset did not sign out old tokens |
| High | Rating without `event_id` overwrote scores of a closed event |
| High | Anyone could rate in an event without joining it |
| High | Admin CSV/XLSX export failed (HTTP 500) once one external participant had been rated |
| High | Token times were shifted by the server's time zone: with a lifetime under the UTC offset nobody could sign in |
| Medium | Spreadsheet formula injection in all exports; control characters broke XLSX export |
| Medium | Delete by rater left orphaned scores; admin tables and reports silently stopped at 200-300 rows |
| Medium | Case-insensitive search did not work for Cyrillic; switched-off criteria pulled averages to zero; dates were shown in UTC as local time |
| Medium | Empty `JWT_SECRET` or admin password accepted; new password of a reset travelled in the query string |
| Low | Spaces around a nickname caused HTTP 500; blank names accepted; 500 responses showed internal errors; validation errors echoed passwords; `Infinity` caused HTTP 500; duplicate criterion names; CSV export ignored `event_id`; student history mixed events; own name offered for rating |
| Setup | Pinned packages did not install on Python 3.15 |

## Decisions
- 2026-12-22: tokens carry the user id plus a fingerprint of the password hash (no schema change).
- 2026-12-22: results, details and exports follow account ids; a name typed for someone without an account is its own row.
- 2026-12-22: ratings of a new event are visible to its participants only (column `events.ratings_public`).
- 2026-12-23: the same for existing events after an upgrade (before: open to everyone signed in). Events the 2026-12-22 version opened by itself are closed at start unless the audit log shows the administrator opening them.
- 2026-12-23: `/api/students` and participant lists are for people who share an event; a rating without an event is for its rater and target, and making one needs a shared event.
- 2026-12-22: sign-in limit in memory, 10 per account and address and 100 per address in 15 minutes; `X-Forwarded-For` only from `TRUSTED_PROXIES`.
- 2026-12-22: API errors are codes translated in the browser; Kazakh uses numeric date and number formats because browsers often lack Kazakh data.
- 2026-12-22: MIT license, copyright GredesCerber.

- 2026-12-22: events have an optional join code; new ones get a random one. Stored as plain text so the administrator can show it.
- 2026-12-23 (owner): active events without a code get a random one once, at the first start after the upgrade (`PRAGMA user_version` = 1 marks the database). Participants stay; `events.join_code_auto` marks these codes for the administrator. Sign-up stays open.
- 2026-12-23 (owner): an event without a code also gets one when it goes from the archive to active; an existing code never changes. Removing a code in the same save, or later while the event is active, leaves it open.
- 2026-12-23: PyJWT 2.15.1 replaces python-jose 3.5.0, which has open critical security alerts and no fixed release. Token contents are the same and tokens issued before the change with `HS256` (the default), `HS384` or `HS512` keep working (`tests/test_tokens.py` holds one made by python-jose). `exp`, `sub` and `pv` are required; `iat` is written but not checked, so a server clock set back does not sign people out. Any other `JWT_ALG` stops the app at start. `cryptography` is no longer installed: only python-jose needed it.

- 2026-12-31: lowering a maximum below a given score is refused; clamping or rescaling would change scores that people gave.
- 2026-12-31: a skipped criterion lowers the total in the students' results and is left out of "Average %" in the admin report; both stay as they are.

## Before updating a running server
- Check its Python version: 3.12+ is tested.
- Back up the database first: columns are added at start, and ratings of older events become visible to participants only.
- Active events without a join code get one: tell the teachers, newcomers will ask for it (admin panel, event list).
- Start Uvicorn with `--no-proxy-headers`; behind a proxy set `TRUSTED_PROXIES`.
- `python scripts/link_external_ratings.py` lists older by-name ratings that can be linked; read the list, then `--apply --ids ...` (or `--all`).
- A criterion whose maximum was lowered earlier can still hold higher scores (averages above 100%): raise its maximum in the admin panel.
- All users have to sign in again if the server is older than PR #1.
- `pip install -r requirements.txt` does not remove old packages: build a new virtual environment, or run `pip uninstall python-jose ecdsa rsa pyasn1 cryptography`.
- A `JWT_SECRET` under 32 bytes (48 for `HS384`, 64 for `HS512`) still works, but the log now shows a warning about it. Changing it signs everyone out.
- Run `python scripts/cleanup_orphan_scores.py` (counts only; `--apply` deletes) after a backup.
- If `scripts/init_db.py` was ever run there, change or disable the demo accounts: their password is public.

## Next steps
The project is finished: nothing is planned, only new real breakage gets fixed. Waiting for the owner:
1. Re-record the admin screenshots: the event list has a new "Join code" column.
2. A native speaker reads `frontend/i18n/kk.json`.
3. Updating a running server, if there is one: see the list above.
