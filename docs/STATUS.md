# Status

Updated: 2026-12-22.

## Goal
Bring the repository to portfolio level: tests, confirmed bugs fixed, CI, bilingual README, license.

## In progress
Branch `chore/portfolio`, draft pull request. Not merged; nothing was deployed.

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
- 2026-12-22: results stay grouped by full name (existing design); the consequences are listed under limitations in the README.
- 2026-12-22: MIT license, copyright GredesCerber.

## Before updating a running server
- Check its Python version: 3.12+ is tested.
- All users have to sign in again.
- An empty `JWT_SECRET`, `ADMIN_LOGIN` or `ADMIN_PASSWORD` now stops the start.
- Back up the database, then run `python scripts/cleanup_orphan_scores.py` (counts only; `--apply` deletes).
- If `scripts/init_db.py` was ever run there, change or disable the demo accounts: their password is public.

## Open questions for the owner
- Should results be grouped by account instead of full name (stops namesakes and renamed accounts from mixing)?
- Should students see who rated whom, and results of events they did not join?
- Is sign-in rate limiting wanted?
- `.env.example` was not opened or changed during this work; check that it still lists the settings in `backend/config.py`.

## Next steps
1. Owner reviews and merges the pull request.
