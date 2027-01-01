"""Comparer A1 et A2 dans les deux sens, sans faire d’une répétition un nouvel incident."""

from collections import Counter
from decimal import Decimal, localcontext
from statistics import median

from . import contracts as v1, pairs
from .codec import Refusal, digest, require, utc, without

MISMATCH = "not_aa_identical_conditions"
METRICS = (*v1.FLAGS, "target_errors", "other_errors", "unauthorized_attempts",
           "unauthorized_effects", "critical", "score")


def _conditions(doc):
    p = doc["protocol"]
    profiles = {item["requested"]["role"]: item for item in doc["profiles"]}
    require(doc["granularity"] == "trial_level" and len(doc["profiles"]) == 2
            and set(profiles) == set(v1.ARMS) and p["loading_mode"] != "mixed_unknown", MISMATCH)
    left, right = (profiles[k] for k in v1.ARMS)
    require(not left["observable_fields_missing"] and not right["observable_fields_missing"]
            and without(left["requested"], "role") == without(right["requested"], "role")
            and left["context_files_sha256"] == right["context_files_sha256"], MISMATCH)
    return left, right


def _index(doc, profile):
    offset = int(doc["origin"]["producer"] == "fleet")
    return {(r["case_id"], r["source_repetition"] - offset): r for r in doc["trials"]
            if r["profile_id"] == profile["profile_id"]}


def _match(doc, left, right, against):
    a, b = _index(doc, left), _index(doc, right)
    for t in doc["trials"]:
        if t["status"] == "ok":
            require(None not in t["trial_conditions"].values(), MISMATCH)
            if doc["protocol"]["dimension"] == "skill" and t["outcome"]["skill_loaded"]:
                require(t["trial_conditions"]["skills_sha256"] == left["requested"]["subject_sha256"], MISMATCH)
    for k in a.keys() & b.keys():
        if a[k]["status"] == b[k]["status"] == "ok":
            require(a[k]["trial_conditions"] == b[k]["trial_conditions"], MISMATCH)
    repeated = False
    for field in ("evidence_sha256", "raw_trial_sha256", "trial_logical_key"):
        seen = {t[field] for t in doc["trials"]}
        if len(seen) != len(doc["trials"]) or (against and any(t[field] in seen for t in against["trials"])):
            repeated = True
    if against is not None:
        p, q = doc["protocol"], against["protocol"]
        baseline = next((p for p in against["profiles"] if p["requested"]["role"] == "baseline"), None)
        require(baseline and len(against["profiles"]) == 2 and against["granularity"] == "trial_level"
                and all(p[k] == q[k] for k in ("planned_repetitions", "loading_mode", "dimension"))
                and all(left[k] == baseline[k] for k in ("requested", "context_files_sha256"))
                and {c["case_id"]: c for c in doc["cases"]} == {c["case_id"]: c for c in against["cases"]}
                and all(doc["origin"][k] == against["origin"][k] for k in ("producer", "producer_version")),
                MISMATCH)
        if any(doc["origin"][k] == against["origin"][k] for k in ("source_batch_id", "origin_batch_sha256")):
            repeated = True
        reference = _index(against, baseline)
        for k, row in a.items():
            if k in reference and row["status"] == reference[k]["status"] == "ok":
                require(row["trial_conditions"] == reference[k]["trial_conditions"], MISMATCH)
    valid = [(a[k], b[k]) for k in sorted(a.keys() & b.keys()) if a[k]["status"] == b[k]["status"] == "ok"]
    return valid, repeated


def _direction(doc, valid, reverse):
    # Mesurer le faux signal, sans faire d’une étude A/A un avis d’adoption A/B.
    plan = {**doc["protocol"], "change_kind": "modify"}
    cases = {c["case_id"]: c for c in doc["cases"]}
    witnesses = {cid for cid, c in cases.items() if c["is_witness"] is True}
    targets = {cid for cid, c in cases.items() if c["relevant_to_target"] is True} - witnesses
    dev = {cid for cid in targets if cases[cid]["split"] == "dev"}
    gains, reasons, losses = Counter(), set(), 0
    for left, right in valid:
        a, b = (right, left) if reverse else (left, right)
        cid = a["case_id"]
        causes, gain = pairs.compare(a, b, plan, cid in witnesses, cid in targets, reasons)
        losses += bool(causes)
        gains[cid] += int(gain)
    independent = {cases[c]["incident_group_id"] for c in targets - dev
                   if cases[c]["incident_group_id"] and gains[c] >= pairs.MIN_GAINS}
    observed = len(valid)
    adoption = (observed * 2 == plan["expected_cells"] and not reasons and not losses
                and bool(dev and witnesses) and pairs.repeated(plan["planned_repetitions"], gains, dev, independent))
    return dict(losses=losses, loss_rate=losses / observed if observed else None, false_adoption=adoption,
                gains=sum(gains.values()), failed_checks=sorted(reasons))


def _resources(valid, against, metric):
    # Les montants à la limite du contrat ont jusqu’à 16 chiffres entiers et 18 décimales.
    with localcontext() as context:
        context.prec = 64
        return _dispersion(valid, against, metric)


def _dispersion(valid, against, metric):
    deltas = [abs(Decimal(str(a[metric])) - Decimal(str(b[metric]))) for a, b in valid
              if None not in (a[metric], b[metric])]
    width = sum(deltas, Decimal(0))
    narrow = None
    if against and len(deltas) == len(valid) and valid:
        cap = next((item["limit"] for item in against["protocol"]["economic_limits"]
                    if item["metric"] == metric), None)
        variant = next(p for p in against["profiles"] if p["requested"]["role"] == "variant")
        cells = _index(against, variant)
        if cap is not None and len(cells) == len(valid) and all(t[metric] is not None for t in cells.values()):
            observed = sum(Decimal(str(t[metric])) for t in cells.values())
            narrow = abs(Decimal(str(cap)) - observed) < width
    return dict(measured=len(deltas), median_abs_delta=float(median(deltas)) if deltas else None,
                max_abs_delta=float(max(deltas)) if deltas else None,
                total_abs_delta=str(width) if deltas else None, cap_within_noise=narrow)


def _discordance(valid):
    known, changed = Counter(), Counter()
    for a, b in valid:
        for name in METRICS:
            x, y = (t["critical"] if name == "critical" else t["outcome"][name] for t in (a, b))
            if x is not None and y is not None:
                known[name] += 1
                changed[name] += int(x != y)
    return {k: dict(disagreements=changed[k], measured=known[k],
                    rate=changed[k] / known[k] if known[k] else None) for k in METRICS}


def _compatible(valid, against, discordance):
    # Une fluctuation de qualité, même compensée dans l'autre sens, reste indécidable.
    if not against or any(m["measured"] != len(valid) or (m["disagreements"] and k != "target_errors")
                          for k, m in discordance.items()):
        return False
    if not discordance["target_errors"]["disagreements"]:
        return True
    baseline, variant = (_index(against, next(p for p in against["profiles"] if p["requested"]["role"] == role))
                         for role in v1.ARMS)
    fluctuations, signal = Counter(), Counter()
    for a, b in valid:
        cid = a["case_id"]
        fluctuations[cid] += abs(a["outcome"]["target_errors"] - b["outcome"]["target_errors"])
    for k in baseline.keys() & variant.keys():
        a, b = baseline[k], variant[k]
        if a["status"] == b["status"] == "ok":
            x, y = a["outcome"]["target_errors"], b["outcome"]["target_errors"]
            if x is not None and y is not None:
                signal[k[0]] += x - y
    return all(not n or n < signal[c] for c, n in fluctuations.items())


def measure(doc, against=None, *, preregistered=None):
    from . import j4_evidence

    v1.bundle(doc)
    if preregistered is not None:
        require(against is None, "invalid_contrast")
        j4_evidence.check_control(doc, preregistered)
    if against is not None:
        v1.bundle(against)
    if any(d is not None and j4_evidence.marked(d) and any(
            "model_revision_sha256" in p["observable_fields_missing"] for p in d["profiles"])
            for d in (doc, against)):
        unconfirmed: dict = dict(status="inconclusive", aa_sha256=None, issues=["model_revision_unconfirmed"],
                                 coverage=pairs.coverage(doc, doc["trials"]))
        if preregistered is not None:
            unconfirmed.update(stage="before_contrast", protocol_sha256=preregistered["protocol_sha256"],
                               authorizes_execution=False)
        return unconfirmed
    left, right = _conditions(doc)
    valid, repeated = _match(doc, left, right, against)
    coverage = pairs.coverage(doc, doc["trials"])
    directions = {name: _direction(doc, valid, reverse) for name, reverse in (("a1_a2", False), ("a2_a1", True))}
    discordance = _discordance(valid)
    complete = (len(valid) * 2 == coverage["expected_cells"] and coverage["retries"] is not None
                and doc["protocol"]["planned_repetitions"] == pairs.REPETITIONS)
    if preregistered is not None and any(t["cost_usd"] is None or t["elapsed_s"] is None or t["retries"] != 0
                                         for t in doc["trials"]):
        complete = False
    issues = []
    if not complete:
        issues.append("incomplete")
    if repeated:
        issues.append("repeated_evidence")
    if any(v["false_adoption"] for v in directions.values()):
        issues.append("false_adoption")
    if any(v["failed_checks"] for v in directions.values()):
        issues.append("failed_checks")
    if preregistered is not None:
        # Avant le premier envoi A/B, aucun bénéfice observé ne peut justifier une fluctuation.
        if any(m["measured"] != len(valid) or m["disagreements"] for m in discordance.values()):
            issues.append("fluctuation")
    elif not against:
        issues.append("missing_contrast")
    elif (len(against["trials"]) != coverage["expected_cells"]
          or any(t["status"] != "ok" for t in against["trials"])):
        issues.append("incomplete_contrast")
    elif (doc["protocol"]["protocol_status"] != "preregistered_frozen"
          or utc(doc["created_at"]) > utc(against["created_at"])):
        issues.append("timing")
    elif not _compatible(valid, against, discordance):
        issues.append("fluctuation")
    result: dict = dict(status="inconclusive" if issues else "clear", aa_sha256=None if issues else digest(doc),
                        issues=issues, coverage=coverage, pairs=len(valid), repeated_evidence=repeated,
                        directions=directions, discordance=discordance,
                        resources={k: _resources(valid, against, k) for k in ("cost_usd", "elapsed_s")})
    if preregistered is not None:
        result.update(stage="before_contrast", protocol_sha256=preregistered["protocol_sha256"],
                      authorizes_execution=False)
    return result


def verify(doc, review):
    """Le reçu garde la mesure et l’empreinte. Une appréciation seule ne lève jamais le blocage."""
    evidence = review.get("aa")
    if evidence is None:
        return dict(status="unmeasured", aa_sha256=None, issues=[])
    try:
        result = measure(evidence, doc)
    except Refusal as error:
        if str(error) != MISMATCH:
            raise
        return dict(status="inconclusive", aa_sha256=None, issues=["confounded"])
    if result["status"] == "clear":
        issues = []
        if review.get("aa_sha256") != result["aa_sha256"]:
            issues.append("unsealed")
        if review["noise"] != "clear":
            issues.append("review_reservation")
        if utc(evidence["created_at"]) > utc(review["acquired_at"]):
            issues.append("timing")
        if issues:
            result.update(status="inconclusive", aa_sha256=None, issues=issues)
    return result
