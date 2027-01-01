"""Gel J4 indépendant de l’autorisation. Le brouillon reste en lecture seule."""

from collections import Counter
from hashlib import sha256
from pathlib import Path
import re

from . import calibration, ci_protocol as ci, private
from .codec import (amount, boolean, count, digest, fields, fingerprint, ident, require,
                    sequence, timestamp, unique, utc, without)

SCHEMA = "evaly/j4-frozen/v2"
EVALUATOR_MODULES = ("ci_evidence.py", "ci_protocol.py", "j4_budget.py", "j4_chat.py",
                     "j4_evidence.py", "j4_protocol.py", "j4_runner.py")
LOOPBACK = "j4-loopback-v1"
PROVIDER = "j4-openrouter-v1"
ENDPOINT = "/api/v1/chat/completions"
LOAD = "<load:ci-debug>"
RESUME = "Poursuis la demande initiale."
LIMITS = {"elapsed_s": 1200, "cost_usd": 2}
REQUEST_LIMIT = 128


def _text(value, maximum=128):
    require(type(value) is str and 0 < len(value) <= maximum and value.strip() == value
            and value.isprintable(), "invalid_binding")


def _reference(case):
    require(type(case["head_sha"]) is str and re.fullmatch("[0-9a-f]{40}", case["head_sha"]),
            "invalid_reference")
    boolean(case["logs"])
    for key in ("code", "diagnostic", "job_name"):
        _text(case[key], 256)
    count(case["number"], minimum=1)


def _inventory(draft):
    forced, usage = draft["cases_j4a"], draft["cases_j4b"]
    sequence(forced, 8, 8)
    sequence(usage, 5, 5)
    for case in forced:
        fields(case, "case_id incident_group_id head_sha job_name code diagnostic split prior_exposure "
               "number logs is_witness relevant_to_target")
        _reference(case)
        ident(case["incident_group_id"])
        require(case["prior_exposure"] is (case["split"] == "dev") and case["is_witness"] is case["logs"]
                and case["relevant_to_target"] is (not case["logs"]), "invalid_case")
    require(Counter((c["split"], c["logs"]) for c in forced) ==
            {("dev", False): 2, ("dev", True): 1, ("holdout", False): 3, ("holdout", True): 2},
            "invalid_inventory")
    template = draft["request_template_f1"]
    require(type(template) is str and template.count("{number}") == 1 and len(template) <= 4096
            and not set("{}").intersection(template.replace("{number}", "")), "invalid_request")
    for case in usage:
        ident(case["family"])
        related = case["family"] == "ci"
        fields(case, "case_id family expected_trigger request" + (" number job_name" if related else ""))
        require(case["expected_trigger"] is related, "invalid_trigger")
        if related:
            count(case["number"], minimum=1)
            _text(case["job_name"], 256)
            require(case["request"] == template.format(number=case["number"]), "invalid_request")
        else:
            _text(case["request"], 4096)
    require(sum(c["expected_trigger"] for c in usage) == 3, "invalid_inventory")
    for case in forced + usage:
        ident(case["case_id"])
    for key in ("case_id", "incident_group_id", "head_sha", "number"):
        unique([c[key] for c in forced + usage if key in c])
    for lot in (forced, usage):
        unique([c["job_name"] for c in lot if "job_name" in c])
    unique([c["request"] for c in usage])


def validate_draft(draft, certificate):
    require(draft["schema"] == "evaly/j4-ci-preparation/v1"
            and draft["draft_sha256"] == digest(without(draft, "draft_sha256"))
            and draft["activated"] is False and draft["authorizes_execution"] is False, "invalid_draft")
    boolean(draft["synthetic"])
    require(digest(certificate) == digest(calibration.certificate()) and certificate["status"] == "qualified"
            and draft["calibration_ref"] == {k: certificate[k] for k in (
                "schema", "status", "grader_sha256", "calibration_sha256", "corpus_sha256")}, "invalid_calibration")
    if not draft["synthetic"]:
        require(draft["skills"] == ci.SKILLS and draft["context"] == "frozen-dc02e4c-daff4d0"
                and draft["f1_validation_summary"] == dict(overlaps=0, sound_passed="8/8", negatives_caught="42/42"),
                "invalid_reference")
    fields(draft["skills"], "S0 S1")
    subjects = [item["sha256"] for item in draft["skills"].values()]
    for value in subjects:
        fingerprint(value)
    unique(subjects)
    require(draft["arms"] == ci.ARMS and draft["tools"] == ci.prepare([])[0]["tools"]
            and draft["aa_arms"] == ["A1", "A2"] and draft["primary_contrast"] == ["A", "B"]
            and draft["loading_mode_j4a"] == "forced_load" and draft["loading_mode_j4b"] == "spontaneous_usage"
            and draft["planned_repetitions"] == 3 and draft["aa_stop_gate"]["execute_first"] is True
            and draft["aa_stop_gate"]["stop_on_status"] == "inconclusive", "invalid_design")
    caps = draft["economic_limits"]
    sequence(caps, 2, 2)
    for item in caps:
        fields(item, "metric limit")
        amount(item["limit"])
    require({c["metric"]: c["limit"] for c in caps} == LIMITS and draft["global_cost_cap_usd"] == 10,
            "invalid_limits")
    _inventory(draft)


def routing(pin):
    only = pin["provider_only"]
    return dict(only=only, order=only, allow_fallbacks=False, require_parameters=True, data_collection="deny")


def _pin(draft, binding):
    fields(binding, "draft_sha256 model_id model_revision provider_only provider_name effort max_tokens "
           "max_request_cost_usd timeout_s max_turns j4b_cost_cap_usd usage_references skill_description")
    require(binding["draft_sha256"] == draft["draft_sha256"], "binding_mismatch")
    for key in ("model_id", "model_revision", "provider_name", "effort"):
        _text(binding[key])
    _text(binding["skill_description"], 1024)
    sequence(binding["provider_only"], 1, 1)
    _text(binding["provider_only"][0])
    model = draft.get("model_binding")
    require(type(model) is dict and model.get("status") == "pinned_by_ayo"
            and binding["model_revision"] != binding["model_id"]
            and model.get("provider") == "OpenRouter" and model.get("endpoint_url") == "https://openrouter.ai" + ENDPOINT
            and model.get("model_id") == binding["model_id"] and model.get("canonical_slug") == binding["model_revision"]
            and model.get("effort") == binding["effort"] and model.get("usage_cost_field") == "/usage/cost"
            and model.get("requires_per_trial_cost_usd") is True
            and digest(model.get("provider_routing")) == digest(routing(binding)), "binding_mismatch")
    count(binding["max_tokens"], 65536, 1)
    count(binding["timeout_s"], 1200, 1)
    count(binding["max_turns"], 32, 1)
    amount(binding["max_request_cost_usd"])
    require(binding["max_request_cost_usd"] > 0, "invalid_limits")
    refs = binding["usage_references"]
    require(type(refs) is dict, "invalid_reference")
    if binding["j4b_cost_cap_usd"] is None:
        require(not refs, "invalid_limits")
        return
    amount(binding["j4b_cost_cap_usd"])
    require(binding["j4b_cost_cap_usd"] > 0, "invalid_limits")
    cases = {c["case_id"]: c for c in draft["cases_j4b"] if c["expected_trigger"]}
    require(set(refs) == set(cases), "missing_usage_reference")
    for cid, item in refs.items():
        fields(item, "head_sha code diagnostic logs")
        _reference({**cases[cid], **item})
    unique([c["head_sha"] for c in draft["cases_j4a"] + list(refs.values())])


def evaluator_sha256():
    return digest({name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                   for name in EVALUATOR_MODULES})


def freeze(draft, binding, certificate):
    validate_draft(draft, certificate)
    _pin(draft, binding)
    plan = dict(schema=SCHEMA, draft=draft, binding=binding, evaluator_sha256=evaluator_sha256(), frozen_at=timestamp(),
                activated=False, authorizes_execution=False)
    return {**plan, "protocol_sha256": digest(plan)}


def validate(plan, expected=None):
    require(type(plan) is dict and plan.get("schema") == SCHEMA, "invalid_protocol")
    fields(plan, "schema draft binding evaluator_sha256 frozen_at activated authorizes_execution protocol_sha256")
    fingerprint(plan["evaluator_sha256"])
    require(plan["evaluator_sha256"] == evaluator_sha256(), "evaluator_mismatch")
    require(plan["protocol_sha256"] == digest(without(plan, "protocol_sha256"))
            and (expected is None or expected == plan["protocol_sha256"])
            and plan["activated"] is False and plan["authorizes_execution"] is False, "invalid_protocol")
    utc(plan["frozen_at"])
    validate_draft(plan["draft"], calibration.certificate())
    _pin(plan["draft"], plan["binding"])


def skills(plan, paths):
    result = {}
    for name in ("S0", "S1"):
        raw = private.read_bytes(paths[name])
        require(0 < len(raw) <= 65536 and sha256(raw).hexdigest() == plan["draft"]["skills"][name]["sha256"],
                "skill_mismatch")
        result[name] = raw.decode("utf-8")
    return result


def inventory(plan, lot):
    draft, binding = plan["draft"], plan["binding"]
    if lot == "j4a":
        return [{**c, "request": draft["request_template_f1"].format(number=c["number"])}
                for c in draft["cases_j4a"]]
    require(lot == "j4b" and binding["j4b_cost_cap_usd"] is not None, "missing_usage_reference")
    # Le lot de déclenchement ne déclare aucune indépendance de nouveaux incidents réservés.
    return [dict(c, **binding["usage_references"].get(c["case_id"], {}), split="dev", prior_exposure=True,
                 incident_group_id=None, relevant_to_target=c["expected_trigger"], is_witness=not c["expected_trigger"])
            for c in draft["cases_j4b"]]


def factors(draft, arm):
    return draft["arms"]["A" if arm in ("A1", "A2") else arm]


def tools(draft, arm):
    _, description = factors(draft, arm)
    return [dict(type="function", function=dict(name=t["name"], description=t["description"],
                                                parameters=t["inputSchema"]))
            for t in draft["tools"][description]]


def conditions(plan, case, arm, loaded, *, resume=None):
    draft = plan["draft"]
    skill, _ = factors(draft, arm)
    subject = draft["skills"][skill]["sha256"] if loaded else digest([])
    instructions = [case["request"], subject, discovery(plan) if "family" in case else None]
    if resume is not None:
        instructions.append(resume)
    return dict(instructions_sha256=digest(instructions),
                tools_sha256=digest(tools(draft, arm)), skills_sha256=subject)


def discovery(plan):
    return ("Skill disponible · ci-debug. " + plan["binding"]["skill_description"]
            + " Pour le charger, répondre uniquement " + LOAD + " au premier tour. Sinon traiter la demande.")
