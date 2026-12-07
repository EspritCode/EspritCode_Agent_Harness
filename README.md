# EspritCode Agent

<p align="center">
  <img src="assets/EspritCodeAgent.png" alt="EspritCode Agent" width="640">
</p>

**EspritCode Agent** est un agent IA open source, **auto-hébergé** et **multi-providers**, écrit en Python.
Il ne s'utilise plus dans un terminal plein écran : c'est un **service** qui tourne en continu et que vous
joignez depuis une **WebUI**, une **API compatible OpenAI**, **Telegram** ou votre propre code Python.

<p align="center"><img src="docs/img/webui-clair.png" width="820" alt="WebUI EspritCode Agent"></p>

Il lit et écrit des fichiers, exécute des commandes (avec votre confirmation), cherche sur le web, garde une
mémoire à long terme, lance des sous-agents et exécute des tâches planifiées.

> Architecture inspirée de [HKUDS/nanobot](https://github.com/HKUDS/nanobot) (MIT) : bus de messages, boucle
> d'agent, canaux, sessions, cron. Le code d'EspritCode Agent est une implémentation indépendante, plus petite.

## Ce qui a changé par rapport à l'ancien CLI

| Avant (`optimusai.py`)                   | Maintenant (paquet `optimusai/`)                                   |
|------------------------------------------|--------------------------------------------------------------------|
| Un fichier de 2300 lignes, TUI plein écran | Service asynchrone modulaire, aucune interface terminale           |
| Confirmation dans le terminal            | Confirmation **dans le chat** (« oui / non / toujours »)           |
| `requests` bloquant                      | `httpx` / `aiohttp` asynchrones, reprise sur erreurs 429/5xx       |
| Une seule session                        | Sessions persistantes par chat, compaction automatique             |
| —                                        | API OpenAI, WebSocket, WebUI, Telegram, cron, sous-agents, mémoire, plugins |

Conservés : les 14 providers, l'analyse de dépôt (REA), Spec Kit, `update_plan`, les skills `SKILL.md`,
le refus de lire les `.env`.

## Installation

```bash
git clone https://github.com/EspritCode/EspritCode_Agent_Harness.git
cd EspritCode_Agent_Harness
python -m venv venv && source venv/bin/activate     # Windows : venv\Scripts\activate
pip install -e .
cp .env.example .env                                # puis renseignez votre clé
optimusai --init                                    # écrit ~/.optimusai/config.json
optimusai                                           # démarre le service (équivalent : python -m optimusai)
```

Ouvrez ensuite **http://127.0.0.1:8765** pour la WebUI.

### Docker

```bash
cp .env.example .env
docker compose up -d
```

## Providers

| Provider | Clé (`.env`) | Provider | Clé (`.env`) |
|---|---|---|---|
| `ollama` | `OLLAMA_API_KEY` (optionnelle) | `deepseek` | `DEEPSEEK_API_KEY` |
| `llamacpp` | `LLAMACPP_API_KEY` (optionnelle) | `nvidia` | `NVIDIA_API_KEY` |
| `claude` | `ANTHROPIC_API_KEY` | `zai` | `ZAI_API_KEY` |
| `openai` | `OPENAI_API_KEY` | `openrouter` | `OPENROUTER_API_KEY` |
| `mistral` | `MISTRAL_API_KEY` | `groq` | `GROQ_API_KEY` |
| `gemini` | `GEMINI_API_KEY` | `xai` | `XAI_API_KEY` |
| `together` | `TOGETHER_API_KEY` | `unorouter` | `UNOROUTER_API_KEY` |
| `opencode` | `OPENCODE_API_KEY` | `freellmapi` | `FREELLMAPI_API_KEY` |
| `custom` | `CUSTOM_API_KEY` + `CUSTOM_BASE_URL` (vLLM, LM Studio, LiteLLM…) | | |

Choix : `OPTIMUSAI_PROVIDER=claude`, `OPTIMUSAI_MODEL=...` ou `agent.provider` / `agent.model` dans `config.json`.
- **OpenCode** : gateway payante multi-modèles (clé et crédits sur [opencode.ai](https://opencode.ai)). Modèle par défaut `deepseek-v4.1-flash` ; les modèles marqués « free » sont réservés par OpenCode à son propre client et peuvent être refusés ici. Ancienne adresse : `OPENCODE_BASE_URL=https://opencode.ai/zen/v1`.
- **FreeLLMAPI** : routeur [auto-hébergé](https://github.com/tashfeenahmed/freellmapi) qui mutualise des offres gratuites. Lancez-le d'abord (`http://localhost:3001`), copiez sa clé unifiée `freellmapi-…` dans `FREELLMAPI_API_KEY`. Modèles : `auto`, `auto:fast`, `auto:smart`, `fusion` ou un identifiant précis. Le projet le destine à un usage d'expérimentation personnelle ; vérifiez les conditions de chaque offre gratuite.

Chaque provider accepte `<NOM>_MODEL` et `<NOM>_BASE_URL`. Les modèles doivent supporter le *tool calling*.

## Canaux

### WebUI et WebSocket
`http://127.0.0.1:8765/` — interface web complète (clair / sombre, adaptée au mobile) :

- barre latérale : nouvelle conversation, recherche, historique des sessions, **Apps** (outils et canaux), **Skills**, **Réglages** ;
- zone de saisie : niveau d'accès (**Accès complet** / **Automatique** / **Confirmer les actions**), choix du provider et du modèle à chaud, dictée vocale, sélection d'un **projet** (sous-dossier du workspace, création incluse) ;
- plan en direct, activité des outils, cartes de confirmation avec boutons Autoriser / Toujours / Refuser.

Avec un jeton : `http://127.0.0.1:8765/?token=VOTRE_JETON`. L'interface s'appuie sur l'API `/api/*` (état, réglages, sessions, projets, skills, cron), protégée par le même jeton.
WebSocket : `ws://127.0.0.1:8765/ws` — envoyez `{"content": "..."}`, recevez `{"type": "final|progress|approval|notice", ...}`.

### API compatible OpenAI
```bash
curl http://127.0.0.1:8765/v1/chat/completions \
  -H "Authorization: Bearer $OPTIMUSAI_API_TOKEN" -H "X-Session-Id: projet-a" \
  -d '{"messages":[{"role":"user","content":"liste les fichiers du workspace"}]}'
```
Fonctionne avec `stream: true` et avec tout client OpenAI (`base_url="http://127.0.0.1:8765/v1"`).
Cette voie est **non interactive** : les commandes demandant confirmation y sont refusées, sauf si
`tools.approval` vaut `auto` ou `yolo`.

### Telegram
1. Créez un bot avec @BotFather, puis `TELEGRAM_BOT_TOKEN=...` dans `.env`.
2. Dans `config.json` : `"telegram": {"enabled": true, "allow_from": ["VOTRE_ID_NUMERIQUE"]}`.

`allow_from` vide = personne n'est autorisé (refus par défaut).

### Ajouter un canal
Sous-classez `optimusai.channels.BaseChannel` (`start`, `stop`, `send`) et exposez-la :
```toml
[project.entry-points."optimusai.channels"]
discord = "mon_paquet.discord:DiscordChannel"
```
Les outils s'ajoutent de la même façon via `optimusai.tools`.

## Sécurité

- **Approbations** (`tools.approval`) : `ask` (défaut) confirme commandes, installations et suppressions ;
  `auto` ne confirme que le dangereux ; `yolo` ne confirme rien, **sauf** `rm -rf /`, `mkfs`, `dd`, suppressions, etc.
- **Workspace** : `restrict_to_workspace` (défaut `true`) interdit tout accès hors de `~/.optimusai/workspace`. Ce projet est configuré avec `restrict_to_workspace: false` pour permettre l'action hors workspace.
- **Secrets** : les `.env` ne sont jamais lus ni écrits par l'agent ; les variables `*_API_KEY`, `*_TOKEN`, `*_SECRET`
  sont retirées de l'environnement des commandes lancées.
- **Web** : `web_fetch` refuse localhost, réseaux privés et métadonnées cloud (anti-SSRF), redirections revalidées.
- **Réseau** : l'API refuse de démarrer sur une adresse publique sans jeton (`OPTIMUSAI_API_TOKEN`).
- Le contenu web ou fichier est traité comme de la donnée, pas comme des instructions (consigne système).

Un agent qui exécute des commandes reste un outil puissant : exposez-le derrière un jeton ou un VPN, et préférez Docker.

## Fonctionnalités de l'agent

| Outil | Rôle |
|---|---|
| `read_file` `write_file` `edit_file` `list_dir` `create_dir` `delete_path` | fichiers (workspace) |
| `exec`, `install_app` | shell et paquets, avec approbation |
| `web_fetch`, `web_search` | web public |
| `analyze_repo` | reverse engineering d'un dépôt (URL ou dossier) |
| `update_plan` | liste d'étapes publiée en direct dans le chat |
| `remember` | mémoire à long terme (`workspace/memory/MEMORY.md`) |
| `cron` | tâches planifiées : intervalle, expression cron, exécution unique |
| `spawn` | sous-agent en arrière-plan |
| `use_skill` | charge une skill (`SKILL.md`) |

Le workspace (`~/.optimusai/workspace`) contient `AGENTS.md`, `SOUL.md`, `USER.md` (rechargés à chaque tour),
`memory/`, `skills/`, `sessions/`, `cron/`. Commandes de chat : `/new`, `/stop`, `/status`, `/help`.

Skills : un dossier `skills/<nom>/SKILL.md` avec en-tête `name` / `description`, dans le workspace,
`~/.optimusai/skills` ou livré avec le paquet.

## SDK Python

```python
import asyncio
from optimusai import Optimus

async def main():
    bot = Optimus.from_config(provider="claude", approval="auto")
    print(await bot.run("crée un dossier demo avec un serveur Flask", session="projet-a"))
    await bot.aclose()

asyncio.run(main())
```

## Développement

```bash
pip install -e ".[dev]"
pytest
```

## Licence

MIT — voir [LICENSE](LICENSE). Inspiré de nanobot (MIT, © HKUDS) ; voir [NOTICE.md](NOTICE.md).
