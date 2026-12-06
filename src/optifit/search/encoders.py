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


class OnnxMiniLMEncoder:
    """The same all-MiniLM-L6-v2, run with ONNX Runtime instead of PyTorch.

    Gives the same vectors (cosine > 0.9999 to the PyTorch ones, so it keeps the
    stored index and its name), but starts in seconds and needs about a third of
    the memory: importing PyTorch alone takes minutes on a 0.1-CPU server. Uses the
    ONNX export that the model's own Hub repository publishes (onnx/model.onnx).
    """

    name = MODEL_NAME
    MAX_TOKENS = 256  # the model's max_seq_length

    def __init__(self) -> None:
        self._session = self._tokenizer = None
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if self._session is None:
                import onnxruntime as ort
                from huggingface_hub import hf_hub_download
                from tokenizers import Tokenizer

                def get(name):
                    try:  # the copy baked into the image, without asking the Hub
                        return hf_hub_download(MODEL_NAME, name, local_files_only=True)
                    except Exception:
                        return hf_hub_download(MODEL_NAME, name)

                tok = Tokenizer.from_file(get("tokenizer.json"))
                tok.enable_truncation(self.MAX_TOKENS)
                tok.enable_padding()
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = int(os.environ.get("OMP_NUM_THREADS", 0) or 0)
                self._session = ort.InferenceSession(get("onnx/model.onnx"), opts,
                                                     providers=["CPUExecutionProvider"])
                self._inputs = {i.name for i in self._session.get_inputs()}
                self._tokenizer = tok
        return self._session

    def encode(self, texts: list[str], batch_size: int = 64) -> np.ndarray:
        """One 384-number, length-1 vector per text, as sentence-transformers makes it."""
        session = self.load()
        batches = []
        for start in range(0, len(texts), batch_size):
            # 1. Text -> token ids. Shorter texts are padded; attention_mask is 1 for
            #    real tokens and 0 for padding.
            encoded = self._tokenizer.encode_batch(list(texts[start:start + batch_size]))
            ids = np.array([e.ids for e in encoded], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask,
                    "token_type_ids": np.zeros_like(ids)}
            # 2. The model gives one vector per token (only the inputs it asks for are sent).
            hidden = session.run(None, {k: v for k, v in feed.items() if k in self._inputs})[0]
            # 3. Mean pooling: average the vectors of the real tokens, ignoring padding.
            real = mask[..., None].astype(np.float32)
            vectors = (hidden * real).sum(1) / np.clip(real.sum(1), 1e-9, None)
            # 4. Scale each vector to length 1, so a dot product is the cosine similarity.
            lengths = np.clip(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12, None)
            batches.append(vectors / lengths)
        if not batches:
            return np.zeros((0, DIM), np.float32)
        return np.vstack(batches).astype(np.float32)


def default_encoder():
    """The encoder named by OPTIFIT_ENCODER: minilm (PyTorch, default), onnx (the same
    model on ONNX Runtime, used by the Docker image) or hashing; falls back to hashing."""
    choice = os.environ.get("OPTIFIT_ENCODER", "minilm").lower()
    if choice == "hashing":
        return HashingEncoder()
    enc = OnnxMiniLMEncoder() if choice == "onnx" else MiniLMEncoder()
    try:
        enc.load()
        return enc
    except Exception as exc:  # offline, missing package ...
        log.warning("Could not load %s (%s); using the hashing encoder.", MODEL_NAME, exc)
        return HashingEncoder()
