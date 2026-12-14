"""Local all-MiniLM-L6-v2 embeddings (sentence-transformers or ONNX fastembed) & cosine."""

from collections.abc import Sequence
import math
import os
import threading

from app.config import get_settings

_model_lock = threading.Lock()
_cached_model = None
_cached_backend: str | None = None
_cached_model_name: str | None = None


def _normalize(vec: Sequence[float]) -> list[float]:
    floats = [float(x) for x in vec]
    norm = math.sqrt(sum(x * x for x in floats))
    if norm == 0.0:
        return floats
    return [x / norm for x in floats]


def _resolve_backend(preferred: str) -> str:
    if preferred in ("sentence_transformers", "fastembed"):
        return preferred
    try:
        import sentence_transformers  # noqa: F401

        return "sentence_transformers"
    except ImportError:
        return "fastembed"


def get_embedding_model() -> tuple[str, object]:
    """Load and cache the configured local all-MiniLM-L6-v2 backend thread-safely."""
    global _cached_model, _cached_backend, _cached_model_name
    settings = get_settings()
    model_name = settings.embedding_model
    backend = _resolve_backend(settings.embedding_backend)

    with _model_lock:
        if (
            _cached_model is None
            or _cached_backend != backend
            or _cached_model_name != model_name
        ):
            if backend == "sentence_transformers":
                from sentence_transformers import SentenceTransformer

                _cached_model = SentenceTransformer(model_name)
            else:
                from fastembed import TextEmbedding

                fe_name = model_name if "/" in model_name else f"sentence-transformers/{model_name}"
                cache_dir = os.getenv("FASTEMBED_CACHE_PATH") or None
                kwargs = {"cache_dir": cache_dir} if cache_dir else {}
                _cached_model = TextEmbedding(model_name=fe_name, **kwargs)
            _cached_backend = backend
            _cached_model_name = model_name
        return _cached_backend, _cached_model


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Compute L2-normalized 384-d embeddings for a batch of texts."""
    if not texts:
        return []
    backend, model = get_embedding_model()
    if backend == "sentence_transformers":
        vectors = model.encode(texts, normalize_embeddings=True, convert_to_numpy=True)
        return [vec.astype(float).tolist() for vec in vectors]
    return [_normalize(vec) for vec in model.embed(texts)]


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
