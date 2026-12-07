"""Lanceur du service : `python -m optimusai` (ou la commande `optimusai`).

Ce n'est pas un CLI interactif : il démarre la passerelle (API, WebUI, Telegram, cron)
d'après config.json / .env, puis tourne jusqu'à Ctrl+C. Tout le reste se passe dans les canaux.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from . import __version__
from .config import CONFIG_FILE, Config, load_config
from .providers import ProviderError


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="optimusai", description="Démarre le service EspritCode Agent.")
    ap.add_argument("--config", help=f"fichier de configuration (défaut : {CONFIG_FILE})")
    ap.add_argument("--init", action="store_true", help="écrit une config.json par défaut puis quitte")
    ap.add_argument("--version", action="version", version=f"optimusai {__version__}")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")
    if args.init:
        path = CONFIG_FILE if not args.config else __import__("pathlib").Path(args.config)
        if path.exists():
            print(f"{path} existe déjà : rien n'a été modifié.")
            return 1
        print(f"Configuration écrite : {Config().save(path)}")
        return 0

    from .gateway import Gateway
    try:
        gw = Gateway(load_config(args.config))
    except ProviderError as e:
        print(f"Configuration : {e}", file=sys.stderr)
        return 2
    try:
        asyncio.run(gw.run_forever())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
