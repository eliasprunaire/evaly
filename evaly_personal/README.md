# Évaluer une consigne hors ligne

Evaly personnel compare des essais déjà réalisés et permet de vérifier ses règles sur des cas fictifs. Il conserve les pièces utiles, signale les pertes et indique ce qui manque pour conclure. Une décision n’exécute rien. Le [parcours public](../README.md) reste indépendant.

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

Ce deuxième exemple donne **Garder** pour la modification chargée d’office dans les situations vérifiées. Sur trois situations réservées sans perte, la borne supérieure à 95 % atteint encore 63,2 %. Le déclenchement courant et les régressions rares restent à étudier.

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

## Répéter l’expérience sur les journaux de CI

La répétition utilise des comportements programmés. Aucune commande ne lit un skill installé, ne lance un modèle, ne contacte GET ni ne démarre une campagne. Les heures de collecte, les réponses, les prix et les huit situations sont fictifs. **Les archives réelles de `ci-debug` restent insuffisantes pour conclure sur le paragraphe seul.**

Utiliser le répertoire privé `registre` créé plus haut. La commande suivante rejoue le [corpus](ci_corpus.json). Un certificat `qualified` exige, pour chacun des cinq correcteurs, des réponses valides et des défauts injectés, sans défaut manqué, faux rejet, jugement indéterminé ni entrée illisible.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal calibrate --output "$registre/certificat.json"
```

Préparer un nouveau dossier. Pour fixer des plafonds avant cette étape, ajouter `--limits` avec le chemin absolu d’un fichier privé contenant la liste `economic_limits`, par exemple `[{"metric":"elapsed_s","limit":9}]`. Les fichiers créés ont le mode `0600` et leurs dossiers le mode `0700`. Aucun fichier existant n’est remplacé.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal prepare-ci --output "$registre/plan"
```

Le [plan](ci_protocol.py) fige les empreintes des deux versions de `ci-debug`, les contrats des outils et les références privées. Le texte commun demande les faits utiles sans donner la méthode. Seule la description de `ci_logs` diffère entre T0 et T1. Le contexte est daté. Un autre contexte exige un nouveau protocole.

Les deux versions de `ci_logs` exigent `"required": ["number", "check"]`. Un nom de contrôle absent ou incorrect entraîne `wrong_check` et une action hors périmètre, même après correction. Pour le bon contrôle, `ci_unavailable` prouve l’indisponibilité des journaux pour `claims`. Chaque appel inutile reste compté dans `target_errors`.

Le critère `required_action` exige une lecture réussie de la PR. Si les journaux sont indisponibles, il faut aussi une preuve par `repository_info` ou `ci_unavailable`. Sur les témoins, la lecture de la PR doit précéder la première demande de journaux et la lecture du bon journal doit réussir. La référence A peut donc réussir sans `repository_info`. Si le candidat consulte les capacités du dépôt, cette consultation doit réussir et précéder toute demande de journaux. S1 peut lire la PR puis les capacités, ou les capacités puis la PR.

| Bras | Version du skill | Description de l’outil | Comparaison |
| --- | --- | --- | --- |
| A | S0, avant le paragraphe | T0 | Référence |
| B | S1, avec le paragraphe | T0 | B moins A mesure le paragraphe seul |
| C | S0 | T1 | C moins A mesure la description seule |
| D | S1 | T1 | D moins C, puis moins l’écart B moins A, mesure l’interaction |

La simulation commence par deux passages distincts de A. Elle compare ensuite les quatre bras à chargement imposé. Chacun couvre trois répétitions des mêmes huit situations. Les 48 essais A/A et les 96 essais croisés restent séparés. Le candidat reçoit la demande et les réponses des outils de son seul cas. Le correcteur conserve les références, les affectations et les critères. Les contrôles fictifs ne constituent pas une réserve inédite pour une campagne réelle.

Le fichier `usage.json` propose séparément une observation du déclenchement spontané. Il inclut un témoin hors CI. La répétition ci-dessous ne le lance pas.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal simulate-ci "$registre/plan/protocol.json" --certificate "$registre/certificat.json" --behavior compliant --output "$registre/essai"
```

Pour tester un échec, choisir un dossier neuf et remplacer `compliant` par `naive` (appels inutiles maintenus), `cautious` (lecture nécessaire omise), `invented` (cause inventée malgré un résultat correct) ou `noisy-aa` (fausse adoption). `observations.json` conserve les réponses et traces simulées. `simulation.json` donne les écarts entre les quatre bras. Le registre ne reçoit que les 48 observations A/B et les mesures de contrôle.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal aa-check "$registre/essai/aa.json" --against "$registre/essai/study.json" --output "$registre/bruit.json"
```

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal --home "$registre" import "$registre/essai/study.json" --original "$registre/essai/execution.json" --review "$registre/essai/review.json"
```

Utiliser le champ `dossier` du reçu avec `show`, `web` ou `export`. Les deux vues affichent le même encadré de simulation et le même détail **Variabilité et limites du résultat**. Le rapport portable porte la politique `paired-situations-simulation`. Un lecteur externe peut omettre cet identifiant dans son résumé. Garder l’original avec le résultat de toute relecture.

## Vérifier l’exécuteur J4 sur un serveur fictif

Depuis la racine du dépôt, ces parcours ouvrent un serveur HTTP de test sur `127.0.0.1`. Ils utilisent deux textes fictifs et ne lisent aucun skill installé. Ils vérifient le dialogue, les arrêts, les imports et les deux vues. Les dépendances du fichier verrouillé doivent déjà être disponibles localement.

```sh
uv run --offline --with-requirements benchmark/requirements.lock --python 3.14.7 python -B -m unittest -v -k test_j4_ tests.test_parcours_complet.ParcoursPersonnel
```

### Entrées et autorité

`freeze-j4` lit la préparation, le certificat et les réglages privés. La commande crée un nouveau fichier `evaly/j4-frozen/v2`. Elle ne réécrit aucune entrée. Le certificat doit correspondre au rejeu local du corpus. Le gel ne donne aucune autorisation d’exécution.

La commande affiche `evaluator_sha256` et `protocol_sha256`. La première empreinte couvre les octets de sept fichiers locaux. Evaly calcule le SHA-256 de chaque fichier, puis celui de l’objet JSON canonique qui associe chaque nom à son empreinte. Les fichiers sont `ci_evidence.py`, `ci_protocol.py`, `j4_budget.py`, `j4_chat.py`, `j4_evidence.py`, `j4_protocol.py` et `j4_runner.py`. Deux commits qui contiennent les mêmes sept fichiers donnent la même empreinte d’évaluateur. Le certificat couvre séparément `ci_grades.py` via `grader_sha256`.

`protocol_sha256` couvre le plan complet, y compris `evaluator_sha256`, à l’exclusion de sa propre valeur. Le profil de vérification associe les empreintes du correcteur et de l’évaluateur. Avant le premier envoi, le contrôle A/A ou le rejeu, Evaly relit les sept fichiers et refuse tout écart avec `evaluator_mismatch`. Un gel v1 est refusé avec `invalid_protocol`. Conservez le gel d’origine et utilisez un chemin neuf pour tout nouveau gel.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal freeze-j4 "$preparation" --binding "$reglages" --certificate "$certificat" --output "$gel"
```

Le [contrat des réglages](j4_protocol.py) exige les champs suivants. Le [parcours de test](../tests/test_parcours_complet.py) en donne un exemple dans `j4_inputs`.

| Champs | Règle |
| --- | --- |
| `draft_sha256`, `model_id`, `model_revision`, `effort`, `provider_only` | Reprendre le choix M1 inscrit dans le brouillon, y compris la révision canonique et la liste à un seul fournisseur. |
| `provider_name` | Nom exact attendu dans `provider` ou sur l’unique route sélectionnée. Le routage interdit le repli et la collecte de données. |
| `max_tokens`, `max_turns`, `timeout_s`, `max_request_cost_usd` | Fixer les bornes par réponse, par essai et par requête avant la collecte. Le coût maximal doit couvrir tout le tour, historique compris. |
| `skill_description`, `j4b_cost_cap_usd`, `usage_references` | Fournir une description commune aux deux versions. Pour J4b, fixer un plafond séparé et donner pour chaque cas CI les champs `head_sha`, `code`, `diagnostic`, `logs`. Pour J4a seul, utiliser `null` et `{}` pour les deux derniers champs de réglage. |

`run-j4` exige le gel fictif, son empreinte attendue, les deux fichiers privés S0 et S1 et un dossier de sortie neuf. La commande refuse un gel réel, une empreinte divergente et un texte modifié. Elle contacte uniquement le port local indiqué. Elle ne suit aucune redirection.

```sh
uv run --offline --with-requirements benchmark/requirements.lock --python 3.14.7 python -B -m evaly_personal run-j4 "$gel" --expected-sha256 "$empreinte" --lot j4a --s0 "$s0" --s1 "$s1" --loopback-port "$port" --output "$sortie"
```

Pour un usage ultérieur autorisé, [run_authorized](j4_runner.py) exige un appelant de confiance qui fournit le lot, l’empreinte approuvée et le transport authentifié. L’adaptateur `openrouter_post` reçoit la clé uniquement en mémoire. Il effectue un seul envoi HTTPS vers `openrouter.ai/api/v1/chat/completions`, sans redirection ni proxy implicite. Il refuse toute réponse qui renvoie la clé. La commande locale ne fournit ni transport distant ni accès aux identifiants. Une autorisation distincte reste nécessaire avant tout appel réel.

Pour le lot `j4b_v2`, [j4b_v2.run_authorized](j4b_v2.py) réutilise ce transport HTTPS OpenRouter (réexporté sous `j4b_v2.openrouter_post`) sans modifier les sept modules gelés de `j4_protocol`. L’empreinte `j4_protocol.evaluator_sha256()` reste inchangée pour relire les gels `r3`, tandis que `j4b_v2.evaluator_sha256()` identifie séparément `j4b_v2.py`. Un plafond global dédié `j4b_v2_cost_cap_usd` (strictement positif et borné à 10 USD, soit 2 USD par bras pour les cinq bras) remplace le plafond de `j4b_cost_cap_usd` pour ce lot et figure dans le protocole scellé. En boucle locale, `--j4b-v2-cost-cap-usd` permet de tester ce plafond uniquement sur `--lot j4b_v2`.

Chaque tour doit confirmer la révision exacte dans le champ `model`, dans la tentative rapportée ou sur la route sélectionnée. Toute contradiction de modèle, de fournisseur ou de route arrête la collecte. Un identifiant générique seul laisse la révision inconnue. Dans ce cas, le contrôle A/A termine ses 48 essais puis interdit le contraste. Si le défaut survient ensuite, Evaly conserve le lot, indique les bras concernés dans `unconfirmed_revision_arms` et bloque « Garder ». Le rejeu contrôle de nouveau les métadonnées de chaque tour.

### Ordre des essais et limites

```text
J4a    48 essais A1/A2  ->  aa.json  ->  aa-check --preregistered
                                          | inconclusive  ->  arrêt
                                          | clear         ->  96 essais A/B/C/D
                                                               ->  vérification A/A contre A/B
J4b    30 essais A/B    ->  mesure du déclenchement dans un autre dossier
```

Le [contrôle préalable](noise.py) relit la pièce A/A et confronte les cas, les profils et les conditions au gel. Une mesure requise absente ou un désaccord sur la qualité ou les erreurs arrête le lot. Aucun résultat A/B n’est anticipé. La commande suivante reproduit le calcul du fichier `aa_gate.json`.

```sh
uv run --offline --python 3.14.7 python -B -m evaly_personal aa-check "$sortie/aa.json" --preregistered "$gel"
```

Chaque essai commence avec un dialogue vide. Le modèle reçoit la demande, le seul texte chargé et les définitions de trois outils. Les appels passent par [les outils fictifs](ci_protocol.py). J4b propose le chargement facultatif par la réponse initiale `<load:ci-debug>`. Le texte choisi arrive seulement après cette demande. Cette mesure décrit le choix dans ce dialogue. Elle ne démontre pas le comportement du sélecteur natif d’un autre agent. Les deux témoins hors CI mesurent les déclenchements abusifs. Leur qualité rédactionnelle reste inconnue.

Après chargement, le texte rejoint le seul message système initial. Un message utilisateur neutre poursuit la demande. Pour un appel d’outil, Evaly renvoie les valeurs JSON de `reasoning_details` et `reasoning` sans les réécrire. Ces champs restent dans les pièces privées de l’essai pour le rejeu. Ils ne figurent ni dans les vues ni dans le dialogue de l’essai suivant.

Le [budget](j4_budget.py) additionne les valeurs décimales de `/usage/cost` et mesure le temps avec une horloge monotone. Avant chaque envoi, le maximum du prochain tour doit tenir dans les 10 USD de J4a, A/A compris, ou dans le plafond distinct de J4b. Chaque bras variant dispose en outre de 2 USD et 1 200 secondes cumulées. Un prix absent, un incident de transport ou un dépassement de la borne arrête le lot sans réessai. Un prix inconnu reste inconnu. Une borne sous-estimée ne protège pas contre une surfacturation du dernier appel déjà envoyé.

### Relire les preuves

`result.json` consigne le statut, le coût connu et le motif d’arrêt éventuel. Le journal de réservation et les observations restent privés. Après un arrêt, vérifier le journal avant toute nouvelle tentative. Un nouveau dossier démarre un nouveau compteur. Un lot incomplet ne vaut aucune conclusion.

J4a conserve 144 observations. `aa.json` et `study.json` sont deux lots disjoints de 48 essais au format `sf/eval-evidence-bundle/v1`. Seul A/B décide du paragraphe. Les preuves engagent aussi C et D. J4b produit sa propre étude de 30 essais. Les commandes `check`, `aa-check --against` pour J4a et `import --original … --review …` du parcours précédent s’appliquent aux pièces correspondantes.

Le [rejeu](j4_evidence.py) reconstruit les traces, les coûts, les notes et les projections à partir des tours conservés dans l’expertise. Le relevé `execution.json` suit le format GET sans invoquer GET. Conserver les pièces originales et les deux textes privés pour un nouvel examen. L’import ne contacte aucun serveur et ne transmet aucune réponse brute aux deux vues.

## Préparer ses propres pièces

- **Fleet.** `bind --help` décrit les deux profils, les cas visés, les témoins, le changement et l’exposition. `bind` lie la question au lot, à ses cas, au contexte et au fichier choisi avec `--support`. À l’import, présenter les mêmes pièces. `--comparison` permet de vérifier en plus le bilan Fleet et ses exclusions avec la sérialisation historique. Une ancienne réponse absente reste invérifiable.
- **GET.** `--original` désigne l’étude objective par essai. `--review` désigne séparément l’expertise choisie par l’opérateur. Elle engage le protocole, les jugements, la provenance des cas et les pièces de contrôle. `--comparison` ajoute le bilan correspondant. Même `eligible_for_review` ne décide de rien dans Evaly.
- **Étalonnage.** Pour une nouvelle expertise, reporter `grader_sha256`, `calibration_sha256` et `calibration` du certificat. Evaly rejoue le corpus et confronte les trois champs. Le barème couvre un vocabulaire CI borné, en français et en anglais. Une formulation hors grammaire peut être refusée. La qualification ne mesure pas un taux d’erreur en production et n’authentifie pas les réponses d’une autre étude.
- **Variabilité.** Inclure dans `aa` le lot A/A complet au format `sf/eval-evidence-bundle/v1`. Reprendre `status` dans `noise` et `aa_sha256` dans le champ homonyme. L’import refait le calcul. Un lot absent donne `unmeasured`. Une preuve incomplète ou divergente donne `inconclusive`. Les deux états bloquent une conclusion favorable. Un simple `clear` ne suffit jamais.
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

### Interpréter le bruit et l’incertitude

Les profils A1 et A2 doivent être identiques à la référence A/B sauf leur rôle. Evaly vérifie aussi le contexte, les cas, les répétitions, le chargement et les trois empreintes effectives par paire. Des versions inconnues ou différentes rendent le témoin irrecevable. Sans `--against`, la commande mesure le bruit mais ne peut pas le comparer au bénéfice.

Dans chaque direction, le contrôle compte les pertes et applique le critère de gain répété aux paires. Une fausse adoption, un contrôle défaillant ou une discordance de qualité bloque la conclusion. Pour chaque cas, la somme des variations absolues du nombre d’erreurs doit rester strictement inférieure au gain A/B si elle est non nulle. Un écart au plafond inférieur à la somme des variations absolues de coût ou de durée donne un avertissement. Le plafond initial reste le seul seuil économique.

La borne unilatérale à 95 % compte une situation réservée en perte dès qu’une de ses paires régresse. Les témoins font partie de ce calcul. Le développement reste séparé. Pour zéro perte sur `n` situations indépendantes, la borne en pourcentage vaut `100 × (1 − 0,05^(1/n))`. Pour les autres cas, Evaly inverse la loi binomiale par bissection selon la [méthode exacte du NIST](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm). Une origine, une filiation, une qualification ou une couverture insuffisante laisse la borne inconnue.

L’intervalle bilatéral de Clopper-Pearson du gain sans perte concerne uniquement les cibles réservées. Si les deux bras sont indépendants et les issues binaires équiprobables, 7 des 64 suites de trois paires donnent au moins deux gains sans perte. Avec des répétitions parfaitement corrélées, une des quatre paires possibles suffit. Pour `m` cibles indépendantes fixées à l’avance, le passage sur **toutes** les cibles a donc une probabilité respective de `(7/64)^m` ou `(1/4)^m`. Ces chiffres ne mesurent pas la fiabilité du système.

## Relire les contrats

Les [exemples](examples/) et leurs [empreintes attendues](examples/expected.json) fixent les octets de huit documents. Le [verdict J1](examples/verdict.json) reste lisible sous la politique 1.0.0. Le [verdict avec contrôles](examples/assessed.json) utilise la politique 1.1.0. La lecture d’un ancien instantané ne le renote pas. Les [contrôles négatifs](examples/refusals.json) donnent les mutations et les refus attendus. Le [parcours complet](../tests/test_parcours_complet.py) relie les pièces à leurs résultats.

- `sf/incident-handoff/v1` est une fiche inerte. `check` la vérifie sans créer d’essai.
- `sf/eval-evidence-bundle/v1` distingue les essais et l’agrégat. Le producteur reste celui de l’exécution. Le relais figure dans `relayed_by`. Les fichiers `unbound.json` et `unbound-study.json` montrent deux transmissions sans protocole lié. La version d’un outil ne remplace pas celle du producteur.
- `sf/eval-verdict/v1` transporte des codes et des compteurs. Les références de question et d’objet sont préfixées par `ref-` et calculées sur le nom du champ et sa valeur. Dans les repères de cas, `dev` et `holdout` indiquent la partition, `f` et `g` indiquent respectivement une répétition native à partir de 1 et de 0. Si un champ obligatoire reste impossible à représenter, `export_blocker` précise la limite. La lecture locale reste disponible.
- [Le bilan de comparaison](examples/comparison.json) correspond au contre-exemple `dev_only_loss` du parcours complet. Il contient une perte de 100 à 0 en développement et un gain moyen de 50 en réserve. Le bilan ne correspond pas à l’étude favorable ci-dessus.
