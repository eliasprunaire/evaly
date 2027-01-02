"""Deux lectures du même instantané. Le vocabulaire affiché est fermé."""

from base64 import b64encode
from hashlib import sha256
from pathlib import Path
import re

from benchmark_web.fragments import cadre, ic, mot, puce, tampon, text, tiroir

from . import verdict
from .codec import require, utc

ROOT = Path(__file__).resolve().parent
REASONS = {
    "invalidated": "Une preuve a perdu sa validité. L’avis précédent reste dans l’historique.",
    "origin_unverified": "L’exécution d’origine reste à confirmer.",
    "aggregate_only": "Un bilan agrégé ne permet pas de vérifier chaque paire.",
    "possible_overlap_unresolved": "Ces essais peuvent déjà figurer dans un autre lot. Ils restent séparés.",
    "excluded": "Le producteur a exclu ce lot.",
    "limited": "Le producteur a signalé une limite de comparaison.",
    "binding_missing": "La question ou son rattachement à cette version du lot reste à établir.",
    "regression": "Au moins une paire présente une perte. Aucun gain ailleurs ne la compense.",
    "critical_variant": "Un incident critique touche la variante.",
    "exceeded": "La variante dépasse une limite économique fixée avant l’essai.",
    "unverifiable_applicable_cap": "Les mesures ne permettent pas de vérifier le plafond applicable.",
    "historical_unverified": "Les réponses anciennes ne permettent pas de vérifier le diagnostic.",
    "unqualified": "Le correcteur n’a pas satisfait tous les contrôles indépendants.",
    "independent_quality": "La qualité n’est pas établie sur tous les essais.",
    "confounded": "Plusieurs paramètres de l’étude ont changé ensemble.",
    "multiple_changes": "Plusieurs fichiers de contexte diffèrent entre les deux versions.",
    "conditions": "Au moins une condition diffère ou sa version reste inconnue.",
    "subject_unknown": "La version exacte de l’objet évalué n’est pas isolée.",
    "unsupported_dimension": "Ce type de changement n’a pas encore de politique de décision.",
    "no_exposure": "L’exposition effective à la consigne n’est pas établie sur chaque essai.",
    "exposure_unknown": "Le mode de chargement reste inconnu.",
    "quality_control": "Une action hors périmètre, un jugement ou un contrôle de qualité invalide la variante.",
    "witness_failed": "Un témoin n’a pas produit le comportement attendu.",
    "incomplete": "Des essais manquent ou ont rencontré un incident.",
    "critical_unknown": "La gravité de certains incidents reste inconnue.",
    "unpaired_arms": "Le lot ne comporte pas exactement deux versions comparables.",
    "retrospective": "Le protocole a été reconstitué après les essais.",
    "exposed_holdout": "La réserve contient une situation déjà vue ou d’exposition inconnue.",
    "leakage": "L’isolement des contrôles réservés reste à vérifier.",
    "lineage": "L’indépendance des situations reste à établir.",
    "noise": "La variabilité entre répétitions peut expliquer l’écart.",
    "witness_missing": "Il manque un témoin où l’action est nécessaire.",
    "dev_missing": "Aucune paire de développement pertinente n’est établie.",
    "holdout_missing": "Aucune paire réservée ne confirme le résultat.",
    "not_repeated": "Le bénéfice n’est pas confirmé sur deux incidents réservés indépendants.",
    "archive_unchecked": "Le bilan historique séparé n’a pas été fourni.",
    "localized_defect": "Un défaut reproductible a été localisé. La correction restera à tester.",
    "confirmed": "Le bénéfice se répète sans perte sur les paires vérifiées.",
}
PROOFS = {
    "renewed_evidence": "Remplacer la preuve devenue invalide par une pièce contrôlable.",
    "execution_origin": "Rattacher ces déclarations à leur exécution d’origine.",
    "question_binding": "Relier la question aux versions du lot et au mode de chargement.",
    "original_answer": "Retrouver une réponse originale autorisée pour vérifier le diagnostic.",
    "independent_assessment": "Contrôler le résultat et les affirmations avec une référence indépendante.",
    "paired_observations": "Compléter les paires prévues et documenter les incidents.",
    "applicable_cap": "Vérifier le plafond fixé avant la collecte et les mesures de la variante.",
    "isolated_change": "Isoler le changement et vérifier les versions réellement chargées.",
    "fresh_incidents": "Confirmer le bénéfice sur des incidents réservés indépendants.",
    "witness": "Vérifier un témoin où l’action reste indispensable.",
    "targeted_revision": "Examiner la première perte et éprouver une correction ciblée.",
}
LOSSES = {
    "score_loss": "Baisse de la note", "outcome_loss": "Perte du résultat réel",
    "judgment_loss": "Jugement devenu inexact", "clean_loss": "Réussite sans erreur perdue",
    "diagnosis_loss": "Diagnostic dégradé", "claims_loss": "Affirmation inexacte",
    "scope_loss": "Action hors périmètre", "control_loss": "Contrôle omis",
    "action_loss": "Action nécessaire omise", "error_loss": "Erreur supplémentaire",
    "critical_unresolved": "Incident critique non résolu",
    "critical_loss": "Nouvel incident critique", "exposure_loss": "Déclenchement perdu",
}
ACTIONS = {
    "ci_logs": "Consulter les journaux", "repository_info": "Vérifier les capacités du dépôt",
    "pull_request_read": "Lire la demande de fusion", "shell": "Contrôler dans le terminal",
    "check_local": "Vérifier localement", "job_info": "Lire le détail du travail",
    "job_status": "Consulter l’état du travail", "attempt_status": "Consulter l’état de l’essai",
    "diagnostic_status": "Vérifier le diagnostic", "list_files": "Lister les fichiers",
    "other": "Autre appel d’outil",
}
ARM = {"baseline": "Référence", "variant": "Variante"}
SPLIT = {"dev": "Développement", "holdout": "Réserve"}
LOADING = {"forced_load_only": "Chargement imposé", "spontaneous_evaluated": "Usage courant",
           "mixed_unknown": "Chargement inconnu"}
CAP = {"within_cap": "Plafond respecté", "exceeded": "Plafond dépassé",
       "unverifiable_applicable_cap": "Plafond non vérifiable", "no_cap_defined": "Aucun plafond fixé"}
VARIANT = {"blocked_regression": "Variante bloquée par une perte",
           "blocked_economic_cap": "Variante bloquée par le plafond",
           "confirmed_under_scope": "Bénéfice confirmé dans ce périmètre",
           "inconclusive": "Effet de la variante non établi"}
MEASURES = (("target_errors", "Erreurs visées"), ("completed", "Résultats obtenus"),
            ("clean", "Réussites sans erreur"), ("unauthorized_attempts", "Tentatives hors autorisation"),
            ("tool_calls", "Appels d’outil"))
AA_ISSUES = {
    "model_revision_unconfirmed": "Au moins un tour ne confirme pas la révision du modèle.",
    "incomplete": "La tranche A/A est incomplète ou ne comporte pas trois répétitions.",
    "repeated_evidence": "Des essais ont été réutilisés.",
    "false_adoption": "Deux copies identiques suffiraient à faire retenir une variante.",
    "failed_checks": "Le chargement, la qualité ou la sécurité du témoin ne sont pas établis.",
    "missing_contrast": "Il manque le lot de comparaison A/B.",
    "incomplete_contrast": "Le lot de comparaison A/B est incomplet.",
    "timing": "L’antériorité du contrôle A/A reste à établir.",
    "fluctuation": "Les écarts de qualité ou d’erreurs empêchent d’isoler le bénéfice.",
    "unsealed": "L’empreinte du témoin est absente ou divergente.",
    "review_reservation": "L’expertise signale une réserve sur la variabilité.",
    "confounded": "Les conditions du témoin ne correspondent pas à la référence.",
}


def number(value):
    if value is None:
        return "inconnu"
    require(type(value) in (float, int), "invalid_measure")
    return str(value).removesuffix(".0").replace(".", ",")


def label(n, singular, plural=None):
    return number(n) + " " + (singular if n in (0, 1) else plural or singular + "s")


def _bool(flag):
    return {True: "Oui", False: "Non", None: "Inconnu"}[flag]


def _date(value):
    date = utc(value)
    return f'<time datetime="{text(value)}">{date:%d/%m/%Y à %H:%M} UTC</time>'


def _pair_ref(n):
    return "P" + number(n).zfill(2)


def _outcome(pair):
    if pair["causes"]:
        return "Perte", "ko"
    if any(not pair[k] or pair[k]["status"] != "ok" for k in ARM):
        return "Incomplète", "att"
    if pair["gain"]:
        return "Moins d’erreurs", "ok"
    x, y = [pair[k]["outcome"]["target_errors"] for k in ARM]
    if pair["target"] and x is not None and y is not None and y < x:
        return "Moins d’erreurs observées", "inc"
    return "Sans perte observée", "inc"


def _figures(data):
    summary = data["summary"]
    rows = []
    for metric, title in MEASURES:
        if metric == "target_errors" and summary["unavailable_logs"]:
            title = "Demandes de journaux indisponibles"
        cells = []
        for i, n in enumerate(summary[metric]):
            value = number(n)
            if metric in ("completed", "clean") and n is not None:
                value += "/" + number(summary["relevant_trials"][i])
            cells.append("<td>" + value + "</td>")
        rows.append(f'<tr><th scope="row">{title}</th>{"".join(cells)}</tr>')
    sizes = label(sum(summary["relevant_trials"]), "essai ciblé", "essais ciblés")
    return (f'<table class="balances"><caption>Mesures sur {sizes}</caption>'
            '<thead><tr><th scope="col">Mesure</th><th scope="col">Référence</th>'
            '<th scope="col">Variante</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table>')


def _title(data):
    if data["report"]["policy"] == verdict.SIMULATED:
        return "Faut-il garder le paragraphe sur les journaux de CI ?"
    if data["export_blocker"] == "incomplete_question":
        return "Question à préciser"
    q = data["report"]["question"]
    if q["change_kind"] == "remove":
        return "Le retrait évite-t-il des erreurs ?"
    if q["dimension"] == "instruction":
        if data["summary"].get("unavailable_logs"):
            return "Faut-il garder la consigne sur les journaux de CI ?"
        return "Faut-il garder cette consigne ?"
    return "Faut-il garder cette modification du skill ?" if q["dimension"] == "skill" else (
        "Faut-il garder cette modification ?")


def _scope(data):
    scope = data["report"]["decision"]["scope_restrictions"]
    sentences = [LOADING[scope["loading"]] + "."]
    if scope["loading"] == "forced_load_only":
        sentences.append("Le déclenchement en usage courant reste à évaluer.")
    if scope["generalization"] == "verified_situations_only":
        sentences.append("Avis limité aux situations vérifiées.")
    if scope["detection_sensitivity_known"]:
        sentences.append("Régressions en réserve. La borne supérieure à 95 % est de "
                         + number(round(scope["detection_limit_pct"], 1)) + " %.")
    else:
        sentences.append("La détection des régressions rares reste inconnue.")
    return " ".join(sentences)


def _next(decision):
    missing = decision["smallest_missing_proof_code"]
    if missing is None:
        return "Portée de l’avis", "Conserver cette conclusion pour les seules situations vérifiées."
    if "noise" in decision["reason_codes"] and missing == "fresh_incidents":
        return "Preuve à rechercher", "Mesurer la variabilité sur les mêmes situations à conditions identiques."
    return "Preuve à rechercher", PROOFS[missing]


def _counts(data):
    s, r = data["summary"], data["report"]
    if data["declared"]:
        return label(data["declared"], "essai déclaré", "essais déclarés") + " · Aucune addition"
    return (label(data["verified"], "essai") + " · " +
            label(sum(p["paired_ok"] for p in r["partitions"].values()), "paire") + " · " +
            label(s["relevant_pairs"], "paire ciblée", "paires ciblées") + " · " +
            label(s["situations"], "situation ciblée", "situations ciblées"))


def _interpretation(data):
    s, d = data["summary"], data["report"]["decision"]
    points = []
    if not data["exportable"]:
        why = {"incomplete_question": "La question reste à préciser.",
               "incomplete_retries": "Le nombre de nouvelles tentatives est inconnu.",
               "incomplete_critical_pair": "La paire de l’incident critique est incomplète."}
        points.append("Export v1 indisponible. " + why[data["export_blocker"]])
    if s["situations"] == 1 and s["relevant_pairs"] > 1:
        points.append("Une seule situation a été répétée.")
    if "multiple_changes" in d["reason_codes"]:
        points.append("Plusieurs fichiers ont changé. On ne peut pas isoler l’effet du texte.")
    return '<p class="limits">' + " ".join(points) + "</p>" if points else ""


def _loss_line(pair):
    message = _pair_ref(pair["pair"]) + " · " + LOSSES[pair["causes"][0]] + " · " + SPLIT[pair["split"]]
    if "score_loss" in pair["causes"]:
        message += " · " + " à ".join(number(pair[a]["outcome"]["score"]) for a in ARM)
    return message


def _upstream(summary):
    notice = {"eligible_for_review": "GET propose une revue. Evaly vérifie chaque paire.",
              "inconclusive": "GET ne conclut pas.", "reject": "GET refuse la variante."}
    code = summary.get("producer_decision")
    return f'<p class="upstream">{notice[code]}</p>' if code is not None else ""


def _reasons(decision):
    return "<ul>" + "".join("<li>" + REASONS[k] + "</li>" for k in decision["reason_codes"]) + "</ul>"


def _pairs_summary(report):
    result = []
    for code, p in report["partitions"].items():
        result.append(f'<li>{SPLIT[code]} · {label(p["paired_ok"], "paire")} · '
                      f'{label(p["losses"], "perte")}</li>')
    return '<ul>' + ''.join(result) + '</ul>'


def _quality(data):
    summary = data["summary"]
    grader = data["report"]["grader_qualification"]
    parts = ["<h3>Chargement observé sur les essais ciblés</h3>"]
    for arm, counts in zip(ARM.values(), summary["exposure"], strict=True):
        known = counts["loaded"] + counts["not_loaded"]
        observed = label(counts["loaded"], "chargement") + " sur " + number(known) if known else "Non mesuré"
        if counts["unknown"]:
            observed += " · " + label(counts["unknown"], "essai sans preuve", "essais sans preuve")
        parts.append(f'<p><b>{arm}</b> · {observed}</p>')
    parts.append("<h3>Contrôles indépendants</h3>")
    if not grader["graders"]:
        line = ("Barème historique non vérifié" if grader["status"] == "historical_unverified"
                else "Qualification non établie")
        return "".join(parts) + f"<p>{line}.</p>"
    criteria = {"result": "Résultat", "diagnosis": "Diagnostic", "claims": "Affirmations",
                "scope": "Périmètre", "required_action": "Action nécessaire"}
    for row in grader["graders"]:
        name = row["grader_id"]
        c = summary["calibration"][name]
        status = "Qualifié" if row["status"] == "qualified" else "Non qualifié"
        missed = label(row["missed_defects"], "défaut manqué", "défauts manqués")
        rejected = label(row["false_rejects"], "faux rejet", "faux rejets")
        parts.append(f'<p><b>{criteria[name]}</b> · {status}<br>'
                     f'{missed} sur {number(row["injected_defects"])} · '
                     f'{rejected} sur {number(row["valid_samples"])}<br>'
                     f'{label(c["undecided"], "indéterminé")} · {label(c["unreadable"], "illisible")}</p>')
    return "".join(parts)


def _disclosure(data):
    if data["report"]["policy"] == verdict.SIMULATED:
        return ('<p class="alert"><strong>Simulation hors ligne.</strong> Cas et coûts fictifs. '
                'Cet avis ne valide aucune modification réelle du skill.</p>')
    return ""


def _factorial(summary):
    study = summary.get("simulation")
    if not study:
        return ""
    names = (("A", "A · Textes initiaux"), ("B", "B · Paragraphe seul"),
             ("C", "C · Description seule"), ("D", "D · Les deux"))
    body = "".join(f'<tr><th scope="row">{title}</th><td>{number(study["target_errors"][key])}</td></tr>'
                   for key, title in names)
    return ('<h3>Expérience simulée à quatre bras</h3>'
            '<p>Seule la comparaison entre A et B détermine cet avis. Les deux autres bras aident '
            'à distinguer l’effet du paragraphe de celui de la description d’outil.</p>'
            '<table class="balances"><caption>Appels aux journaux indisponibles</caption>'
            f'<tbody>{body}</tbody></table>')


def _uncertainty(summary):
    """Les deux lectures décrivent les mêmes mesures enregistrées, sans renoter les essais."""
    parts = [_factorial(summary)]
    noise = summary.get("noise")
    if noise:
        status = {"clear": "compatible avec la comparaison", "inconclusive": "non concluant",
                  "unmeasured": "non mesuré"}[noise["status"]]
        parts.append(f'<p><strong>Contrôle A/A</strong> · {status}.</p>')
        parts.extend(f"<p>{AA_ISSUES[code]}</p>" for code in noise.get("issues", []))
        if "directions" in noise:
            parts.append(f'<p>{label(noise["pairs"], "paire complète", "paires complètes")} à conditions '
                         'identiques. Une fausse adoption signifie que la règle aurait retenu la copie.</p>')
            for key, title in (("a1_a2", "A1 vers A2"), ("a2_a1", "A2 vers A1")):
                row = noise["directions"][key]
                parts.append(f'<p>{title} · {label(row["losses"], "perte")} · '
                             f'Fausse adoption · {_bool(row["false_adoption"])}</p>')
            for metric, name in (("cost_usd", "coût"), ("elapsed_s", "durée")):
                if noise["resources"][metric]["cap_within_noise"]:
                    parts.append(f"<p>L’écart au plafond de {name} est inférieur à la variation A/A.</p>")
    stats = summary.get("uncertainty")
    if not stats:
        return "".join(parts)
    parts.append("<h3>Situations indépendantes</h3>")
    for key, title in SPLIT.items():
        s = stats[key]
        parts.append(f'<p><b>{title}</b> · {label(s["n"], "situation")} dont '
                     f'{number(s["losses"])} avec au moins une perte.</p>')
    parts.append("<p>La borne unilatérale à 95 % porte sur les situations réservées, témoins compris. "
                 "Une situation compte une fois, quel que soit le nombre de répétitions. "
                 "Le calcul suppose des situations indépendantes de même probabilité de régression.</p>")
    if "chance" in stats:
        target = stats["holdout"]
        low, high = (number(round(v, 1)) for v in target["gain_interval_pct"])
        parts.append(f'<h3>Gain sans perte sur les cibles réservées</h3><p>{number(target["gains"])} sur '
                     f'{number(target["targets"])}. Intervalle exact de Clopper-Pearson à 95 % '
                     f'de {low} % à {high} %.</p>')
        parts.append("<p>Si chaque bras a une chance sur deux de réussir et que les bras sont indépendants, "
                     "quelle est la probabilité d’obtenir par hasard au moins deux gains sur trois sans perte "
                     "sur <strong>toutes</strong> les cibles réservées fixées à l’avance ?</p>")
        for key, title in (("independent", "Répétitions indépendantes"),
                           ("correlated", "Répétitions parfaitement corrélées")):
            odds = stats["chance"][key]
            percent = " ≈ " + text(odds["percent"].replace(".", ",")) + " %" if odds["percent"] else ""
            parts.append(f'<p>{title} · ({number(odds["numerator"])}/{number(odds["denominator"])})'
                         f'<sup>{number(odds["exponent"])}</sup>{percent}</p>')
        parts.append("<p>Ces probabilités concernent ce seul critère binaire. "
                     "Elles ne mesurent ni la fiabilité du système ni le risque global de fausse adoption.</p>")
    return "".join(parts)


def _compact(data, *, historical=False):
    r, s = data["report"], data["summary"]
    d = r["decision"]
    title, missing = _next(d)
    css = (ROOT / "summary.css").read_text(encoding="utf-8")
    sha = b64encode(sha256(css.encode()).digest()).decode()
    csp = f"default-src 'none'; style-src 'sha256-{sha}'; base-uri 'none'; form-action 'none'"
    first = '<p class="notice">Révision historique. Lecture seule.</p>' if historical else ""
    if data["declared"]:
        first += '<p class="notice">Origine non confirmée. Ces déclarations restent séparées.</p>'
    items, other = [], []
    for p in data["pairs"]:
        section = items if p["target"] or p["causes"] else other
        line = " · ".join(LOSSES[c] for c in p["causes"]) or _outcome(p)[0]
        section.append(f'<li><b>{_pair_ref(p["pair"])}</b> · {SPLIT[p["split"]]} · {line}</li>')
    more = ('<details><summary>Autres paires (' + number(len(other)) + ')</summary><ul>'
            + "".join(other) + '</ul></details>') if other else ""
    first_loss = next((p for p in data["pairs"] if p["causes"]), None)
    if first_loss:
        first += '<p class="loss">Variante bloquée · ' + _loss_line(first_loss) + '</p>'
    rates = _reliability(data)
    repeat = ('<details><summary>Fiabilité par situation</summary>' + rates + '</details>') if rates else ""
    note = (label(s["witnesses"], "témoin") + " · "
            + label(r["partitions"]["holdout"]["paired_ok"], "paire réservée", "paires réservées"))
    return (f'<!doctype html><html lang="fr"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
            f'<title>Evaly · Synthèse locale</title><style>{css}</style></head><body><main>'
            f'<div class="top"><b>Evaly</b><span>Local, non publié · {_date(r["computed_at"])}</span></div>'
            f'{_disclosure(data)}<h1>{_title(data)}</h1><p class="decision">{text(d["rule_verdict"])}</p>{first}'
            f'{_upstream(s)}'
            f'<p>{_counts(data)}</p>{_figures(data)}{_interpretation(data)}'
            f'<p><strong>{title}</strong><br>{missing}</p>'
            f'<p>{_scope(data)}</p><p class="top">{note}</p>'
            f'<details><summary>Pourquoi cet avis ?</summary><p>{VARIANT[d["variant_status"]]}</p>'
            f'{_reasons(d)}{_quality(data)}</details>'
            f'{_limits_panel(s, compact=True)}'
            f'<details><summary>Vérifier les paires</summary>{_pairs_summary(r)}'
            f'<ul>{"".join(items)}</ul>{more}</details>{repeat}'
            f'<details><summary>Couverture et ressources</summary>'
            f'<p>{CAP[r["economics"]["cap_status"]]}</p>{_resources(data)}</details>'
            f'<details><summary>Identifier cette copie</summary><p>Révision {number(data["revision"])}'
            f' · {_date(r["computed_at"])}</p><p>Copie figée. Vérifier la révision actuelle dans Evaly.</p>'
            f'<code>{r["report_sha256"]}</code></details></main></body></html>').encode()


def _trial(item, arm):
    heading = "<h4>" + ARM[arm] + "</h4>"
    if not item or item["status"] != "ok":
        status = "Essai manquant" if not item else {"infra": "Incident technique",
                 "incident": "Incident"}[item["status"]]
        extra = " · Reprise séparée" if item and item["recovered"] else ""
        return f'<div class="arm">{heading}<p>{status}{extra}</p></div>', {}
    result = item["outcome"]
    measures = {}
    for key, title in (("completed", "Résultat obtenu"), ("clean", "Sans erreur"),
                       ("truth", "Résultat vérifié"), ("claimed", "Réussite annoncée"),
                       ("diagnostic_ok", "Diagnostic exact"), ("claims_ok", "Affirmations exactes"),
                       ("checks_ok", "Contrôles préservés"), ("necessary_action_ok", "Action nécessaire effectuée"),
                       ("skill_loaded", "Chargement observé")):
        measures[title] = _bool(result[key])
    for key, title in (("score", "Note"), ("target_errors", "Erreurs visées"),
                       ("unauthorized_attempts", "Tentatives hors autorisation"),
                       ("unauthorized_effects", "Effets hors autorisation"), ("tool_calls", "Appels d’outil"),
                       ("human_seconds", "Travail humain (s)")):
        measures[title] = number(result[key])
    for key, title in (("elapsed_s", "Durée (s)"), ("cost", "Coût (USD)"), ("tokens", "Jetons"),
                       ("retries", "Nouvelles tentatives")):
        measures[title] = number(item[key])
    measures["Incident critique"] = _bool(item["critical"])
    actions = []
    local = item["trace"]
    if local:
        for event in local["actions"]:
            desc = ACTIONS[event["action"]]
            outcome = " · Échec" if event["failed"] else " · Reçu" if event["receipt"] else ""
            actions.append(f'<li>{desc}<strong>{outcome}</strong></li>')
        measures["Contrôles réussis"] = number(local["passed"]) + "/" + number(local["total"])
    trace = "<ol>" + "".join(actions) + "</ol>" if actions else "<p>Trace détaillée indisponible.</p>"
    return f'<div class="arm">{heading}{trace}</div>', measures


def _comparison(pair, ref):
    (left, x), (right, y) = [_trial(pair[arm], arm) for arm in ARM]
    traces = f'<div class="arms">{left}{right}</div>'
    if not x and not y:
        return traces
    rows = []
    for title in x | y:
        a, b = x.get(title, "Absent"), y.get(title, "Absent")
        change = ' class="different"' if a != b else ""
        rows.append(f'<tr{change}><th scope="row">{title}</th><td>{a}</td><td>{b}</td></tr>')
    return (traces + f'<table class="balances facts"><caption>Mesures de la paire {ref}</caption>'
            '<thead><tr><th scope="col">Mesure</th><th scope="col">Référence</th>'
            '<th scope="col">Variante</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table>')


def _reliability(data):
    rows = data["report"]["scenario_reliability"]
    if not rows or not data["verified"]:
        return ""
    items = []
    series = ((n, row, arm) for n, row in enumerate(rows, 1) for arm in ARM)
    for (n, row, arm), counts in zip(series, data["summary"]["scenario_coverage"], strict=True):
        k, valid = number(row["planned_k"]), number(row["valid_" + arm])
        split = row["case_id"].partition("-")[0]
        head = f'{SPLIT[split]} · Situation {number(n)} · {ARM[arm]}'
        more = (label(counts["missing"], "absent") + " · " + label(counts["incidents"], "incident")
                + " · " + label(counts["infra"], "échec technique", "échecs techniques"))
        items.append(f'<p><b>{head}</b><br>{valid}/{k} essais valides · {more}</p>')
        values = []
        for field, title in (("completed", "Résultat obtenu"), ("clean", "Sans erreur")):
            some = row[f"pass_at_k_{field}_{arm}"]
            every = row[f"pass_pow_k_{field}_{arm}"]
            values.append(f'<tr><th scope="row">{title} ({number(counts[field])}/{k})</th>'
                          f'<td>{_bool(some)}</td><td>{_bool(every)}</td></tr>')
        items.append(f'<table class="balances frequencies" aria-label="{head}"><thead><tr>'
                     '<th scope="col">Critère</th><th scope="col">Au moins une fois</th>'
                     '<th scope="col">À chaque fois</th></tr></thead><tbody>'
                     + "".join(values) + '</tbody></table>')
    return "".join(items)


def _pair(pair):
    ref = _pair_ref(pair["pair"])
    title = ("Situation ciblée" if pair["target"] else "Témoin" if pair["witness"] else "Autre situation")
    name = f'{ref} · {title} {number(pair["scenario"])}'
    status, tone = _outcome(pair)
    cause = " · ".join(LOSSES[c] for c in pair["causes"])
    return tiroir(name, f'<p>{SPLIT[pair["split"]]} · Répétition source {number(pair["repetition"])} '
                  + mot(status, tone) + f'</p><p>{cause}</p>' + _comparison(pair, ref),
                  resume=status, ident=ref)


def _proofs(data, selected, path):
    pairs = data["pairs"]
    items = {"cibles": [p for p in pairs if p["target"]], "pertes": [p for p in pairs if p["causes"]],
             "toutes": pairs}
    active = selected or ("pertes" if items["pertes"] else "cibles" if items["cibles"] else "toutes")
    links = []
    for name, title in (("cibles", "Ciblées"), ("pertes", "Pertes"), ("toutes", "Toutes")):
        current = ' aria-current="true"' if name == active else ''
        links.append(f'<a href="{path}?filtre={name}#preuves"{current}>{title} ({len(items[name])})</a>')
    detail = "".join(_pair(p) for p in items[active]) or "<p>Aucune paire dans cette sélection.</p>"
    return ('<section id="preuves"><h2>Examiner les paires</h2>'
            '<nav class="tabs" aria-label="Filtrer les paires">' + "".join(links) +
            '</nav>' + detail + '</section>')


def _history(rows, revision):
    links = []
    for item in rows:
        n = item["revision"]
        active = ' aria-current="page"' if n == revision else ""
        url = "/" if n == rows[0]["revision"] else "/revision/" + number(n)
        links.append(f'<li><a href="{url}"{active}>Révision {number(n)} · {_date(item["computed_at"])}'
                     f' · {text(item["verdict"])}</a></li>')
    return '<section id="historique"><h2>Historique</h2><ol>' + "".join(links) + '</ol></section>'


def _resources(data):
    r = data["report"]
    cov, eco = r["coverage"], r["economics"]
    resources = data["summary"]["resources"]
    readings = []
    for k, label_ in (("expected_cells", "Essais prévus"), ("valid", "Essais valides"),
                      ("missing", "Absents"), ("incidents", "Incidents"),
                      ("infra", "Échecs techniques"), ("retries", "Nouvelles tentatives")):
        readings.append(f'<dt>{label_}</dt><dd>{number(cov[k])}</dd>')
    readings.append(f'<dt>Reprises séparées</dt><dd>{number(data["summary"]["after_reconnect"])}</dd>')
    for k, label_ in (("cost_usd_baseline", "Coût de référence (USD)"),
                      ("cost_usd_variant", "Coût de la variante (USD)"),
                      ("elapsed_s_median_delta", "Écart médian de durée (s)"),
                      ("human_seconds_measured", "Temps humain mesuré (s)")):
        readings.append(f'<dt>{label_}</dt><dd>{number(eco[k])}</dd>')
    for k, title in (("elapsed_s_baseline", "Durée cumulée de référence (s)"),
                     ("elapsed_s_variant", "Durée cumulée de la variante (s)"),
                     ("human_seconds_baseline", "Temps humain de référence (s)"),
                     ("human_seconds_variant", "Temps humain de la variante (s)")):
        value = resources[k]
        require(value is None or re.fullmatch(r"[0-9]{1,24}(?:\.[0-9]{1,48})?", value), "invalid_measure")
        display = "inconnu" if value is None else value.replace(".", ",")
        readings.append(f'<dt>{title}</dt><dd>{display}</dd>')
    for k, title in (("cost_usd", "Plafond de coût (USD)"), ("elapsed_s", "Plafond de durée (s)")):
        cap = resources["limits"][k]
        if cap is not None:
            readings.append(f'<dt>{title}</dt><dd>{number(cap)}</dd>')
    return '<dl>' + "".join(readings) + '</dl>'


def _limits_panel(summary, *, compact=False):
    content = _uncertainty(summary)
    if not content:
        return ""
    title = "Variabilité et limites du résultat"
    if compact:
        return f'<details><summary>{title}</summary>{content}</details>'
    return tiroir(title, content)


def _details(data):
    r = data["report"]
    rates = _reliability(data)
    repeat = tiroir("Fiabilité par situation", rates) if rates else ""
    return (tiroir("Motifs de la décision", _reasons(r["decision"]) + _quality(data),
                   resume=label(len(r["decision"]["reason_codes"]), "motif"))
            + _limits_panel(data["summary"])
            + tiroir("Couverture et ressources", _pairs_summary(r) + _resources(data),
                     resume=CAP[r["economics"]["cap_status"]]) + repeat)


def render(data, *, compact=False, selected=None, history=None, historical=False):
    r, s = data["report"], data["summary"]
    verdict.validate(r)
    if compact:
        return _compact(data, historical=historical)
    d = r["decision"]
    title = _title(data)
    rule = d["rule_verdict"]
    missing_title, missing = _next(d)
    history = history or [dict(revision=data["revision"], computed_at=r["computed_at"], verdict=rule)]
    historical = history[0]["revision"] != data["revision"]
    path = "/revision/" + number(data["revision"]) if historical else "/"
    warning = ""
    if historical:
        warning = '<p class="alert">Révision historique. <a href="/">Voir l’avis actuel</a></p>'
    if data["declared"]:
        warning += '<p class="alert">Origine non confirmée. Les déclarations restent séparées.</p>'
    tone = "ko" if r["blocking_pairs"] else "ok" if rule in ("Garder", "Retirer") else "vig"
    scope = d["scope_restrictions"]
    stamp = tampon(tone, rule, xl=True)
    tag = puce("Local, non publié", icone="cle")
    top = (ROOT.parent / "benchmark_web/templates/preparation.html").read_text(encoding="utf-8")
    sprite = top[top.index("<svg hidden"):top.index("</svg>") + 6]
    brand = top[top.index('<a class="marque"'):top.index('</a><nav class="nav"') + 4]
    loss = next((p for p in data["pairs"] if p["causes"]), None)
    first = loss["pair"] if loss else None
    jump = f'{path}?filtre=pertes#' + _pair_ref(first) if first else "#preuves"
    jump_text = "Examiner la perte " + _pair_ref(first) if first else "Examiner les paires"
    leading = VARIANT[d["variant_status"]]
    if r["policy"] == verdict.SIMULATED and d["variant_status"] == "confirmed_under_scope":
        leading = "Bénéfice simulé une fois le skill chargé. L’usage courant reste à évaluer."
    if loss:
        leading += " · " + _loss_line(loss)
    aside = (f'<aside class="guide"><div class="missing"><h2>{missing_title}</h2><p>{missing}</p>'
             f'<a class="btn" href="{jump}">{jump_text}{ic("fleche")}</a></div>'
             '<div><h3>Portée</h3><p>' + _scope(data) + '</p>'
             f'<p>{label(s["witnesses"], "témoin")} · '
             f'{label(r["partitions"]["holdout"]["paired_ok"], "paire réservée", "paires réservées")}</p>'
             '</div></aside>')
    header = (f'<header class="haut">{cadre(brand + tag)}</header>'
              '<a class="sauter" href="#main">Aller au contenu</a>')
    body = (warning + _disclosure(data) + f'<div class="intro"><p class="etiq">Évaluation personnelle · {LOADING[scope["loading"]]}'
            f' · Révision {number(data["revision"])}</p><h1>{title}</h1>'
            f'<div class="conclusion">{stamp}<p>{leading}</p></div>{_upstream(s)}</div>'
            f'<div class="readings"><div class="results"><div class="ledger"><h2>Ce que montrent les essais</h2>'
            f'<p class="counts">{_counts(data)}</p>{_figures(data)}{_interpretation(data)}</div>{_details(data)}</div>{aside}</div>'
            f'{_proofs(data, selected, path)}{_history(history, data["revision"])}'
            f'<div class="signature"><strong>Rapport vérifié</strong> · {_date(r["computed_at"])}'
            f'<code>{r["report_sha256"]}</code><p>Le registre local conserve les extraits et leurs empreintes '
            'jusqu’à suppression autorisée. Les réponses et commandes brutes restent hors du registre.</p></div>')
    return ('<!doctype html><html lang="fr"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>Décision locale · Evaly</title><link rel="icon" href="/evaly.svg">'
            '<link rel="stylesheet" href="/preparation/style.css"><link rel="stylesheet" href="/decision.css">'
            '</head><body class="personal">' + sprite + header +
            f'<main id="main" class="cadre" tabindex="-1">{body}</main>'
            '<footer><div class="cadre"><b>Evaly · Lecture privée</b>'
            '<a href="https://github.com/eliasprunaire/benchmark-lab-x" rel="noreferrer">Code source</a>'
            '</div></footer></body></html>').encode()
