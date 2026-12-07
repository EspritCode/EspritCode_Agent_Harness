---
name: spec-kit
description: Workflow Spec Kit (constitution, spec, plan, tâches) pour les projets de taille moyenne ou grande.
---
# Spec Kit

Pour un projet qui dépasse quelques fichiers, structure le travail avant de coder.

1. Crée le dossier `.specify/` dans le projet avec `create_dir`.
2. Écris avec `write_file` :
   - `.specify/constitution.md` : principes (qualité, tests, simplicité, contraintes).
   - `.specify/spec.md` : description, user stories, critères d'acceptation.
   - `.specify/plan.md` : architecture, stack, risques.
   - `.specify/tasks.md` : liste de tâches `- [ ] T001 ...`, ordonnées et petites.
3. Publie le plan avec `update_plan`, puis exécute les tâches une à une en cochant `tasks.md`.
4. Lance les tests après chaque tâche significative.
