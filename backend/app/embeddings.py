"""Local sentence-transformers embeddings (all-MiniLM-L6-v2) and cosine helper."""

from collections.abc import Sequence
import math
import threading

from app.config import get_settings

_model_lock = threading.Lock()
_cached_model = None
_cached_model_name: str | None = None


def get_embedding_model():
    """Load and cache the local SentenceTransformer model thread-safely."""
    global _cached_model, _cached_model_name
    model_name = get_settings().embedding_model
    with _model_lock:
        if _cached_model is None or _cached_model_name != model_name:
            from sentence_transformers import SentenceTransformer

            _cached_model = SentenceTransformer(model_name)
            _cached_model_name = model_name
        return _cached_model


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Compute L2-normalized 384-d embeddings for a batch of texts."""
    if not texts:
        return []
    model = get_embedding_model()
    vectors = model.encode(texts, normalize_embeddings=True, convert_to_numpy=True)
    return [vec.astype(float).tolist() for vec in vectors]


def embed_text(text: str) -> list[float]:
    """Compute a normalized embedding vector for a single string."""
    return embed_texts([text])[0]


def cosine_similarity(vec_a: Sequence[float] | None, vec_b: Sequence[float] | None) -> float:
    """Compute cosine similarity between two equal-length vectors in [-1.0, 1.0]."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(float(a) * float(b) for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(float(a) * float(a) for a in vec_a))
    norm_b = math.sqrt(sum(float(b) * float(b) for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (norm_a * norm_b)))
