# EspritCode Agent

<p align="center">
  <img src="docs/img/webui-clair.png" alt="EspritCode Agent WebUI Clair" width="48%"/>
  <img src="docs/img/webui-dark.png" alt="EspritCode Agent WebUI Sombre" width="48%"/>
</p>
<p align="center">
  <img src="docs/img/webui-sombre.png" alt="EspritCode Agent WebUI Sombre" width="48%"/>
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