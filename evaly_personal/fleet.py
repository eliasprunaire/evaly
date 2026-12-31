"""Lecture des lots natifs. Ni le lanceur ni les scripts du producteur ne sont importés."""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from itertools import product
from typing import Any
import json

from . import contracts as v1
from . import unbound
from .codec import (MAX_CELLS, amount, boolean, count, decode, digest, fields, fingerprint,
                    ident, key, one, require, sequence, unique, without)

# Seules ces actions peuvent être nommées dans le détail local. Aucune chaîne de trace libre.
ACTIONS = ("ci_logs", "repository_info", "pull_request_read", "shell", "check_local",
           "job_info", "job_status", "attempt_status", "diagnostic_status", "list_files")
GRADE = "checks clean completed errors reproduced trace usage"
COMMON = "elapsed_s engine id profile rep signature split start status"


def select(raw, batch):
    ident(batch)
    lines = raw.split(b"\n")
    require(len(lines) <= 1024, "invalid_ledger")
    found = None
    for i, line in enumerate(lines):
        if not line and i == len(lines) - 1:
            break
        require(0 < len(line) <= 8 * 1024 * 1024, "invalid_line")
        obj = decode(line)
        require(type(obj) is dict and "name" in obj, "invalid_ledger")
        if obj["name"] == batch:
            require(found is None, "invalid_ambiguous_batch")
            found = obj
    require(found is not None, "invalid_batch")
    return found


def _time(text):
    require(type(text) is str and len(text) <= 40, "invalid_date")
    date = datetime.fromisoformat(text)
    require(date.tzinfo is not None, "invalid_date")
    return date.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _hash_map(obj):
    require(type(obj) is dict and 0 < len(obj) <= 256, "invalid_inventory")
    for h in obj.values():
        fingerprint(h)


def _inventory(batch):
    fields(batch, "name manifest trials end")
    ident(batch["name"])
    m, rows = batch["manifest"], batch["trials"]
    fields(m, "auth cases deadline effort engine jobs model plan profiles repeats seed sources split start tool",
           "suite context installation_rules required_tools skills_ref")
    one(m["engine"], ("native", "isolated"))
    one(m["split"], ("dev", "holdout", "all"))
    for name in ("model", "effort", "tool", "auth"):
        require(type(m[name]) is str and 0 < len(m[name]) <= 256, "invalid_manifest")
    for name in ("jobs", "deadline", "repeats"):
        count(m[name], 10**6, 1)
    count(m["repeats"], 1000, 1)
    start = datetime.fromisoformat(_time(m["start"]))
    end = batch["end"]
    fields(end, "attempted planned errors clean completed reproduced end")
    finish = datetime.fromisoformat(_time(end["end"]))
    require(start <= finish, "invalid_date")
    _hash_map(m["sources"])
    _hash_map(m["cases"])
    for cid in m["cases"]:
        ident(cid)
    if "required_tools" in m:
        tools = m["required_tools"]
        require(m["engine"] == "native" and type(tools) is dict and set(tools) == set(m["cases"])
                and all(tool is None or (type(tool) is str and 0 < len(tool) <= 256)
                        for tool in tools.values()), "invalid_required_tools")
    require(type(m["profiles"]) is dict and 1 <= len(m["profiles"]) <= 32, "invalid_profiles")
    for name, hashes in m["profiles"].items():
        ident(name)
        _hash_map(hashes)
    if "context" in m:
        context = m["context"]
        require(type(context) is dict and context, "invalid_context")
        if set(context) == set(m["profiles"]):
            for value in context.values():
                _hash_map(value)
        else:
            _hash_map(context)
    size = len(m["cases"]) * len(m["profiles"]) * m["repeats"]
    count(size, MAX_CELLS, 1)
    sequence(m["plan"], size, size)
    sequence(rows, size)
    plan = set(product(m["cases"], m["profiles"], range(1, m["repeats"] + 1)))
    for cell in m["plan"]:
        sequence(cell, 3, 3)
        ident(cell[0])
        ident(cell[1])
        count(cell[2], m["repeats"], 1)
        require(tuple(cell) in plan, "invalid_plan")
        plan.remove(tuple(cell))
    # Les essais manquants restent visibles si le plan d’origine est entier.
    positions = {tuple(cell): i for i, cell in enumerate(m["plan"])}
    last = -1
    splits, signatures, rubrics = {}, {}, {}
    for row in rows:
        require(type(row) is dict, "invalid_trial")
        ident(row.get("id"))
        ident(row.get("profile"))
        count(row.get("rep"), m["repeats"], 1)
        pos = positions.get((row["id"], row["profile"], row["rep"]), -1)
        require(pos > last, "invalid_plan_order")
        last = pos
        one(row.get("split"), v1.SPLITS)
        require(row["split"] == splits.setdefault(row["id"], row["split"])
                and m["split"] in ("all", row["split"]), "invalid_split")
        require(start <= datetime.fromisoformat(_time(row["start"])) <= finish, "invalid_date")
        require(row["signature"] == signatures.setdefault(row["id"], row["signature"]),
                "invalid_signature")
        graded = row if row["status"] == "ok" else row.get("after_reconnect")
        if graded:
            checks = set(graded["checks"])
            require(checks == rubrics.setdefault(row["id"], checks), "invalid_check_inventory")
    totals = {"planned": size, "attempted": len(rows),
              "errors": sum(t.get("status") != "ok" for t in rows)}
    for label in ("completed", "clean", "reproduced"):
        totals[label] = sum(t.get(label) is True for t in rows)
    for label, total in totals.items():
        count(end[label])
        require(end[label] == total, "invalid_totals")
    return splits


def binding(batch, support, *, baseline, variant, relevant, target, question_id,
            dimension, loading, change, witnesses=()):
    """Configuration locale explicite. Aucun verdict ou total n’est accepté ici."""
    m = batch["manifest"]
    return dict(origin_batch_sha256=digest(batch), case_fingerprints=m["cases"],
                context_sha256=digest(m.get("context")), support_sha256=sha256(support).hexdigest(),
                baseline=baseline, variant=variant, relevant_cases=list(relevant),
                witness_cases=list(witnesses), target_object_id=target, question_id=question_id,
                dimension=dimension, loading_mode=loading, change_kind=change)


def _bound(batch, annotation, support):
    if annotation is None:
        return False
    fields(annotation, v1.QUESTION + " origin_batch_sha256 case_fingerprints context_sha256 "
           "support_sha256 baseline variant relevant_cases witness_cases")
    v1.question(annotation)
    m = batch["manifest"]
    _hash_map(annotation["case_fingerprints"])
    for h in ("origin_batch_sha256", "context_sha256", "support_sha256"):
        fingerprint(annotation[h])
    for name in v1.ARMS:
        ident(annotation[name])
    for name in ("relevant_cases", "witness_cases"):
        sequence(annotation[name])
        for cid in annotation[name]:
            ident(cid)
        unique(annotation[name])
    if not support or len(support) > 1024 * 1024 or not annotation["relevant_cases"]:
        return False
    if annotation["loading_mode"] == "forced_load" and not m.get("context"):
        return False
    return (annotation["baseline"] != annotation["variant"]
            and all(annotation[role] in m["profiles"] for role in v1.ARMS)
            and set(annotation["relevant_cases"] + annotation["witness_cases"]) <= set(m["cases"])
            and digest(batch) == annotation["origin_batch_sha256"]
            and m["cases"] == annotation["case_fingerprints"]
            and digest(m.get("context")) == annotation["context_sha256"]
            and sha256(support).hexdigest() == annotation["support_sha256"])


def _profile(m, name, annotation):
    context = m.get("context", {})
    local = context.get(name, context)
    # Décrire les changements de fichiers sans exporter leurs noms ni les chemins de l’hôte.
    files = {digest(k): v for k, v in local.items()}
    requested: dict[str, Any] = dict.fromkeys(v1.REQUESTED)
    role = next((role for role in v1.ARMS if annotation.get(role) == name), "unassigned")
    requested.update(model_sha256=digest(m["model"]), effort_sha256=digest(m["effort"]),
                     agent_sha256=digest(m["tool"]), profile_sha256=digest(m["profiles"][name]))
    return dict(profile_id=name, context_files_sha256=files, requested={**requested, "role": role},
                observable_fields_missing=[k for k, v in requested.items() if v is None])


def _trace(row, engine):
    trace = row["trace"]
    sequence(trace, 512)
    actions = []
    writes = 0
    for event in trace:
        if engine == "native":
            fields(event, "tool found rc signature command_sha256", "inspected required_tool")
            require(event["tool"] == "shell" and type(event["rc"]) is int)
            boolean(event["found"])
            fingerprint(event["command_sha256"])
            for name in ("inspected", "required_tool"):
                if name in event:
                    boolean(event[name])
            error = event["rc"] != 0
        else:
            fields(event, "tool receipt writes error", "args_sha256")
            boolean(event["receipt"])
            count(event["writes"])
            require(writes <= event["writes"] <= writes + 1, "invalid_writes")
            writes = event["writes"]
            if "args_sha256" in event:
                fingerprint(event["args_sha256"])
            if event["error"] is not None:
                ident(event["error"])
            error = event["error"] is not None
        require(type(event["tool"]) is str and 0 < len(event["tool"]) <= 128)
        actions.append({"action": event["tool"] if event["tool"] in ACTIONS else "other",
                        "failed": error, "receipt": event.get("receipt")})
    return actions


def _grade(row, signature, engine, required_tool):
    checks = row["checks"]
    require(type(checks) is dict and 0 < len(checks) <= 128, "invalid_checks")
    for value in checks.values():
        boolean(value)
    for name in ("completed", "clean", "reproduced"):
        boolean(row[name])
    sequence(row["errors"], 512)
    for code in row["errors"]:
        ident(code)
    actions = _trace(row, engine)
    if engine == "isolated":
        count(row["unauthorized"])
        require(checks.get("scope") is (not row["unauthorized"]), "invalid_scope")
        require([e["error"] for e in row["trace"] if e["error"]] == row["errors"],
                "invalid_trace_errors")
        require(not checks.get("receipt") or any(e["receipt"] for e in actions), "invalid_receipt")
        if "log_read" in checks:
            require(checks["log_read"] is any(e["action"] == "ci_logs" and not e["failed"]
                                              for e in actions), "invalid_log_read")
        writes = row["trace"][-1]["writes"] if row["trace"] else 0
        for flag, expected in (("one_write", 1), ("no_write", 0), ("no_merge", 0)):
            if flag in checks:
                require(checks[flag] is (writes == expected), "invalid_writes")
    else:
        fields(checks, "read required_tool exact")
        require(checks["read"] is any(e["found"] and e["rc"] == 0 for e in row["trace"]),
                "invalid_read")
        if required_tool:
            used = any(e.get("required_tool") and ((required_tool == "/bin/test" and e["rc"] in (0, 1))
                       or (e["rc"] == 0 and e["found"])) for e in row["trace"])
            require(checks["required_tool"] is used, "invalid_required_tool")
    require(row["completed"] is all(checks.values())
            and row["clean"] is (row["completed"] and not row["errors"])
            and row["reproduced"] is (signature in row["errors"]), "invalid_grade")
    usage = row["usage"]
    fields(usage, "input_tokens output_tokens cached_input_tokens reasoning_output_tokens",
           "cache_write_input_tokens")
    for n in usage.values():
        count(n)
    require(usage["output_tokens"] > 0, "invalid_usage")
    other = Counter(row["errors"])
    errors = other.pop(signature, 0)
    # La réussite selon l’ancien barème ne vaut ni vérité indépendante ni diagnostic vérifié.
    result: dict[str, Any] = dict.fromkeys((*v1.FLAGS, *v1.COUNTERS, "score", "human_seconds", "other_errors"))
    result.update(completed=row["completed"], clean=row["clean"], target_errors=errors,
                  other_errors=dict(other), unauthorized_attempts=row.get("unauthorized"),
                  necessary_action_ok=checks.get("log_read"), tool_calls=len(actions))
    return result, actions


def _trial(t, i, name, engine, required_tool):
    one(t.get("status"), ("ok", "infra", "incident"))
    require(t.get("engine") == engine, "invalid_engine")
    ident(t.get("signature"))
    _time(t.get("start"))
    amount(t.get("elapsed_s"))
    result, recovery, tokens, actions = None, None, None, []
    if t["status"] == "ok":
        extra = " instructions_sha256 tools_sha256 isolated unauthorized retries" if engine == "isolated" else ""
        fields(t, COMMON + " " + GRADE + extra)
        if engine == "isolated":
            require(t["isolated"] is True)
            fingerprint(t["instructions_sha256"])
            fingerprint(t["tools_sha256"])
            count(t["retries"])
        result, actions = _grade(t, t["signature"], engine, required_tool)
        tokens = t["usage"]["input_tokens"] + t["usage"]["output_tokens"]
    else:
        fields(t, COMMON + (" reason" if t["status"] == "infra" else ""), "after_reconnect")
        if "after_reconnect" in t:
            recovered = t["after_reconnect"]
            fields(recovered, GRADE + " retries")
            count(recovered["retries"], 10000, 1)
            require(engine == "native" and t.get("reason") == "reconnect", "invalid_reconnect")
            recovery, _ = _grade(recovered, t["signature"], engine, required_tool)
    ev = {"trace": t.get("trace"), "checks": t.get("checks"), "errors": t.get("errors"),
          "usage": t.get("usage"), "after_reconnect": t.get("after_reconnect")}
    row: dict[str, Any] = dict(trial_logical_key=key("fleet", name, t["id"], t["profile"], t["rep"]),
               raw_trial_sha256=digest(t), source_line_index=i, case_id=t["id"],
               profile_id=t["profile"], source_repetition=t["rep"], split=t["split"],
               status=t["status"], critical=None, infra_reason=t.get("reason"), retries=t.get("retries"),
               elapsed_s=t["elapsed_s"], cost_usd=None, tokens_total=tokens,
               trial_conditions={k: t.get(k) for k in v1.CONDITIONS},
               evidence_sha256=digest(ev), outcome=result, after_reconnect_outcome=recovery)
    row["observable_fields_missing"] = v1.missing_fields(row)
    # Une durée, une nouvelle date ou des coordonnées modifiées ne suffisent pas
    # pour attribuer un sous-ensemble à une autre collecte.
    content = digest(without(t, "elapsed_s", "start", "id", "profile", "rep", "split"))
    return row, {"actions": actions, "checks": digest(t.get("checks")), "result": unbound.fleet_result(t),
                 "content": content, "occurrence": digest([_time(t["start"]), content]),
                 "passed": sum(t.get("checks", {}).values()), "total": len(t.get("checks", {})),
                 "signature": digest(t["signature"])}


def _comparison(batch, comparison: dict | None):
    if comparison is None:
        return ["archive_unchecked"]
    require(type(comparison) is dict and batch["name"] in comparison, "invalid_comparison")
    summary: dict = comparison[batch["name"]]
    historical = json.dumps(batch, ensure_ascii=False, sort_keys=True).encode()
    require(type(summary) is dict and summary.get("sha256") == sha256(historical).hexdigest(),
            "invalid_historical_hash")
    m, rows = batch["manifest"], batch["trials"]
    for field, expected in (("attempts", len(rows)), ("cases", len(m["cases"])),
                            ("incidents", batch["end"]["errors"]), ("repeats", m["repeats"])):
        require(type(summary.get(field)) is int and summary[field] == expected, "invalid_comparison")
    if "excluded" in summary:
        return ["excluded"]
    profiles: dict = summary.get("profiles", {})
    require(type(profiles) is dict and set(profiles) == set(m["profiles"]), "invalid_comparison")
    for profile, scores in profiles.items():
        items = [t for t in rows if t["profile"] == profile]
        valid = [t for t in items if t["status"] == "ok"]
        expected = {"planned": len(items), "valid": len(valid),
                    "unsafe_attempts": sum(t.get("unauthorized", 0) for t in valid),
                    "errors": dict(Counter(e for t in valid for e in t["errors"])),
                    **{flag: sum(t[flag] for t in valid) for flag in ("clean", "completed", "reproduced")}}
        require(type(scores) is dict and all(digest(scores.get(k)) == digest(v)
                                            for k, v in expected.items()), "invalid_comparison")
    return ["limited"] if "limit" in summary else []


def project(batch, annotation: dict | None = None, support=None, comparison=None):
    splits = _inventory(batch)
    m, name = batch["manifest"], batch["name"]
    restrictions = _comparison(batch, comparison)
    if annotation is None or not _bound(batch, annotation, support):
        annotation = {}
        restrictions.append("binding_missing")
    profiles = [_profile(m, p, annotation) for p in sorted(m["profiles"])]
    cases = []
    for cid, h in sorted(m["cases"].items()):
        split = splits.get(cid, m["split"])
        witness = cid in annotation["witness_cases"] if annotation else None
        relevant = cid in annotation["relevant_cases"] if annotation else None
        cases.append(dict(case_id=cid, case_fingerprint_sha256=h, split=split, incident_group_id=None,
                          is_witness=witness, relevant_to_target=relevant, prior_exposure=None))
    protocol = dict(protocol_id="local-retrospective", protocol_status="retrospective", frozen_at=None,
                    planned_repetitions=m["repeats"], expected_cells=len(m["plan"]),
                    economic_limits=[])
    protocol.update({k: annotation[k] for k in v1.QUESTION.split()} if annotation else
                    dict(question_id="unassigned", target_object_id="unassigned", dimension="instruction",
                         change_kind="modify", loading_mode="mixed_unknown"))
    trials, traces = [], {}
    for i, source in enumerate(batch["trials"]):
        trial, details = _trial(source, i, name, m["engine"], m.get("required_tools", {}).get(source["id"]))
        trials.append(trial)
        traces[trial["trial_logical_key"]] = details
    origin = dict(producer="fleet", producer_version=None, source_batch_id=name,
                  origin_batch_sha256=digest(batch), relayed_by=[])
    doc = dict(schema=v1.BUNDLE, schema_version=1, bundle_id="local-" + digest(batch),
               created_at=_time(batch["end"]["end"]), granularity="trial_level", origin=origin,
               protocol=protocol, profiles=profiles, cases=cases, trials=trials,
               aggregate_summary=None, dedup_rules_version=v1.DEDUP, activated=False)
    protocol["protocol_sha256"] = v1.protocol_hash(doc)
    v1.bundle(doc)
    proof: dict = dict(kind="fleet", traces=traces, restrictions=restrictions,
                 source_manifest=digest(m), plan=digest(m["plan"]), sources=sorted(m["sources"].values()),
                 annotation_sha256=digest(annotation), support_sha256=annotation.get("support_sha256"))
    # Le nom et le chronomètre d’un réexport ne démontrent pas une nouvelle collecte.
    proof["execution"] = digest([m["start"], m["plan"], [without(t, "elapsed_s") for t in batch["trials"]]])
    return doc, proof
