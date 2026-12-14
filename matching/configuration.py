"""Runtime configuration for optional text and image match providers."""

from __future__ import annotations

import importlib
import os
from collections.abc import Callable, Mapping
from typing import Any

from .service import (
    CohereEmbeddingProvider,
    MatchingService,
    ResNet10ImageProvider,
    ScoreProvider,
)


DEFAULT_RESNET10_ENCODER_FACTORY = (
    "ebay_negotiation_agent.matching.resnet10_factory:build_encoder"
)


def matching_service_from_env(
    *,
    environ: Mapping[str, str] | None = None,
    cohere_provider_factory: Callable[[str, str], ScoreProvider] = CohereEmbeddingProvider,
    module_importer: Callable[[str], Any] = importlib.import_module,
) -> MatchingService:
    """Build Matching with configured providers, leaving model loads lazy.

    Cohere is enabled when ``COHERE_API_KEY`` is present. ResNet-10 defaults
    to the project's lazy factory; setting ``RESNET10_ENCODER_FACTORY`` to an
    empty value disables image embeddings, while a custom value uses the
    ``module.path:factory_name`` form.
    """

    values = os.environ if environ is None else environ
    semantic_provider = None
    cohere_api_key = values.get("COHERE_API_KEY", "").strip()
    if cohere_api_key:
        semantic_provider = cohere_provider_factory(
            cohere_api_key,
            values.get("COHERE_EMBED_MODEL", "embed-v4.0").strip() or "embed-v4.0",
        )

    image_provider = None
    factory_path = values.get(
        "RESNET10_ENCODER_FACTORY", DEFAULT_RESNET10_ENCODER_FACTORY
    ).strip()
    if factory_path:
        module_name, separator, factory_name = factory_path.partition(":")
        if not separator or not module_name or not factory_name:
            raise ValueError("RESNET10_ENCODER_FACTORY must use module.path:factory_name")
        factory = getattr(module_importer(module_name), factory_name)
        encoder = factory()
        if not callable(encoder):
            raise ValueError("Configured ResNet-10 factory must return a callable image encoder")
        image_provider = ResNet10ImageProvider(encoder)

    return MatchingService(
        semantic_provider=semantic_provider,
        image_provider=image_provider,
    )
