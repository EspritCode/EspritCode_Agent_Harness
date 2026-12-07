"""EspritCode Agent — agent open source, auto-hébergé, multi-providers."""
from .config import Config, load_config
from .sdk import Optimus

__version__ = "1.0.0"
__all__ = ["Optimus", "Config", "load_config", "__version__"]


def __getattr__(name: str):  # import paresseux : évite de charger aiohttp pour le seul SDK
    if name == "Gateway":
        from .gateway import Gateway
        return Gateway
    raise AttributeError(name)
