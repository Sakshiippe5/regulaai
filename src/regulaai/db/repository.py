from sqlalchemy import select
from sqlalchemy.orm import Session

from regulaai.db.models import AuditEvent, Finding, Obligation, ReviewDecision, Run, Task
from regulaai.models.analysis import GapFinding
from regulaai.models.applicability import ObligationApplicability
from regulaai.models.regulatory import Circular
from regulaai.models.report import RemediationTask

DECISION_TO_STATUS = {"approve": "approved", "reject": "rejected"}


def add_audit(
    session: Session, event: str, *, run: Run | None = None, actor: str | None = None,
    payload: dict | None = None,
) -> AuditEvent:
    row = AuditEvent(run_id=run.id if run else None, event=event, actor=actor, payload=payload or {})
    session.add(row)
    session.flush()
    return row


def create_run(
    session: Session, *, thread_id: str, institution_name: str, source_file: str | None = None
) -> Run:
    run = Run(
        thread_id=thread_id, institution_name=institution_name,
        source_file=source_file, status="running",
    )
    session.add(run)
    session.flush()
    add_audit(session, "run_created", run=run, payload={"institution": institution_name})
    return run


def get_run(session: Session, thread_id: str) -> Run:
    run = session.scalars(select(Run).where(Run.thread_id == thread_id)).first()
    if run is None:
        raise LookupError(f"No run with thread_id {thread_id}")
    return run


def save_analysis(
    session: Session,
    run: Run,
    circular: Circular,
    applicability: list[ObligationApplicability],
    findings: list[GapFinding],
    tasks: list[RemediationTask],
) -> None:
    """Stores the analysis results of one run. The caller commits."""
    if run.status != "running":
        raise ValueError(f"Run is '{run.status}'; analysis can only be saved for a running run.")

    applic_by_ref = {a.obligation_id: a for a in applicability}
    rows: dict[str, Obligation] = {}
    for o in circular.obligations:
        a = applic_by_ref.get(o.id)
        row = Obligation(
            run_id=run.id, ref=o.id, section=o.section, text=o.text,
            obligation_type=o.obligation_type.value, deadline=o.deadline, source_page=o.source_page,
            applies=a.applies if a else None,
            applicability_reason=a.reason if a else None,
            applicability_confidence=a.confidence.value if a else None,
            applicability_needs_review=a.needs_human_review if a else False,
        )
        session.add(row)
        rows[o.id] = row
    session.flush()  # gives every obligation its database id

    for f in findings:
        session.add(Finding(
            run_id=run.id, obligation_id=rows[f.obligation_id].id, status=f.status.value,
            rationale=f.rationale, confidence=f.confidence.value,
            needs_human_review=f.needs_human_review,
            evidence=[e.model_dump() for e in f.evidence],
        ))
    for t in tasks:
        session.add(Task(
            run_id=run.id, obligation_id=rows[t.obligation_id].id, ref=t.id, title=t.title,
            description=t.description, priority=t.priority.value,
            suggested_owner=t.suggested_owner, due_date=t.due_date, status=t.status.value,
        ))

    run.circular_title = circular.title
    run.status = "awaiting_review" if tasks else "completed"
    session.flush()
    add_audit(
        session, "analysis_saved", run=run,
        payload={"obligations": len(circular.obligations), "findings": len(findings), "tasks": len(tasks)},
    )


def record_review(
    session: Session, run: Run, reviewer: str, decisions: dict[str, str]
) -> list[Task]:
    """decisions maps a task ref (TASK-001) to 'approve' or 'reject'.
    Tasks left out stay 'proposed'. Returns the approved tasks. The caller commits."""
    # --- validate everything first, so a bad request changes nothing ---
    if run.status != "awaiting_review":
        raise ValueError(f"Run is '{run.status}'; only a run awaiting review can be reviewed.")
    if not reviewer.strip():
        raise ValueError("reviewer is required for the audit trail.")
    tasks = {t.ref: t for t in session.scalars(select(Task).where(Task.run_id == run.id))}
    unknown = sorted(set(decisions) - set(tasks))
    if unknown:
        raise ValueError(f"Unknown task refs: {unknown}")
    bad = {ref: d for ref, d in decisions.items() if d not in DECISION_TO_STATUS}
    if bad:
        raise ValueError(f"Decisions must be 'approve' or 'reject': {bad}")

    # --- apply ---
    reviewer = reviewer.strip()
    approved: list[Task] = []
    for ref, decision in decisions.items():
        task = tasks[ref]
        task.status = DECISION_TO_STATUS[decision]
        session.add(ReviewDecision(run_id=run.id, task_id=task.id, reviewer=reviewer, decision=decision))
        if decision == "approve":
            approved.append(task)
    run.status = "completed"
    session.flush()
    add_audit(
        session, "review_completed", run=run, actor=reviewer,
        payload={
            "decisions": decisions,
            "skipped": sorted(set(tasks) - set(decisions)),
            "tasks_approved": [t.ref for t in approved],
        },
    )
    return approved


def load_report(session: Session, thread_id: str) -> dict:
    """A plain dictionary describing the run, ready to be returned by an API."""
    run = get_run(session, thread_id)
    obligations = session.scalars(
        select(Obligation).where(Obligation.run_id == run.id).order_by(Obligation.ref)
    ).all()
    findings = {f.obligation_id: f for f in session.scalars(select(Finding).where(Finding.run_id == run.id))}
    tasks = session.scalars(select(Task).where(Task.run_id == run.id).order_by(Task.ref)).all()
    return {
        "run": {
            "thread_id": run.thread_id, "institution": run.institution_name,
            "circular": run.circular_title, "status": run.status,
        },
        "obligations": [
            {
                "ref": o.ref, "section": o.section, "applies": o.applies,
                "finding_status": findings[o.id].status if o.id in findings else None,
            }
            for o in obligations
        ],
        "tasks": [
            {
                "ref": t.ref, "title": t.title, "priority": t.priority, "owner": t.suggested_owner,
                "status": t.status, "due_date": t.due_date.isoformat() if t.due_date else None,
            }
            for t in tasks
        ],
    }