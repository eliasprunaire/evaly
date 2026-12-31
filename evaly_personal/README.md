# Évaluer une consigne hors ligne

Evaly personnel compare des essais déjà réalisés. Il conserve les pièces utiles, signale les pertes et indique ce qui manque pour conclure. Une décision n’exécute rien. Le [parcours public](../README.md) reste indépendant.

## Ouvrir un exemple

Depuis la racine du dépôt, utiliser Python 3.14.7 déjà disponible. Les exemples sont fictifs. L’import ne demande ni clé, ni service, ni installation de GET, Fleet ou T3.

Créer un répertoire privé hors dépôt. Garder le même terminal pour les commandes suivantes.

```sh
registre="$(realpath "$(mktemp -d)")"
```

Importer les essais natifs avec leur question et la pièce qui décrit le chargement imposé.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" import evaly_personal/examples/fleet.jsonl --batch atelier --question evaly_personal/examples/question.json --support evaly_personal/examples/protocol.txt
```

Importer une seconde présentation des mêmes essais.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" import evaly_personal/examples/relay.json
```

Le dossier `d-20aa262ddd4c4c4cb03d5459` conserve 30 essais vérifiés, 15 paires et 3 paires ciblées sur une seule situation. Le résultat reste **Preuves insuffisantes**. En inversant les imports, Evaly commence par isoler les 30 déclarations. Une fois l’original reconnu, le premier reçu permet de rouvrir l’avis courant.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" list
```

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" show d-20aa262ddd4c4c4cb03d5459
```

### Consulter les preuves sur le Web

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" web d-20aa262ddd4c4c4cb03d5459
```

Choisir un mot de passe temporaire inédit de 16 à 128 caractères ASCII imprimables. La saisie reste masquée. Ouvrir l’adresse de boucle locale affichée et fournir l’identifiant affiché et ce mot de passe au navigateur. Ne pas enregistrer ces informations. Examiner **P01**, comparer les deux colonnes, sélectionner **Toutes** puis **Pertes**. L’historique distingue l’avis courant des anciennes révisions. La session dessert ce seul dossier pendant quinze minutes au maximum. Ctrl+C ferme le serveur.

### Lire la même conclusion dans T3

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" export d-20aa262ddd4c4c4cb03d5459 --format t3 --output "$registre/synthese.html"
```

Demander à T3 d’afficher le fichier local avec `html_render`. Déplier **Pourquoi cet avis ?** et **Vérifier les paires**. La synthèse fonctionne aussi dans un lecteur HTML hors ligne. Elle exclut les traces, les noms d’origine, les scripts et les ressources distantes. Une copie contient la date du calcul. Seule la réouverture du registre indique si l’avis est encore actuel.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" export d-20aa262ddd4c4c4cb03d5459 --format json --output "$registre/avis.json"
```

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal check "$registre/avis.json"
```

La commande, le Web, T3 et le document JSON reprennent le même `report_sha256`. Cette empreinte couvre l’instantané sans le champ lui-même. Le `sha256` que renvoie `check` couvre le document entier, y compris ce champ. Les deux valeurs sont donc distinctes. Aucun export ne remplace un fichier ni ne l’envoie à un autre outil.

## Vérifier une étude accompagnée d’une expertise

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" import evaly_personal/examples/study.json --original evaly_personal/examples/execution.json --review evaly_personal/examples/review.json
```

Ce deuxième exemple donne **Garder** pour la modification chargée d’office dans les situations vérifiées. Il ne démontre ni le déclenchement courant ni la détection des régressions rares.

Pour simuler la perte de validité d’une pièce sur cet exemple, enregistrer une nouvelle révision. La commande conserve l’avis initial.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" invalidate d-aa23f3a46bb38ff0de9677ff
```

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" history d-aa23f3a46bb38ff0de9677ff
```

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" show d-aa23f3a46bb38ff0de9677ff --revision 1
```

## Préparer ses propres pièces

- **Fleet.** `bind --help` décrit les deux profils, les cas visés, les témoins, le changement et l’exposition. `bind` lie la question au lot, à ses cas, au contexte et au fichier choisi avec `--support`. À l’import, présenter les mêmes pièces. `--comparison` permet de vérifier en plus le bilan Fleet et ses exclusions avec la sérialisation historique. Une ancienne réponse absente reste invérifiable.
- **GET.** `--original` désigne l’étude objective par essai. `--review` désigne séparément l’expertise choisie par l’opérateur. Elle engage le protocole, les jugements, la provenance des cas, les contrôles du correcteur et l’appréciation de la variabilité. `--comparison` ajoute le bilan correspondant. Même `eligible_for_review` ne décide de rien dans Evaly.
- **Confiance.** L’opérateur vérifie l’origine des pièces, l’antériorité du protocole, l’indépendance des références et le sens des étiquettes. Evaly confronte les empreintes, les mesures et les affectations. Les empreintes seules ne prouvent pas ces faits. Une déclaration, un agrégat seul ou des répétitions du même cas ne créent aucune situation indépendante.
- **Conservation.** Le registre par défaut se trouve dans `~/.evaly-personal`. Le répertoire et les sorties doivent rester privés et hors dépôt. Les répertoires exigent le mode `0700` et les fichiers créés utilisent `0600`. Evaly conserve des extraits structurés et des empreintes jusqu’à suppression autorisée. Il ne copie pas les commandes, les réponses brutes ni les autres lots du journal. Les originaux restent nécessaires si une nouvelle notation exige des éléments absents des extraits. Aucun chiffrement applicatif ne protège un compte local compromis.

## Lire la décision

Chaque paire de développement et de réserve compte. Une perte bloque la variante, même si la moyenne progresse. Les motifs se cumulent. Un échec de la variante ne prouve pas qu’il faut retirer l’objet.

| Avis | Preuve nécessaire |
| --- | --- |
| Garder | Baisse de l’erreur visée sur au moins deux des trois répétitions des cas visés de développement et de chacun d’au moins deux incidents réservés indépendants. Les témoins, la qualité, l’exposition et toutes les comparaisons doivent être valides, sans perte. |
| Modifier | Défaut attribué et reproduit sur les cas nommés, avec un témoin distinct et sain. La correction reste à tester. |
| Retirer | Le changement testé retire exactement l’objet visé et satisfait les mêmes conditions favorables. |
| Preuves insuffisantes | Toute autre situation. La première pièce utile et les autres limites restent visibles. |

Les limites facultatives de `economic_limits` sont des objets `metric` et `limit`. Les métriques sont `cost_usd` et `elapsed_s`. Chaque limite concerne le total du bras variante, reprises comprises, fixé avant l’essai. Le dépassement strict bloque. Une limite applicable impossible à vérifier empêche de conclure favorablement. Aucune économie n’est requise. Les durées humaines doivent déjà exclure les chevauchements. Les jetons et le temps machine ne donnent ni le prix ni le temps humain.

## Relire les contrats

Les [exemples](examples/) et leurs [empreintes attendues](examples/expected.json) fixent les octets de sept documents. Les [contrôles négatifs](examples/refusals.json) donnent les mutations et les refus attendus. Le [parcours complet](../tests/test_parcours_complet.py) relie les pièces à leurs résultats.

- `sf/incident-handoff/v1` est une fiche inerte. `check` la vérifie sans créer d’essai.
- `sf/eval-evidence-bundle/v1` distingue les essais et l’agrégat. Le producteur reste celui de l’exécution. Le relais figure dans `relayed_by`. Les fichiers `unbound.json` et `unbound-study.json` montrent deux transmissions sans protocole lié. La version d’un outil ne remplace pas celle du producteur.
- `sf/eval-verdict/v1` transporte des codes et des compteurs. Les références de question et d’objet sont préfixées par `ref-` et calculées sur le nom du champ et sa valeur. Dans les repères de cas, `dev` et `holdout` indiquent la partition, `f` et `g` indiquent respectivement une répétition native à partir de 1 et de 0. Si un champ obligatoire reste impossible à représenter, `export_blocker` précise la limite. La lecture locale reste disponible.
- [Le bilan de comparaison](examples/comparison.json) correspond au contre-exemple `dev_only_loss` du parcours complet. Il contient une perte de 100 à 0 en développement et un gain moyen de 50 en réserve. Le bilan ne correspond pas à l’étude favorable ci-dessus.
