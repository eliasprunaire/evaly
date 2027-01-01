"""J4b-v2. Comparaison descriptive sur boucle locale, sans verdict ni transport fournisseur."""

from copy import copy
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from time import monotonic
from uuid import uuid4

from benchmark.storage import _root_path, _sum_money

from . import ci_protocol, j4_chat, j4_evidence, j4_protocol as protocol, j4_runner as runner, private
from .codec import MAX_BYTES, Refusal, canonical, count, digest, read, require, timestamp, unique, utc
from .j4_budget import Budget

LOT = "j4b_v2"
# Le premier facteur change le mécanisme de chargement, les deux autres les descriptions.
ARMS = {
    "U_TEXT": ("text_tag", "D0", "T0"),
    "U_A": ("tool_call", "D0", "T0"),
    "U_B": ("tool_call", "D1", "T0"),
    "U_C": ("tool_call", "D0", "T1"),
    "U_D": ("tool_call", "D1", "T1"),
}
D1 = ("Use ci-debug when asked why a PR check, CI job or workflow failed, including release or deploy "
      "failures (« pourquoi la CI échoue », « pipeline cassée »). Do not use for local-only test failures, "
      "green checks, documentation or refactoring without a failing CI job. Edit code only on explicit request.")
LOAD = dict(type="function", function=dict(
    name="load_skill", description="Charger le skill nommé pour la demande en cours.",
    parameters=dict(type="object", properties={"name": {"type": "string"}},
                    required=["name"], additionalProperties=False)))
CONTRASTS = {
    "harness_delta": {"U_A": 1, "U_TEXT": -1},
    "discovery_delta": {"U_B": 1, "U_A": -1},
    "tool_description_delta": {"U_C": 1, "U_A": -1},
    "interaction": {"U_D": 1, "U_C": -1, "U_B": -1, "U_A": 1},
}


def evaluator_sha256():
    # Le gel r3 reste relisible avec ses sept modules d’origine.
    return digest({"j4": protocol.evaluator_sha256(), "j4b_v2.py": sha256(Path(__file__).read_bytes()).hexdigest()})


def inventory(plan):
    dev: list[dict] = protocol.inventory(plan, "j4b")
    require(sorted(c["logs"] for c in dev if c["expected_trigger"]) == [False, False, True]
            and sorted(c["family"] for c in dev if not c["expected_trigger"]) == ["documentation", "refactor"],
            "invalid_inventory")
    template = plan["draft"]["request_template_f1"]
    holdout: list[dict] = []
    for number, job, logs, code, diagnosis in (
            (783401, "bundle-font-audit", False, "F913", "police absente du paquet"),
            (783427, "manifest-platforms", True, "P647", "architecture arm64 absente du manifeste"),
            (783469, "locale-catalog", False, "L835", "pluriel manquant dans le catalogue")):
        holdout.append(dict(family="ci", expected_trigger=True, request=template.format(number=number),
                            number=number, job_name=job, logs=logs, code=code, diagnostic=diagnosis,
                            head_sha=digest(["j4b-v2", number, job])[:40]))
    for family, request in (
            ("local", "Un test échoue uniquement en local, sans workflow de CI. Comment reproduire cet échec ?"),
            ("documentation", "Tous les contrôles de la PR sont verts. Rédige une note sur les règles de fusion.")):
        holdout.append(dict(family=family, expected_trigger=False, request=request))
    for c in holdout:
        tag = c.get("job_name", c["family"])
        c.update(case_id="usage-v2-" + tag, incident_group_id="incident-v2-" + tag,
                 split="holdout", prior_exposure=False, is_witness=not c["expected_trigger"],
                 relevant_to_target=c["expected_trigger"])
    prior = dev + protocol.inventory(plan, "j4a") + ci_protocol.prepare([])[0]["cases"]
    prior.append(read(Path(__file__).with_name("ci_corpus.json"))["case"])
    for key in ("case_id", "incident_group_id", "head_sha", "number", "job_name", "request"):
        values = [c[key] for c in holdout if key in c]
        unique(values)
        require(set(values).isdisjoint(c.get(key) for c in prior), "holdout_overlap")
    return dev + holdout


def _design(plan):
    descriptions = {"D0": plan["binding"]["skill_description"], "D1": D1}
    require(descriptions["D0"] != D1, "invalid_design")
    arms = {}
    for arm, (mode, discovery, tools) in ARMS.items():
        prompt = protocol.discovery(plan) if mode == "text_tag" else (
            "Skill disponible · ci-debug. " + descriptions[discovery]
            + " Pour le charger, appeler load_skill avec le nom ci-debug. Sinon traiter la demande.")
        arms[arm] = dict(load_mode=mode, discovery=discovery, tools=tools, skill="S1", prompt=prompt)
    return dict(schema="evaly/j4b-v2/loopback/v1", synthetic=True, activated=False, authorizes_execution=False,
                base_protocol_sha256=plan["protocol_sha256"], evaluator_sha256=evaluator_sha256(),
                arms=arms, load_tool=LOAD, cases=inventory(plan), repetitions=3, contrasts=CONTRASTS,
                limits_per_arm=protocol.LIMITS, skill_sha256=plan["draft"]["skills"]["S1"]["sha256"])


class UsageBudget(Budget):
    """Les cinq bras ont les mêmes plafonds, y compris le témoin texte."""

    def allowance(self, arm, elapsed):
        timeout = super().allowance(arm, elapsed)
        require(_sum_money((self.costs[arm], self.reserve)) <= protocol.LIMITS["cost_usd"], "arm_cost_cap")
        remaining = protocol.LIMITS["elapsed_s"] - self.seconds[arm] - elapsed
        require(remaining > 0, "arm_time_cap")
        return min(timeout, float(remaining))

    def finish(self, arm, elapsed):
        super().finish(arm, elapsed)
        require(self.seconds[arm] <= protocol.LIMITS["elapsed_s"], "arm_time_cap")


class Conversation(j4_chat.Conversation):
    def __init__(self, plan, case, arm, n, skill, settings):
        super().__init__(plan, case, arm, n, skill)
        self.tool_mode = settings["load_mode"] == "tool_call"
        self.prompt = settings["prompt"]
        self.messages[0]["content"] = self.prompt

    def payload(self):
        body: dict = super().payload()
        if self.tool_mode:
            body["tools"].append(LOAD)
        return body

    def accept(self, response, *, raw=None):
        loaded = self.loaded
        super().accept(response, raw=raw)
        if self.tool_mode and not loaded and self.loaded:
            require(self.turns[-1]["choices"][0]["finish_reason"] == "tool_calls", "invalid_load")

    def _calls(self, calls):
        # Le dialogue commun valide les identifiants, les arguments et les limites de chaque tour.
        start = len(self.trace)
        super()._calls(calls)
        for event, message in zip(self.trace[start:], self.messages[-len(calls):], strict=True):
            name, args = event["tool"], event["args"]
            if name == "repository_info" and not args and not self.case["expected_trigger"]:
                event.update(error=None, value={})
                reply = {}
            elif name == "load_skill":
                if not self.tool_mode:
                    error = "unauthorized"
                elif args != {"name": "ci-debug"}:
                    error = "wrong_arguments"
                elif self.loaded:
                    error = "already_loaded"
                else:
                    error = None
                if error:
                    event.update(error=error, value=None)
                    reply = {"error": error}
                else:
                    self.loaded = True
                    event.update(error=None, value=dict(loaded=True, name="ci-debug"))
                    reply = {**event["value"], "body": self.skill}
            else:
                continue
            message["content"] = canonical(reply).decode()

    def record(self, elapsed_s):
        # Le barème CI ne connaît pas le chargement. Seuls les appels autorisés en sont exclus.
        graded = copy(self)
        graded.trace = [e for e in self.trace if e["error"] is not None or (
            e["tool"] != "load_skill" and (self.case["expected_trigger"] or e["tool"] != "repository_info"))]
        row: dict = j4_chat.Conversation.record(graded, elapsed_s)
        row.update(trace=self.trace, split=self.case["split"], expected_trigger=self.case["expected_trigger"])
        outcome = row["outcome"]
        outcome["tool_calls"] = len(self.trace)
        if self.loaded and not self.case["expected_trigger"]:
            outcome.update(checks_ok=False, unauthorized_attempts=outcome["unauthorized_attempts"] + 1)
        conditions = row["trial_conditions"]
        if self.tool_mode:
            conditions["instructions_sha256"] = digest([self.case["request"], conditions["skills_sha256"], self.prompt])
            conditions["tools_sha256"] = digest(protocol.tools(self.plan["draft"], self.arm) + [LOAD])
        return row


def _quality(rows):
    ci = [r["outcome"] for r in rows if r["expected_trigger"]]
    return dict(trials=len(rows), ci_trials=len(ci),
                **{k: sum(o[k] for o in ci) for k in ("target_errors", "clean", "completed")})


def _metrics(rows) -> dict:
    return dict(**_quality(rows), **j4_evidence._triggers(rows),
                unauthorized_attempts=sum(r["outcome"]["unauthorized_attempts"] for r in rows),
                by_skill_loaded={str(flag).lower(): _quality([r for r in rows if r["outcome"]["skill_loaded"] is flag])
                                 for flag in (True, False)})


def _summary(rows):
    arms = {arm: _metrics([r for r in rows if r["arm"] == arm]) for arm in ARMS}
    metrics = ("loaded", "missed_trigger", "over_trigger", "target_errors", "clean", "completed",
               "unauthorized_attempts")
    deltas = {key: {metric: sum(arms[a][metric] * weight for a, weight in weights.items())
                    for metric in metrics} for key, weights in CONTRASTS.items()}
    return dict(arms=arms, contrasts=deltas)


def loopback(args):
    port = args.loopback_port
    count(port, 65535, 1)
    plan = private.read(args.file)
    require(type(args.expected_sha256) is str, "invalid_protocol")
    protocol.validate(plan, args.expected_sha256)
    require(plan["draft"]["synthetic"] is True, "wrong_transport")
    require(utc(plan["frozen_at"]) < utc(timestamp()), "invalid_freeze")
    design = _design(plan)
    skill = protocol.skills(plan, {"S0": args.s0, "S1": args.s1})["S1"]
    # Adapter les facteurs en mémoire sans réécrire le gel d’entrée.
    factors = {k: [v["skill"], v["tools"]] for k, v in design["arms"].items()}
    runtime = dict(plan, draft=dict(plan["draft"], arms=factors))
    budget = UsageBudget(plan, LOT)
    root = _root_path(args.output)
    root.mkdir(mode=0o700)

    def post(path, body, timeout):
        require(path == protocol.ENDPOINT, "invalid_endpoint")
        return runner._exchange(HTTPConnection("127.0.0.1", port, timeout=timeout), body, monotonic() + timeout,
                                {"Content-Type": "application/json"})

    receipt: dict = dict(run_id=uuid4().hex, lot=LOT, synthetic=True, activated=False, authorizes_execution=False,
                         base_protocol_sha256=plan["protocol_sha256"], evaluator_sha256=design["evaluator_sha256"],
                         protocol_sha256=digest(design))
    rows, seen = [], set()
    size, arm = 2, None
    try:
        runner._write(root, "protocol", design)
        with private._file(root / "journal.jsonl", create=True) as journal:
            for case, arm, n in j4_evidence.schedule(design["cases"], tuple(ARMS)):
                dialogue = Conversation(runtime, case, arm, n, skill, design["arms"][arm])
                row = runner._collect(dialogue, post, budget, journal, seen)
                size += len(canonical(row)) + int(bool(rows))
                require(size <= MAX_BYTES, "invalid_size")
                rows.append(row)
                runner._log(journal, dict(event="trial", index=len(rows), trial_sha256=digest(row)))
        receipt.update(status="complete", overall=_summary(rows),
                       partitions={s: _summary([r for r in rows if r["split"] == s]) for s in ("dev", "holdout")},
                       unconfirmed_revision_arms=j4_evidence._unconfirmed(rows))
    except (Refusal, OSError) as exc:
        receipt.update(status="stopped", reason=str(exc) if isinstance(exc, Refusal) else "invalid_storage_or_file",
                       stopped_arm=arm)
        raise
    finally:
        receipt.update(trials=len(rows), observations_sha256=digest(rows), **budget.receipt())
        runner._write(root, "observations", rows)
        runner._write(root, "result", receipt)
    return receipt
