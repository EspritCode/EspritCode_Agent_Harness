---
name: repo-analysis
description: Comprendre ou reproduire un dépôt existant (reverse engineering) avant de le modifier.
---
# Analyse de dépôt (REA)

1. Appelle `analyze_repo` avec l'URL GitHub ou le dossier local.
2. Lis avec `read_file` les points d'entrée et manifestes signalés dans le rapport.
3. Décris : objectif, architecture, modules clés, dépendances, commandes de build/test.
4. Pour reproduire ou adapter le projet, propose un plan (`update_plan`) avant d'écrire du code.
5. N'importe jamais de code sans vérifier sa licence ; cite la source.
