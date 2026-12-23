from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

# Allow running as: python scripts/init_db.py
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import inspect, literal, select

from backend.database import SessionLocal, engine
from backend.migrations import migrate
from backend.models import Base, Criterion, Evaluation, EvaluationScore, Event, User
from backend.security import hash_password
from backend.services import clamp_score


ENGLISH = {
    'Иванов Иван Иванович': 'Ivan Ivanov',
    'Петрова Анна Сергеевна': 'Anna Petrova',
    'Сидоров Павел Олегович': 'Pavel Sidorov',
    'Смирнова Мария Ильинична': 'Maria Smirnova',
    'Кузнецов Артём Денисович': 'Artem Kuznetsov',
    'Волкова Екатерина Павловна': 'Ekaterina Volkova',
    'Козлов Дмитрий Александрович': 'Dmitry Kozlov',
    'Морозова Ольга Викторовна': 'Olga Morozova',
    'Новиков Алексей Игоревич': 'Alexey Novikov',
    'Фёдорова Елена Андреевна': 'Elena Fedorova',
    'Соколов Михаил Петрович': 'Mikhail Sokolov',
    'Лебедева Наталья Сергеевна': 'Natalia Lebedeva',
    'ИС-31': 'CS-31',
    'ИС-32': 'CS-32',
    'ИМ-31': 'MM-31',
    'ИМ-32': 'MM-32',
    'ПИ-31': 'SE-31',
    'Семестровая оценка 2024': 'Semester review 2024',
    'Оценка работы студентов за осенний семестр 2024': 'How students worked in the autumn semester of 2024',
    'Проектная работа IT': 'IT project work',
    'Оценка командных проектов по информационным технологиям': 'Team projects in information technology',
    'Хакатон 2023': 'Hackathon 2023',
    'Прошедший хакатон по разработке приложений': 'A past app development hackathon',
    'Качество': 'Quality',
    'Насколько качественно выполнена работа': 'How well the work is done',
    'Сроки': 'Deadlines',
    'Соблюдение сроков': 'Keeping to deadlines',
    'Коммуникация': 'Communication',
    'Взаимодействие в команде': 'Working with the team',
    'Техническая реализация': 'Implementation',
    'Качество кода и архитектуры': 'Quality of code and architecture',
    'Презентация': 'Presentation',
    'Качество защиты проекта': 'How the project was defended',
    'Инновационность': 'Originality',
    'Оригинальность решения': 'How original the solution is',
    'Работа в команде': 'Teamwork',
    'Вклад в командную работу': 'Contribution to the team',
    'Креативность': 'Creativity',
    'Оригинальность идеи': 'How original the idea is',
    'Реализация': 'Delivery',
    'Техническая реализация за ограниченное время': 'What was built in limited time',
}
_LANG = "ru"
DEMO_JOIN_CODE = "TRYME7"


def tr(text: str) -> str:
    return ENGLISH[text] if _LANG == "en" else text


def _get_or_create_user(db, *, nickname: str, full_name: str, group: str, password: str) -> User:
    u = db.query(User).filter(User.nickname == nickname).first()
    if u:
        return u
    u = User(
        nickname=nickname,
        full_name=full_name,
        group=group,
        password_hash=hash_password(password),
        is_active=True,
    )
    db.add(u)
    db.flush()
    return u


def _get_or_create_criterion(db, *, name: str, description: str, max_score: float, active: bool = True, event_id: int = None) -> Criterion:
    q = db.query(Criterion).filter(Criterion.name == name)
    if event_id:
        q = q.filter(Criterion.event_id == event_id)
    c = q.first()
    if c:
        return c
    c = Criterion(name=name, description=description, max_score=float(max_score), active=bool(active), event_id=event_id)
    db.add(c)
    db.flush()
    return c


def _get_or_create_event(db, *, name: str, description: str = "", is_active: bool = True) -> Event:
    e = db.query(Event).filter(Event.name == name).first()
    if e:
        return e
    e = Event(name=name, description=description, is_active=is_active)
    db.add(e)
    db.flush()
    return e


from backend.models import EventParticipant

def _add_users_to_event(db, *, users: list[User], event: Event) -> None:
    """Добавляет пользователей как участников события."""
    for user in users:
        existing = db.query(EventParticipant).filter(
            EventParticipant.event_id == event.id,
            EventParticipant.user_id == user.id
        ).first()
        if not existing:
            ep = EventParticipant(event_id=event.id, user_id=user.id)
            db.add(ep)
    db.flush()


def _seed_evaluations(db, *, users: list[User], criteria: list[Criterion], event_id: int = None) -> None:
    rng = random.Random(42)

    # If there are already evaluations, don't duplicate.
    existing_q = db.query(Evaluation)
    if event_id:
        existing_q = existing_q.filter(Evaluation.event_id == event_id)
    existing = existing_q.count()
    if existing:
        return

    active_users = [u for u in users if u.is_active]
    if len(active_users) < 3 or not criteria:
        return

    # For each target user create a few evaluations from others
    for target in active_users:
        raters = [u for u in active_users if u.id != target.id]
        rng.shuffle(raters)
        for rater in raters[: min(4, len(raters))]:
            e = Evaluation(event_id=event_id, rater_id=rater.id, target_id=target.id, comment="")
            db.add(e)
            db.flush()

            for crit in criteria:
                # Используем целые числа для оценок
                max_s = int(crit.max_score)
                min_score = max(1, int(max_s * 0.5))  # минимум 50% от макс
                score = rng.randint(min_score, max_s)
                db.add(EvaluationScore(evaluation_id=e.id, criterion_id=crit.id, score=float(score)))

    # Add one intentionally anomalous score to demonstrate highlighting
    target = active_users[0]
    rater = active_users[1]
    crit = criteria[0]
    e = Evaluation(event_id=event_id, rater_id=rater.id, target_id=target.id, comment="(seed) deliberately unusual score")
    db.add(e)
    db.flush()
    db.add(EvaluationScore(evaluation_id=e.id, criterion_id=crit.id, score=float(int(crit.max_score))))


def _has_data() -> bool:
    """Looks at rows only: an older database may lack some of today's tables and columns."""
    existing = set(inspect(engine).get_table_names())
    with engine.connect() as connection:
        return any(
            connection.execute(select(literal(1)).select_from(table).limit(1)).first()
            for table in Base.metadata.sorted_tables if table.name in existing
        )


def main(argv: list[str] | None = None) -> None:
    global _LANG
    parser = argparse.ArgumentParser(description="Create the tables and load demo data.")
    parser.add_argument("--lang", choices=("ru", "en"), default="ru", help="language of the demo data")
    parser.add_argument("--demo", action="store_true",
                        help="add the demo data to a database that already has data")
    args = parser.parse_args(argv)
    _LANG = args.lang

    # Before anything is created or upgraded: a refusal must leave the database as it was.
    if not args.demo and _has_data():
        sys.exit("This database already has data. The demo accounts have a public password, so nothing was changed. "
                 "Only for a local trial: run again with --demo.")

    Base.metadata.create_all(bind=engine)
    migrate(engine)

    db = SessionLocal()
    try:
        # Users - расширенный список
        users = [
            _get_or_create_user(db, nickname="ivanov", full_name=tr("Иванов Иван Иванович"), group=tr("ИС-31"), password="password123"),
            _get_or_create_user(db, nickname="petrova", full_name=tr("Петрова Анна Сергеевна"), group=tr("ИС-31"), password="password123"),
            _get_or_create_user(db, nickname="sidorov", full_name=tr("Сидоров Павел Олегович"), group=tr("ИС-31"), password="password123"),
            _get_or_create_user(db, nickname="smirnova", full_name=tr("Смирнова Мария Ильинична"), group=tr("ИС-32"), password="password123"),
            _get_or_create_user(db, nickname="kuznetsov", full_name=tr("Кузнецов Артём Денисович"), group=tr("ИС-32"), password="password123"),
            _get_or_create_user(db, nickname="volkova", full_name=tr("Волкова Екатерина Павловна"), group=tr("ИС-32"), password="password123"),
            # Дополнительные пользователи
            _get_or_create_user(db, nickname="kozlov", full_name=tr("Козлов Дмитрий Александрович"), group=tr("ИМ-31"), password="password123"),
            _get_or_create_user(db, nickname="morozova", full_name=tr("Морозова Ольга Викторовна"), group=tr("ИМ-31"), password="password123"),
            _get_or_create_user(db, nickname="novikov", full_name=tr("Новиков Алексей Игоревич"), group=tr("ИМ-32"), password="password123"),
            _get_or_create_user(db, nickname="fedorova", full_name=tr("Фёдорова Елена Андреевна"), group=tr("ИМ-32"), password="password123"),
            _get_or_create_user(db, nickname="sokolov", full_name=tr("Соколов Михаил Петрович"), group=tr("ПИ-31"), password="password123"),
            _get_or_create_user(db, nickname="lebedeva", full_name=tr("Лебедева Наталья Сергеевна"), group=tr("ПИ-31"), password="password123"),
        ]

        # Событие 1 - основное
        event1 = _get_or_create_event(db, name=tr("Семестровая оценка 2024"), description=tr("Оценка работы студентов за осенний семестр 2024"), is_active=True)

        # Событие 2 - проектная работа
        event2 = _get_or_create_event(db, name=tr("Проектная работа IT"), description=tr("Оценка командных проектов по информационным технологиям"), is_active=True)
        event2.join_code = DEMO_JOIN_CODE  # to try joining by code; published in the README
        event2.join_code_auto = False
        
        # Событие 3 - неактивное
        event3 = _get_or_create_event(db, name=tr("Хакатон 2023"), description=tr("Прошедший хакатон по разработке приложений"), is_active=False)

        # Критерии для события 1
        criteria1 = [
            _get_or_create_criterion(db, name=tr("Качество"), description=tr("Насколько качественно выполнена работа"), max_score=10, event_id=event1.id),
            _get_or_create_criterion(db, name=tr("Сроки"), description=tr("Соблюдение сроков"), max_score=10, event_id=event1.id),
            _get_or_create_criterion(db, name=tr("Коммуникация"), description=tr("Взаимодействие в команде"), max_score=10, event_id=event1.id),
        ]

        # Критерии для события 2
        criteria2 = [
            _get_or_create_criterion(db, name=tr("Техническая реализация"), description=tr("Качество кода и архитектуры"), max_score=10, event_id=event2.id),
            _get_or_create_criterion(db, name=tr("Презентация"), description=tr("Качество защиты проекта"), max_score=10, event_id=event2.id),
            _get_or_create_criterion(db, name=tr("Инновационность"), description=tr("Оригинальность решения"), max_score=10, event_id=event2.id),
            _get_or_create_criterion(db, name=tr("Работа в команде"), description=tr("Вклад в командную работу"), max_score=10, event_id=event2.id),
        ]

        # Критерии для события 3 (хакатон)
        criteria3 = [
            _get_or_create_criterion(db, name=tr("Креативность"), description=tr("Оригинальность идеи"), max_score=10, event_id=event3.id),
            _get_or_create_criterion(db, name=tr("Реализация"), description=tr("Техническая реализация за ограниченное время"), max_score=10, event_id=event3.id),
        ]

        # Добавляем пользователей как участников событий
        _add_users_to_event(db, users=users[:6], event=event1)  # Первые 6 в событие 1
        _add_users_to_event(db, users=users[4:10], event=event2)  # Средние 6 в событие 2
        _add_users_to_event(db, users=users[6:], event=event3)  # Последние в хакатон

        _seed_evaluations(db, users=users[:6], criteria=[c for c in criteria1 if c.active], event_id=event1.id)
        _seed_evaluations(db, users=users[4:10], criteria=[c for c in criteria2 if c.active], event_id=event2.id)

        db.commit()
        print("OK: DB initialized and seeded")
        print(f"Join code of the second event: {DEMO_JOIN_CODE}")
        print(f"\nСобытия:")
        print(f"  1. {event1.name} (ID: {event1.id}) - активно")
        print(f"  2. {event2.name} (ID: {event2.id}) - активно")
        print(f"  3. {event3.name} (ID: {event3.id}) - неактивно")
        print(f"\nПользователей: {len(users)}")
        print(f"\nТестовые аккаунты:")
        print(f"  ivanov / password123 ({tr('ИС-31')})")
        print(f"  petrova / password123 ({tr('ИС-31')})")
        print(f"  kozlov / password123 ({tr('ИМ-31')})")
        print(f"  novikov / password123 ({tr('ИМ-32')})")
    finally:
        db.close()


if __name__ == "__main__":
    main()
