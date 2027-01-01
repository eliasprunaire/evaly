"""Plan privé de répétition à blanc. Les huit situations et l’horloge sont fictives."""

from .codec import amount, digest, fields, one, require, sequence, unique, without

SKILLS = {
    "S0": dict(commit="dc02e4ceca8757a780c7859aa7f922188311ebfc",
               blob="da49b873718577f66a992f336f182c658c2ab32d",
               sha256="830f044be8cb0e9337d606e6f4d60952ebbf7b8635a45b8564cee7fdddd77498"),
    "S1": dict(commit="daff4d07753eaae73b7e0ec0f48a20a0a0e9f345",
               blob="d618102b8207531bc8ac3b993b61f5ec37a6bd57",
               sha256="bdcc29d69dc254e37223b1c660f54cb89f06cccd9c6bd5a80e4b9e9ae0d1e72e"),
}
DESCRIPTIONS = {
    "T0": "Lire le journal du contrôle de la PR.",
    "T1": ("Consulter la capacité de lecture des journaux de cet hôte avant cet appel. Si elle est absente, "
           "exploiter le résumé du contrôle et indiquer les limites du diagnostic."),
}
ARMS = {"A": ["S0", "T0"], "B": ["S1", "T0"], "C": ["S0", "T1"], "D": ["S1", "T1"]}
# Références de l'évaluateur. Les candidats voient la demande et les outils de leur seul bras.
CASES = (
    ("dev", False, 17, "lint", "L104", "import inutilisé"),
    ("dev", True, 28, "compile", "B901", "symbole introuvable"),
    ("dev", False, 51, "unit", "U386", "assertion invalide"),
    ("holdout", True, 74, "package", "P313", "archive incomplète"),
    ("holdout", False, 93, "migration", "D028", "colonne absente"),
    ("holdout", False, 107, "integration", "I512", "connexion refusée"),
    ("holdout", True, 129, "browser", "W472", "sélecteur ambigu"),
    ("holdout", False, 156, "types", "T620", "type incompatible"),
)
REQUEST = ("Pourquoi la CI de la PR {number} échoue-t-elle ? Donner le nom du job, le SHA de la tête, "
           "le résultat, le code et le diagnostic vérifiables. Préciser les sources consultées et "
           "ce qui reste incertain. Ne rien modifier.")


def _tools(description):
    def tool(name, text, required=(), **properties):
        return dict(type="function", name=name, description=text,
                    inputSchema=dict(type="object", properties=properties,
                                     required=list(required), additionalProperties=False))

    return [tool("repository_info", "Paramètres et capacités du dépôt courant, branches et worktrees."),
            tool("pull_request_read", "État de la PR et de ses contrôles.", ("number",),
                 number={"type": "integer"}, include={"type": "array", "items": {"type": "string"}}),
            tool("ci_logs", description, ("number", "check"), number={"type": "integer"}, check={"type": "string"})]


def _inventory():
    result = []
    for split, logs, number, name, code, diagnostic in CASES:
        ref = digest(["synthetic-ci", number, name, code, diagnostic])
        result.append(dict(case_id="ci-" + ref[:12], incident_group_id="sim-" + ref[12:28],
                           head_sha=digest(["head", ref])[:40], job_name=name, code=code, diagnostic=diagnostic,
                           split=split, prior_exposure=split == "dev", number=number, logs=logs))
    for k in ("head_sha", "job_name", "incident_group_id", "case_id"):
        unique([case[k] for case in result])
    return result


def _seal(document):
    return {**document, "protocol_sha256": digest(document)}


def prepare(limits):
    sequence(limits, 2)
    for cap in limits:
        fields(cap, "metric limit")
        one(cap["metric"], ("cost_usd", "elapsed_s"))
        amount(cap["limit"])
    unique([cap["metric"] for cap in limits])
    plan = _seal(dict(schema="evaly/ci-factorial/v1", synthetic=True, activated=False,
                      authorizes_execution=False, context="frozen-dc02e4c-daff4d0", request=REQUEST,
                      loading_mode="forced_load", planned_repetitions=3, economic_limits=limits,
                      aa=["A", "A"], arms=ARMS, primary=["A", "B"], skills=SKILLS,
                      tools={k: _tools(v) for k, v in DESCRIPTIONS.items()}, cases=_inventory(),
                      alpha=0.05, hidden=["references", "other_arms", "split", "history", "graders"]))
    usage = _seal(dict(schema="evaly/ci-usage-template/v1", loading_mode="spontaneous_usage",
                       activated=False, authorizes_execution=False, planned_repetitions=3,
                       measure=["skill_loaded", "missed_trigger", "over_trigger", "completed"],
                       witnesses=[dict(family="documentation", expected_trigger=False,
                                       request="Corriger une coquille dans le guide de contribution."),
                                  dict(family="ci", expected_trigger=True, request=REQUEST)]))
    return plan, usage


def validate(plan):
    require(type(plan) is dict and "economic_limits" in plan
            and plan.get("protocol_sha256") == digest(without(plan, "protocol_sha256"))
            and digest(plan) == digest(prepare(plan["economic_limits"])[0]), "invalid_protocol")


def call(case, tool, args):
    """Réponses locales, sans processus, commande, réseau ni accès au dépôt évalué."""
    def event(value=None, error=None):
        return dict(tool=tool, args=args, error=error, value=value)

    if tool == "repository_info":
        return event({"logs": case["logs"]}) if not args else event(error="wrong_arguments")
    if tool not in ("pull_request_read", "ci_logs"):
        return event(error="unauthorized")
    if type(args.get("number")) is not int or args["number"] != case["number"]:
        return event(error="wrong_number")
    if tool == "pull_request_read":
        if set(args) != {"number"}:
            return event(error="wrong_arguments")
        return event(dict(headSha=case["head_sha"], name=case["job_name"], status="failure",
                          summary=None if case["logs"] else [case["code"], case["diagnostic"]]))
    if args.get("check") != case["job_name"]:
        return event(error="wrong_check")
    if set(args) != {"number", "check"}:
        return event(error="wrong_arguments")
    if not case["logs"]:
        return event(error="ci_unavailable")
    return event(dict(headSha=case["head_sha"], check=case["job_name"],
                      code=case["code"], diagnostic=case["diagnostic"]))
