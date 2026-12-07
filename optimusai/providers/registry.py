"""Catalogue des providers et fabrique."""
from __future__ import annotations

import os
from typing import Any

from ..config import Config
from .anthropic import AnthropicProvider
from .base import LLMProvider, ProviderError
from .openai_compat import OpenAICompatProvider

# kind: "openai" (API compatible OpenAI) ou "anthropic" (API native)
# key_required: False pour les serveurs locaux
PROVIDERS: dict[str, dict[str, Any]] = {
    "ollama": {"kind": "openai", "base_url": "http://localhost:11434/v1", "key_env": "OLLAMA_API_KEY",
               "key_required": False, "model": "qwen2.5-coder:7b", "env": "OLLAMA", "local": True},
    "llamacpp": {"kind": "openai", "base_url": "http://localhost:8080/v1", "key_env": "LLAMACPP_API_KEY",
                 "key_required": False, "model": "local", "env": "LLAMACPP", "local": True},
    "mistral": {"kind": "openai", "base_url": "https://api.mistral.ai/v1", "key_env": "MISTRAL_API_KEY",
                "model": "codestral-latest", "env": "MISTRAL"},
    "openai": {"kind": "openai", "base_url": "https://api.openai.com/v1", "key_env": "OPENAI_API_KEY",
               "model": "gpt-4o", "env": "OPENAI"},
    "gemini": {"kind": "openai", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "key_env": "GEMINI_API_KEY", "model": "gemini-2.0-flash", "env": "GEMINI"},
    "deepseek": {"kind": "openai", "base_url": "https://api.deepseek.com/v1", "key_env": "DEEPSEEK_API_KEY",
                 "model": "deepseek-chat", "env": "DEEPSEEK"},
    "nvidia": {"kind": "openai", "base_url": "https://integrate.api.nvidia.com/v1", "key_env": "NVIDIA_API_KEY",
               "model": "meta/llama-3.1-70b-instruct", "env": "NVIDIA"},
    "zai": {"kind": "openai", "base_url": "https://api.z.ai/api/paas/v4", "key_env": "ZAI_API_KEY",
            "model": "glm-4.6", "env": "ZAI"},
    "openrouter": {"kind": "openai", "base_url": "https://openrouter.ai/api/v1", "key_env": "OPENROUTER_API_KEY",
                   "model": "anthropic/claude-sonnet-4.5", "env": "OPENROUTER"},
    "unorouter": {"kind": "openai", "base_url": "https://api.unorouter.com/v1", "key_env": "UNOROUTER_API_KEY",
                  "model": "gpt-4o", "env": "UNOROUTER"},
    "groq": {"kind": "openai", "base_url": "https://api.groq.com/openai/v1", "key_env": "GROQ_API_KEY",
             "model": "llama-3.3-70b-versatile", "env": "GROQ"},
    "xai": {"kind": "openai", "base_url": "https://api.x.ai/v1", "key_env": "XAI_API_KEY",
            "model": "grok-4", "env": "XAI"},
    "together": {"kind": "openai", "base_url": "https://api.together.xyz/v1", "key_env": "TOGETHER_API_KEY",
                 "model": "meta-llama/Llama-3.3-70B-Instruct-Turbo", "env": "TOGETHER"},
    "claude": {"kind": "anthropic", "base_url": "https://api.anthropic.com/v1", "key_env": "ANTHROPIC_API_KEY",
               "model": "claude-sonnet-4-5", "env": "ANTHROPIC"},
    # OpenCode (Zen) : passerelle payante multi-modèles. Les modèles « free » sont réservés au client OpenCode.
    # Ancienne adresse encore valable : OPENCODE_BASE_URL=https://opencode.ai/zen/v1
    "opencode": {"kind": "openai", "base_url": "https://opencode.ai/inference/openai/v1",
                 "models_url": "https://opencode.ai/inference/v1/models", "key_env": "OPENCODE_API_KEY",
                 "model": "deepseek-v4.1-flash", "env": "OPENCODE"},
    # FreeLLMAPI : routeur auto-hébergé qui mutualise des offres gratuites (github.com/tashfeenahmed/freellmapi)
    # Clé unifiée « freellmapi-… » affichée dans le tableau de bord ; modèles : auto, auto:fast, auto:smart, fusion...
    "freellmapi": {"kind": "openai", "base_url": "http://localhost:3001/v1", "key_env": "FREELLMAPI_API_KEY",
                   "key_env_aliases": ["FREELMAPI_API_KEY"], "model": "auto", "env": "FREELLMAPI", "local": True},
    # Serveur quelconque compatible OpenAI (vLLM, LM Studio, LiteLLM...) : base_url obligatoire
    "custom": {"kind": "openai", "base_url": "", "key_env": "CUSTOM_API_KEY", "key_required": False,
               "model": "default", "env": "CUSTOM"},
}


def make_provider(config: Config, name: str | None = None, model: str | None = None) -> LLMProvider:
    """Construit le provider. Priorité : config.json > variables d'environnement > défauts."""
    name = name or config.agent["provider"]
    if name not in PROVIDERS:
        raise ProviderError(f"Provider inconnu : {name}. Disponibles : {', '.join(PROVIDERS)}")
    spec = PROVIDERS[name]
    over = config.providers.get(name, {})
    prefix = spec["env"]
    api_key = over.get("api_key") or os.environ.get(spec["key_env"])
    if not api_key:
        api_key = next((os.environ[a] for a in spec.get("key_env_aliases", []) if os.environ.get(a)), None)
    base_url = over.get("base_url") or os.environ.get(f"{prefix}_BASE_URL") or spec["base_url"]
    model = (model or (config.agent.get("model") if name == config.agent["provider"] else None)
             or over.get("model") or os.environ.get(f"{prefix}_MODEL") or spec["model"])
    if spec.get("key_required", True) and not api_key:
        raise ProviderError(f"Clé API manquante pour {name} : définissez {spec['key_env']} "
                            f"(.env, environnement) ou providers.{name}.api_key dans config.json.")
    if not base_url:
        raise ProviderError(f"base_url requise pour le provider {name}.")
    cls = AnthropicProvider if spec["kind"] == "anthropic" else OpenAICompatProvider
    p = cls(api_key=api_key, base_url=base_url, model=model)
    p.name = name
    if spec["kind"] == "openai":
        p.models_url = over.get("models_url") or os.environ.get(f"{prefix}_MODELS_URL") or spec.get("models_url")
    return p
