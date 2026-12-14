"""Matching service boundary for user-to-listing relevance ranking."""

from .configuration import matching_service_from_env
from .service import (
    BM25Provider,
    CohereEmbeddingProvider,
    MatchEvidence,
    MatchContext,
    MatchResult,
    MatchingService,
    ResNet10ImageProvider,
    reciprocal_rank_fusion,
)

__all__ = [
    "BM25Provider",
    "CohereEmbeddingProvider",
    "MatchEvidence",
    "MatchContext",
    "MatchResult",
    "MatchingService",
    "ResNet10ImageProvider",
    "reciprocal_rank_fusion",
    "matching_service_from_env",
]
