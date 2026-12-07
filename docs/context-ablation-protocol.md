---
style_gate: pass
---

# Protocole d'ablation de contexte en aveugle (profil de carte de tâche)

Ce profil applique le [gabarit de carte de tâche](task-template.md) pour évaluer si des instructions, règles ou skills ajoutées à une configuration améliorent réellement le résultat sur des tâches représentatives d'un dépôt, sans créer de source d'autorité concurrente.

## 1. Invariant de comparaison et manifeste fermé

Les configurations comparées ne diffèrent **que** par l'ensemble de texte destiné aux agents exposé dans le manifeste fermé du paquet :

- `A_full` : instructions racine complètes, règles et skills actuelles.
- `B_domain_only` : instructions limitées au domaine de la tâche.
- `C_minimal_root` : instructions racine minimales uniquement (zéro skill ni documentation supplémentaire).

Conformément à la section 3 de la carte de tâche, le manifeste de chaque bras déclare explicitement les fichiers avec les rôles `instructions` et `input`, sans découverte automatique cachée de Markdown hors manifeste. Chaque exécution démarre sur un worktree ou commit propre et isolé, avec **3 réplicats indépendants minimum par bras**.

## 2. Règle d'élagage pré-enregistrée (hors empreinte)

Avant tout appel candidat, le responsable de campagne consigne une règle de décision binaire dans le champ d'approbation hors empreinte :

- Écarter l'ensemble de texte le plus volumineux sauf si sa médiane bat l'ensemble le plus petit d'au moins **+2,0 points** sur la grille objective.
- Bloquer le maintien (`PRUNE_TO_SMALLER` ou `INCONCLUSIVE`) en cas de régression sur une erreur éliminatoire (sécurité, intégrité des données, fuite de secret ou rupture de contrat).

## 3. Audit de fuite et notation en aveugle

1. **Audit de fuite des traces** : distinguer les fichiers explicitement ouverts par le candidat pendant l'exécution des fichiers injectés passivement dans le contexte initial ; recenser les documents jamais ouverts.
2. **Sondes exécutables d'abord** : noter d'abord les artefacts construits et les diffs par des tests automatisés et vérifications statiques déterministes.
3. **Juge séparé en aveugle** : soumettre au juge uniquement les diffs et artefacts anonymisés (noms de branche, SHA de commit, notes d'agent et identifiants de condition `A_full`/`B_domain_only`/`C_minimal_root` retirés), par un modèle distinct des candidats.

## 4. Limite d'attribution et suite

La conclusion porte uniquement sur les cas, les réplicats, les configurations et la date de la campagne ; elle n'établit ni supériorité générale d'un modèle ni généralisation hors du dépôt testé. Toute classe d'échec récurrente identifiée pendant l'ablation doit être transformée en type, lint ou test exécutable plutôt qu'en nouvelle prose.
