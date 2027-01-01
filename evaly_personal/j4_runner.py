"""Exécuteur J4. La commande accepte seulement la boucle locale et des données fictives."""

from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import os
from time import monotonic, monotonic_ns
from uuid import uuid4

from benchmark.storage import _root_path

from . import contracts as v1, j4_evidence as evidence, j4_protocol as protocol, noise, private, source
from .codec import MAX_BYTES, Refusal, canonical, count, decode, digest, one, require, timestamp, utc
from .j4_budget import Budget
from .j4_chat import Conversation
from .pairs import _json_number

MAX_WIRE = 1024 * 1024


def _exchange(connection, body, deadline, headers):
    """Un seul POST. Le délai couvre aussi la lecture d’une réponse fragmentée."""
    from benchmark.provider_access import _deadline_guard, remaining_budget

    with closing(connection) as conn:
        conn.connect()
        sock = conn.sock
        if sock is None:
            raise Refusal("transport_interrupted")
        sock.settimeout(remaining_budget(deadline))
        with _deadline_guard(sock, deadline):
            conn.request("POST", protocol.ENDPOINT, body=body, headers=headers)
            with closing(conn.getresponse()) as reply:
                require(reply.status == 200, "http_status")
                length = reply.length
                require(length is None or 0 <= length <= MAX_WIRE, "invalid_response")
                raw = reply.read(MAX_WIRE + 1)
                remaining_budget(deadline)
                require(len(raw) <= MAX_WIRE, "invalid_response")
                require(length is None or len(raw) == length, "transport_interrupted")
                return raw


def _reject_reflection(raw, key):
    """Refuser avant le journal, y compris les échappements JSON dans les arguments d’outils."""
    require(key.encode() not in raw, "credential_reflected")
    document = decode(raw)

    def inspect(value, nested=False):
        if type(value) is dict:
            for k, v in value.items():
                require(key not in k, "credential_reflected")
                inspect(v, nested)
        elif type(value) is list:
            for item in value:
                inspect(item, nested)
        elif type(value) is str:
            require(key not in value, "credential_reflected")
            if not nested and "\\" in value:
                try:
                    inner = decode(value.encode())
                except Refusal:
                    return
                inspect(inner, True)

    inspect(document)


def openrouter_post(api_key):
    """Transport réservé à run_authorized. L’appelant fournit la clé en mémoire."""
    from benchmark.transports import openrouter

    key = openrouter.validate_key(api_key)

    def post(path, body, timeout):
        require(path == protocol.ENDPOINT == openrouter.PATH and openrouter.HOST == "openrouter.ai",
                "invalid_endpoint")
        require(type(timeout) in (float, int) and 0 < timeout <= 1200, "invalid_timeout")
        require(type(body) is bytes and len(body) <= MAX_WIRE, "invalid_request")
        _reject_reflection(body, key)
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key,
                   "X-OpenRouter-Metadata": "enabled"}
        deadline = monotonic() + timeout
        try:
            raw = _exchange(HTTPSConnection(openrouter.HOST, timeout=timeout), body, deadline, headers)
        except (HTTPException, OSError):
            raise Refusal("transport_interrupted") from None
        _reject_reflection(raw, key)
        return raw

    return post


def loopback(args):
    """Aucune option d’URL, aucun proxy, aucune redirection, aucune lecture de clé."""
    port = args.loopback_port
    count(port, 65535, 1)

    def post(path, body, timeout):
        require(path == protocol.ENDPOINT, "invalid_endpoint")
        return _exchange(HTTPConnection("127.0.0.1", port, timeout=timeout), body, monotonic() + timeout,
                         {"Content-Type": "application/json"})

    return _run(args.file, expected_sha256=args.expected_sha256, lot=args.lot, output=args.output,
                skills={"S0": args.s0, "S1": args.s1}, post=post, synthetic=True)


def run_authorized(path, *, approved_sha256, lot, output, skills, post):
    """L’appelant autorisé fournit le transport OpenRouter et le gel approuvé hors du protocole.

    post(chemin, corps JSON en octets, délai maximal en secondes) rend les octets d’une seule réponse.
    Ce point d’entrée n’est relié ni à la CLI, ni à un fournisseur, ni au registre.
    """
    return _run(path, expected_sha256=approved_sha256, lot=lot, output=output, skills=skills,
                post=post, synthetic=False)


def _write(root, name, data):
    raw = canonical(data)
    require(len(raw) <= MAX_BYTES, "invalid_size")
    private.write(root / (name + ".json"), raw)


def _log(journal, event):
    journal.write(canonical(event) + b"\n")
    journal.flush()
    os.fsync(journal.fileno())


def _elapsed(start):
    return Decimal(monotonic_ns() - start) / 1_000_000_000


def _collect(dialogue, post, budget, journal, seen):
    arm = dialogue.arm
    start = monotonic_ns()
    try:
        while dialogue.answer is None:
            raw = dialogue.wire()
            require(len(raw) <= MAX_WIRE, "request_too_large")
            budget.allowance(arm, _elapsed(start))
            _log(journal, dict(event="reservation", arm=arm, case_id=dialogue.case["case_id"],
                               repetition=dialogue.n, ordinal=budget.requests + 1, request_sha256=sha256(raw).hexdigest(),
                               reserved_usd=str(budget.reserve)))
            # La synchronisation du journal peut avoir consommé le temps restant.
            timeout = budget.before(arm, _elapsed(start))
            try:
                reply = post(protocol.ENDPOINT, raw, timeout)
            except (HTTPException, OSError):
                raise Refusal("transport_interrupted") from None
            require(type(reply) is bytes and len(reply) <= MAX_WIRE, "invalid_response")
            response = decode(reply)
            budget.charge(arm, response)
            _log(journal, dict(event="cost", ordinal=budget.requests, cost_usd=response["usage"]["cost"],
                               response_sha256=digest(response)))
            dialogue.accept(response, raw=reply)
            rid = response["id"]
            require(rid not in seen, "repeated_response")
            seen.add(rid)
            _log(journal, dict(event="turn", ordinal=budget.requests, value=dialogue.turns[-1]))
    finally:
        elapsed = _elapsed(start)
        budget.finish(arm, elapsed)
    return dialogue.record(_json_number(elapsed))


def _run(path, *, expected_sha256, lot, output, skills, post, synthetic):
    plan = private.read(path)
    require(type(expected_sha256) is str, "invalid_protocol")
    protocol.validate(plan, expected_sha256)
    draft = plan["draft"]
    require(draft["synthetic"] is synthetic, "wrong_transport")
    require(utc(plan["frozen_at"]) < utc(timestamp()), "invalid_freeze")
    one(lot, ("j4a", "j4b"))
    cases = protocol.inventory(plan, lot)
    bodies = protocol.skills(plan, skills)
    root = _root_path(output)
    root.mkdir(mode=0o700)
    budget = Budget(plan, lot)
    run_id = uuid4().hex
    records, seen = [], set()
    observations_size = 2  # Crochets du tableau JSON canonique.
    aa, arm = None, None
    receipt: dict = dict(run_id=run_id, protocol_sha256=expected_sha256, lot=lot, synthetic=synthetic,
                         activated=False, authorizes_execution=False)
    acquired_at = timestamp()
    try:
        with private._file(root / "journal.jsonl", create=True) as journal:
            for arms in evidence.PHASES[lot]:
                for case, arm, n in evidence.schedule(cases, arms):
                    skill, _ = protocol.factors(draft, arm)
                    dialogue = Conversation(plan, case, arm, n, bodies[skill])
                    record = _collect(dialogue, post, budget, journal, seen)
                    observations_size += len(canonical(record)) + int(bool(records))
                    require(observations_size <= MAX_BYTES, "invalid_size")
                    records.append(record)
                    _log(journal, dict(event="trial", index=len(records), trial_sha256=digest(record)))
                if arms[0] == "A1":
                    aa = evidence.project(plan, lot, run_id, records, timestamp(), control=True)[0]
                    v1.check(aa)
                    _write(root, "aa", aa)
                    # Même calcul que « aa-check --preregistered », sur la pièce qui vient d’être écrite.
                    gate = noise.measure(private.read(root / "aa.json"), preregistered=plan)
                    _write(root, "aa_gate", gate)
                    require(gate["status"] == "clear" and gate["aa_sha256"] == digest(aa), "aa_inconclusive")
                    acquired_at = timestamp()
                    require(utc(aa["created_at"]) <= utc(acquired_at), "invalid_clock")
        docs = evidence.documents(plan, lot, run_id, records, aa, acquired_at, timestamp())
        v1.check(docs["study"])
        proof = source.execution(docs["study"], docs["execution"])
        source.attach_review(docs["study"], proof, docs["review"])
        # L’étude importable apparaît en dernier, après vérification des pièces complémentaires.
        for name in ("execution", "review", "study"):
            _write(root, name, docs[name])
        receipt.update(status="complete", **evidence.summary(lot, records))
    except Refusal as error:
        receipt.update(status="stopped", reason=str(error), stopped_arm=arm)
        raise
    except OSError:
        receipt.update(status="stopped", reason="invalid_storage_or_file", stopped_arm=arm)
        raise
    finally:
        receipt.update(trials=len(records), **budget.receipt())
        _write(root, "result", receipt)
        _write(root, "observations", records)
    return receipt
