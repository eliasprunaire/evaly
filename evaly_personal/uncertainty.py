"""Bornes binomiales par situation. Les répétitions ne font jamais augmenter n."""

from collections import defaultdict
from math import exp, expm1, fsum, lgamma, log, log1p

from . import pairs
from .contracts import SPLITS

ALPHA = 0.05
UNVERIFIED = frozenset({
    "invalidated", "origin_unverified", "aggregate_only", "possible_overlap_unresolved", "excluded",
    "limited", "binding_missing", "historical_unverified", "unqualified", "independent_quality",
    "confounded", "multiple_changes", "conditions", "subject_unknown", "unsupported_dimension",
    "no_exposure", "exposure_unknown", "incomplete", "critical_unknown", "unpaired_arms",
    "retrospective", "exposed_holdout", "leakage", "lineage", "holdout_missing", "archive_unchecked",
})


def upper(n: int, k: int, alpha=ALPHA):
    """Résoudre P(X ≤ k | n, p) = alpha. Évaluer les termes en log pour les grands n."""
    if k == n:
        return 1.0
    if k == 0:
        return -expm1(log(alpha) / n)
    coefficients = [lgamma(n + 1) - lgamma(j + 1) - lgamma(n - j + 1) for j in range(k + 1)]
    low, high = 0.0, 1.0
    for _ in range(60):
        p = (low + high) / 2
        if p in (low, high):
            break
        a, b = log(p), log1p(-p)
        cdf = fsum(exp(c + j * a + (n - j) * b) for j, c in enumerate(coefficients))
        if cdf > alpha:
            low = p
        else:
            high = p
    return high


def _interval(n, k):
    return [100 * (1 - upper(n, n - k, ALPHA / 2)), 100 * upper(n, k, ALPHA / 2)]


def detection(rows, blocks, reasons):
    # Le contrat v1 contient déjà les situations et les pertes. Recalcul possible à la lecture.
    if UNVERIFIED.intersection(reasons):
        return None
    n = sum(row["case_id"].startswith("holdout-") for row in rows)
    lost = {b["case_id"] for b in blocks if b["split"] == "holdout"}
    return round(100 * upper(n, len(lost)), 12) if n else None


def describe(comparisons, known):
    """Les témoins comptent pour les pertes. Seules les cibles peuvent démontrer un gain."""
    if not known:
        return None
    groups = defaultdict(list)
    for pair in comparisons:
        groups[pair["scenario"]].append(pair)
    result = {}
    for split in SPLITS:
        cases = [group for group in groups.values() if group[0]["split"] == split]
        targets = [group for group in cases if group[0]["target"]]
        losses = sum(any(p["causes"] for p in group) for group in cases)
        valid = bool(targets) and all(len(g) == pairs.REPETITIONS for g in targets)
        gains = sum(not any(p["causes"] for p in g) and sum(p["gain"] for p in g) >= pairs.MIN_GAINS
                    for g in targets)
        result[split] = dict(n=len(cases), losses=losses, targets=len(targets),
                             gains=gains if valid else None,
                             gain_interval_pct=_interval(len(targets), gains) if valid else None)
    # Pour m cibles fixées, toutes gagnantes. Ce n'est pas le seuil « au moins deux ».
    m = result["holdout"]["targets"]
    if m and result["holdout"]["gains"] is not None:
        result["chance"] = {name: dict(numerator=a, denominator=b, exponent=m,
                                       percent=format(100 * (a / b) ** m, ".5g") if m < 300 else None)
                            for name, a, b in (("independent", 7, 64), ("correlated", 1, 4))}
    return result
