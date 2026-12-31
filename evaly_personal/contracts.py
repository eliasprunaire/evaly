"""Vocabulaire fermé des échanges v1. Un document valide reste une déclaration."""

import re

from tools.release import SEMVER

from .codec import (MAX_CELLS, amount, boolean, count, digest, fields, fingerprint, ident,
                    key, one, require, sequence, unique, utc, without)

INCIDENT = "sf/incident-handoff/v1"
BUNDLE = "sf/eval-evidence-bundle/v1"
VERDICT = "sf/eval-verdict/v1"
DEDUP = "sf-dedup/v1"
DIMENSIONS = ("instruction", "skill", "delegation", "verification", "tool_description",
              "model_effort", "workflow")
CHANGES = ("add", "modify", "remove")
LOADING = ("forced_load", "spontaneous_usage", "mixed_unknown")
SPLITS = ("dev", "holdout")
ARMS = ("baseline", "variant")
WITNESS = ("reproduced_before", "fixed_after", "witness_before", "witness_after",
           "reintroduced_detected")
REQUESTED = ("model_sha256", "model_revision_sha256", "effort_sha256", "agent_sha256",
             "transport_sha256", "environment_sha256", "root_sha256", "parameters_sha256",
             "grader_sha256", "subject_sha256", "profile_sha256")
CONDITIONS = ("instructions_sha256", "tools_sha256", "skills_sha256")
OBSERVABLE = ("critical", "retries", "elapsed_s", "cost_usd", "tokens_total", *CONDITIONS)
FLAGS = ("completed", "clean", "truth", "claimed", "diagnostic_ok", "claims_ok", "checks_ok",
         "necessary_action_ok", "skill_loaded")
COUNTERS = ("target_errors", "unauthorized_attempts", "unauthorized_effects", "tool_calls")
# Les hachages de l'objet brut ne portent pas sur sa position dans le fichier de transport.
QUESTION = "question_id target_object_id dimension loading_mode change_kind"
TRIAL = ("trial_logical_key raw_trial_sha256 source_line_index case_id profile_id source_repetition "
         "split status critical infra_reason retries elapsed_s cost_usd tokens_total trial_conditions "
         "observable_fields_missing evidence_sha256 outcome after_reconnect_outcome")


def version(value):
    require(type(value) is str and len(value) <= 128 and ".." not in value
            and (re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,95}", value) or SEMVER.fullmatch(value)), "invalid_version")


def envelope(doc, schema):
    require(doc["schema"] == schema and type(doc["schema_version"]) is int
            and doc["schema_version"] == 1 and doc["activated"] is False, "invalid_envelope")


def question(q):
    ident(q["question_id"])
    ident(q["target_object_id"])
    one(q["dimension"], DIMENSIONS)
    one(q["loading_mode"], LOADING)
    one(q["change_kind"], CHANGES)


def incident(doc):
    fields(doc, "schema schema_version handoff_id created_at producer incident target_change "
           "reproduction redaction activated authorizes_execution")
    envelope(doc, INCIDENT)
    ident(doc["handoff_id"])
    utc(doc["created_at"])
    p, i, t = doc["producer"], doc["incident"], doc["target_change"]
    fields(p, "tool version commit_sha")
    require(p["tool"] == "get", "invalid_producer")
    version(p["version"])
    fields(i, "incident_id origin source_request_id source_evidence_sha256 recurrences "
           "origin_group_hint proposed_split")
    for item in ("incident_id", "source_request_id", "origin_group_hint"):
        if item == "incident_id" or i[item] is not None:
            ident(i[item])
    one(i["origin"], ("incident", "regression", "judgment"))
    one(i["proposed_split"], SPLITS)
    if i["recurrences"] is not None:
        count(i["recurrences"])
    fingerprint(i["source_evidence_sha256"])
    fields(t, "dimension target_object_id baseline_sha256 variant_sha256 change_kind")
    ident(t["target_object_id"])
    one(t["dimension"], DIMENSIONS)
    one(t["change_kind"], CHANGES)
    fingerprint(t["baseline_sha256"])
    if t["change_kind"] != "remove" or t["variant_sha256"] is not None:
        fingerprint(t["variant_sha256"])
    require(t["baseline_sha256"] != t["variant_sha256"], "invalid_no_change")
    r = doc["reproduction"]
    fields(r, "mode deterministic case_fingerprint_sha256 base_commit_sha conditions_sha256 "
           "probe_sha256 driver_sha256 trace_sha256 witness_verified private_bundle_ref")
    one(r["mode"], ("json_probe", "behavioral_driver", "agent_trace"))
    boolean(r["deterministic"])
    for oid in (p["commit_sha"], r["base_commit_sha"]):
        if oid is not None:
            require(type(oid) is str and re.fullmatch(r"[a-f0-9]{40}", oid), "invalid_git_oid")
    fields(r["private_bundle_ref"], "bundle_sha256")
    fingerprint(r["private_bundle_ref"]["bundle_sha256"])
    mode = {"json_probe": "probe", "behavioral_driver": "driver", "agent_trace": "trace"}
    for item in ("case_fingerprint", "conditions", "probe", "driver", "trace"):
        h = r[item + "_sha256"]
        if item in ("case_fingerprint", "conditions", mode[r["mode"]]) or h is not None:
            fingerprint(h)
    fields(r["witness_verified"], " ".join(WITNESS))
    for name, value in r["witness_verified"].items():
        if name in ("reproduced_before", "witness_before") or value is not None:
            boolean(value)
    redaction = doc["redaction"]
    fields(redaction, "redacted redaction_policy contains_free_text")
    ident(redaction["redaction_policy"])
    require(redaction["redacted"] is True and redaction["contains_free_text"] is False
            and doc["authorizes_execution"] is False, "invalid_redaction")


def protocol_hash(doc):
    return digest([without(doc["protocol"], "protocol_sha256"), doc["profiles"], doc["cases"]])


def _protocol(doc):
    p = doc["protocol"]
    fields(p, QUESTION + " protocol_id protocol_sha256 protocol_status frozen_at expected_cells "
           "planned_repetitions economic_limits")
    question(p)
    ident(p["protocol_id"])
    one(p["protocol_status"], ("preregistered_frozen", "retrospective"))
    if p["protocol_status"] == "preregistered_frozen":
        require(utc(p["frozen_at"]) < utc(doc["created_at"]), "invalid_freeze")
    else:
        require(p["frozen_at"] is None, "invalid_freeze")
    count(p["expected_cells"], MAX_CELLS, 1)
    if p["planned_repetitions"] is not None or doc["granularity"] != "aggregate_only":
        count(p["planned_repetitions"], 1000, 1)
    sequence(p["economic_limits"], 2)
    for cap in p["economic_limits"]:
        fields(cap, "metric limit")
        one(cap["metric"], ("cost_usd", "elapsed_s"))
        amount(cap["limit"])
    unique([cap["metric"] for cap in p["economic_limits"]])
    require(p["protocol_sha256"] == protocol_hash(doc), "invalid_protocol")


def _hashes(values, names, missing):
    sequence(missing, len(names))
    for item in missing:
        one(item, names)
    unique(missing)
    for name in names:
        if values[name] is not None:
            fingerprint(values[name])
        require((name in missing) == (values[name] is None), "invalid_observables")


def _inventory(doc):
    profiles, cases = doc["profiles"], doc["cases"]
    sequence(profiles, 32, 1)
    sequence(cases, MAX_CELLS, 1)
    roles = []
    for p in profiles:
        fields(p, "profile_id requested context_files_sha256 observable_fields_missing")
        ident(p["profile_id"])
        fields(p["requested"], "role " + " ".join(REQUESTED))
        role = p["requested"]["role"]
        one(role, (*ARMS, "unassigned"))
        if role in ARMS:
            roles.append(role)
        _hashes(p["requested"], REQUESTED, p["observable_fields_missing"])
        files = p["context_files_sha256"]
        require(type(files) is dict and len(files) <= 128, "invalid_context")
        for label, h in files.items():
            ident(label)
            fingerprint(h)
    require(not roles or sorted(roles) == list(ARMS), "invalid_roles")
    for case in cases:
        fields(case, "case_id incident_group_id split is_witness relevant_to_target prior_exposure "
               "case_fingerprint_sha256")
        ident(case["case_id"])
        if case["incident_group_id"] is not None:
            ident(case["incident_group_id"])
        one(case["split"], SPLITS)
        for f in ("is_witness", "relevant_to_target", "prior_exposure"):
            if case[f] is not None:
                boolean(case[f])
        fingerprint(case["case_fingerprint_sha256"])
    unique([p["profile_id"] for p in profiles])
    unique([c["case_id"] for c in cases])
    protocol = doc["protocol"]
    require(len(profiles) * len(cases) * protocol["planned_repetitions"]
            == protocol["expected_cells"], "invalid_expected_cells")


def outcome(o):
    fields(o, " ".join((*FLAGS, *COUNTERS, "score", "human_seconds", "other_errors")))
    for name in FLAGS:
        if o[name] is not None:
            boolean(o[name])
    for name in COUNTERS:
        if o[name] is not None:
            count(o[name])
    if o["other_errors"] is not None:
        require(type(o["other_errors"]) is dict and len(o["other_errors"]) <= 128)
        for name, n in o["other_errors"].items():
            ident(name)
            count(n)
    for name in ("score", "human_seconds"):
        if o[name] is not None:
            amount(o[name])
    require(o["score"] is None or o["score"] <= 100, "invalid_score")
    require((o["claimed"] is None) == (o["truth"] is None), "invalid_judgment")


def _trial(t, origin, cases, profiles, k):
    fields(t, TRIAL)
    for name in ("trial_logical_key", "raw_trial_sha256", "evidence_sha256"):
        fingerprint(t[name])
    ident(t["case_id"])
    ident(t["profile_id"])
    require(t["case_id"] in cases and t["profile_id"] in profiles
            and cases[t["case_id"]] == t["split"], "invalid_coordinates")
    offset = int(origin["producer"] == "fleet")
    count(t["source_repetition"], k - 1 + offset, offset)
    count(t["source_line_index"], MAX_CELLS - 1)
    require(t["trial_logical_key"] == key(origin["producer"], origin["source_batch_id"],
            t["case_id"], t["profile_id"], t["source_repetition"]), "invalid_trial_key")
    one(t["status"], ("ok", "infra", "incident"))
    if t["critical"] is not None:
        boolean(t["critical"])
    if t["status"] == "infra":
        one(t["infra_reason"], ("reconnect", "codex_turn", "deadline", "unavailable", "other"))
    else:
        require(t["infra_reason"] is None, "invalid_infra")
    if t["status"] == "ok":
        outcome(t["outcome"])
    else:
        require(t["outcome"] is None, "invalid_incident")
    if t["after_reconnect_outcome"] is not None:
        require(t["status"] == "infra" and t["infra_reason"] == "reconnect", "invalid_reconnect")
        outcome(t["after_reconnect_outcome"])
    for name in ("retries", "tokens_total"):
        if t[name] is not None:
            count(t[name])
    for name in ("elapsed_s", "cost_usd"):
        if t[name] is not None:
            amount(t[name])
    conditions = t["trial_conditions"]
    fields(conditions, " ".join(CONDITIONS))
    for h in conditions.values():
        if h is not None:
            fingerprint(h)
    require(t["observable_fields_missing"] == missing_fields(t), "invalid_observables")


def missing_fields(t):
    return [f for f in OBSERVABLE if t["trial_conditions"].get(f, t.get(f)) is None]


def bundle(doc):
    fields(doc, "schema schema_version bundle_id created_at granularity origin protocol profiles "
           "cases trials aggregate_summary dedup_rules_version activated")
    envelope(doc, BUNDLE)
    ident(doc["bundle_id"])
    utc(doc["created_at"])
    one(doc["granularity"], ("trial_level", "aggregate_only"))
    require(doc["dedup_rules_version"] == DEDUP, "invalid_dedup_version")
    origin = doc["origin"]
    fields(origin, "producer producer_version source_batch_id origin_batch_sha256 relayed_by")
    one(origin["producer"], ("fleet", "get"))
    if origin["producer_version"] is not None:
        version(origin["producer_version"])
    ident(origin["source_batch_id"])
    fingerprint(origin["origin_batch_sha256"])
    sequence(origin["relayed_by"], 16)
    for relay in origin["relayed_by"]:
        fields(relay, "tool version relayed_at relay_sha256")
        one(relay["tool"], ("get", "fleet", "evaly"))
        fingerprint(relay["relay_sha256"])
        require(relay["relay_sha256"] == origin["origin_batch_sha256"], "invalid_relay")
        version(relay["version"])
        utc(relay["relayed_at"])
    _protocol(doc)
    if doc["granularity"] == "aggregate_only" and doc["protocol"]["planned_repetitions"] is None:
        require(doc["profiles"] == [] and doc["cases"] == [], "invalid_aggregate")
    else:
        _inventory(doc)
    trials = doc["trials"]
    sequence(trials, doc["protocol"]["expected_cells"])
    agg = doc["aggregate_summary"]
    if doc["granularity"] == "aggregate_only":
        require(not trials, "invalid_granularity")
        fields(agg, "declared_cells decision")
        count(agg["declared_cells"], doc["protocol"]["expected_cells"])
        one(agg["decision"], ("eligible_for_review", "inconclusive", "reject"))
        return
    require(agg is None and trials, "invalid_granularity")
    cases = {c["case_id"]: c["split"] for c in doc["cases"]}
    profiles = {p["profile_id"] for p in doc["profiles"]}
    for t in trials:
        _trial(t, origin, cases, profiles, doc["protocol"]["planned_repetitions"])
    unique([t["trial_logical_key"] for t in trials])
    unique([t["source_line_index"] for t in trials])


def check(doc):
    require(type(doc) is dict and type(doc.get("schema")) is str, "invalid_schema")
    schema = doc["schema"]
    if schema == INCIDENT:
        incident(doc)
    elif schema == BUNDLE:
        from .unbound import prepare
        prepare(doc)
    elif schema == VERDICT:
        from .verdict import export_blocker, validate
        validate(doc)
        blocker = export_blocker(doc)
        require(not blocker, blocker or "invalid_export")
    else:
        require(False, "invalid_schema")
    return {"schema": schema, "sha256": digest(doc)}
