"""Subject-aware ranking for natural CIAR replay evidence (default since 2026-12-03).

The earlier overlap ranker (``rank_replay_facts``, ``YAAM_CIAR_REPLAY_RANKING=overlap``) (``rank_replay_facts``) counts query words shared with
fact content, so facts that repeat the subject's name crowd out first-person
facts that carry the answer. This ranker treats capitalised subject names as
non-discriminating and scores facts on the remaining attribute terms.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Awaitable, Callable, Sequence

from src.memory.models import Fact
from src.memory.services.ciar_replay import QUERY_STOP_WORDS, rank_replay_facts

REPLAY_RANKING_ENV = "YAAM_CIAR_REPLAY_RANKING"
REPLAY_RANKING_MODES = frozenset({"overlap", "subject_aware", "semantic", "hybrid"})
#: Modes that need an embedding provider (YAAM-REQ-0041, opt-in).
EMBEDDING_RANKING_MODES = frozenset({"semantic", "hybrid"})
#: Reciprocal-rank-fusion constant (Cormack et al., 2009).
RRF_K = 60
#: Query instruction for Qwen3 embedding models; documents are embedded without one.
EMBEDDING_QUERY_INSTRUCTION = (
    "Instruct: Given a question about a person, retrieve the memory records that answer it\nQuery: "
)

Embedder = Callable[[list[str]], Awaitable[list[list[float]]]]

_WORD = re.compile(r"[^\W_]{3,}")
_CAPITALISED = re.compile(r"\b[A-Z][a-z]+\b")
_MONTHS = frozenset({
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    "january", "february", "march", "april", "june", "july", "august", "september",
    "october", "november", "december",
})


def replay_ranking_mode() -> str:
    """Return the replay ranking mode.

    Default subject_aware; overlap restores the old order; semantic and hybrid are the
    opt-in embedding modes of YAAM-REQ-0041.
    """
    mode = os.environ.get(REPLAY_RANKING_ENV, "subject_aware")
    if mode not in REPLAY_RANKING_MODES:
        raise ValueError(f"unsupported {REPLAY_RANKING_ENV} value")
    return mode


def _query_terms(query: str) -> tuple[set[str], set[str]]:
    """Split query terms into (subject terms, attribute terms)."""
    terms = set(_WORD.findall(query.casefold())) - QUERY_STOP_WORDS
    subjects: set[str] = set()
    for match in _CAPITALISED.finditer(query):
        if match.start() == 0:
            # The first token of the query is usually a question word, not a name.
            continue
        word = match.group().casefold()
        if word not in _MONTHS:
            subjects.add(word)
    subjects &= terms
    attributes = {
        term for term in terms - subjects
        if term not in _MONTHS and not term.isdigit()
    }
    return subjects, attributes


def rank_subject_aware(facts: list[Fact], query: str) -> list[Fact]:
    """Order facts by attribute-term matches, ignoring subject names and dates.

    Ties keep the incoming (CIAR) order. Queries with no attribute terms fall back
    to ``rank_replay_facts``.
    """
    _, attributes = _query_terms(query)
    if not attributes:
        return rank_replay_facts(facts, query)

    def score(fact: Fact) -> tuple[int, int, int]:
        revision = fact.metadata.get("ciar_revision")
        has_revision = isinstance(revision, dict)
        predicate = revision.get("predicate", "") if has_revision else ""
        predicate_words = set(_WORD.findall(str(predicate or "").casefold()))
        content_words = set(_WORD.findall(fact.content.casefold()))
        return (
            len(attributes & (content_words | predicate_words)),
            len(attributes & predicate_words),
            1 if has_revision else 0,
        )

    return sorted(facts, key=score, reverse=True)


def _lexical_score(fact: Fact, query: str) -> tuple[int, int]:
    """Shared attribute terms (all terms when the query has none), as in the lexical rankers."""
    _, attributes = _query_terms(query)
    if not attributes:
        attributes = set(_WORD.findall(query.casefold())) - QUERY_STOP_WORDS
    revision = fact.metadata.get("ciar_revision")
    predicate = revision.get("predicate", "") if isinstance(revision, dict) else ""
    predicate_words = set(_WORD.findall(str(predicate or "").casefold()))
    content_words = set(_WORD.findall(fact.content.casefold()))
    return len(attributes & (content_words | predicate_words)), len(attributes & predicate_words)


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


def embedding_text(fact: Fact) -> str:
    """Text embedded for a fact: its content, plus its predicate when bound."""
    revision = fact.metadata.get("ciar_revision")
    predicate = revision.get("predicate") if isinstance(revision, dict) else None
    if isinstance(predicate, str) and predicate:
        return f"{predicate.replace('_', ' ')}: {fact.content}"
    return fact.content


SUBJECT_PLACEHOLDER = "the person"


def mask_subjects(text: str, subjects: set[str]) -> str:
    """Replace the query's subject names with a neutral placeholder.

    A run of name words ("Ines Duarte") becomes one placeholder and a possessive is kept,
    so the embedding of "How has Ines Duarte's health changed?" is about health, not Ines.
    """
    if not subjects:
        return text
    name = "(?:" + "|".join(re.escape(s) for s in sorted(subjects, key=len, reverse=True)) + ")"
    pattern = re.compile(rf"\b{name}(?:\s+{name})*\b(['\u2019]s)?", re.I)
    return pattern.sub(lambda m: SUBJECT_PLACEHOLDER + ("'s" if m.group(1) else ""), text)


async def rank_by_embedding(facts: list[Fact], query: str, mode: str, embedder: Embedder) -> list[Fact]:
    """Order facts by embedding similarity to the query (YAAM-REQ-0041).

    ``semantic`` sorts by cosine similarity; ``hybrid`` fuses that order with the
    subject-aware lexical ranks by reciprocal rank. Both only reorder the given facts, and ties
    keep the incoming order.
    """
    if mode not in EMBEDDING_RANKING_MODES:
        raise ValueError(f"unsupported embedding ranking mode {mode!r}")
    if not facts:
        return facts
    # As in the subject-aware lexical ranker, the subject's name does not discriminate between
    # facts about that subject, so it is masked in the question and in every fact.
    subjects, _ = _query_terms(query)
    vectors = await embedder([
        EMBEDDING_QUERY_INSTRUCTION + mask_subjects(query, subjects),
        *(mask_subjects(embedding_text(f), subjects) for f in facts),
    ])
    if len(vectors) != len(facts) + 1:
        raise ValueError("embedder returned the wrong number of vectors")
    similarity = [_cosine(vectors[0], vector) for vector in vectors[1:]]
    semantic_order = sorted(range(len(facts)), key=lambda i: similarity[i], reverse=True)
    if mode == "semantic":
        return [facts[i] for i in semantic_order]
    lexical = [_lexical_score(fact, query) for fact in facts]
    # Competition ranks: facts with equal lexical scores share a rank, so the many facts
    # with no shared word do not outrank each other by storage order.
    lexical_rank = [sum(other > score for other in lexical) for score in lexical]
    fused = [0.0] * len(facts)
    for rank, index in enumerate(semantic_order):
        fused[index] = 1 / (RRF_K + rank + 1) + 1 / (RRF_K + lexical_rank[index] + 1)
    return [facts[i] for i in sorted(range(len(facts)), key=lambda i: fused[i], reverse=True)]
