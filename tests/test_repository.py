import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session

from regulaai.db import repository as repo
from regulaai.db.models import AuditEvent, Base, Finding, ReviewDecision, Task
from regulaai.models.analysis import Confidence, Evidence, GapFinding, GapStatus
from regulaai.models.applicability import ObligationApplicability
from regulaai.models.regulatory import Circular
from regulaai.models.regulatory import Obligation as Ob
from regulaai.models.report import Priority, RemediationTask


@pytest.fixture
def session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def sample(n: int = 3):
    obs = [
        Ob(id=f"OBL-{i:03d}", section=str(i), text=f"Requirement {i}.", obligation_type="process", source_page=1)
        for i in range(1, n + 1)
    ]
    circular = Circular(title="Cyber Circular", obligations=obs)
    applicability = [
        ObligationApplicability(obligation_id=o.id, applies=True, reason="in scope",
                                confidence=Confidence.HIGH, needs_human_review=False)
        for o in obs
    ]
    findings = [
        GapFinding(
            obligation_id=o.id, obligation_text=o.text, status=GapStatus.PARTIAL, rationale="gap",
            evidence=[Evidence(chunk_id="isp:2", source="isp.md", section="2. Vulnerability", text="Once a year.")],
            confidence=Confidence.HIGH, needs_human_review=False,
        )
        for o in obs
    ]
    tasks = [
        RemediationTask(id=f"TASK-{i:03d}", obligation_id=o.id, title=f"Fix {i}", description="Amend.",
                        priority=Priority.MEDIUM, suggested_owner="CISO")
        for i, o in enumerate(obs, start=1)
    ]
    return circular, applicability, findings, tasks


def saved_run(session, thread_id="t1"):
    run = repo.create_run(session, thread_id=thread_id, institution_name="Test Bank")
    repo.save_analysis(session, run, *sample())
    return run


def test_save_analysis_stores_obligations_findings_and_proposed_tasks(session):
    run = saved_run(session)
    report = repo.load_report(session, "t1")
    assert run.status == "awaiting_review"
    assert [o["ref"] for o in report["obligations"]] == ["OBL-001", "OBL-002", "OBL-003"]
    assert report["obligations"][0]["finding_status"] == "partial"
    assert {t["status"] for t in report["tasks"]} == {"proposed"}
    assert session.scalars(select(Finding)).first().evidence[0]["source"] == "isp.md"


def test_review_approves_rejects_and_skips(session):
    run = saved_run(session)
    approved = repo.record_review(session, run, "sakshi", {"TASK-001": "approve", "TASK-002": "reject"})
    statuses = {t["ref"]: t["status"] for t in repo.load_report(session, "t1")["tasks"]}
    assert statuses == {"TASK-001": "approved", "TASK-002": "rejected", "TASK-003": "proposed"}
    assert [t.ref for t in approved] == ["TASK-001"]
    assert run.status == "completed"
    assert session.scalar(select(func.count()).select_from(ReviewDecision)) == 2


def test_second_review_is_refused(session):
    run = saved_run(session)
    repo.record_review(session, run, "r1", {"TASK-001": "approve"})
    with pytest.raises(ValueError):
        repo.record_review(session, run, "r2", {"TASK-002": "approve"})


def test_unknown_task_or_bad_decision_changes_nothing(session):
    run = saved_run(session)
    with pytest.raises(ValueError):
        repo.record_review(session, run, "r1", {"TASK-001": "approve", "TASK-999": "approve"})
    with pytest.raises(ValueError):
        repo.record_review(session, run, "r1", {"TASK-001": "maybe"})
    assert run.status == "awaiting_review"
    assert {t["status"] for t in repo.load_report(session, "t1")["tasks"]} == {"proposed"}


def test_reviewer_name_is_required(session):
    run = saved_run(session)
    with pytest.raises(ValueError):
        repo.record_review(session, run, "  ", {"TASK-001": "approve"})


def test_same_refs_in_two_runs_get_distinct_database_ids(session):
    saved_run(session, "t1")
    saved_run(session, "t2")
    ids = session.scalars(select(Task.id).where(Task.ref == "TASK-001")).all()
    assert len(ids) == 2 and len(set(ids)) == 2


def test_audit_events_are_recorded_in_order(session):
    run = saved_run(session)
    repo.record_review(session, run, "sakshi", {"TASK-001": "approve"})
    events = session.scalars(
        select(AuditEvent.event).where(AuditEvent.run_id == run.id).order_by(AuditEvent.id)
    ).all()
    assert events == ["run_created", "analysis_saved", "review_completed"]