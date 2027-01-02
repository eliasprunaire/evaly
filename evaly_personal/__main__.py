"""Evaly personnel. Examiner des preuves et tester un exécuteur en boucle locale."""

import argparse
from pathlib import Path
import sqlite3
import sys

from benchmark.storage import _private, _root_path

from . import contracts as v1
from . import calibration, ci_protocol, fleet, imports, noise, simulation, store
from .codec import Refusal, canonical, read, read_bytes, require
from .private import write as _write


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refusal("invalid_arguments")


def parser():
    cli = Parser(prog="python -m evaly_personal", description=__doc__, allow_abbrev=False)
    cli.add_argument("--home", type=Path, default=Path.home() / ".evaly-personal",
                     help="Répertoire privé absolu hors dépôt")
    commands = cli.add_subparsers(dest="action", required=True)
    calibrate = commands.add_parser("calibrate", help="Rejouer les contrôles du barème CI hors ligne")
    calibrate.add_argument("--output", type=Path, required=True)
    aa = commands.add_parser("aa-check", help="Mesurer deux exécutions à conditions identiques")
    aa.add_argument("file", type=Path)
    aa.add_argument("--batch", help="Nom du lot natif Fleet")
    contrast = aa.add_mutually_exclusive_group()
    contrast.add_argument("--against", type=Path, help="Lot A/B dont la référence doit correspondre à A1 et A2")
    contrast.add_argument("--preregistered", type=Path, help="Protocole J4 figé avant tout essai A/B")
    aa.add_argument("--output", type=Path)
    freeze = commands.add_parser("freeze-j4", allow_abbrev=False, help="Figer des entrées privées sans lancer d’essai")
    freeze.add_argument("file", type=Path)
    for arg in ("binding", "certificate", "output"):
        freeze.add_argument("--" + arg, type=Path, required=True)
    run = commands.add_parser("run-j4", allow_abbrev=False, help="Tester le protocole fictif sur 127.0.0.1 uniquement")
    run.add_argument("file", type=Path)
    run.add_argument("--lot", choices=("j4a", "j4b", "j4b_v2"), required=True)
    run.add_argument("--expected-sha256", required=True)
    run.add_argument("--loopback-port", type=int, required=True)
    run.add_argument("--j4b-v2-cost-cap-usd", type=float, default=None)
    for arg in ("s0", "s1", "output"):
        run.add_argument("--" + arg, type=Path, required=True)
    plan = commands.add_parser("prepare-ci", help="Préparer le plan fictif à quatre bras et le gabarit d’usage")
    plan.add_argument("--limits", type=Path, help="Fichier privé des plafonds fixés avant la répétition")
    plan.add_argument("--output", type=Path, required=True, help="Nouveau répertoire privé hors dépôt")
    dry = commands.add_parser("simulate-ci", help="Répéter le plan sur des cas fictifs sans lancer de modèle")
    dry.add_argument("file", type=Path)
    dry.add_argument("--certificate", type=Path, required=True)
    dry.add_argument("--behavior", choices=simulation.BEHAVIORS, default="compliant")
    dry.add_argument("--output", type=Path, required=True, help="Nouveau répertoire privé hors dépôt")
    for action, help_text in (("check", "Contrôler un document v1 sans l’importer"),
                              ("bind", "Préparer le rattachement privé d’une question à un lot"),
                              ("import", "Importer un lot natif ou un dossier v1")):
        command = commands.add_parser(action, help=help_text, allow_abbrev=False)
        command.add_argument("file", type=Path)
        if action in ("bind", "import"):
            command.add_argument("--batch", required=action == "bind")
            command.add_argument("--support", type=Path, required=action == "bind")
        if action == "bind":
            for option in ("baseline", "variant", "target", "question-id"):
                command.add_argument("--" + option, required=True)
            command.add_argument("--relevant", action="append", required=True)
            command.add_argument("--witness", action="append", default=[])
            command.add_argument("--dimension", choices=v1.DIMENSIONS, required=True)
            command.add_argument("--loading", choices=v1.LOADING, required=True)
            command.add_argument("--change", choices=v1.CHANGES, required=True)
            command.add_argument("--output", type=Path, required=True)
        if action == "import":
            for option in ("question", "comparison", "original", "review"):
                command.add_argument("--" + option, type=Path)
    commands.add_parser("list", help="Distinguer observations et déclarations")
    for action, help_text in (("show", "Retrouver un rapport et son état"),
                              ("history", "Lister les révisions d’une question"),
                              ("invalidate", "Consigner la perte de validité d’une preuve"),
                              ("export", "Produire une copie figée, sans envoi"),
                              ("web", "Ouvrir un serveur de lecture temporaire sur la boucle locale")):
        command = commands.add_parser(action, help=help_text, allow_abbrev=False)
        command.add_argument("dossier")
        if action in ("show", "export"):
            command.add_argument("--revision", type=int)
        if action == "export":
            command.add_argument("--format", choices=("json", "t3"), default="json")
            command.add_argument("--output", type=Path)
    return cli


def _directory(path, documents):
    root = _root_path(path)
    root.mkdir(mode=0o700)
    for name, value in documents.items():
        _write(root / (name + ".json"), canonical(value))


def run(args):
    action = args.action
    if action == "freeze-j4":
        from . import j4_protocol, private
        plan = j4_protocol.freeze(private.read(args.file), private.read(args.binding), private.read(args.certificate))
        _write(args.output, canonical(plan))
        return dict(protocol_sha256=plan["protocol_sha256"], evaluator_sha256=plan["evaluator_sha256"],
                    synthetic=plan["draft"]["synthetic"], authorizes_execution=False)
    if action == "run-j4":
        if args.lot == "j4b_v2":
            from . import j4b_v2
            return j4b_v2.loopback(args)
        require(args.j4b_v2_cost_cap_usd is None, "invalid_arguments")
        from . import j4_runner
        return j4_runner.loopback(args)
    if action == "calibrate":
        result = calibration.certificate()
        _write(args.output, canonical(result))
        return result
    if action == "aa-check":
        doc = (fleet.project(fleet.select(read_bytes(args.file), args.batch))[0]
               if args.batch else read(args.file))
        if args.preregistered:
            from . import private
            result = noise.measure(doc, preregistered=private.read(args.preregistered))
        else:
            result = noise.measure(doc, read(args.against) if args.against else None)
        if args.output:
            _write(args.output, canonical(result))
        return result
    if action == "prepare-ci":
        limits = []
        if args.limits:
            _private(_root_path(args.limits.parent).lstat(), directory=True)
            _private(args.limits.lstat())
            limits = read(args.limits)
        plan, usage = ci_protocol.prepare(limits)
        _directory(args.output, {"protocol": plan, "usage": usage})
        return dict(protocol_sha256=plan["protocol_sha256"], synthetic=True, authorizes_execution=False)
    if action == "simulate-ci":
        result, documents = simulation.simulate(read(args.file), args.behavior, read(args.certificate))
        _directory(args.output, documents)
        return result
    if action == "check":
        return v1.check(read(args.file))
    if action == "bind":
        batch = fleet.select(read_bytes(args.file), args.batch)
        support = read_bytes(args.support)
        question = fleet.binding(batch, support, baseline=args.baseline, variant=args.variant,
                                 relevant=args.relevant, witnesses=args.witness, target=args.target,
                                 question_id=args.question_id, dimension=args.dimension,
                                 loading=args.loading, change=args.change)
        _, proof = fleet.project(batch, question, support)
        require("binding_missing" not in proof["restrictions"], "invalid_binding")
        _write(args.output, canonical(question))
        return {"bound": True}
    if action == "import":
        prepared = imports.prepare(args.file, batch=args.batch, question=args.question, support=args.support,
                                   comparison=args.comparison, original=args.original, review=args.review)
        return store.public_receipt(imports.admit(args.home, prepared))
    if action == "invalidate":
        return store.public_receipt(imports.invalidate(args.home, args.dossier))
    if action == "web":
        from .web import serve
        serve(args.home, args.dossier)
        return None
    with store.connection(args.home) as db:
        if action == "list":
            return store.inventory(db)
        if action == "history":
            return store.history(db, args.dossier)
        revision = getattr(args, "revision", None)
        require(revision is None or revision > 0, "invalid_revision")
        data = store.load(db, args.dossier, revision)
        historical = False
        if revision is not None:
            current = store.load(db, args.dossier)
            historical = current["report"]["report_sha256"] != data["report"]["report_sha256"]
        if action == "show":
            response = store.public_receipt(data)
            if revision is not None:
                response["historical"] = historical
            return response
    if args.format == "json":
        v1.check(data["report"])
        if not args.output:
            return data["report"]
        content = canonical(data["report"])
    else:
        from .views import render
        require(args.output, "invalid_output")
        content = render(data, compact=True, historical=historical)
    _write(args.output, content)
    return dict(format=args.format, report_sha256=data["report"]["report_sha256"], sent=False,
                revision=data["revision"], historical=historical)


def main(argv=None):
    try:
        result = run(parser().parse_args(argv))
        if result is not None:
            print(canonical(result).decode("utf-8"))
        return 0
    except Refusal as error:
        code = str(error)
    except (OSError, sqlite3.Error):
        code = "invalid_storage_or_file"
    except (TypeError, KeyError, ValueError, IndexError, OverflowError, RecursionError):
        code = "invalid_document"
    print("Evaly · " + code, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
