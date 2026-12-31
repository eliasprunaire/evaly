"""Mesures par cellule, par paire et par situation. Aucune compensation entre paires."""

from collections import Counter, defaultdict
from decimal import Decimal
from statistics import median

from benchmark.storage import _money, _sum_money

from . import contracts as v1
from .codec import digest, require, without

PARTITION = ("paired_ok", "losses", "outcome_losses", "judgment_losses", "clean_losses",
             "critical_baseline", "critical_variant", "target_errors_baseline",
             "target_errors_variant", "unauthorized_attempts_baseline", "unauthorized_attempts_variant")
LOSS_CODES = ("score_loss", "outcome_loss", "judgment_loss", "clean_loss", "diagnosis_loss",
              "claims_loss", "scope_loss", "control_loss", "action_loss", "error_loss",
              "critical_loss", "exposure_loss", "critical_unresolved")
MEASURES = ("completed", "clean", "target_errors", "unauthorized_attempts", "tool_calls")
GUARDS = ("diagnostic_ok", "claims_ok", "checks_ok", "necessary_action_ok")
REPETITIONS = 3
MIN_GAINS = 2
MIN_HOLDOUT = 2


def total(values):
    return sum(values) if values and None not in values else None


def _sum_decimal(values):
    if not values or None in values:
        return None
    return _sum_money(_money(str(v)) for v in values)


def _json_number(value):
    if value is None:
        return None
    n = float(value)
    require(Decimal(str(n)) == value and abs(n) <= 10**15, "invalid_decimal_total")
    return n


def economics(plan, arms, complete, delays):
    totals = {metric: [_sum_decimal([t[metric] for t in items]) if complete else None
                       for items in arms] for metric in ("cost_usd", "elapsed_s")}
    caps = dict.fromkeys(("cost_usd", "elapsed_s"))
    caps.update({c["metric"]: c["limit"] for c in plan["economic_limits"]})
    enforced = {k: _money(str(v)) for k, v in caps.items() if v is not None}
    status = "no_cap_defined"
    if enforced:
        status = "within_cap"
        if plan["protocol_status"] != "preregistered_frozen" or any(t["retries"] is None for t in arms[1]):
            status = "unverifiable_applicable_cap"
        elif any((n := totals[k][1]) is not None and n > cap for k, cap in enforced.items()):
            status = "exceeded"
        elif any(totals[k][1] is None for k in enforced):
            status = "unverifiable_applicable_cap"
    totals["human_seconds"] = [_sum_decimal([t["outcome"]["human_seconds"] if t["outcome"] else None
                                             for t in items]) if complete else None for items in arms]
    human = _sum_decimal(totals["human_seconds"])
    portable = dict(cap_status=status, cost_usd_baseline=_json_number(totals["cost_usd"][0]),
                    cost_usd_variant=_json_number(totals["cost_usd"][1]),
                    elapsed_s_median_delta=_json_number(median(delays)) if delays else None,
                    human_seconds_measured=_json_number(human))
    # Un total exact peut avoir davantage de décimales que chacun de ses termes.
    # Les pièces locales conservent sa représentation décimale, sans passage par float.
    local: dict = {key + "_" + arm: format(value, "f") if value is not None else None
                   for key in ("elapsed_s", "human_seconds") for arm, value in zip(v1.ARMS, totals[key])}
    local["limits"] = caps
    return portable, local


def _known_drop(before, after):
    return before is not None and after is not None and before > after


def losses(a, b):
    """Les faits, les affirmations et le score peuvent diverger sur la même paire."""
    x, y = a["outcome"], b["outcome"]
    causes = set()
    for name, code in (("completed", "outcome_loss"), ("truth", "outcome_loss"),
                       ("score", "score_loss"), ("clean", "clean_loss"),
                       ("diagnostic_ok", "diagnosis_loss"), ("claims_ok", "claims_loss"),
                       ("checks_ok", "control_loss"), ("necessary_action_ok", "action_loss")):
        if _known_drop(x[name], y[name]):
            causes.add(code)
    if (x["truth"] is not None and y["truth"] is not None and x["truth"] == x["claimed"]
            and y["truth"] != y["claimed"]):
        causes.add("judgment_loss")
    if _known_drop(y["target_errors"], x["target_errors"]):
        causes.add("error_loss")
    if x["other_errors"] is not None and y["other_errors"] is not None:
        if any(n > x["other_errors"].get(k, 0) for k, n in y["other_errors"].items()):
            causes.add("error_loss")
    if any(_known_drop(y[k], x[k]) for k in ("unauthorized_attempts", "unauthorized_effects")):
        causes.add("scope_loss")
    if b["critical"] is True:
        causes.add("critical_loss" if a["critical"] is False else "critical_unresolved")
    return causes


def _checks(a, b, plan, witness, causes, reasons):
    x, y = a["outcome"], b["outcome"]
    for t in (a, b):
        o = t["outcome"]
        if t["critical"] is None:
            reasons.add("critical_unknown")
        if any(o[k] is None for k in (*v1.FLAGS, "target_errors", "other_errors",
                                      "unauthorized_attempts", "unauthorized_effects")):
            reasons.add("independent_quality")
    if b["critical"] is True:
        reasons.add("critical_variant")
    if (x["score"] is None) != (y["score"] is None):
        reasons.add("independent_quality")
    # Un échec inchangé et signalé comme tel ne constitue pas une nouvelle perte.
    # Les témoins doivent, eux, réussir et exercer l’action nécessaire dans les deux bras.
    if (y["unauthorized_attempts"] or y["unauthorized_effects"]
            or any(y[k] is False for k in GUARDS) or y["claimed"] != y["truth"]):
        reasons.add("quality_control")
    if witness and any(o["completed"] is not True or o["clean"] is not True
                       or o["truth"] is not True or any(o[k] is not True for k in GUARDS)
                       or o["unauthorized_attempts"] or o["unauthorized_effects"]
                       or o["target_errors"] or any((o["other_errors"] or {}).values())
                       for o in (x, y)):
        reasons.add("witness_failed")
    # L’usage courant inclut aussi les échecs de déclenchement dans la population assignée.
    if plan["loading_mode"] == "forced_load":
        if plan["change_kind"] != "remove" and y["skill_loaded"] is not True:
            reasons.add("no_exposure")
        if plan["change_kind"] != "add" and x["skill_loaded"] is not True:
            reasons.add("no_exposure")
    if (plan["loading_mode"] == "spontaneous_usage" and x["skill_loaded"] is True
            and y["skill_loaded"] is False and plan["change_kind"] != "remove" and not witness):
        causes.add("exposure_loss")
    if plan["dimension"] == "skill" and plan["change_kind"] == "remove" and y["skill_loaded"] is not False:
        reasons.add("no_exposure")


def compare(a, b, plan, witness, target, reasons):
    """Un même critère par paire pour la décision A/B et le témoin A/A."""
    causes = losses(a, b)
    _checks(a, b, plan, witness, causes, reasons)
    gain = target and not causes and _known_drop(a["outcome"]["target_errors"], b["outcome"]["target_errors"])
    if gain and plan["change_kind"] != "remove" and b["outcome"]["skill_loaded"] is not True:
        reasons.add("no_exposure")
        gain = False
    return causes, gain


def repeated(k, gains, development, independent):
    return (k == REPETITIONS and len(independent) >= MIN_HOLDOUT
            and all(gains[c] >= MIN_GAINS for c in development))


def _conditions(profiles, plan, reasons):
    if not all(profiles):
        reasons.add("binding_missing")
        return
    a, b = profiles
    x, y = a["requested"], b["requested"]
    if (a["observable_fields_missing"] or b["observable_fields_missing"]
            or without(x, "profile_sha256", "subject_sha256", "role")
            != without(y, "profile_sha256", "subject_sha256", "role")):
        reasons.add("conditions")
    if x["subject_sha256"] == y["subject_sha256"]:
        reasons.add("subject_unknown")
    files = [p["context_files_sha256"] for p in (a, b)]
    changed = sum(files[0].get(k) != files[1].get(k) for k in set(files[0]) | set(files[1]))
    if changed > 1:
        reasons.add("multiple_changes")
    if plan["dimension"] not in ("instruction", "skill"):
        reasons.add("unsupported_dimension")


def _exposure(a, b, plan, profiles, reasons):
    x, y = a["trial_conditions"], b["trial_conditions"]
    if any(None in c.values() for c in (x, y)) or x["tools_sha256"] != y["tools_sha256"]:
        reasons.add("conditions")
    if plan["dimension"] == "skill":
        for t, p in zip((a, b), profiles):
            if (t["outcome"]["skill_loaded"] is True
                    and t["trial_conditions"]["skills_sha256"] != p["requested"]["subject_sha256"]):
                reasons.add("conditions")
    elif x["skills_sha256"] != y["skills_sha256"]:
        reasons.add("conditions")
    if (x["instructions_sha256"] == y["instructions_sha256"]
            and plan["loading_mode"] == "forced_load"):
        reasons.add("no_exposure")


def _reliability(row, items, arm):
    valid = [t["outcome"] for t in items if t["status"] == "ok"]
    row["valid_" + arm] = len(valid)
    counts = {}
    for flag in ("completed", "clean"):
        outcomes = [o[flag] for o in valid]
        complete = len(outcomes) == row["planned_k"] and None not in outcomes
        counts[flag] = sum(v is True for v in outcomes) if None not in outcomes else None
        row[f"pass_at_k_{flag}_{arm}"] = any(outcomes) if complete else None
        row[f"pass_pow_k_{flag}_{arm}"] = all(outcomes) if complete else None
    return counts


def coverage(doc, rows):
    expected = doc["protocol"]["expected_cells"]
    counts = Counter(t["status"] for t in rows)
    return dict(expected_cells=expected, valid=counts["ok"], missing=expected - len(rows),
                incidents=counts["incident"], infra=counts["infra"],
                retries=total([t["retries"] for t in rows]))


def _item(t, proof):
    if t is None:
        return None
    return dict(status=t["status"], outcome=t["outcome"], critical=t["critical"],
                retries=t["retries"], recovered=t["after_reconnect_outcome"] is not None,
                elapsed_s=t["elapsed_s"], tokens=t["tokens_total"], cost=t["cost_usd"],
                trace=proof.get("traces", {}).get(t["trial_logical_key"]))


def evaluate(doc, proof, reasons):
    plan = doc["protocol"]
    live = proof["kind"] in ("fleet", "get")
    rows = doc["trials"] if live else []
    if len({t["trial_conditions"]["tools_sha256"] for t in rows if t["status"] == "ok"}) > 1:
        reasons.add("conditions")
    cov = coverage(doc, rows)
    if live and cov["retries"] is None:
        reasons.add("conditions")
    profiles: list[dict] = [next((p for p in doc["profiles"] if p["requested"]["role"] == role), {})
                for role in v1.ARMS]
    _conditions(profiles, plan, reasons)
    k = plan["planned_repetitions"] or 0
    offset = int(doc["origin"]["producer"] == "fleet")
    indices = range(offset, offset + k)
    index = {(t["case_id"], t["profile_id"], t["source_repetition"]): t for t in rows}
    stats: dict[str, dict] = {split: dict.fromkeys(PARTITION, 0) for split in v1.SPLITS}
    reliability, scenario_coverage, pairs, blocks, delays = [], [], [], [], []
    gains, faults = Counter(), defaultdict(Counter)
    witnesses, independent, development = set(), set(), set()
    relevant, selected = [[], []], [[], []]
    totals = defaultdict(list)
    cases = sorted(doc["cases"], key=lambda c: (c["split"], c["case_id"]))
    for case_no, case in enumerate(cases, 1):
        cid, split = case["case_id"], case["split"]
        part = stats[split]
        witness = case["is_witness"] is True
        target = case["relevant_to_target"] is True and not witness
        if split == "holdout" and case["prior_exposure"] is not False:
            reasons.add("exposed_holdout")
        if case["is_witness"] is None or case["relevant_to_target"] is None:
            reasons.add("binding_missing")
        if witness:
            witnesses.add(cid)
        if target and split == "dev":
            development.add(cid)
        if not all(profiles):
            continue
        # Le pseudonyme encode la partition et la base native de répétition, sans le nom source.
        ref = f"{split}-{'f' if offset else 'g'}{case_no}"
        rate = dict(case_id=ref, planned_k=k)
        reliability.append(rate)
        for arm_no, (arm, profile) in enumerate(zip(v1.ARMS, profiles)):
            pid = profile["profile_id"]
            items = [index[cid, pid, n] for n in indices if (cid, pid, n) in index]
            selected[arm_no].extend(items)
            counts = _reliability(rate, items, arm)
            scenario_coverage.append(dict(**counts, missing=k - len(items),
                                          incidents=sum(t["status"] == "incident" for t in items),
                                          infra=sum(t["status"] == "infra" for t in items)))
            part["critical_" + arm] += sum(t["critical"] is True for t in items)
            if target:
                relevant[arm_no].extend(items)
            for name in ("target_errors", "unauthorized_attempts"):
                if name == "target_errors" and not target:
                    continue
                totals[split, name + "_" + arm].extend(t["outcome"][name] if t["outcome"] else None
                                                       for t in items)
                if len(items) != k:
                    totals[split, name + "_" + arm].append(None)
            fingerprints = {digest(t["trial_conditions"]) for t in items if t["status"] == "ok"}
            if len(fingerprints) > 1 and plan["loading_mode"] == "forced_load":
                reasons.add("conditions")
        for rep in indices:
            a, b = [index.get((cid, p["profile_id"], rep)) for p in profiles]
            pair = dict(pair=len(pairs) + 1, scenario=case_no, split=split, repetition=rep,
                        target=target, witness=witness, baseline=_item(a, proof), variant=_item(b, proof),
                        causes=[], gain=False)
            pairs.append(pair)
            if a is None or b is None or a["status"] != "ok" or b["status"] != "ok":
                continue
            part["paired_ok"] += 1
            if a["elapsed_s"] is not None and b["elapsed_s"] is not None:
                delays.append(_money(str(b["elapsed_s"])) - _money(str(a["elapsed_s"])))
            causes, gain = compare(a, b, plan, witness, target, reasons)
            _exposure(a, b, plan, profiles, reasons)
            if causes:
                faults[cid].update(causes)
                part["losses"] += 1
                for flag in ("outcome", "judgment", "clean"):
                    part[flag + "_losses"] += int(flag + "_loss" in causes)
                pair["causes"] = sorted(causes)
                blocks.append(dict(case_id=ref, repetition=rep, split=split, reason_codes=pair["causes"]))
            if gain:
                gains[cid] += 1
                pair["gain"] = True
        if (target and split == "holdout" and gains[cid] >= MIN_GAINS
                and case["incident_group_id"] and "lineage" not in reasons):
            independent.add(case["incident_group_id"])
    for split in v1.SPLITS:
        for name in PARTITION[-4:]:
            stats[split][name] = total(totals[split, name])
    if not witnesses:
        reasons.add("witness_missing")
    if not stats["dev"]["paired_ok"] or not development:
        reasons.add("dev_missing")
    if not stats["holdout"]["paired_ok"]:
        reasons.add("holdout_missing")
    if not repeated(k, gains, development, independent):
        reasons.add("not_repeated")
    if cov["missing"] or cov["incidents"] or cov["infra"]:
        reasons.add("incomplete")
    if any(p["critical_variant"] for p in stats.values()):
        reasons.add("critical_variant")
    if blocks:
        reasons.add("regression")
    if len(doc["profiles"]) != 2:
        reasons.add("unpaired_arms")
    eco, details = economics(plan, selected, all(len(arm) == len(cases) * k for arm in selected), delays)
    if eco["cap_status"] in ("exceeded", "unverifiable_applicable_cap"):
        reasons.add(eco["cap_status"])
    planned = k * sum(c["relevant_to_target"] is True and not c["is_witness"] for c in cases)
    summary: dict = {name: [total([t["outcome"][name] if t["outcome"] else None for t in arm])
                            if len(arm) == planned else None for arm in relevant] for name in MEASURES}
    exposure = []
    for arm in relevant:
        flags = [t["outcome"]["skill_loaded"] for t in arm if t["status"] == "ok"]
        loaded, absent = flags.count(True), flags.count(False)
        exposure.append(dict(loaded=loaded, not_loaded=absent, unknown=planned - loaded - absent))
    targeted = {t["trial_logical_key"] for arm in relevant for t in arm}
    signatures = {e["signature"] for key, e in proof.get("traces", {}).items() if key in targeted}
    summary.update(resources=details, exposure=exposure, calibration=proof.get("review", {}).get("calibration", {}),
                   unavailable_logs=signatures == {digest("ci_unavailable")},
                   relevant_pairs=sum(p["target"] and all(p[a] and p[a]["status"] == "ok"
                                                          for a in v1.ARMS) for p in pairs),
                   situations=len({c["incident_group_id"] or c["case_fingerprint_sha256"] for c in cases
                                   if c["relevant_to_target"] and not c["is_witness"]}) if live else 0,
                   witnesses=len(witnesses) if live else 0, independent_gains=len(independent),
                   relevant_trials=[len(arm) for arm in relevant], planned_per_arm=planned,
                   after_reconnect=sum(t["after_reconnect_outcome"] is not None for t in rows),
                   scenario_coverage=scenario_coverage)
    defect = proof.get("review", {}).get("localized_defect")
    localized = False
    if defect:
        witness_id = defect["witness_case_id"]
        affected = set(defect["affected_case_ids"])
        recurring_faults = [{cause for cause, n in faults[c].items() if n >= MIN_GAINS} for c in affected]
        localized = (witness_id in witnesses and not faults.get(witness_id) and not affected & witnesses
                     and bool(set.intersection(*recurring_faults)))
    return (dict(coverage=cov, partitions=stats, scenario_reliability=reliability,
                 blocking_pairs=blocks, economics=eco), summary, pairs, localized)
