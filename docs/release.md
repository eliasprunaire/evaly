# Release et livraison d’Evaly

## Règle de version

`tools/release.py` lit les Conventional Commits depuis l’ancre de versionnement sur `main` (sans créer ni exiger de nouveaux tags Git) :

- `feat` produit ou rupture sous `0.x` : `MINOR`, avec `PATCH` remis à zéro ;
- `fix`, `refactor` et `perf` : `PATCH` ;
- `docs`, `test`, `chore`, `ci`, `style`, ainsi que les scopes `ci`, et autres types : aucune release ;
- `!` ou `BREAKING CHANGE:` : rupture ; `MAJOR` à partir de `1.0.0`.

La version calculée est passée au constructeur, injectée dans `benchmark.VERSION` et `release.json`, sans création de tag Git ni de GitHub Release publique. Une préversion avec un suffixe comme `alpha.N` est demandée par l’entrée `pre_release` du déclenchement manuel ou par la variable `BENCHMARK_PRE_RELEASE`. Le même commit produit toujours la même version et le même artefact : la concurrence est sérialisée et `SHA256SUMS` scelle `benchmark-runtime.tar.gz`, `build-receipt.json` et `release-decision.json` dans le lot Actions transmis directement à `deploy`.

En fin de livraison réussie, le workflow enregistre le statut de commit GitHub `evaly/release-receipt` sur le SHA livré (sans créer de tag ni accorder `contents: write`). Lors d’un push suivant, `prepare` recherche le dernier commit de `main` portant `evaly/release-receipt` en succès depuis l’ancre de versionnement afin de ne jamais perdre un changement produit non encore livré après une exécution interrompue ou un échec de déploiement.

### Périmètre des évaluations personnelles

Un commit limité à `evaly_personal/` ne compte pas dans la version. Dès qu’un fichier partagé change, les règles habituelles s’appliquent, sauf pour les adaptations précises de J1 décrites ci-dessous. Par exemple, un `fix(release)` qui corrige le workflow de livraison conserve son effet même si le commit touche aussi le module personnel.

Le [calcul de version](../tools/release.py) limite les adaptations possibles aux douze chemins de `J1_COMPANIONS`. Il vérifie ensuite les modifications de tous ces fichiers ensemble. Les [empreintes de référence](../tools/release-j1.json) identifient le changement initial de J1 (`initial`), la correction du filtre (`correction`) et leur regroupement en un seul commit (`combined`). Le changement initial et le regroupement doivent aussi toucher le module personnel. La correction et le regroupement doivent ajouter le fichier de référence à l’identique. Un fichier partagé modifié seul conserve son effet habituel.

Chaque empreinte SHA-256 couvre les enregistrements Git bruts des chemins partagés, triés par chemin. Chaque enregistrement contient les modes et les identifiants complets des objets avant et après, le statut, un octet nul, le chemin puis un octet nul. Git traite un renommage comme une suppression et un ajout. Le fichier de référence est vérifié séparément pour éviter une empreinte circulaire. Le calculateur utilise la référence qui l’accompagne, y compris avec `--repo`. Une référence requise absente ou mal formée interrompt le calcul. Ces empreintes décrivent les changements vérifiés de J1 et ne se recalculent pas à partir du candidat à publier.

Le [scénario de regroupement](../tests/test_release.py) vérifie que le même correctif public a le même effet en un ou deux commits. Le filtre s’applique à chaque commit hors fusion depuis l’ancre et depuis le dernier reçu, y compris au calcul du plancher.

Sur un envoi vers `main`, `--event-base` identifie le commit qui précédait l’envoi. Le calcul examine aussi les différences entre les deux arbres pour repérer les résolutions de fusion. Un envoi entièrement privé donne une version nulle. Aucune construction de livraison, mise en production ni création de reçu ne suit. Un correctif public en attente reste dû au prochain envoi public, y compris documentaire. Une borne absente ou sans lien d’ascendance suspend le calcul. Le déclenchement manuel pour une préversion explicite garde son fonctionnement.

Le paquet de production ne contient que les fichiers autorisés par [le constructeur](../tools/build_runtime.py). Les dossiers locaux et le module personnel en sont exclus.

## Preuves

La CI PR exécute les tests, valide la syntaxe des workflows, construit deux fois le runtime et compare les octets. La chaîne de livraison produit un lot Actions vérifié contenant `benchmark-runtime.tar.gz`, `release-decision.json`, `build-receipt.json` et `SHA256SUMS`. Le service de déploiement vérifie ensuite la provenance, l’intégrité et la santé de la version livrée.

## Exploitation active

Le workflow GitHub est commandé par les variables de dépôt `BENCHMARK_RELEASE_ENABLED` et `BENCHMARK_DEPLOY_ENABLED`. L’environnement GitHub `production` porte les secrets SSH nécessaires au seul job de déploiement. Les jobs de pull request n’utilisent ni cet environnement, ni le runner interne.

Après une fusion dans `main`, la décision SemVer, la release et le déploiement sont automatiques. Un déclenchement manuel reste disponible pour une préversion ou une reprise opérateur ; le SHA demandé doit toujours être le `main` courant.

Le dépôt, la CI et l’artefact ciblent la version de Python définie dans `.python-version`. La production possède un runtime applicatif isolé construit depuis `benchmark/requirements-runtime.lock`. Le service de déploiement refuse une release si l’empreinte de ce lock diffère de celle du runtime provisionné.

Le déploiement utilise un runner GitHub dédié portant le seul label `bench-deploy`. Un hook local refuse avant les étapes tout job qui ne provient pas du dépôt, de `main`, du workflow de release et d’un événement autorisé.

### Déployer depuis un fork

La CI d’une pull request peut fonctionner sur les runners hébergés par GitHub sans accès à l’environnement de déploiement du projet d’origine.

Pour publier et déployer depuis un fork, son propriétaire doit fournir son propre runner GitHub, sa propre cible, son environnement protégé et ses secrets. Un fork n’a accès ni au runner, ni aux secrets, ni à la production du projet d’origine. Le workflow doit être adapté à l’infrastructure du fork sans recopier une topologie ou des identifiants privés.

Le runner du fork doit télécharger l’artefact produit par la même exécution, vérifier `SHA256SUMS` et utiliser un accès restreint à sa propre cible. Le workflow reste rouge tant que le reçu terminal et les contrôles de santé ne concordent pas.

## Urgence manuelle

Utiliser le workflow opérateur d’urgence en mode `submit`, avec une transaction nouvelle et les identités exactes de l’artefact, du reçu de build et du service de déploiement. En cas d’interruption, utiliser `recover` avec la même transaction. Ne jamais lancer `execute` directement, réutiliser une transaction ambiguë, contourner l’autorisation de déploiement ou présenter `SUBMITTED` comme une livraison terminée. Seuls les états terminaux documentés constituent une fin vérifiée ; tout autre état reste à examiner.
