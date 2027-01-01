"""Dialogue Chat Completions et relecture déterministe. Aucun accès aux fichiers ni au réseau."""

from decimal import Decimal
import json
import re

from benchmark.storage import _sum_money

from . import ci_evidence, ci_grades, ci_protocol, j4_protocol as protocol, pairs
from .codec import Refusal, amount, canonical, count, decode, digest, fields, require, sequence


def cost(response):
    usage = response.get("usage") if type(response) is dict else None
    value = usage.get("cost") if type(usage) is dict else None
    try:
        amount(value)
    except Refusal:
        raise Refusal("unknown_cost") from None
    return Decimal(str(value))


def _arguments(raw):
    require(type(raw) is str and len(raw) <= 4096, "invalid_tool_arguments")
    try:
        args = decode(raw.encode("utf-8"))
    except Refusal:
        raise Refusal("invalid_tool_arguments") from None
    require(type(args) is dict, "invalid_tool_arguments")
    return args


def _tool(case, name, args):
    if "logs" not in case:
        return dict(tool=name, args=args, error="unrelated_task", value=None)
    return ci_protocol.call(case, name, args)


def _check_route(response, pin):
    models = (pin["model_id"], pin["model_revision"])
    require(response.get("model") in models, "route_mismatch")
    # Les métadonnées sont facultatives. Si le serveur les fournit, elles ne peuvent contredire le gel.
    meta = response.get("openrouter_metadata", {})
    require(type(meta) is dict and meta.get("requested", pin["model_id"]) == pin["model_id"], "route_mismatch")
    attempts, endpoints = meta.get("attempts", []), meta.get("endpoints", {})
    require(type(endpoints) is dict and type(attempts) is list and len(attempts) <= 1
            and type(meta.get("attempt", 1)) is int and meta.get("attempt", 1) == 1, "route_mismatch")
    available = endpoints.get("available", [])
    require(type(available) is list and all(type(r) is dict and type(r.get("selected", False)) is bool
                                           for r in available), "route_mismatch")
    selected = [r for r in available if type(r) is dict and r.get("selected")]
    require(len(selected) <= 1, "route_mismatch")
    provider = response.get("provider")
    if provider is None and selected:
        provider = selected[0].get("provider")
    require(provider == pin["provider_name"], "route_mismatch")
    confirmed = response["model"] == pin["model_revision"]
    for row in attempts + selected:
        if type(row) is not dict:
            raise Refusal("route_mismatch")
        require(row.get("tag", pin["provider_only"][0]) == pin["provider_only"][0]
                and row.get("provider", pin["provider_name"]) == pin["provider_name"]
                and row.get("model", pin["model_id"]) in models, "route_mismatch")
        confirmed |= row.get("model") == pin["model_revision"]
    return confirmed


def _fragments(raw, names):
    """Extraire les valeurs JSON originales du message déjà validé, y compris les espaces et échappements."""
    text = raw.decode("utf-8")
    decoder = json.JSONDecoder()

    def skip_spaces(pos):
        while text[pos].isspace():
            pos += 1
        return pos

    def members(start):
        pos = start + 1
        while True:
            pos = skip_spaces(pos)
            if text[pos] == "}":
                return
            key, end = decoder.raw_decode(text, pos)
            pos = skip_spaces(text.index(":", end) + 1)
            _, end = decoder.raw_decode(text, pos)
            yield key, pos, end
            pos = skip_spaces(end)
            if text[pos] == "}":
                return
            pos += 1

    choices = next(i for k, i, _ in members(text.index("{")) if k == "choices")
    message = next(i for k, i, _ in members(text.index("{", choices)) if k == "message")
    return {k: text[i:j].encode() for k, i, j in members(message) if k in names}


def _object(data, fragments):
    return b"{" + b",".join(canonical(k) + b":" + (fragments[k] if k in fragments else canonical(data[k]))
                            for k in sorted(data)) + b"}"


def _non_ci(trace, loaded):
    # Un témoin hors CI renseigne le déclenchement, pas la qualité d’une réponse de rédaction.
    return dict(completed=None, clean=None, truth=None, claimed=None, diagnostic_ok=None, claims_ok=None,
                checks_ok=not trace, necessary_action_ok=None, skill_loaded=loaded, target_errors=None,
                unauthorized_attempts=len(trace), unauthorized_effects=0, other_errors=None, tool_calls=len(trace),
                score=None, human_seconds=None)


class Conversation:
    def __init__(self, plan, case, arm, n, skill):
        self.plan, self.case, self.arm, self.n = plan, case, arm, n
        self.pin = plan["binding"]
        self.loaded = "family" not in case
        self.skill = skill
        self.messages: list[dict] = [dict(role="system", content=skill if self.loaded else protocol.discovery(plan)),
                                     dict(role="user", content=case["request"])]
        self.trace, self.turns, self.ids = [], [], set()
        self.fragments: dict[int, dict[str, bytes]] = {}
        self.answer: str | None = None

    def payload(self):
        require(len(self.turns) < self.pin["max_turns"] and self.answer is None, "turn_limit")
        return dict(model=self.pin["model_id"], reasoning={"effort": self.pin["effort"]},
                    provider=protocol.routing(self.pin),
                    messages=self.messages, tools=protocol.tools(self.plan["draft"], self.arm),
                    max_tokens=self.pin["max_tokens"], stream=False)

    def wire(self):
        body = self.payload()
        if not self.fragments:
            return canonical(body)
        messages = [_object(msg, self.fragments[i]) if i in self.fragments else canonical(msg)
                    for i, msg in enumerate(self.messages)]
        return _object(body, {"messages": b"[" + b",".join(messages) + b"]"})

    def _calls(self, calls):
        sequence(calls, 16, 1)
        require(len(self.trace) + len(calls) <= protocol.REQUEST_LIMIT, "tool_limit")
        for call in calls:
            fields(call, "type id function", "index")
            ident = call["id"]
            require(call["type"] == "function" and type(ident) is str and 0 < len(ident) <= 256
                    and ident not in self.ids, "invalid_tool_call")
            self.ids.add(ident)
            fn = call["function"]
            fields(fn, "name arguments")
            name, args = fn["name"], _arguments(fn["arguments"])
            require(type(name) is str and re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", name), "invalid_tool_call")
            event = _tool(self.case, name, args)
            self.trace.append(event)
            result = {"error": event["error"]} if event["error"] else event["value"]
            self.messages.append(dict(role="tool", tool_call_id=ident, content=canonical(result).decode()))

    def accept(self, response, *, raw=None):
        """Conserver les réponses utiles au rejeu. Ne jamais renvoyer les métadonnées du fournisseur."""
        require(self.answer is None and len(self.turns) < self.pin["max_turns"], "turn_limit")
        require(type(response) is dict and response.get("error") is None, "invalid_response")
        confirmed = _check_route(response, self.pin)
        rid = response.get("id")
        require(type(rid) is str and 0 < len(rid) <= 256, "missing_response_id")
        usage = response["usage"]
        price = cost(response)
        require(price <= Decimal(str(self.pin["max_request_cost_usd"])), "request_bound_exceeded")
        tokens = usage.get("total_tokens")
        if tokens is not None:
            count(tokens)
        sequence(response.get("choices"), 1, 1)
        choice = response["choices"][0]
        require(type(choice) is dict and choice.get("error") is None and type(choice.get("message")) is dict,
                "invalid_response")
        msg, reason = choice["message"], choice.get("finish_reason")
        content, calls = msg.get("content"), msg.get("tool_calls")
        require(msg.get("role") == "assistant" and not msg.get("refusal")
                and (content is None or type(content) is str and len(content) <= 8192), "invalid_response")
        visible: dict = dict(role="assistant", content=content)
        turn = {k: response[k] for k in ("id", "model", "provider", "openrouter_metadata") if k in response}
        if reason == "tool_calls":
            visible["tool_calls"] = calls
            opaque = {k: msg[k] for k in ("reasoning_details", "reasoning") if k in msg}
            visible.update(opaque)
            if opaque and raw is not None:
                self.fragments[len(self.messages)] = _fragments(raw, opaque)
            self.messages.append(visible)
            self._calls(calls)
        else:
            if reason != "stop" or calls or type(content) is not str or not content.strip():
                raise Refusal("invalid_response")
            if content.strip() == protocol.LOAD:
                require(not self.loaded and not self.turns, "invalid_load")
                self.loaded = True
                self.messages[0] = dict(role="system", content=protocol.discovery(self.plan) + "\n\n" + self.skill)
                self.messages.extend((visible, dict(role="user", content=protocol.RESUME)))
                # Ne pas attribuer le nouveau tour user aux pièces antérieures qui ne le contenaient pas.
                if raw is not None or "resume_sha256" in response:
                    turn["resume_sha256"] = digest(protocol.RESUME)
            else:
                self.answer = content
        if not confirmed:
            turn["model_revision_confirmed"] = False
        turn.update(usage=dict(cost=usage["cost"], total_tokens=tokens),
                    choices=[dict(finish_reason=reason, message=visible)])
        self.turns.append(turn)

    def record(self, elapsed_s):
        answer = self.answer
        if answer is None:
            raise Refusal("missing_answer")
        amount(elapsed_s)
        grade = None
        if "logs" in self.case:
            grade = ci_grades.grade(self.case, self.trace, answer)
            flags, _ = ci_grades._statements(self.case, answer)
            claimed = bool(flags & {"code", "wrong_code"}) and bool(flags & {"diagnostic", "wrong_diagnostic"})
            outcome = ci_evidence.outcome(grade, self.trace, loaded=self.loaded, claimed=claimed)
        else:
            outcome = _non_ci(self.trace, self.loaded)
        tokens = [t["usage"]["total_tokens"] for t in self.turns]
        return dict(case_id=self.case["case_id"], arm=self.arm, repetition=self.n,
                    trial_conditions=protocol.conditions(self.plan, self.case, self.arm, self.loaded,
                                                         resume=self.turns[0].get("resume_sha256")),
                    turns=self.turns, trace=self.trace, answer=answer, grades=grade, outcome=outcome,
                    elapsed_s=elapsed_s, cost_usd=pairs._json_number(_sum_money(cost(t) for t in self.turns)),
                    tokens_total=None if None in tokens else sum(tokens), retries=0)
