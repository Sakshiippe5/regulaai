import argparse
import uuid
from pathlib import Path

from regulaai.db import repository as repo
from regulaai.db.session import make_session_factory
from regulaai.graph.workflow import build_graph, get_state, pending_review, start_run, submit_review
from regulaai.ingestion.pdf_reader import read_pdf
from regulaai.models.institution import InstitutionProfile
from regulaai.rag.chunking import load_policies
from regulaai.rag.embeddings import FastEmbedder
from regulaai.rag.index import PolicyIndex

parser = argparse.ArgumentParser()
parser.add_argument("profile", nargs="?", default="data/institutions/sample_ucb.json")
args = parser.parse_args()

profile = InstitutionProfile.model_validate_json(Path(args.profile).read_text(encoding="utf-8"))
pdf_path = "data/circulars/sample_cyber_circular.pdf"

index = PolicyIndex(FastEmbedder())
index.build(load_policies("data/policies"))
graph = build_graph(index)
factory = make_session_factory()
thread_id = str(uuid.uuid4())


def print_summary():
    with factory() as session:
        report = repo.load_report(session, thread_id)
    print(f"\nSaved in PostgreSQL: run '{report['run']['status']}' for {report['run']['institution']}")
    for o in report["obligations"]:
        print(f"  {o['ref']} | applies={o['applies']} | {o['finding_status']}")
    for t in report["tasks"]:
        print(f"  {t['ref']} | {t['priority']} | {t['status']} | {t['title']}")


with factory.begin() as session:  # commits at the end of the block
    repo.create_run(session, thread_id=thread_id, institution_name=profile.name,
                    source_file=Path(pdf_path).name)

start_run(graph, read_pdf(pdf_path), profile, thread_id)
state = get_state(graph, thread_id)

with factory.begin() as session:
    run = repo.get_run(session, thread_id)
    repo.save_analysis(session, run, state.circular, state.applicability,
                       state.findings, state.report.tasks)

review = pending_review(graph, thread_id)
if review is None:
    print("Nothing to review: no remediation tasks were proposed.")
    print_summary()
    raise SystemExit(0)

print(f"\nThe run is PAUSED. {len(review['tasks'])} proposed tasks await your review.\n")
reviewer = input("Reviewer role or name: ").strip() or "unknown"

decisions = {}
for t in review["tasks"]:
    print(f"\n{t['id']} | {t['obligation_id']} | priority={t['priority']} | owner={t['suggested_owner']}")
    print(f"   {t['title']}: {t['description']}")
    choice = input("   [a]pprove / [r]eject / [s]kip: ").strip().lower()
    if choice == "a":
        decisions[t["id"]] = "approve"
    elif choice == "r":
        decisions[t["id"]] = "reject"

submit_review(graph, thread_id, reviewer, decisions)

with factory.begin() as session:
    run = repo.get_run(session, thread_id)
    repo.record_review(session, run, reviewer, decisions)

print_summary()