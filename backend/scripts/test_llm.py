"""Vérifie la configuration IA du .env sans envoyer aucune donnée d'étude.

Usage (depuis le dossier backend) :
    uv run python scripts/test_llm.py            # teste le fournisseur actif (LLM_PROVIDER)
    uv run python scripts/test_llm.py gemini     # teste Gemini même si un autre fournisseur est actif
    uv run python scripts/test_llm.py gemini --models   # liste aussi les modèles Gemini accessibles
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from app.ai.providers import _build_external_provider
from app.core.config import get_settings

GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"


def _list_gemini_models(api_key: str) -> None:
    resp = httpx.get(
        GEMINI_MODELS_URL,
        params={"pageSize": 200},
        headers={"x-goog-api-key": api_key},
        timeout=20,
    )
    if resp.status_code >= 400:
        print(f"  Liste des modèles impossible (HTTP {resp.status_code}) : {resp.text[:200]}")
        return
    names = [
        m["name"].removeprefix("models/")
        for m in resp.json().get("models", [])
        if "generateContent" in m.get("supportedGenerationMethods", []) and "gemini" in m["name"]
    ]
    print("  Modèles Gemini utilisables (GEMINI_MODEL=...) :")
    for name in sorted(names):
        print(f"    - {name}")


async def _probe(provider_name: str) -> int:
    settings = get_settings().model_copy(update={"llm_provider": provider_name})
    print(f"Fournisseur : {provider_name}")
    print(f"Modèle      : {settings.active_llm_model}")
    try:
        provider = _build_external_provider(settings)
    except ValueError as exc:
        print(f"ÉCHEC configuration : {exc}")
        return 1

    # Texte neutre et inventé : aucune donnée réelle ne quitte le serveur
    try:
        parsed = await provider._post_json(
            'Réponds uniquement en JSON : {"ok": true, "message": "<un mot>"}',
            "Test de connexion de l'outil de relecture.",
        )
    except Exception as exc:
        print(f"ÉCHEC appel : {exc}")
        return 1
    print(f"OK, réponse reçue : {parsed}")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    provider_name = args[0] if args else get_settings().llm_provider
    if provider_name == "mock":
        print("LLM_PROVIDER=mock : aucun appel externe à tester.")
        return 0
    code = asyncio.run(_probe(provider_name))
    if provider_name == "gemini" and "--models" in sys.argv:
        settings = get_settings()
        key = settings.gemini_key
        if key:
            _list_gemini_models(key)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
