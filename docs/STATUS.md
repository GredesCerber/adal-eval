# Status

Updated: 2026-12-31.

## Goal
A finished product for a reviewer: three languages, clear UI on a phone, and the three functional gaps closed.

## In progress
PR #2 (languages, UI, results by account, sign-in limit, score visibility), PR #3 (join codes), PR #4 (names and ratings only for people who share an event), PR #5 (codes for older active events), PR #6 (a code for an event that comes back from the archive) and PR #7 (PyJWT replaces python-jose) are merged. Nothing was deployed.

In a draft PR, waiting for the owner's review: fixes for issues #8, #10, part of #9 and most of #12, each with a regression test. `python -m pytest` passes; the pages were not opened in a browser.
- #8: a criterion set to "Not rated" loses its earlier score: the form sends `null` for it. A criterion that is not in the request keeps its score. A rating typed by name still only adds or replaces scores in the interface, because its form does not show the earlier ones.
- #9: "Average %" in the admin report and its export counts active criteria only.
- #10: the admin report shows one person for all spellings of a typed name.
- #12: an admin password in any alphabet, no disabled accounts in the students' participant list and a fitting answer when such a name is typed, a fuller question before deleting a user, no unused filters on `GET /api/admin/evaluations`, no HTTP 500 on a double "Join".

Still open: #9, whether the two tables should treat unrated criteria the same way (the admin report divides by the maximum of the rated criteria, the students' results count an unrated one as nothing, so partly rated people can rank differently); #11 (a real `.xlsx` from the "Excel" button; `tests/test_frontend.py` pins the current text file) and, from #12, what happens to higher scores when the maximum of a criterion is lowered.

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

## Before updating a running server
- Check its Python version: 3.12+ is tested.
- Back up the database first: columns are added at start, and ratings of older events become visible to participants only.
- Active events without a join code get one: tell the teachers, newcomers will ask for it (admin panel, event list).
- Start Uvicorn with `--no-proxy-headers`; behind a proxy set `TRUSTED_PROXIES`.
- `python scripts/link_external_ratings.py` lists older by-name ratings that can be linked; read the list, then `--apply --ids ...` (or `--all`).
- All users have to sign in again if the server is older than PR #1.
- `pip install -r requirements.txt` does not remove old packages: build a new virtual environment, or run `pip uninstall python-jose ecdsa rsa pyasn1 cryptography`.
- A `JWT_SECRET` under 32 bytes (48 for `HS384`, 64 for `HS512`) still works, but the log now shows a warning about it. Changing it signs everyone out.
- Run `python scripts/cleanup_orphan_scores.py` (counts only; `--apply` deletes) after a backup.
- If `scripts/init_db.py` was ever run there, change or disable the demo accounts: their password is public.

## Next steps
1. Owner reviews the draft PR with the fixes above and decides on unrated criteria (#9), on #11 and on lowering a maximum (#12).
2. Re-record the admin screenshots: the event list has a new "Join code" column.
3. A native speaker reads `frontend/i18n/kk.json`.
