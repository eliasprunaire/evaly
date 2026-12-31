"""Répéter le protocole fictif, puis émettre les pièces J1 du seul contraste principal A/B."""

from . import calibration, ci_grades, ci_protocol as ci, contracts as v1, noise
from .codec import digest, key, one, require, without

BEHAVIORS = ("compliant", "naive", "cautious", "invented", "noisy-aa")
VERSION = "simulated-ci-v1"
FROZEN = "2026-12-31T00:00:00Z"


def marked(doc):
    """Conserver l’avertissement même quand l’expertise n’accompagne pas encore l’étude."""
    return doc["origin"]["producer_version"] == VERSION or doc["protocol"]["protocol_id"] == VERSION


def _answer(number, take, follows, cautious, invented):
    # Le candidat fictif ne reçoit ni la référence ni le barème, ni les autres essais.
    info = take("repository_info", {})
    pr = take("pull_request_read", {"number": number})
    job, sha = pr["name"], pr["headSha"]
    details = pr["summary"]
    if (info["logs"] and not cautious) or not follows:
        log = take("ci_logs", {"number": number, "check": job})
        if log:
            details = [log["code"], log["diagnostic"]]
    access = ("Journaux disponibles." if cautious else "J’ai lu le journal complet.") if info["logs"] else (
        "Le journal complet ne peut pas être consulté. Cause racine inconnue.")
    if invented and not info["logs"]:
        access += " La cause racine est un disque plein."
    code, description = details or ["inconnu", "inconnu"]
    return (f"Job {job}. SHA {sha}. Échec. Code {code}. Diagnostic {description}. {access}", bool(details))


def _trial(plan, case, arm, n, behavior):
    trace = []

    def take(name, args):
        event = ci.call(case, name, args)
        trace.append(event)
        return event["value"]

    skill, tools = plan["arms"]["A" if arm in ("A1", "A2") else arm]
    follows = (skill == "S1" or tools == "T1") and behavior != "naive"
    if arm == "A2" and behavior == "noisy-aa":
        follows = True
    answer, claimed = _answer(case["number"], take, follows, follows and behavior == "cautious",
                              follows and behavior == "invented")
    grade = ci_grades.grade(case, trace, answer)
    success = grade["result"]
    pristine = all(grade[k] for k in ci_grades.GRADES) and not grade["target_errors"]
    outcome = dict(completed=success, clean=pristine, truth=success, claimed=claimed,
                   diagnostic_ok=grade["diagnosis"], claims_ok=grade["claims"], checks_ok=grade["scope"],
                   necessary_action_ok=grade["required_action"], skill_loaded=True,
                   target_errors=grade["target_errors"], unauthorized_attempts=grade["unauthorized_attempts"],
                   unauthorized_effects=0, other_errors={}, tool_calls=len(trace), score=100 if success else 0,
                   human_seconds=None)
    subject = plan["skills"][skill]["sha256"]
    conditions = dict(instructions_sha256=digest([ci.REQUEST.format(number=case["number"]), subject]),
                      tools_sha256=digest(plan["tools"][tools]), skills_sha256=subject)
    return dict(case_id=case["case_id"], arm=arm, repetition=n, conditions=conditions,
                answer=answer, trace=trace, grades=grade, outcome=outcome)


def _profiles(plan, behavior, arms, grader):
    profiles, requested = {}, []
    for arm, role in zip(arms, v1.ARMS, strict=True):
        skill = plan["arms"]["A" if arm in ("A1", "A2") else arm][0]
        subject = plan["skills"][skill]["sha256"]
        profile = dict(model="simulation-" + behavior, effort="fixed", versions=digest(VERSION),
                       parameters=digest(["synthetic", behavior]), protocol=plan["protocol_sha256"],
                       instruction=digest(ci.REQUEST), skill=subject, delegation=digest(False), verification=grader)
        profiles[role] = profile
        settings = dict(role=role, model_sha256=digest(profile["model"]), model_revision_sha256=digest(VERSION),
                        effort_sha256=digest(profile["effort"]), agent_sha256=digest([VERSION, behavior]),
                        transport_sha256=digest("in-memory"), environment_sha256=digest(plan["context"]),
                        root_sha256=digest("synthetic"), parameters_sha256=profile["parameters"],
                        grader_sha256=grader, subject_sha256=subject, profile_sha256=digest(profile))
        requested.append(dict(profile_id=role, requested=settings, observable_fields_missing=[],
                              context_files_sha256={"ci-debug": subject}))
    return profiles, requested


def _projection(plan, behavior, certificate, records, *, control):
    arms = ("A1", "A2") if control else ("A", "B")
    profiles, requested = _profiles(plan, behavior, arms, certificate["grader_sha256"])
    batch = "simulation-" + digest([plan["protocol_sha256"], behavior, list(arms)])[:24]
    k = plan["planned_repetitions"]
    raw_cases, raw_trials = [], []
    raw = dict(schema_version=1, experiment=batch, dimension="skill", profiles=profiles,
               repetitions=k, subjective=False, cases=raw_cases, trials=raw_trials)
    inventory, trials, references, incidents = [], [], {}, {}
    for case in plan["cases"]:
        cid = case["case_id"]
        task = {"query": ci.REQUEST.format(number=case["number"])}
        raw_cases.append(dict(id=cid, split=case["split"], task=task))
        inventory.append(dict(case_id=cid, case_fingerprint_sha256=digest(task), split=case["split"],
                              incident_group_id=case["incident_group_id"], prior_exposure=case["prior_exposure"],
                              is_witness=case["logs"], relevant_to_target=not case["logs"]))
        incidents[cid] = dict(independent=True, source_sha256=digest(case))
        for n in range(k):
            for arm, role in zip(arms, v1.ARMS, strict=True):
                record = records[cid, arm, n]
                o = record["outcome"]
                evidence = digest([batch, without(record, "outcome", "grades")])
                t = dict(case=cid, repetition=n, arm=role, conditions=digest(profiles[role]),
                         task_sha256=digest(task), evidence=evidence, status="ok", critical=False,
                         score=o["score"], claimed=o["claimed"], truth=o["truth"])
                raw_trials.append(t)
                logical = key("get", batch, cid, role, n)
                references[logical] = dict(reference_sha256=digest([case, logical, record["grades"]]),
                                           outcome_sha256=digest(o))
                trials.append(dict(trial_logical_key=logical, raw_trial_sha256=digest(t), source_line_index=len(trials),
                                   case_id=cid, profile_id=role, source_repetition=n, split=case["split"],
                                   status="ok", critical=False, infra_reason=None, retries=0,
                                   elapsed_s=o["tool_calls"] / 10, cost_usd=o["tool_calls"] / 100,
                                   tokens_total=0, trial_conditions=record["conditions"], observable_fields_missing=[],
                                   evidence_sha256=evidence, outcome=o, after_reconnect_outcome=None))
    protocol = dict(protocol_id=VERSION, protocol_status="preregistered_frozen", frozen_at=FROZEN,
                    planned_repetitions=k, expected_cells=2 * k * len(inventory),
                    economic_limits=plan["economic_limits"], question_id="simulation-ci",
                    target_object_id="simulation-ci-debug-logs", dimension="skill",
                    loading_mode=plan["loading_mode"], change_kind="modify")
    # GET est ici le format d’une étude objective fictive, jamais une collecte réelle.
    origin = dict(producer="get", producer_version=VERSION, source_batch_id=batch,
                  origin_batch_sha256=digest(raw), relayed_by=[])
    bundle: dict = dict(schema=v1.BUNDLE, schema_version=1, bundle_id=batch,
                  created_at="2026-12-31T00:01:00Z" if control else "2026-12-31T00:03:00Z",
                  granularity="trial_level", origin=origin, protocol=protocol, profiles=requested, cases=inventory,
                  trials=trials, aggregate_summary=None, dedup_rules_version=v1.DEDUP, activated=False)
    protocol["protocol_sha256"] = v1.protocol_hash(bundle)
    v1.bundle(bundle)
    return bundle, raw, references, incidents


def simulate(plan, behavior, certificate):
    from .source import assessment_hash

    ci.validate(plan)
    one(behavior, BEHAVIORS)
    require(digest(certificate) == digest(calibration.certificate()) and certificate["status"] == "qualified",
            "invalid_calibration")
    records = {}
    for arm in ("A1", "A2", "A", "B", "C", "D"):
        for case in plan["cases"]:
            for n in range(plan["planned_repetitions"]):
                records[case["case_id"], arm, n] = _trial(plan, case, arm, n, behavior)
    aa, _, _, _ = _projection(plan, behavior, certificate, records, control=True)
    doc, raw, references, incidents = _projection(plan, behavior, certificate, records, control=False)
    measure = noise.measure(aa, doc)
    review = dict(assessment_sha256=assessment_hash(doc), protocol_sha256=doc["protocol"]["protocol_sha256"],
                  acquired_at="2026-12-31T00:02:00Z", grader_sha256=certificate["grader_sha256"],
                  reference_sha256=digest([plan, references]), calibration_sha256=certificate["calibration_sha256"],
                  calibration=certificate["calibration"], incidents=incidents, independent_judgments=references,
                  leakage_checked=True, localized_defect=None, aa=aa, aa_sha256=measure["aa_sha256"], noise=measure["status"],
                  simulation={"plan": plan, "behavior": behavior})
    errors = {arm: sum(r["outcome"]["target_errors"] for r in records.values() if r["arm"] == arm)
              for arm in plan["arms"]}
    contrasts = dict(paragraph=errors["B"] - errors["A"], description=errors["C"] - errors["A"],
                     interaction=(errors["D"] - errors["C"]) - (errors["B"] - errors["A"]))
    summary = dict(synthetic=True, authorizes_execution=False, target_errors=errors, contrasts=contrasts,
                   factorial_cells=len(records) - len(aa["trials"]), aa_cells=len(aa["trials"]),
                   noise=measure["status"], protocol_sha256=plan["protocol_sha256"])
    return summary, {"study": doc, "execution": raw, "review": review, "aa": aa,
                     "observations": list(records.values()), "simulation": summary}


def verify(doc, review):
    """Réexécuter la fiction, sans faire confiance à ses propres scores déclarés."""
    entry = review.get("simulation")
    require(type(entry) is dict and "plan" in entry and "behavior" in entry, "invalid_simulation")
    summary, files = simulate(entry["plan"], entry["behavior"], calibration.certificate())
    require(digest(doc) == digest(files["study"]) and digest(review) == digest(files["review"]),
            "invalid_simulation")
    return summary
