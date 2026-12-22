# Status

Updated: 2026-12-22.

## Goal
A finished product for a reviewer: three languages, clear UI on a phone, and the three functional gaps closed.

## In progress
Branch `feat/ui-i18n`, draft pull request #2. Not merged; nothing was deployed. PR #1 (`chore/portfolio`) is merged.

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
- 2026-12-22: ratings of a new event are visible to its participants only; existing events keep showing them to everyone signed in (column `events.ratings_public`).
- 2026-12-22: sign-in limit in memory, 10 per account and address and 100 per address in 15 minutes; `X-Forwarded-For` only from `TRUSTED_PROXIES`.
- 2026-12-22: API errors are codes translated in the browser; Kazakh uses numeric date and number formats because browsers often lack Kazakh data.
- 2026-12-22: MIT license, copyright GredesCerber.

## Before updating a running server
- Check its Python version: 3.12+ is tested.
- Back up the database first: one column is added at start.
- Start Uvicorn with `--no-proxy-headers`; behind a proxy set `TRUSTED_PROXIES`.
- `python scripts/link_external_ratings.py` lists older by-name ratings that can be linked; read the list, then `--apply --ids ...` (or `--all`).
- All users have to sign in again if the server is older than PR #1.
- Run `python scripts/cleanup_orphan_scores.py` (counts only; `--apply` deletes) after a backup.
- If `scripts/init_db.py` was ever run there, change or disable the demo accounts: their password is public.

## Open questions for the owner
- Should joining a participants-only event need approval or a code? Today any signed-in user can join an active event and then see its ratings.

## Next steps
1. Owner reviews and merges PR #2.
2. A native speaker reads `frontend/i18n/kk.json`.
