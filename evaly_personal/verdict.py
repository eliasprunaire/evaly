"""Décision sur des paires et relecture des politiques connues, sans réécrire les instantanés."""

from collections import Counter

from . import contracts as v1
from . import pairs, simulation, uncertainty
from .codec import (MAX_CELLS, amount, boolean, count, digest, fields, fingerprint, ident, one,
                    require, sequence, unique, utc, without)
from .source import GRADES, groups

LEGACY = {"policy_id": "paired-situations", "policy_version": "1.0.0",
          "policy_sha256": "27316e4c2943c31ccc5207edb8554b774dc3cd69160908fa9cce3008550daa18"}
POLICY = {"policy_id": "paired-situations", "policy_version": "1.1.0"}
POLICY["policy_sha256"] = digest([POLICY, LEGACY["policy_sha256"], pairs.REPETITIONS,
                                  pairs.MIN_GAINS, pairs.MIN_HOLDOUT, list(pairs.LOSS_CODES),
                                  "replayed-ci-calibration", "bidirectional-aa", "holdout-clopper-pearson",
                                  uncertainty.ALPHA, sorted(uncertainty.UNVERIFIED)])
SIMULATED = {**POLICY, "policy_id": "paired-situations-simulation",
             "policy_sha256": digest([POLICY, "simulation-only"])}
INSUFFICIENT = "Preuves insuffisantes"
REASONS = (
    "invalidated", "origin_unverified", "aggregate_only", "possible_overlap_unresolved", "excluded",
    "limited", "binding_missing", "regression", "critical_variant", "exceeded",
    "unverifiable_applicable_cap", "historical_unverified", "unqualified", "independent_quality",
    "confounded", "multiple_changes", "conditions", "subject_unknown", "unsupported_dimension",
    "no_exposure", "exposure_unknown", "quality_control", "witness_failed", "incomplete",
    "critical_unknown", "unpaired_arms", "retrospective", "exposed_holdout", "leakage",
    "lineage", "noise", "witness_missing", "dev_missing", "holdout_missing", "not_repeated",
    "archive_unchecked", "localized_defect", "confirmed")
PROOFS = ("execution_origin", "question_binding", "original_answer", "independent_assessment",
          "paired_observations", "applicable_cap", "isolated_change", "fresh_incidents",
          "witness", "targeted_revision", "renewed_evidence")
SCOPE = {"forced_load": "forced_load_only", "spontaneous_usage": "spontaneous_evaluated",
         "mixed_unknown": "mixed_unknown"}
LIMITS = ("within_cap", "exceeded", "unverifiable_applicable_cap", "no_cap_defined")
SUCCESS_CAPS = ("within_cap", "no_cap_defined")


def _missing(reasons):
    if "confirmed" in reasons:
        return None
    for code, blockers in (
        ("renewed_evidence", {"invalidated"}),
        ("execution_origin", {"origin_unverified", "aggregate_only", "possible_overlap_unresolved"}),
        ("question_binding", {"binding_missing", "exposure_unknown"}),
        ("original_answer", {"historical_unverified"}),
        ("targeted_revision", {"localized_defect", "regression", "critical_variant"}),
        ("applicable_cap", {"exceeded", "unverifiable_applicable_cap"}),
        ("independent_assessment", {"independent_quality", "unqualified", "critical_unknown"}),
        ("paired_observations", {"incomplete", "dev_missing", "unpaired_arms"}),
        ("isolated_change", {"confounded", "multiple_changes", "conditions", "subject_unknown",
                            "unsupported_dimension", "no_exposure"}),
        ("witness", {"witness_missing", "witness_failed"}),
    ):
        if reasons & blockers:
            return code
    return "fresh_incidents"


def status(reasons):
    if "regression" in reasons:
        return "blocked_regression"
    if "exceeded" in reasons:
        return "blocked_economic_cap"
    if "confirmed" in reasons:
        return "confirmed_under_scope"
    return "inconclusive"


def decide(doc, proof, inputs, now):
    """Le texte libre, les identifiants sources et les pièces restent hors de l’avis portable."""
    p = doc["protocol"]
    evidence = inputs["dedup_summary"]
    reasons = set(proof["restrictions"])
    if evidence["unresolved_overlap_detected"]:
        reasons.add("possible_overlap_unresolved")
    if evidence["has_aggregate_only"]:
        reasons.add("aggregate_only")
    if proof["kind"] not in ("fleet", "get"):
        reasons.add("origin_unverified")
    if doc["origin"]["producer_version"] is None:
        reasons.add("conditions")
    grader = proof.get("qualification", {"status": "historical_unverified"
                       if proof["kind"] == "fleet" else "unqualified", "graders": []})
    if grader["status"] != "qualified":
        reasons.add(grader["status"])
    if "review" in proof and proof.get("noise", {}).get("status") != "clear":
        reasons.add("noise")
    if not groups(doc, proof):
        reasons.add("lineage")
    if p["protocol_status"] == "retrospective":
        reasons.add("retrospective")
    if p["loading_mode"] == "mixed_unknown":
        reasons.add("exposure_unknown")
    measures, summary, comparisons, localized = pairs.evaluate(doc, proof, reasons)
    rule = INSUFFICIENT
    if not reasons:
        rule = "Retirer" if p["change_kind"] == "remove" else "Garder"
        reasons.add("confirmed")
    elif localized and not reasons.difference({"regression", "not_repeated", "quality_control",
                                              "exceeded", "critical_variant"}):
        rule = "Modifier"
        reasons.add("localized_defect")
    require(reasons <= set(REASONS), "invalid_reason")
    limit = uncertainty.detection(measures["scenario_reliability"], measures["blocking_pairs"], reasons)
    summary.update(noise=proof.get("noise", {"status": "unmeasured", "aa_sha256": None}),
                   uncertainty=uncertainty.describe(comparisons, limit is not None))
    scope = dict(loading=SCOPE[p["loading_mode"]], generalization="verified_situations_only"
                 if rule in ("Garder", "Retirer") else "none",
                 detection_sensitivity_known=limit is not None, detection_limit_pct=limit)
    decision = dict(rule_verdict=rule, variant_status=status(reasons), scope_restrictions=scope,
                    reason_codes=[r for r in REASONS if r in reasons],
                    smallest_missing_proof_code=_missing(reasons))
    question = {k: p[k] for k in v1.QUESTION.split()}
    for k in ("question_id", "target_object_id"):
        question[k] = "ref-" + digest([k, p[k]])
    policy = SIMULATED if "simulation" in proof or simulation.marked(doc) else POLICY
    if "simulation" in proof:
        summary["simulation"] = proof["simulation"]
    identifier = digest([inputs, now, question, digest(proof), policy["policy_sha256"]])
    report = dict(schema=v1.VERDICT, schema_version=1, verdict_id="v-" + identifier,
                  computed_at=now, policy=policy, question=question, inputs=inputs, decision=decision,
                  grader_qualification=grader, **measures, human_decision=None,
                  contains_free_text=False, activated=False, authorizes_execution=False)
    report["report_sha256"] = digest(report)
    validate(report)
    return report, summary, comparisons


def export_blocker(report):
    """Les champs imposés par l’échange doivent être représentables sans valeur inventée."""
    if "binding_missing" in report["decision"]["reason_codes"]:
        return "incomplete_question"
    if report["coverage"]["retries"] is None:
        return "incomplete_retries"
    if "critical_variant" in report["decision"]["reason_codes"] and not report["blocking_pairs"]:
        return "incomplete_critical_pair"
    return None


def _graders(grader):
    fields(grader, "status graders")
    one(grader["status"], ("historical_unverified", "unqualified", "qualified"))
    rows = grader["graders"]
    sequence(rows, len(GRADES))
    if not rows:
        require(grader["status"] != "qualified", "invalid_grader")
        return
    for g in rows:
        fields(g, "grader_id version status missed_defects injected_defects false_rejects valid_samples")
        fingerprint(g["version"])
        one(g["status"], ("unqualified", "qualified"))
        count(g["injected_defects"], 1_000_000)
        count(g["valid_samples"], 1_000_000)
        count(g["missed_defects"], g["injected_defects"])
        count(g["false_rejects"], g["valid_samples"])
        if g["status"] == "qualified":
            require(g["injected_defects"] and g["valid_samples"]
                    and not g["missed_defects"] and not g["false_rejects"], "invalid_grader")
    require(tuple(g["grader_id"] for g in rows) == GRADES
            and len({g["version"] for g in rows}) == 1, "invalid_grader")
    ok = all(g["status"] == "qualified" for g in rows)
    require(grader["status"] == ("qualified" if ok else "unqualified"), "invalid_grader")


def _range(row, metric, arm, allow_unknown):
    """Bornes du nombre de succès compatibles avec les deux indicateurs publiés."""
    some = row[f"pass_at_k_{metric}_{arm}"]
    every = row[f"pass_pow_k_{metric}_{arm}"]
    k, valid = row["planned_k"], row["valid_" + arm]
    if valid < k or some is None or every is None:
        require(some is None and every is None and (valid < k or allow_unknown), "invalid_reliability")
        return 0, valid
    boolean(some)
    boolean(every)
    require((some or not every) and (k > 1 or some == every), "invalid_reliability")
    return (k if every else int(some)), (k if every else k - 1 if some else 0)


def _coverage(doc):
    c = doc["coverage"]
    fields(c, "expected_cells valid missing incidents infra retries")
    for name in ("expected_cells", "valid", "missing", "incidents", "infra"):
        count(c[name], MAX_CELLS)
    if c["retries"] is not None:
        count(c["retries"], 2**53 - 1)
    require(c["expected_cells"] > 0 and c["expected_cells"] == sum(c[k] for k in (
        "valid", "missing", "incidents", "infra")), "invalid_coverage")
    seen, attempts = {}, 0
    rows = doc["scenario_reliability"]
    sequence(rows, MAX_CELLS // 2)
    metrics = ("completed", "clean")
    rates = [f"pass_{kind}_k_{m}_{a}" for kind in ("at", "pow") for m in metrics for a in v1.ARMS]
    allow_unknown = set(doc["decision"]["reason_codes"]) & {"independent_quality", "incomplete"}
    previous = "dev"
    producer = None
    for n, row in enumerate(rows, 1):
        fields(row, "case_id planned_k valid_baseline valid_variant " + " ".join(rates))
        cid = row["case_id"]
        ident(cid)
        split, _, suffix = cid.partition("-")
        one(split, v1.SPLITS)
        require(split >= previous and suffix in (f"f{n}", f"g{n}"), "invalid_reliability")
        previous = split
        producer = producer or suffix[0]
        require(suffix[0] == producer, "invalid_reliability")
        count(row["planned_k"], 1000, 1)
        for arm in v1.ARMS:
            count(row["valid_" + arm], row["planned_k"])
            attempts += row["valid_" + arm]
            low, _ = _range(row, "clean", arm, allow_unknown)
            _, high = _range(row, "completed", arm, allow_unknown)
            require(low <= high, "invalid_reliability")
        seen[cid] = row
    require(attempts <= c["valid"] and 2 * sum(row["planned_k"] for row in rows) <= c["expected_cells"],
            "invalid_coverage")
    if rows:
        require(len({row["planned_k"] for row in rows}) == 1, "invalid_reliability")
    if not set(doc["decision"]["reason_codes"]) & {"binding_missing", "unpaired_arms"}:
        require(attempts == c["valid"] and 2 * sum(row["planned_k"] for row in rows) == c["expected_cells"],
                "invalid_coverage")
    return seen


def _partitions(doc, rows):
    fields(doc["partitions"], "dev holdout")
    blocks = doc["blocking_pairs"]
    sequence(blocks, MAX_CELLS // 2)
    affected, subtotals, losses = Counter(), Counter(), Counter()
    positions = {cid: i for i, cid in enumerate(rows)}
    order = []
    for block in blocks:
        fields(block, "case_id repetition split reason_codes")
        cid, split = block["case_id"], block["split"]
        ident(cid)
        one(split, v1.SPLITS)
        require(cid in rows and cid.startswith(split + "-"), "invalid_block")
        offset = int(cid.startswith(split + "-f"))
        count(block["repetition"], rows[cid]["planned_k"] - 1 + offset, offset)
        order.append((positions[cid], block["repetition"]))
        codes = block["reason_codes"]
        sequence(codes, len(pairs.LOSS_CODES), 1)
        for code in codes:
            one(code, pairs.LOSS_CODES)
            subtotals[split, code] += 1
            losses[cid, code] += 1
        require(codes == sorted(set(codes)), "invalid_block")
        affected[split] += 1
    require(order == sorted(set(order)), "invalid_block")
    for cid, row in rows.items():
        for name, code in (("completed", "outcome_loss"), ("clean", "clean_loss")):
            before, _ = _range(row, name, "baseline", True)
            _, after = _range(row, name, "variant", True)
            if row["valid_baseline"] == row["valid_variant"] == row["planned_k"]:
                require(before - after <= losses[cid, code], "invalid_losses")
    for split, stats in doc["partitions"].items():
        fields(stats, " ".join(pairs.PARTITION))
        for k, n in stats.items():
            if k not in pairs.PARTITION[-4:] or n is not None:
                count(n)
        cases = [row for cid, row in rows.items() if cid.startswith(split + "-")]
        lower = sum(max(0, r["valid_baseline"] + r["valid_variant"] - r["planned_k"]) for r in cases)
        upper = sum(min(r["valid_baseline"], r["valid_variant"]) for r in cases)
        require(affected[split] == stats["losses"] <= stats["paired_ok"]
                and lower <= stats["paired_ok"] <= upper, "invalid_losses")
        for cause in ("outcome", "judgment", "clean"):
            require(stats[cause + "_losses"] == subtotals[split, cause + "_loss"], "invalid_losses")
        planned = sum(r["planned_k"] for r in cases)
        for arm in v1.ARMS:
            require(stats["critical_" + arm] <= planned, "invalid_critical")
        critical = subtotals[split, "critical_loss"] + subtotals[split, "critical_unresolved"]
        require(critical <= stats["critical_variant"] <= critical + planned - stats["paired_ok"],
                "invalid_critical")


def validate(doc):
    """Un rapport incohérent reste irrecevable après recalcul de son empreinte."""
    fields(doc, "schema schema_version verdict_id report_sha256 computed_at policy question inputs "
           "decision grader_qualification coverage partitions scenario_reliability blocking_pairs "
           "economics human_decision contains_free_text activated authorizes_execution")
    v1.envelope(doc, v1.VERDICT)
    ident(doc["verdict_id"])
    require(doc["verdict_id"].startswith("v-"), "invalid_id")
    fingerprint(doc["verdict_id"][2:])
    utc(doc["computed_at"])
    require(doc["contains_free_text"] is False and doc["human_decision"] is None
            and doc["authorizes_execution"] is False, "invalid_authority")
    require(doc["report_sha256"] == digest(without(doc, "report_sha256")), "invalid_report_hash")
    require(doc["policy"] in (LEGACY, POLICY, SIMULATED), "invalid_policy")
    q = doc["question"]
    fields(q, v1.QUESTION)
    v1.question(q)
    for name in ("question_id", "target_object_id"):
        require(q[name].startswith("ref-"), "invalid_id")
        fingerprint(q[name][4:])
    inputs = doc["inputs"]
    fields(inputs, "bundle_digests dedup_summary")
    sequence(inputs["bundle_digests"], MAX_CELLS, 1)
    for h in inputs["bundle_digests"]:
        fingerprint(h)
    unique(inputs["bundle_digests"])
    ds = inputs["dedup_summary"]
    fields(ds, "duplicates_merged conflicts unresolved_overlap_detected has_aggregate_only")
    count(ds["duplicates_merged"])
    count(ds["conflicts"])
    boolean(ds["unresolved_overlap_detected"])
    boolean(ds["has_aggregate_only"])
    d = doc["decision"]
    fields(d, "rule_verdict variant_status scope_restrictions reason_codes smallest_missing_proof_code")
    one(d["rule_verdict"], ("Garder", "Retirer", "Modifier", INSUFFICIENT))
    scope = d["scope_restrictions"]
    fields(scope, "loading generalization detection_sensitivity_known detection_limit_pct")
    require(scope["loading"] == SCOPE[q["loading_mode"]], "invalid_scope")
    one(scope["generalization"], ("none", "verified_situations_only", "general_evaluated"))
    boolean(scope["detection_sensitivity_known"])
    if scope["detection_sensitivity_known"]:
        amount(scope["detection_limit_pct"])
        require(scope["detection_limit_pct"] <= 100, "invalid_scope")
    else:
        require(scope["detection_limit_pct"] is None, "invalid_scope")
    sequence(d["reason_codes"], len(REASONS), 1)
    require(d["reason_codes"] == [r for r in REASONS if r in d["reason_codes"]], "invalid_reasons")
    reasons = set(d["reason_codes"])
    require(d["variant_status"] == status(reasons) and d["smallest_missing_proof_code"] == _missing(reasons),
            "invalid_decision")
    grader = doc["grader_qualification"]
    _graders(grader)
    rows = _coverage(doc)
    _partitions(doc, rows)
    bound = (None if doc["policy"] == LEGACY else
             uncertainty.detection(doc["scenario_reliability"], doc["blocking_pairs"], reasons))
    require(scope["detection_limit_pct"] == bound, "invalid_scope")
    eco = doc["economics"]
    fields(eco, "cap_status cost_usd_baseline cost_usd_variant elapsed_s_median_delta human_seconds_measured")
    one(eco["cap_status"], LIMITS)
    for k, value in eco.items():
        if k != "cap_status" and value is not None:
            amount(value, signed=k == "elapsed_s_median_delta")
    cov = doc["coverage"]
    parts = doc["partitions"]
    for reason, condition in (
        ("regression", bool(doc["blocking_pairs"])),
        ("incomplete", bool(cov["missing"] + cov["incidents"] + cov["infra"])),
        ("critical_variant", any(p["critical_variant"] for p in parts.values())),
        ("exceeded", eco["cap_status"] == "exceeded"),
        ("unverifiable_applicable_cap", eco["cap_status"] == "unverifiable_applicable_cap"),
        ("aggregate_only", ds["has_aggregate_only"]),
        ("possible_overlap_unresolved", ds["unresolved_overlap_detected"]),
        ("historical_unverified", grader["status"] == "historical_unverified"),
        ("unqualified", grader["status"] == "unqualified"),
        ("exposure_unknown", scope["loading"] == "mixed_unknown"),
        ("holdout_missing", not parts["holdout"]["paired_ok"]),
    ):
        require((reason in reasons) == condition, "invalid_consistency")
    favorable = d["rule_verdict"] in ("Garder", "Retirer")
    require(("confirmed" in reasons) == favorable
            and ("localized_defect" in reasons) == (d["rule_verdict"] == "Modifier"), "invalid_decision")
    if favorable:
        require(reasons == {"confirmed"} and (d["rule_verdict"] == "Retirer") == (q["change_kind"] == "remove")
                and not ds["conflicts"] and grader["status"] == "qualified" and cov["retries"] is not None
                and scope["generalization"] == "verified_situations_only"
                and eco["cap_status"] in SUCCESS_CAPS and not doc["blocking_pairs"]
                and all(part["paired_ok"] > 0 and part["unauthorized_attempts_variant"] == 0
                        and part["target_errors_baseline"] is not None and part["target_errors_variant"] is not None
                        and part["target_errors_variant"] < part["target_errors_baseline"]
                        for part in parts.values())
                and parts["holdout"]["paired_ok"] >= pairs.MIN_HOLDOUT * pairs.REPETITIONS
                and all(parts[split]["target_errors_baseline"] - parts[split]["target_errors_variant"] >= minimum
                        for split, minimum in (("dev", pairs.MIN_GAINS),
                                               ("holdout", pairs.MIN_GAINS * pairs.MIN_HOLDOUT)))
                and all(row["valid_" + arm] == row["planned_k"] == pairs.REPETITIONS
                        for row in rows.values() for arm in v1.ARMS)
                and 2 * sum(p["paired_ok"] for p in parts.values()) == cov["valid"],
                "invalid_adoption")
    else:
        require(scope["generalization"] == "none", "invalid_scope")
        if d["rule_verdict"] == "Modifier":
            require("regression" in reasons and grader["status"] == "qualified", "invalid_defect")
