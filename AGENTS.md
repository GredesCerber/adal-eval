# Adal Eval

Peer-assessment platform for students: events, criteria, scores, results, admin panel. FastAPI + SQLAlchemy 2 + SQLite + plain JavaScript (ES modules, no build step). Public repository `GredesCerber/adal-eval`, kept as a portfolio piece.

## Run and test
- Python 3.12+ (checked on 3.12 and 3.15). `python -m venv .venv`, activate, `pip install -r requirements-dev.txt`.
- Settings come from environment variables or `.env` (see `.env.example` and `backend/config.py`). `JWT_SECRET`, `ADMIN_LOGIN`, `ADMIN_PASSWORD` are required.
- `python scripts/init_db.py` loads demo data into an empty database (`--demo` for one that has data); `python -m uvicorn backend.main:app --reload` serves http://127.0.0.1:8000 (run from the repository root).
- `python -m pytest` runs everything on a temporary database. The frontend tests need Node.js and are skipped without it.

## Layout
- `backend/` - `routes/` (auth, user, events, admin), `models.py`, `schemas.py`, `security.py`, `deps.py`, `services.py`, `anomalies.py`, `audit.py`.
- `frontend/` - static pages served by the app; `js/app.js` (student), `js/admin.js`, `js/common.js`.
- `scripts/` - `init_db.py` (demo data), `cleanup_orphan_scores.py`.
- `tests/` - pytest; `tests/js/harness.mjs` runs the browser scripts in Node with a stubbed DOM.
- `docs/demo/record_demo.py` - re-records the README GIF and screenshots.

## Conventions
- Interface text lives in `frontend/i18n/{en,ru,kk}.json` (no hard-coded text; `tests/test_i18n.py` checks); API errors are codes in `backend/errors.py`. README exists in English and Russian with a switch at the top. Everything on GitHub is in English.
- Conventional Commits; branches and pull requests, no direct pushes to `main`.
- Every bug fix gets a regression test.
- Students read names and ratings only of events they share: use `visible_to` and `shares_event_with` from `backend/services.py` in every new student route (`tests/test_access.py`).
- Times are stored and sent as naive UTC.
- Schema changes go into `backend/migrations.py`, inside its single locked transaction; work that must happen once per database is guarded by `PRAGMA user_version`.
- Join codes never go into logs, the audit log or student answers.
- Never commit `.env` or database files.

## Approval in this project
- Deploying or changing any server, running the cleanup script on real data, and merging need the owner's explicit yes.

## More
- Current state and next steps: `docs/STATUS.md`.
