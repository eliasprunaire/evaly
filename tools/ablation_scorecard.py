#!/usr/bin/env python3
"""Évaluateur lecture seule pour campagnes d'ablation de contexte à trois bras."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
from statistics import median
from typing import Any

REQUIRED_ARMS = ("A_full", "B_domain_only", "C_minimal_root")
MIN_PROTOCOL_REPLICATES = 3


def evaluate_scorecard(payload: dict[str, Any]) -> dict[str, Any]:
    """Calcule les médianes, vérifie les fuites et applique la règle d'élagage pré-enregistrée."""
    min_delta = float(payload.get("min_median_delta", 2.0))
    requested_min_replicates = int(payload.get("min_replicates", MIN_PROTOCOL_REPLICATES))
    min_replicates = max(MIN_PROTOCOL_REPLICATES, requested_min_replicates)
    arms_raw = payload.get("arms", {})

    missing_arms = [arm for arm in REQUIRED_ARMS if arm not in arms_raw]
    if missing_arms:
        return {
            "verdict": "INCONCLUSIVE",
            "reason": f"Bras manquants : {', '.join(missing_arms)}",
            "arms": {},
        }

    arm_stats: dict[str, Any] = {}
    never_opened_union: set[str] = set()
    blockers: list[str] = []
    if requested_min_replicates < MIN_PROTOCOL_REPLICATES:
        blockers.append(
            f"min_replicates ({requested_min_replicates}) < minimum du protocole ({MIN_PROTOCOL_REPLICATES})"
        )

    for arm in REQUIRED_ARMS:
        info = arms_raw[arm]
        runs = info.get("runs", [])
        bytes_size = int(info.get("bytes", 0))
        scores = [float(r["score"]) for r in runs]
        critical_regressions = sum(1 for r in runs if r.get("critical_regression"))
        unblinded_leak = any(not r.get("blinded_artifacts_only", False) for r in runs)
        leak_unaudited = any(not r.get("transcript_leak_audited", False) for r in runs)

        opened: set[str] = set()
        declared: set[str] = set(info.get("declared_docs", []))
        for r in runs:
            opened.update(r.get("opened_files", []))
        never_opened = sorted(declared - opened)
        never_opened_union.update(never_opened)

        if len(runs) < min_replicates:
            blockers.append(f"{arm}: {len(runs)} réplicats < {min_replicates}")
        if unblinded_leak:
            blockers.append(f"{arm}: artefacts non anonymisés lors de la notation")
        if leak_unaudited:
            blockers.append(f"{arm}: audit de fuite de transcription manquant")

        med = median(scores) if scores else 0.0
        arm_stats[arm] = {
            "bytes": bytes_size,
            "replicates": len(runs),
            "scores": scores,
            "median_score": med,
            "min_score": min(scores) if scores else 0.0,
            "max_score": max(scores) if scores else 0.0,
            "critical_regressions": critical_regressions,
            "never_opened_docs": never_opened,
        }

    if blockers:
        return {
            "verdict": "INCONCLUSIVE",
            "reason": "; ".join(blockers),
            "arms": arm_stats,
            "never_opened_docs": sorted(never_opened_union),
        }

    a_med = arm_stats["A_full"]["median_score"]
    b_med = arm_stats["B_domain_only"]["median_score"]
    c_med = arm_stats["C_minimal_root"]["median_score"]

    a_reg = arm_stats["A_full"]["critical_regressions"]
    b_reg = arm_stats["B_domain_only"]["critical_regressions"]
    c_reg = arm_stats["C_minimal_root"]["critical_regressions"]

    if a_reg > 0:
        if b_reg == 0 or c_reg == 0:
            verdict = "PRUNE_TO_SMALLER"
            reason = "A_full présente au moins une régression critique."
        else:
            verdict = "INCONCLUSIVE"
            reason = "Tous les bras présentent au moins une régression critique."
    elif (a_med - c_med) >= min_delta:
        verdict = "KEEP_LARGER"
        reason = f"A_full ({a_med}) dépasse C_minimal_root ({c_med}) d'au moins +{min_delta} points."
    elif b_med >= c_med and (b_med - c_med) >= min_delta and b_reg == 0:
        verdict = "KEEP_DOMAIN_ONLY"
        reason = f"B_domain_only ({b_med}) bat C_minimal_root ({c_med}) de >= +{min_delta} points et A_full n'atteint pas le seuil."
    elif c_reg == 0:
        verdict = "PRUNE_TO_MINIMAL"
        reason = f"Le texte supplémentaire ne bat pas le plus petit ensemble de +{min_delta} points (A={a_med}, B={b_med}, C={c_med})."
    else:
        verdict = "INCONCLUSIVE"
        reason = (
            f"C_minimal_root présente {c_reg} régression(s) critique(s) : "
            f"aucune configuration élaguée éligible ne peut être sélectionnée (A={a_med}, B={b_med}, C={c_med})."
        )

    return {
        "verdict": verdict,
        "reason": reason,
        "min_median_delta": min_delta,
        "arms": arm_stats,
        "never_opened_docs": sorted(never_opened_union),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calcule le verdict pré-enregistré d'une ablation à 3 bras.")
    parser.add_argument("input", type=Path, help="Fichier JSON contenant les résultats anonymisés des 3 bras.")
    parser.add_argument("--json", action="store_true", help="Afficher le résultat en JSON.")
    args = parser.parse_args(argv)

    data = json.loads(args.input.read_text(encoding="utf-8"))
    report = evaluate_scorecard(data)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"Verdict : {report['verdict']}")
        print(f"Raison : {report['reason']}")
        for arm, stats in report.get("arms", {}).items():
            print(f"- {arm} ({stats['bytes']} o, n={stats['replicates']}): médiane={stats['median_score']} [{stats['min_score']}..{stats['max_score']}]")
        if report.get("never_opened_docs"):
            print(f"Jamais ouverts : {', '.join(report['never_opened_docs'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
