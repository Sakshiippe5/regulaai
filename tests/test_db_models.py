import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from regulaai.db.models import Base, Finding, Obligation, Run, Task


@pytest.fixture
def session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")  # SQLite ignores FKs by default

    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def add_run(s, thread_id="t1"):
    run = Run(thread_id=thread_id, institution_name="Test Bank")
    s.add(run)
    s.flush()
    return run


def add_obligation(s, run, ref="OBL-001"):
    ob = Obligation(run_id=run.id, ref=ref, section="3.2", text="Do it.", obligation_type="process")
    s.add(ob)
    s.flush()
    return ob


def add_task(s, run, ob, ref="TASK-001"):
    t = Task(run_id=run.id, obligation_id=ob.id, ref=ref, title="Fix", description="Amend.",
             priority="medium", suggested_owner="CISO")
    s.add(t)
    s.flush()
    return t


def test_task_ids_are_unique_across_runs_even_when_refs_repeat(session):
    r1, r2 = add_run(session, "t1"), add_run(session, "t2")
    t1 = add_task(session, r1, add_obligation(session, r1))
    t2 = add_task(session, r2, add_obligation(session, r2))
    assert t1.ref == t2.ref == "TASK-001"
    assert t1.id != t2.id


def test_same_task_ref_twice_in_one_run_is_rejected(session):
    run = add_run(session)
    ob = add_obligation(session, run)
    add_task(session, run, ob)
    with pytest.raises(IntegrityError):
        add_task(session, run, ob)


def test_deleting_a_run_removes_its_children(session):
    run = add_run(session)
    add_task(session, run, add_obligation(session, run))
    session.delete(run)
    session.flush()
    assert session.scalar(select(func.count()).select_from(Obligation)) == 0
    assert session.scalar(select(func.count()).select_from(Task)) == 0


def test_json_evidence_round_trips(session):
    run = add_run(session)
    ob = add_obligation(session, run)
    evidence = [{"source": "isp.md", "section": "2. Vulnerability", "text": "Once a year."}]
    f = Finding(run_id=run.id, obligation_id=ob.id, status="partial", rationale="yearly",
                confidence="high", evidence=evidence)
    session.add(f)
    session.flush()
    session.expire_all()
    assert session.scalars(select(Finding)).one().evidence == evidence