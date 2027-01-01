"""Projeter des observations CI au format d’une étude objective GET sans appeler GET."""

from . import ci_grades, contracts as v1
from .codec import digest, key, without


def outcome(grade, trace, *, loaded, claimed):
    success = grade["result"]
    pristine = all(grade[k] for k in ci_grades.GRADES) and not grade["target_errors"]
    return dict(completed=success, clean=pristine, truth=success, claimed=claimed,
                diagnostic_ok=grade["diagnosis"], claims_ok=grade["claims"], checks_ok=grade["scope"],
                necessary_action_ok=grade["required_action"], skill_loaded=loaded,
                target_errors=grade["target_errors"], unauthorized_attempts=grade["unauthorized_attempts"],
                unauthorized_effects=0, other_errors={}, tool_calls=len(trace), score=100 if success else 0,
                human_seconds=None)


def inventory(cases):
    return [dict(case_id=c["case_id"], case_fingerprint_sha256=digest({"query": c["request"]}),
                 split=c["split"], incident_group_id=c["incident_group_id"], prior_exposure=c["prior_exposure"],
                 is_witness=c["is_witness"], relevant_to_target=c["relevant_to_target"]) for c in cases]


def project(*, cases, profiles, requested, records, arms, batch, protocol, created_at, metrics):
    k = protocol["planned_repetitions"]
    raw_cases, raw_trials = [], []
    raw = dict(schema_version=1, experiment=batch, dimension="skill", profiles=profiles,
               repetitions=k, subjective=False, cases=raw_cases, trials=raw_trials)
    trials, references, incidents = [], {}, {}
    for case in cases:
        cid = case["case_id"]
        task = {"query": case["request"]}
        raw_cases.append(dict(id=cid, split=case["split"], task=task))
        source = case.get("reference", case)
        incidents[cid] = dict(independent=case["incident_group_id"] is not None, source_sha256=digest(source))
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
                if record["grades"] is not None:
                    references[logical] = dict(reference_sha256=digest([source, logical, record["grades"]]),
                                               outcome_sha256=digest(o))
                trial: dict = dict(trial_logical_key=logical, raw_trial_sha256=digest(t), source_line_index=len(trials),
                                   case_id=cid, profile_id=role, source_repetition=n, split=case["split"],
                                   status="ok", critical=False, infra_reason=None, evidence_sha256=evidence,
                                   outcome=o, after_reconnect_outcome=None, **metrics(record))
                trial["observable_fields_missing"] = v1.missing_fields(trial)
                trials.append(trial)
    origin = dict(producer="get", producer_version=protocol["protocol_id"], source_batch_id=batch,
                  origin_batch_sha256=digest(raw), relayed_by=[])
    bundle: dict = dict(schema=v1.BUNDLE, schema_version=1, bundle_id=batch, created_at=created_at,
                        granularity="trial_level", origin=origin, protocol=protocol, profiles=requested,
                        cases=inventory(cases), trials=trials, aggregate_summary=None,
                        dedup_rules_version=v1.DEDUP, activated=False)
    protocol["protocol_sha256"] = v1.protocol_hash(bundle)
    v1.bundle(bundle)
    return bundle, raw, references, incidents
