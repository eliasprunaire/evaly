"""Une transmission sans protocole ne choisit ni la question ni le sens du contraste."""

from . import contracts as v1
from .codec import (MAX_CELLS, boolean, count, digest, fields, fingerprint, ident, one, require,
                    sequence, unique, without)


def _profile(profile, producer, dimension):
    fields(profile, "profile_id requested context_files_sha256 observable_fields_missing")
    pid, raw, files = (profile[name] for name in ("profile_id", "requested", "context_files_sha256"))
    ident(pid)
    require(type(files) is dict and len(files) <= 128 and profile["observable_fields_missing"]
            == ([] if files else ["context_files_sha256"]), "invalid_context")
    for path, h in files.items():
        require(0 < len(path) <= 512, "invalid_context")
        fingerprint(h)
    requested: dict = dict.fromkeys(v1.REQUESTED)
    if producer == "fleet":
        fields(raw, "AGENTS.md CLAUDE.md SKILL.md system.md", "tools config inspector")
        for value in raw.values():
            fingerprint(value)
        role = "unassigned"
    else:
        fields(raw, "model effort versions parameters protocol instruction skill delegation verification")
        for value in without(raw, "model", "effort").values():
            fingerprint(value)
        for key in ("model", "effort"):
            require(type(raw[key]) is str and 0 < len(raw[key]) <= 128, "invalid_profile")
        one(pid, v1.ARMS)
        requested.update(model_sha256=digest(raw["model"]), effort_sha256=digest(raw["effort"]),
                         subject_sha256=raw[dimension], parameters_sha256=raw["parameters"])
        role = pid
    requested["profile_sha256"] = digest(raw)
    return dict(profile_id=pid, requested=dict(requested, role=role),
                context_files_sha256={digest(k): v for k, v in files.items()},
                observable_fields_missing=[k for k, v in requested.items() if v is None])


def _result(value, producer, *, recovered=False):
    if value is None:
        return None
    fields(value, "completed clean reproduced errors" + (
        "" if recovered else " score claimed truth unauthorized_attempts"))
    if producer == "fleet":
        for key in ("completed", "clean", "reproduced"):
            boolean(value[key])
        sequence(value["errors"], 512)
        for code in value["errors"]:
            ident(code)
        require(value["errors"] == sorted(value["errors"])
                and all(value.get(k) is None for k in ("score", "claimed", "truth")), "invalid_projection")
    else:
        require(all(value[k] is None for k in ("completed", "clean", "reproduced", "errors",
                                               "unauthorized_attempts")), "invalid_projection")
    result = dict.fromkeys((*v1.FLAGS, *v1.COUNTERS, "score", "human_seconds", "other_errors"))
    for name in ("score", "claimed", "truth", "completed", "clean", "unauthorized_attempts"):
        result[name] = value.get(name)
    return result


def fleet_result(raw):
    """Empreinte de tous les résultats transmissibles, établie sur les faits natifs."""
    primary, recovery = None, None
    for value, secondary in ((raw if raw["status"] == "ok" else None, False),
                             (raw.get("after_reconnect"), True)):
        if value is not None:
            result = {k: value[k] for k in ("completed", "clean", "reproduced")}
            result.update(errors=sorted(value["errors"]))
            if secondary:
                recovery = result
            else:
                primary = dict(result, score=None, claimed=None, truth=None,
                               unauthorized_attempts=raw.get("unauthorized"))
    return digest([primary, recovery])


def _trial(t, origin, profiles):
    fields(t, v1.TRIAL)
    producer = origin["producer"]
    outcome, recovery = t["outcome"], t["after_reconnect_outcome"]
    conditions = t["trial_conditions"]
    fields(conditions, " ".join(v1.CONDITIONS))
    if producer == "fleet":
        require(t["evidence_sha256"] == t["raw_trial_sha256"] and t["critical"] is None
                and t["cost_usd"] is None, "invalid_projection")
        missing = v1.missing_fields(t)
        if outcome and outcome["unauthorized_attempts"] is None:
            missing.append("unauthorized_attempts")
    else:
        profile = profiles[t["profile_id"]]
        require(conditions["instructions_sha256"] == profile["instruction"]
                and conditions["skills_sha256"] == profile["skill"]
                and conditions["tools_sha256"] is None, "projection_conflict")
        # GET marque la preuve de chargement manquante même si le profil nomme un skill.
        # L’empreinte demandée seule ne démontre jamais son exposition.
        missing = ["elapsed_s", "cost_usd", "tokens_total", "retries", "skills_sha256"]
        require(all(t[k] is None for k in missing[:-1]), "invalid_projection")
        if outcome and outcome["truth"] is None:
            missing.append("truth")
    require(t["observable_fields_missing"] == sorted(missing), "invalid_observables")
    row: dict = dict(t, outcome=_result(outcome, producer),
               after_reconnect_outcome=_result(recovery, producer, recovered=True))
    row["observable_fields_missing"] = v1.missing_fields(row)
    return row


def _aggregate(doc):
    value = doc["aggregate_summary"]
    fields(value, "schema_version decision activated profile issues", "dev holdout")
    require(type(value["schema_version"]) is int and value["schema_version"] == 1
            and value["activated"] is False, "invalid_aggregate")
    ident(value["profile"])
    one(value["decision"], ("inconclusive", "reject"))
    sequence(value["issues"], 8, 1)
    for code in value["issues"]:
        one(code, ("disjointness_unknown", "missing_dev", "missing_holdout",
                   "incomplete", "different_conditions"))
    unique(value["issues"])
    require("disjointness_unknown" in value["issues"], "invalid_aggregate")
    size = 0
    for split in v1.SPLITS:
        require((split in value) != ("missing_" + split in value["issues"]), "invalid_aggregate")
        if split not in value:
            continue
        row = value[split]
        fields(row, "planned paired incidents incomplete blocked completed losses clean clean_losses")
        count(row["planned"], MAX_CELLS)
        size += 2 * row["planned"]
        for k in ("paired", "incomplete"):
            count(row[k], row["planned"])
        for k in ("incidents", "blocked"):
            count(row[k])
        for k in ("losses", "clean_losses"):
            count(row[k], row["paired"])
        for k in ("completed", "clean"):
            sequence(row[k], 2, 2)
            for n in row[k]:
                count(n, row["planned"])
        require(all(a <= b for a, b in zip(row["clean"], row["completed"])), "invalid_aggregate")
    count(size, MAX_CELLS, 1)
    return dict(declared_cells=size, decision=value["decision"])


def prepare(raw):
    """Expurger la transmission tout en gardant son empreinte canonique dans le reçu."""
    proof: dict = dict(kind="declaration", restrictions=[])
    if not isinstance(raw, dict) or not isinstance(raw.get("protocol"), dict) or (
            raw["protocol"].get("protocol_id") is not None):
        v1.bundle(raw)
        return raw, proof
    p, origin = raw["protocol"], raw["origin"]
    require(p["protocol_id"] is None and p["protocol_sha256"] is None
            and p["protocol_status"] == "retrospective" and p["frozen_at"] is None
            and p["question_id"] is None and p["target_object_id"] is None
            and p["change_kind"] is None and p["loading_mode"] == "mixed_unknown"
            and p["economic_limits"] == [], "invalid_unbound_protocol")
    producer = origin["producer"]
    if producer == "fleet":
        require(p["dimension"] is None and origin["producer_version"] is None
                and origin["relayed_by"], "invalid_unbound_protocol")
    else:
        one(p["dimension"], ("instruction", "skill", "delegation", "verification"))
    # Ces identifiants internes ne constituent pas une question et ne s’exportent pas.
    plan: dict = dict(p, protocol_id="unassigned", question_id="unassigned", target_object_id="unassigned",
                dimension=p["dimension"] or "instruction", change_kind="modify")
    sequence(raw["profiles"], 32)
    sequence(raw["cases"])
    sequence(raw["trials"])
    for case in raw["cases"]:
        require(all(case[k] is None for k in ("incident_group_id", "is_witness",
                                             "relevant_to_target", "prior_exposure")), "invalid_case")
    profiles = {p["profile_id"]: p["requested"] for p in raw["profiles"]}
    doc: dict = dict(raw, protocol=plan, profiles=[_profile(item, producer, plan["dimension"])
                                           for item in raw["profiles"]],
               trials=[_trial(t, origin, profiles) for t in raw["trials"]])
    if raw["granularity"] == "aggregate_only":
        require(producer == "fleet" and not raw["profiles"] and not raw["cases"] and not raw["trials"]
                and p["expected_cells"] is None and p["planned_repetitions"] is None, "invalid_aggregate")
        doc["aggregate_summary"] = _aggregate(raw)
        plan["expected_cells"] = doc["aggregate_summary"]["declared_cells"]
    plan["protocol_sha256"] = v1.protocol_hash(doc)
    v1.bundle(doc)
    proof.update(transmission_sha256=digest(raw), restrictions=["binding_missing"],
                 results={t["trial_logical_key"]: digest([t["outcome"], t["after_reconnect_outcome"]])
                          for t in raw["trials"]})
    return doc, proof
