"""Pièces du contrôle préalable, du contraste principal et du lot de déclenchement."""

from decimal import Decimal
import re

from . import calibration, ci_evidence, contracts as v1, j4_protocol as protocol, noise
from .codec import digest, fields, require, sequence, unique, utc, without
from .j4_budget import Budget
from .j4_chat import Conversation

PHASES = {"j4a": (("A1", "A2"), ("A", "B", "C", "D")), "j4b": (("A", "B"),)}


def marked(doc):
    return any(value in (protocol.LOOPBACK, protocol.PROVIDER) for value in
               (doc["origin"]["producer_version"], doc["protocol"]["protocol_id"]))


def _version(plan):
    return protocol.LOOPBACK if plan["draft"]["synthetic"] else protocol.PROVIDER


def schedule(cases, arms):
    # Alterner le premier bras d’une paire ou d’un quadruplet, sans partager les conversations.
    for n in range(3):
        for i, case in enumerate(cases):
            start = (i + n) % len(arms)
            for arm in arms[start:] + arms[:start]:
                yield case, arm, n


def _unconfirmed(records):
    return sorted({row["arm"] for row in records
                   if any(turn.get("model_revision_confirmed") is False for turn in row["turns"])})


def _profiles(plan, arms, missing):
    raw, requested = {}, []
    draft, pin = plan["draft"], plan["binding"]
    revision = digest([pin["model_revision"], pin["provider_name"]])
    grader = draft["calibration_ref"]["grader_sha256"]
    verification = digest([grader, plan["evaluator_sha256"]])
    parameters = digest(without(pin, "usage_references"))
    for arm, role in zip(arms, v1.ARMS, strict=True):
        subject = draft["skills"][protocol.factors(draft, arm)[0]]["sha256"]
        profile = dict(model=pin["model_id"], effort=pin["effort"], versions=revision, parameters=parameters,
                       protocol=plan["protocol_sha256"], instruction=digest(draft["request_template_f1"]),
                       skill=subject, delegation=digest(False), verification=verification)
        raw[role] = profile
        settings: dict = dict(role=role, model_sha256=digest(pin["model_id"]), model_revision_sha256=revision,
                        effort_sha256=digest(pin["effort"]), agent_sha256=digest(_version(plan)),
                        transport_sha256=digest([_version(plan), pin["provider_only"]]),
                        environment_sha256=digest(draft["context"]), root_sha256=digest("isolated-ci"),
                        parameters_sha256=parameters, grader_sha256=grader, subject_sha256=subject,
                        profile_sha256=digest(profile))
        if role in missing:
            settings["model_revision_sha256"] = None
        requested.append(dict(profile_id=role, requested=settings,
                              observable_fields_missing=["model_revision_sha256"] if role in missing else [],
                              context_files_sha256={"ci-debug": subject}))
    return raw, requested


def _design(plan, lot, size):
    draft = plan["draft"]
    return dict(protocol_id=_version(plan), protocol_status="preregistered_frozen", frozen_at=plan["frozen_at"],
                planned_repetitions=3, expected_cells=6 * size, economic_limits=draft["economic_limits"],
                question_id="ci-debug-" + lot, target_object_id="ci-debug-logs", dimension="skill",
                loading_mode=draft["loading_mode_" + lot], change_kind="modify")


def check_control(doc, plan):
    """Vérifier le plan fixé avant A/A sans produire une seule observation A/B."""
    protocol.validate(plan)
    cases = protocol.inventory(plan, "j4a")
    missing = {p["profile_id"] for p in doc["profiles"] if p["requested"]["model_revision_sha256"] is None}
    _, requested = _profiles(plan, ("A1", "A2"), missing)
    require(without(doc["protocol"], "protocol_sha256") == _design(plan, "j4a", len(cases))
            and doc["origin"]["producer"] == "get" and doc["origin"]["producer_version"] == _version(plan)
            and doc["profiles"] == requested and doc["cases"] == ci_evidence.inventory(cases), noise.MISMATCH)
    by_id = {c["case_id"]: protocol.conditions(plan, c, "A", True) for c in cases}
    for t in doc["trials"]:
        if t["status"] == "ok":
            require(t["trial_conditions"] == by_id[t["case_id"]], noise.MISMATCH)


def project(plan, lot, run_id, records, created_at, *, control=False):
    cases = protocol.inventory(plan, lot)
    arms = ("A1", "A2") if control else ("A", "B")
    # C partage S0 avec A, D partage S1 avec B. Un tour non attribué invalide la comparaison du lot.
    missing = {v1.ARMS[0] if arm in ("A1", "A", "C") else v1.ARMS[1] for arm in _unconfirmed(records)}
    profiles, requested = _profiles(plan, arms, missing)
    batch = "j4-" + digest([plan["protocol_sha256"], lot, run_id, list(arms)])[:32]
    # L’identité du lot demeure stable. Les preuves A/B engagent aussi les observations C et D.
    cohort = digest(records)
    index = {(o["case_id"], o["arm"], o["repetition"]): dict(o, cohort_sha256=cohort)
             for o in records if o["arm"] in arms}

    def metrics(record):
        return {key: record[key] for key in ("elapsed_s", "cost_usd", "tokens_total", "retries", "trial_conditions")}

    return ci_evidence.project(cases=cases, profiles=profiles, requested=requested, records=index, arms=arms,
                               batch=batch, protocol=_design(plan, lot, len(cases)), created_at=created_at,
                               metrics=metrics)


def _triggers(rows):
    loaded = [r for r in rows if r["outcome"]["skill_loaded"]]
    return dict(loaded=len(loaded),
                missed_trigger=sum(r["grades"] is not None and not r["outcome"]["skill_loaded"] for r in rows),
                over_trigger=sum(r["grades"] is None for r in loaded))


def summary(lot, records):
    missing = _unconfirmed(records)
    limits = {"unconfirmed_revision_arms": missing} if missing else {}
    if lot == "j4b":
        return dict(trigger=_triggers(records), **limits,
                    trigger_by_arm={arm: _triggers([r for r in records if r["arm"] == arm]) for arm in "AB"})
    errors = {arm: sum(r["outcome"]["target_errors"] for r in records if r["arm"] == arm) for arm in "ABCD"}
    return dict(target_errors=errors, **limits,
                contrasts=dict(paragraph=errors["B"] - errors["A"],
                description=errors["C"] - errors["A"], interaction=errors["D"] - errors["C"]
                - errors["B"] + errors["A"]))


def documents(plan, lot, run_id, records, aa, acquired_at, created_at):
    from .source import assessment_hash

    study, raw, references, incidents = project(plan, lot, run_id, records, created_at)
    cert = plan["draft"]["calibration_ref"]
    # Le rejeu utilise les tours reçus, jamais les notes ou les totaux fournis.
    rows = [{k: row[k] for k in ("case_id", "arm", "repetition", "turns", "elapsed_s")} for row in records]
    review: dict = dict(assessment_sha256=assessment_hash(study), protocol_sha256=study["protocol"]["protocol_sha256"],
                        acquired_at=acquired_at, grader_sha256=cert["grader_sha256"],
                        reference_sha256=digest([plan["protocol_sha256"], references]),
                        calibration_sha256=cert["calibration_sha256"], calibration=calibration.certificate()["calibration"],
                        incidents=incidents, independent_judgments=references, leakage_checked=True,
                        localized_defect=None, noise="unmeasured",
                        j4=dict(plan=plan, lot=lot, run_id=run_id, observations=rows))
    if aa is not None:
        measured = noise.measure(aa, study)
        review.update(aa=aa, aa_sha256=measured["aa_sha256"], noise=measured["status"])
    return dict(study=study, execution=raw, review=review)


def verify(doc, review):
    """Reconstruire les traces, les notes et les deux études sans requête HTTP."""
    data = review.get("j4")
    fields(data, "plan lot run_id observations")
    plan, lot, run_id = data["plan"], data["lot"], data["run_id"]
    protocol.validate(plan)
    require(lot in ("j4a", "j4b") and type(run_id) is str and re.fullmatch("[a-f0-9]{32}", run_id),
            "invalid_j4_evidence")
    cases = protocol.inventory(plan, lot)
    budget = Budget(plan, lot)
    rows = data["observations"]
    total = 144 if lot == "j4a" else 30
    sequence(rows, total, total)
    records, ids = [], []
    aa = None
    for arms in PHASES[lot]:
        for case, arm, n in schedule(cases, arms):
            row = rows[len(records)]
            require((case["case_id"], arm, n) == (row["case_id"], row["arm"], row["repetition"]),
                    "invalid_j4_evidence")
            dialogue = Conversation(plan, case, arm, n, "")
            sequence(row["turns"], plan["binding"]["max_turns"], 1)
            for turn in row["turns"]:
                budget.before(arm, Decimal(0))
                budget.charge(arm, turn)
                dialogue.accept(turn)
                ids.append(turn["id"])
            record = dialogue.record(row["elapsed_s"])
            budget.finish(arm, Decimal(str(row["elapsed_s"])))
            records.append(record)
        if arms[0] == "A1":
            aa = project(plan, lot, run_id, records, review["aa"]["created_at"], control=True)[0]
            require(utc(aa["created_at"]) <= utc(review["acquired_at"]) <= utc(doc["created_at"]), "invalid_clock")
            require(noise.measure(aa, preregistered=plan)["status"] == "clear", "aa_inconclusive")
    unique(ids)
    rebuilt = documents(plan, lot, run_id, records, aa, review["acquired_at"], doc["created_at"])
    require(digest(doc) == digest(rebuilt["study"]) and digest(review) == digest(rebuilt["review"]),
            "invalid_j4_evidence")
    return summary(lot, records)
