<p align="right"><b>English</b> | <a href="README.ru.md">Русский</a></p>

# Adal Eval

[![tests](https://github.com/GredesCerber/adal-eval/actions/workflows/tests.yml/badge.svg)](https://github.com/GredesCerber/adal-eval/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A peer-assessment platform for students. An administrator creates events with scoring criteria; students join an event, rate each other and see a results table with averages. FastAPI, SQLite and plain JavaScript without a build step.

**The interface is in English, Russian and Kazakh** (switch in the header and on the sign-in page; the first visit follows the browser). API errors carry a code and an English text. A native speaker has not checked the Kazakh.

![Demo: a student signs in, opens a classmate, enters scores for three criteria, saves them, sorts the results table and opens the details of one row](docs/demo/demo.gif)

![Results table](docs/screenshots/results.png)

## Features

- **Students:** sign-up and sign-in, joining and leaving events, rating participants by criteria with a comment (rating again updates the earlier score), rating a person who is not registered by name, results table with search, group filter and sorting, per-rater details, profile and password change.
- **Administrator:** events, criteria with a maximum score, users (create, edit, disable, reset password, delete), all evaluations in a detailed view or a per-person report, spreadsheet export, bulk delete for one event.
- **Rules enforced by the server:** only participants of an active event can rate, only participants can be rated, nobody rates themselves, scores stay within the criterion's maximum.
- **Join codes:** a new event gets a six-character code (no look-alike characters) that a student enters to join; the administrator sees it in the event list and can set, replace or remove it. Active events from before the codes get one during the upgrade, archived ones when they are made active again.
- **Privacy:** the student list and participant lists show only people from the student's own events. An event shows who gave which score to its participants only, unless the administrator opens its ratings, with the names in them, to every signed-in user.
- **Interface:** light and dark theme, works on a phone (tables become cards), keyboard use and field-level form errors.
- **Sign-in limit:** 10 attempts per account and address (100 per address) in 15 minutes.
- **API only (no screen):** audit log of admin actions, z-score anomaly flags, CSV/XLSX exports, correction of a single score.

| Events | Rating a participant |
|---|---|
| ![Events](docs/screenshots/events.png) | ![Rating](docs/screenshots/evaluate.png) |
| **Admin: events** | **Admin: report** |
| ![Admin events](docs/screenshots/admin-events.png) | ![Admin report](docs/screenshots/admin-report.png) |

All people in the screenshots are fictional demo data.

## Tech stack

- **Backend:** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2, SQLite
- **Sign-in:** bcrypt password hashes, JWT bearer tokens for students, HTTP Basic for the administrator
- **Frontend:** static HTML, CSS and ES modules
- **Tests:** pytest with TestClient; browser scripts are exercised in Node.js; GitHub Actions on Ubuntu and Windows

## Quick start

Requirements: Python 3.12 or newer and Git.

```bash
git clone https://github.com/GredesCerber/adal-eval.git
cd adal-eval
python -m venv .venv
# Windows PowerShell:  .\.venv\Scripts\Activate.ps1
# Linux/macOS:         source .venv/bin/activate
pip install -r requirements.txt
```

Create `.env` from `.env.example` and set your own `JWT_SECRET` (a long random string), `ADMIN_LOGIN` and `ADMIN_PASSWORD`. The app does not start without them. A random secret: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

```bash
python scripts/init_db.py          # optional demo data in Russian; add --lang en for English
                                   # join code of the second demo event: TRYME7
python -m uvicorn backend.main:app --reload
```

- Students: http://127.0.0.1:8000/login.html (demo account `ivanov` / `password123`)
- Administrator: http://127.0.0.1:8000/admin.html
- API docs: http://127.0.0.1:8000/docs

> [!WARNING]
> `scripts/init_db.py` creates demo accounts with a public password. Use it for local trials only, never on a server that other people can reach. It refuses a database that already has data unless you add `--demo`.

The database is `app.db` in the project root (`DATABASE_URL` changes that). Other settings are listed in `backend/config.py`.

### Running under PM2

`ecosystem.config.js` starts Uvicorn under [PM2](https://pm2.keymetrics.io/), taking `APP_HOST` and `APP_PORT` from `.env`; it expects the virtual environment in `.venv`. Run `pm2 start ecosystem.config.js`, then `pm2 logs adal-eval-api`. The default host is `0.0.0.0`; put the app behind a reverse proxy with HTTPS, because passwords and tokens are otherwise sent in clear text.

### Upgrading an existing installation

- Reinstall the dependencies (`pip install -r requirements.txt`); Python 3.12+ is what is tested.
- Everyone has to sign in again: tokens now identify the account, not the nickname.
- Events gain a join code (`events.join_code`). The first start of this version gives one to every active event that has none, once: people who already take part stay, newcomers need the code. The administrator finds the codes in the event list, marked "added by the update", and can replace or remove them; a removed code does not come back while the event stays active. Reload admin pages that were open during the upgrade: saving an event from an old page can remove its new code. This includes events left open on purpose: remove the code to open them again. Back up the database first.
- An archived event without a code gets one when the administrator makes it active again; an existing code does not change. To reopen such an event to everyone, remove the code after that, in a separate save.
- The schema also gains `events.ratings_public`, added at start: ratings of every event, old or new, are for its participants until the administrator opens them in the event's settings. If a version from 22 December 2026 already opened your old events by itself, they are closed again at start, except those the administrator opened; the audit log notes each one. Back up the database first.
- Ratings made outside any event (early versions allowed them) are shown only to the two people in them and to the administrator.
- Results now follow accounts, not names, so a rating typed by name before the person registered shows as a separate external row. `python scripts/link_external_ratings.py` lists the unambiguous ones. Read the list first: anyone can put another person's full name on an account, also after you looked. Then `--apply --ids 3 7` links only the numbers you checked (`--apply --all` links the whole list), after a backup. No score is deleted.
- Earlier versions could leave orphaned score rows after "delete by rater": back up the database, run `python scripts/cleanup_orphan_scores.py` to count them, and add `--apply` to remove them.

### Behind a reverse proxy

The sign-in limit counts by client address. Start Uvicorn with `--no-proxy-headers` (the PM2 file does) and set `TRUSTED_PROXIES` to the address of your proxy; only then is `X-Forwarded-For` believed.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a temporary database and cover sign-in and token handling, admin access, scoring and limits, event participation, admin actions and the audit log, anomaly flags, exports, the demo-data script and the browser scripts (these need Node.js and are skipped without it). CI runs them on Ubuntu and Windows with Python 3.12 and the newest Python.

## Architecture

```
frontend/            static pages; app.js (student), admin.js (administrator)
   | fetch, JSON
backend/routes/      auth, user (rating and results), events, admin
   -> deps.py        who is calling: student token or admin credentials
   -> services.py    score limits, per-person statistics, spreadsheet safety
   -> anomalies.py   mean, standard deviation, z-score
   -> audit.py       audit log of admin actions
   -> models.py      SQLAlchemy tables: users, events, participants, criteria, evaluations, scores, audit log
SQLite
```

## Known limitations

This is a study project, not a hardened product.

- **Names are not verified identities.** Registration is open and anyone can choose any full name. Results follow accounts, but a person with several accounts can still rate many times, and a rating typed by name is as reliable as the typing.
- **Ratings are not anonymous.** Participants see who gave which score. "Participants only" is as private as the join code: anyone who has it can join, and an active event without a code can be joined by any signed-in user.
- The sign-in limit lives in memory: a restart clears it, several workers count separately, and failed attempts are not logged.
- One administrator account from the environment; student tokens live in `localStorage`, admin credentials in `sessionStorage`.
- Passwords longer than 72 bytes are cut by bcrypt.
- An anomaly needs at least six ratings of the same criterion: with fewer, a z-score of 2 cannot be reached. Flags are not shown in the interface.
- A person's total is the sum over criteria, so an evaluation that skips a criterion lowers the average. "Average %" in the admin report covers rated criteria only, so the two tables can order partly rated people differently.
- No migration tool (additive columns are applied at start); SQLite only. Two simultaneous submissions can create a duplicate evaluation.

## License

[MIT](LICENSE)
