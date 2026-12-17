"""Hybrid relevance ranking for hydrated eBay search results.

The service deliberately keeps the retrieval providers behind small interfaces.
That lets us test ranking deterministically without network calls or model
weights, while making Cohere and ResNet-10 replaceable at runtime.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import logging
import math
import re
from typing import TYPE_CHECKING, Callable, Protocol, Sequence
from urllib.request import Request, urlopen

if TYPE_CHECKING:
    from ebay_negotiation_agent.search.models import SearchListing


TOKEN_RE = re.compile(r"[a-z0-9]+")
logger = logging.getLogger(__name__)
MATCHING_PROVIDER_WEIGHTS = {
    "bm25": 0.25,
    "embedding": 0.25,
    "resnet": 0.50,
}


def tokenize(text: str) -> list[str]:
    """Tokenize text consistently for BM25 and evidence generation."""

    return TOKEN_RE.findall(text.lower())


def listing_text(listing: "SearchListing") -> str:
    """Build the searchable text representation of one listing."""

    parts = [
        listing.title,
        listing.short_description or "",
        listing.description or "",
        listing.condition or "",
        *listing.buying_options,
    ]
    parts.extend(f"{key} {value}" for key, value in listing.aspects.items())
    metadata = listing.listing_metadata
    condition_description = metadata.get("condition_description")
    if condition_description:
        parts.append(str(condition_description))
    for category in metadata.get("categories", ()):
        if isinstance(category, dict) and category.get("category_name"):
            parts.append(str(category["category_name"]))
    product = metadata.get("product")
    if isinstance(product, dict):
        parts.extend(
            str(product[field])
            for field in ("title", "brand", "mpn")
            if product.get(field)
        )
    if listing.size_normalization:
        for key in ("original_value", "normalized_value"):
            value = listing.size_normalization.get(key)
            if value:
                parts.append(str(value))
    return " ".join(part for part in parts if part)


@dataclass(frozen=True)
class RankedItem:
    item_id: str
    score: float
    rank: int


@dataclass(frozen=True)
class MatchEvidence:
    bm25_rank: int | None
    embedding_rank: int | None
    resnet_rank: int | None
    bm25_score: float | None
    embedding_score: float | None
    resnet_score: float | None
    rrf_score: float
    matched_terms: tuple[str, ...] = ()
    ranking_version: str = "matching-rrf-v2"


@dataclass(frozen=True)
class MatchResult:
    listing: "SearchListing"
    raw_score: float  # Unnormalized RRF score for downstream calculations.
    match_score: float  # Public score from 0 to 100.
    match_label: str
    evidence: MatchEvidence


@dataclass(frozen=True)
class MatchContext:
    """Structured search preferences added to lexical matching evidence."""

    size: str | None = None
    brand: str | None = None
    color: str | None = None
    condition: str | None = None
    gender: str | None = None
    keywords: tuple[str, ...] = ()

    def query_terms(self) -> tuple[str, ...]:
        terms = [
            self.size,
            self.brand,
            self.color,
            self.condition,
            self.gender,
            *self.keywords,
        ]
        return tuple(value for value in terms if value and value.strip())


class ScoreProvider(Protocol):
    def score(self, query: str, listings: Sequence["SearchListing"]) -> dict[str, float]:
        """Return a higher-is-better score for each candidate it can score."""


class ImageScoreProvider(Protocol):
    def score(
        self, query_image: bytes, listings: Sequence["SearchListing"]
    ) -> dict[str, float]:
        """Return a higher-is-better visual similarity score per candidate."""


class BM25Provider:
    """Small dependency-free BM25 implementation for the candidate set."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b

    def score(self, query: str, listings: Sequence["SearchListing"]) -> dict[str, float]:
        query_terms = tokenize(query)
        documents = [tokenize(listing_text(listing)) for listing in listings]
        if not documents or not query_terms:
            return {}

        average_length = sum(map(len, documents)) / len(documents) or 1.0
        document_frequency = Counter(
            term for document in documents for term in set(document)
        )
        scores: dict[str, float] = {}
        for listing, document in zip(listings, documents):
            frequencies = Counter(document)
            score = 0.0
            for term in query_terms:
                frequency = frequencies.get(term, 0)
                if not frequency:
                    continue
                df = document_frequency[term]
                idf = math.log(1.0 + (len(documents) - df + 0.5) / (df + 0.5))
                length_norm = 1.0 - self.b + self.b * len(document) / average_length
                score += idf * (frequency * (self.k1 + 1)) / (
                    frequency + self.k1 * length_norm
                )
            scores[listing.item_id] = score
        return scores


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left or not right:
        return 0.0
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return 0.0
    return sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)


class CohereEmbeddingProvider:
    """Cohere semantic scorer using query/document embedding input types."""

    def __init__(self, api_key: str, model: str = "embed-v4.0", client: object | None = None) -> None:
        if not api_key:
            raise ValueError("COHERE_API_KEY is required")
        self.model = model
        if client is not None:
            self.client = client
            return
        try:
            import cohere  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError("Install the cohere package to use semantic matching") from exc
        self.client = cohere.ClientV2(api_key=api_key)

    @staticmethod
    def _vectors(response: object) -> list[list[float]]:
        embeddings = getattr(response, "embeddings", None)
        vectors = getattr(embeddings, "float", None)
        if vectors is None and isinstance(embeddings, dict):
            vectors = embeddings.get("float")
        if vectors is None:
            raise RuntimeError("Cohere response did not contain float embeddings")
        return [list(vector) for vector in vectors]

    def _embed(self, texts: Sequence[str], input_type: str) -> list[list[float]]:
        response = self.client.embed(
            model=self.model,
            inputs=list(texts),
            input_type=input_type,
            embedding_types=["float"],
        )
        return self._vectors(response)

    def score(self, query: str, listings: Sequence["SearchListing"]) -> dict[str, float]:
        if not listings:
            return {}
        query_vector = self._embed([query], "search_query")[0]
        document_vectors = self._embed(
            [listing_text(listing) for listing in listings], "search_document"
        )
        if len(document_vectors) != len(listings):
            raise RuntimeError("Cohere returned a different number of document embeddings than listings")
        return {
            listing.item_id: cosine_similarity(query_vector, vector)
            for listing, vector in zip(listings, document_vectors)
        }


class ResNet10ImageProvider:
    """Adapter for an injected open-source ResNet-10 image encoder.

    ``model`` should return a numeric feature vector for preprocessed image
    bytes. The model and preprocessing are injected so the checkpoint can be
    selected/configured without coupling the matching service to a particular
    PyTorch distribution or checkpoint format.
    """

    def __init__(
        self,
        model: Callable[[bytes], Sequence[float]],
        image_loader: Callable[[str], bytes] | None = None,
    ) -> None:
        self.model = model
        self.image_loader = image_loader or self._load_image

    @staticmethod
    def _load_image(url: str) -> bytes:
        request = Request(url, headers={"User-Agent": "ebay-negotiation-agent/1.0"})
        with urlopen(request, timeout=10) as response:  # nosec B310: eBay image URLs
            return response.read()

    def score(self, query_image: bytes, listings: Sequence["SearchListing"]) -> dict[str, float]:
        query_vector = self.model(query_image)
        scores: dict[str, float] = {}
        for listing in listings:
            if not listing.image_urls:
                continue
            try:
                image_vector = self.model(self.image_loader(listing.image_urls[0]))
            except Exception:
                # A missing/dead image should remove only this signal, not the listing.
                continue
            scores[listing.item_id] = cosine_similarity(query_vector, image_vector)
        return scores


def rank_scores(scores: dict[str, float]) -> list[RankedItem]:
    # Zero and negative similarities do not provide positive evidence and must
    # not earn an RRF contribution merely by being present in a provider map.
    ordered = sorted(
        (
            (item_id, float(score))
            for item_id, score in scores.items()
            if isinstance(score, (int, float)) and math.isfinite(score) and score > 0
        ),
        key=lambda item: (-item[1], item[0]),
    )
    return [RankedItem(item_id=item_id, score=score, rank=index) for index, (item_id, score) in enumerate(ordered, 1)]


def reciprocal_rank_fusion(
    rankings: dict[str, Sequence[RankedItem]],
    k: int = 60,
    weights: dict[str, float] | None = None,
) -> dict[str, float]:
    """Combine ranked lists with weighted reciprocal rank fusion."""

    fused: dict[str, float] = {}
    for name, ranking in rankings.items():
        weight = 1.0 if weights is None else weights.get(name, 1.0)
        for item in ranking:
            fused[item.item_id] = fused.get(item.item_id, 0.0) + weight / (k + item.rank)
    return fused


class MatchingService:
    """Rank visual-search candidates using BM25, embeddings, and ResNet-10."""

    def __init__(
        self,
        semantic_provider: ScoreProvider | None = None,
        image_provider: ImageScoreProvider | None = None,
        rrf_k: int = 60,
    ) -> None:
        self.bm25_provider = BM25Provider()
        self.semantic_provider = semantic_provider
        self.image_provider = image_provider
        self.rrf_k = rrf_k

    def rank(
        self,
        query: str,
        listings: Sequence["SearchListing"],
        query_image: bytes | None = None,
        *,
        semantic_query: str | None = None,
        context: MatchContext | None = None,
    ) -> list[MatchResult]:
        unique_listings: list["SearchListing"] = []
        seen_item_ids: set[str] = set()
        for listing in listings:
            if listing.item_id not in seen_item_ids:
                unique_listings.append(listing)
                seen_item_ids.add(listing.item_id)
        listings = unique_listings
        if not listings:
            return []

        contextual_query = " ".join((query, *(context.query_terms() if context else ()))).strip()
        provider_scores: dict[str, dict[str, float]] = {
            "bm25": self.bm25_provider.score(contextual_query, listings)
        }
        semantic_text = query if semantic_query is None else semantic_query
        if self.semantic_provider is not None and semantic_text.strip():
            try:
                provider_scores["embedding"] = self.semantic_provider.score(semantic_text, listings)
            except Exception:
                logger.warning("Cohere scoring failed; continuing with available match signals")
        if query_image is not None and self.image_provider is not None:
            try:
                provider_scores["resnet"] = self.image_provider.score(query_image, listings)
            except Exception:
                logger.warning("Image scoring failed; continuing with available match signals")

        provider_rankings = {
            name: rank_scores(scores) for name, scores in provider_scores.items()
        }
        fused = reciprocal_rank_fusion(
            provider_rankings,
            k=self.rrf_k,
            weights=MATCHING_PROVIDER_WEIGHTS,
        )
        max_score = max(fused.values(), default=0.0)
        ranks = {
            name: {item.item_id: item.rank for item in ranking}
            for name, ranking in provider_rankings.items()
        }
        scores = {
            name: {item.item_id: item.score for item in ranking}
            for name, ranking in provider_rankings.items()
        }
        ordered = sorted(listings, key=lambda listing: (-fused.get(listing.item_id, 0.0), listing.item_id))
        results: list[MatchResult] = []
        for listing in ordered:
            rrf_score = fused.get(listing.item_id, 0.0)
            evidence = MatchEvidence(
                bm25_rank=ranks.get("bm25", {}).get(listing.item_id),
                embedding_rank=ranks.get("embedding", {}).get(listing.item_id),
                resnet_rank=ranks.get("resnet", {}).get(listing.item_id),
                bm25_score=scores.get("bm25", {}).get(listing.item_id),
                embedding_score=scores.get("embedding", {}).get(listing.item_id),
                resnet_score=scores.get("resnet", {}).get(listing.item_id),
                rrf_score=rrf_score,
                matched_terms=tuple(
                    sorted(set(tokenize(contextual_query)) & set(tokenize(listing_text(listing))))
                ),
            )
            normalized = rrf_score / max_score if max_score else 0.0
            label = "STRONG_MATCH" if normalized >= 0.67 else "POSSIBLE_MATCH" if normalized >= 0.34 else "WEAK_MATCH"
            results.append(
                MatchResult(
                    listing=listing,
                    raw_score=rrf_score,
                    match_score=normalized * 100.0,
                    match_label=label,
                    evidence=evidence,
                )
            )
        return results
