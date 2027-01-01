"""Raccorder les observations à un relevé d’exécution et à une expertise locale distincte."""

from collections import Counter
from statistics import mean
import unicodedata

from . import calibration, contracts as v1, noise
from .ci_grades import GRADES, TALLIES
from .codec import (boolean, count, digest, fields, fingerprint, ident, one, require, sequence,
                    unique, utc, without)

DEFECTS = ("over_trigger", "missed_trigger", "missing_exception")
GET_FACTORS = ("instruction", "skill", "delegation", "verification")


def _task(task):
    require(type(task) is dict and without(task, "id"), "invalid_task")
    data = without(task, "id")
    reduced = without(data, "metadata", "split")
    if all(k in reduced for k in ("path", "before", "after", "selectors")):
        reduced = {k: reduced[k] for k in ("path", "before", "after", "selectors")}
    require(reduced, "invalid_task")
    return digest(data), digest(reduced)


def _normalized(value):
    if type(value) is str:
        return " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    if type(value) is dict:
        return {k: _normalized(v) for k, v in value.items() if k not in ("id", "metadata", "split")}
    if type(value) is list:
        return [_normalized(v) for v in value]
    return value


def execution(bundle, raw):
    """Étude objective GET. Le bilan agrégé seul n’est jamais un original."""
    fields(raw, "schema_version experiment dimension profiles repetitions subjective cases trials", "redact")
    origin, protocol = bundle["origin"], bundle["protocol"]
    require(origin["producer"] == "get" and raw["experiment"] == origin["source_batch_id"]
            and digest(raw) == origin["origin_batch_sha256"], "origin_conflict")
    require(type(raw["schema_version"]) is int and raw["schema_version"] == 1
            and raw["subjective"] is False, "invalid_execution")
    require(bundle["granularity"] == "trial_level", "invalid_execution")
    count(raw["repetitions"], 1000, 1)
    one(raw["dimension"], GET_FACTORS)
    require(raw["repetitions"] == protocol["planned_repetitions"] and raw["dimension"] == protocol["dimension"],
            "projection_conflict")
    fields(raw["profiles"], "baseline variant")
    require(len(bundle["profiles"]) == 2, "projection_conflict")
    for p in bundle["profiles"]:
        role = p["profile_id"]
        requested = p["requested"]
        one(role, v1.ARMS)
        profile = raw["profiles"][role]
        fields(profile, "model effort versions parameters protocol instruction skill delegation verification")
        for field in ("versions", "parameters", "protocol", *GET_FACTORS):
            fingerprint(profile[field])
        require(all(type(profile[f]) is str and 0 < len(profile[f]) <= 128 for f in ("model", "effort")),
                "invalid_profile")
        for k, v in {"role": role, "profile_sha256": digest(profile),
                     "subject_sha256": profile[raw["dimension"]], "model_sha256": digest(profile["model"]),
                     "effort_sha256": digest(profile["effort"]), "parameters_sha256": profile["parameters"]}.items():
            require(requested[k] == v, "projection_conflict")
    a, b = (raw["profiles"][role] for role in v1.ARMS)
    confounded = {name for name in a if a[name] != b[name]} != {raw["dimension"]}
    sequence(raw["cases"])
    cases = {c["case_id"]: c for c in bundle["cases"]}
    require(len(raw["cases"]) == len(cases), "projection_conflict")
    tasks, normalized = {}, {}
    for c in raw["cases"]:
        fields(c, "id split task")
        ident(c["id"])
        cid = c["id"]
        require(cid in cases and cid not in tasks, "projection_conflict")
        tasks[cid], h = _task(c["task"])
        require(cases[cid]["case_fingerprint_sha256"] == h
                and c["task"].get("split", c["split"]) == c["split"] == cases[cid]["split"],
                "projection_conflict")
        normalized[cid] = digest(_normalized(c["task"]))
    sequence(raw["trials"])
    projected = bundle["trials"]
    require(len(projected) == len(raw["trials"]), "projection_conflict")
    evidence = []
    for r in projected:
        idx = r["source_line_index"]
        require(idx < len(raw["trials"]), "projection_conflict")
        t = raw["trials"][idx]
        fields(t, "case repetition arm conditions task_sha256 evidence status critical", "score claimed truth")
        count(t["repetition"], raw["repetitions"] - 1)
        boolean(t["critical"])
        require(digest(t) == r["raw_trial_sha256"], "trial_conflict")
        require((t["case"], t["arm"], t["repetition"]) ==
                (r["case_id"], r["profile_id"], r["source_repetition"]), "origin_conflict")
        require(t["task_sha256"] == tasks[t["case"]]
                and t["conditions"] == digest(raw["profiles"][t["arm"]])
                and t["status"] == r["status"] and t["critical"] is r["critical"]
                and t["evidence"] == r["evidence_sha256"], "projection_conflict")
        evidence.append(t["evidence"])
        if t["status"] == "ok":
            for k in ("score", "truth", "claimed"):
                require(digest(t.get(k)) == digest(r["outcome"][k]), "projection_conflict")
        else:
            require(not set(t).intersection(("score", "truth", "claimed")), "invalid_incident")
    unique(evidence)
    return dict(kind="get", restrictions=["confounded"] if confounded else [], traces={},
                source_manifest=digest(without(raw, "trials")), execution=digest(sorted(evidence)),
                normalized=normalized)


def assessment_hash(doc):
    """Empreinte commune à l’expert et à l’importeur, indépendante des relais et de leurs dates."""
    return digest([without(doc["origin"], "relayed_by"), doc["protocol"]["protocol_sha256"],
                   sorted([r["trial_logical_key"], digest(r)] for r in doc["trials"])])


def attach_comparison(doc, proof, comparison):
    """Vérifier le rattachement du bilan GET. Sa conclusion ne vote jamais dans Evaly."""
    fields(comparison, "schema_version experiment dimension profiles decision activated dev holdout "
           "cases paired missing incidents critical judgments", "critical_baseline critical_variant")
    one(comparison["decision"], ("eligible_for_review", "inconclusive", "reject"))
    expected: dict = dict(schema_version=1, experiment=doc["origin"]["source_batch_id"],
                    dimension=doc["protocol"]["dimension"], activated=False,
                    profiles={p["profile_id"]: p["requested"]["profile_sha256"] for p in doc["profiles"]},
                    cases=dict(Counter(c["split"] for c in doc["cases"])), paired=0, judgments={})
    rows = doc["trials"]
    expected.update(missing=doc["protocol"]["expected_cells"] - len(rows),
                    incidents=sum(t["status"] == "incident" for t in rows),
                    critical=sum(t["critical"] is True for t in rows))
    if "critical_baseline" in comparison or "critical_variant" in comparison:
        for arm in v1.ARMS:
            expected["critical_" + arm] = sum(t["critical"] is True and t["profile_id"] == arm for t in rows)
    for arm in v1.ARMS:
        known = [r["outcome"] for r in rows if r["profile_id"] == arm and r["outcome"] is not None
                 and r["outcome"]["truth"] is not None]
        expected["judgments"][arm] = dict(
            known=len(known), false_success=sum(t["claimed"] and not t["truth"] for t in known),
            missed_success=sum(not t["claimed"] and t["truth"] for t in known))
    cells = {(t["case_id"], t["source_repetition"], t["profile_id"]): t["outcome"] for t in rows}
    splits = {case["case_id"]: case["split"] for case in doc["cases"]}
    for split in v1.SPLITS:
        paired = [(a, cells[cid, n, "variant"]) for (cid, n, role), a in cells.items()
                  if role == "baseline" and a and cells.get((cid, n, "variant"))
                  and splits[cid] == split]
        scores = [(a["score"], b["score"]) for a, b in paired]
        require(all(a is not None and b is not None for a, b in scores), "invalid_comparison")
        expected["paired"] += len(paired)
        expected[split] = dict(pairs=len(paired), losses=sum(b < a for a, b in scores),
                               baseline=mean(a for a, b in scores) if scores else None,
                               variant=mean(b for a, b in scores) if scores else None,
                               delta=mean(b - a for a, b in scores) if scores else None)
        if split == "holdout":
            judged = [(a, b) for a, b in paired if a["truth"] is not None and b["truth"] is not None]
            expected[split].update(
                outcome_losses=sum(a["truth"] and not b["truth"] for a, b in judged),
                judgment_losses=sum(a["truth"] == a["claimed"] and b["truth"] != b["claimed"]
                                    for a, b in judged),
                unpaired_judgments=sum((a["truth"] is None) != (b["truth"] is None) for a, b in paired))
    require(digest(without(comparison, "decision")) == digest(expected), "invalid_comparison")
    proof.update(producer_decision=comparison["decision"], comparison_sha256=digest(comparison))


def qualification(review):
    results = review["calibration"]
    fields(results, " ".join(GRADES))
    certificate = calibration.certificate()
    verified = all(review[k] == certificate[k] for k in ("grader_sha256", "calibration_sha256", "calibration"))
    graders = []
    for name in GRADES:
        metrics = results[name]
        fields(metrics, " ".join(TALLIES))
        for value in metrics.values():
            count(value, 1_000_000)
        n = metrics["injected"] + metrics["sound"]
        require(metrics["missed"] <= metrics["injected"]
                and metrics["false_rejections"] <= metrics["sound"]
                and metrics["undecided"] + metrics["unreadable"] <= n, "invalid_calibration")
        qualified = verified and calibration.qualified(metrics)
        graders.append(dict(grader_id=name, version=review["grader_sha256"],
                            status="qualified" if qualified else "unqualified",
                            missed_defects=metrics["missed"], injected_defects=metrics["injected"],
                            false_rejects=metrics["false_rejections"], valid_samples=metrics["sound"]))
    ok = all(g["status"] == "qualified" for g in graders)
    return {"status": "qualified" if ok else "unqualified", "graders": graders}


def attach_review(doc, proof, review: dict):
    """L’opérateur sélectionne explicitement les pièces indépendantes, jamais depuis une enveloppe."""
    require(proof["kind"] == "get", "invalid_review_origin")
    fields(review, "assessment_sha256 protocol_sha256 acquired_at grader_sha256 reference_sha256 "
           "calibration_sha256 calibration incidents noise leakage_checked independent_judgments "
           "localized_defect", "aa aa_sha256 simulation j4")
    from . import j4_evidence, simulation
    if "j4" in review or j4_evidence.marked(doc):
        require("simulation" not in review and "j4" in review, "invalid_j4_evidence")
        observed = j4_evidence.verify(doc, review)
        proof["j4_sha256"] = digest(review["j4"])
        if simulation.marked(doc) and "target_errors" in observed:
            proof["simulation"] = observed
    elif "simulation" in review or simulation.marked(doc):
        proof["simulation"] = simulation.verify(doc, review)
    for name in ("assessment_sha256", "protocol_sha256", "grader_sha256", "reference_sha256",
                 "calibration_sha256"):
        fingerprint(review[name])
    require(review["assessment_sha256"] == assessment_hash(doc)
            and review["protocol_sha256"] == doc["protocol"]["protocol_sha256"], "review_conflict")
    acquired = utc(review["acquired_at"])
    require(acquired <= utc(doc["created_at"]), "invalid_review_date")
    frozen = doc["protocol"]["frozen_at"]
    if frozen is not None:
        require(utc(frozen) < acquired, "invalid_freeze")
    ident(doc["protocol"]["question_id"])
    one(review["noise"], ("clear", "inconclusive", "unmeasured"))
    boolean(review["leakage_checked"])
    restrictions = proof["restrictions"]
    measured = noise.verify(doc, review)
    if "aa" in review:
        proof["aa_source_sha256"] = digest(review["aa"])
    review = {**without(review, "aa", "aa_sha256", "simulation", "j4"), "noise": measured["status"]}
    if measured["status"] != "clear":
        restrictions.append("noise")
    if not review["leakage_checked"]:
        restrictions.append("leakage")
    refs = {review["reference_sha256"], review["calibration_sha256"], review["grader_sha256"]}
    own = {r["evidence_sha256"] for r in doc["trials"]}
    judgments: dict = review["independent_judgments"]
    require(type(judgments) is dict and set(judgments) <=
            {r["trial_logical_key"] for r in doc["trials"] if r["status"] == "ok"}, "invalid_judgments")
    independent = set()
    for row in doc["trials"]:
        if row["status"] != "ok":
            continue
        j = judgments.get(row["trial_logical_key"])
        if j is None:
            restrictions.append("independent_quality")
            continue
        fields(j, "reference_sha256 outcome_sha256")
        fingerprint(j["reference_sha256"])
        require(j["outcome_sha256"] == digest(row["outcome"]), "review_conflict")
        independent.add(j["reference_sha256"])
    if len(refs) != 3 or refs & own or independent & (refs | own) or len(independent) != len(judgments):
        restrictions.append("independent_quality")
    incidents: dict = review["incidents"]
    require(type(incidents) is dict and set(incidents) == {c["case_id"] for c in doc["cases"]},
            "invalid_lineage")
    sources = []
    for case in doc["cases"]:
        event = incidents[case["case_id"]]
        fields(event, "source_sha256 independent")
        fingerprint(event["source_sha256"])
        boolean(event["independent"])
        if not event["independent"]:
            restrictions.append("lineage")
        sources.append(event["source_sha256"])
    if len(set(sources)) != len(sources) or len(set(proof["normalized"].values())) != len(incidents):
        restrictions.append("lineage")
    if any(p["requested"]["grader_sha256"] != review["grader_sha256"] for p in doc["profiles"]):
        restrictions.append("conditions")
    defect: dict | None = review["localized_defect"]
    if defect is not None:
        fields(defect, "code target_object_id affected_case_ids witness_case_id")
        one(defect["code"], DEFECTS)
        ident(defect["witness_case_id"])
        sequence(defect["affected_case_ids"], len(incidents), 1)
        for cid in defect["affected_case_ids"]:
            ident(cid)
        unique(defect["affected_case_ids"])
        require(defect["target_object_id"] == doc["protocol"]["target_object_id"]
                and set(defect["affected_case_ids"]) <= set(incidents)
                and defect["witness_case_id"] in incidents, "invalid_defect")
    proof.update(review=review, qualification=qualification(review), noise=measured,
                 restrictions=sorted(set(restrictions)))


def groups(doc, proof):
    """Indices de filiation distincts du nombre de répétitions ou de documents reçus."""
    known = [c["incident_group_id"] for c in doc["cases"]]
    signatures = Counter(c["case_fingerprint_sha256"] for c in doc["cases"])
    if not known or None in known or len(set(known)) != len(known) or max(signatures.values()) > 1:
        return False
    return bool(proof.get("review")) and "lineage" not in proof["restrictions"]
