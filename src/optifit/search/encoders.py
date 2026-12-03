"""Text encoders for the semantic search.

``MiniLMEncoder`` wraps sentence-transformers ``all-MiniLM-L6-v2`` (384-d,
normalised). ``HashingEncoder`` is a small dependency-free bag-of-words
encoder used by the tests and as a fallback when the model cannot be loaded
(e.g. offline on first run). Pick one with ``OPTIFIT_ENCODER=minilm|hashing``.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading

import numpy as np

log = logging.getLogger(__name__)

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DIM = 384


class HashingEncoder:
    """Hashes words and word pairs into a fixed-size, L2-normalised vector."""

    name = "hashing-384"

    def encode(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for i, text in enumerate(texts):
            words = re.findall(r"[a-z0-9]+", text.lower())
            for tok in words + [a + "_" + b for a, b in zip(words, words[1:])]:
                h = int.from_bytes(hashlib.md5(tok.encode()).digest()[:4], "little")
                out[i, h % DIM] += 1.0 if (h >> 31) & 1 else -1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)


class MiniLMEncoder:
    """sentence-transformers all-MiniLM-L6-v2, loaded on first use (thread-safe)."""

    name = MODEL_NAME

    def __init__(self) -> None:
        self._model = None
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if self._model is None:
                for name in ("httpx", "huggingface_hub", "sentence_transformers"):
                    logging.getLogger(name).setLevel(logging.WARNING)
                from sentence_transformers import SentenceTransformer
                try:  # use the cached copy without asking the Hub
                    self._model = SentenceTransformer(MODEL_NAME, device="cpu",
                                                      local_files_only=True)
                except Exception:
                    self._model = SentenceTransformer(MODEL_NAME, device="cpu")
        return self._model

    def encode(self, texts: list[str]) -> np.ndarray:
        model = self.load()
        return np.asarray(model.encode(texts, batch_size=64, normalize_embeddings=True,
                                       show_progress_bar=False), dtype=np.float32)


def default_encoder():
    """The encoder named by OPTIFIT_ENCODER (default MiniLM, falling back to hashing)."""
    choice = os.environ.get("OPTIFIT_ENCODER", "minilm").lower()
    if choice == "hashing":
        return HashingEncoder()
    enc = MiniLMEncoder()
    try:
        enc.load()
        return enc
    except Exception as exc:  # offline, missing package ...
        log.warning("Could not load %s (%s); using the hashing encoder.", MODEL_NAME, exc)
        return HashingEncoder()
