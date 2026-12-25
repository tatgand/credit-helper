"""Адаптер Search для LangGraph."""
from functools import cached_property
import logging
from pathlib import Path

import numpy as np

from ..contracts import DATA, Passage
from ..routing import normal
from . import index
from .documents import checksums, data_root, parse, sources
from .embeddings import Berta, DIM
from .ranking import rank, terms

logger = logging.getLogger(__name__)


class HybridSearch:
    def __init__(self, root: Path | None = None, folder: Path | None = None, encoder=None):
        self.root = data_root(root)
        self.folder = folder or (DATA if root is None else self.root) / "rag_index"
        self.encoder = encoder or Berta()
        self.mode = "uninitialized"
        self.reason = ""

    @cached_property
    def corpus(self):
        files = sources(self.root)
        sections = parse(files)
        return sections, index.lexical(sections), checksums(files)

    @cached_property
    def matrix(self):
        sections, _, fingerprints = self.corpus
        return index.load(self.folder, fingerprints, sections)

    def semantic(self, query):
        vectors, rows = self.matrix
        vector = self.encoder.query(query)
        if vector.shape != (DIM,) or not np.isclose(np.linalg.norm(vector), 1, atol=1e-4):
            raise ValueError("Некорректный вектор запроса")
        scores = np.full(len(self.corpus[0]), -np.inf)
        np.maximum.at(scores, rows, vectors @ vector)
        return scores

    def search(self, query: str) -> list[Passage]:
        sections, bm25, _ = self.corpus
        q = normal(query)
        words, names = terms(q, sections)
        if not words:
            self.mode, self.reason = "empty", ""
            return []
        lexical = bm25.get_scores(words)
        try:
            semantic = self.semantic(query)
            self.mode, self.reason = "hybrid", ""
        except Exception as exc:
            # Сбой изолирован в векторной ветви. Ошибки регламентов обрабатывает граф.
            reason = type(exc).__name__
            if self.mode != "bm25" or self.reason != reason:
                logger.warning("Векторный поиск недоступен, переход на BM25 (%s)", reason)
            self.mode, self.reason = "bm25", reason
            semantic = None
        return [Passage(ref=s.ref, text=s.text)
                for s in rank(sections, q, words, names, lexical, semantic)]
