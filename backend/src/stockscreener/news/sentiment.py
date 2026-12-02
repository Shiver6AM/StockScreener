"""Headline sentiment: FinBERT (finance-tuned BERT) when available, else a finance lexicon.

FinBERT runs on CPU in the worker and downloads its weights from Hugging Face on first use
(cached in a Docker volume). If the model can't load (no network, missing packages), the
lexicon model is used and the job reports a warning, so news never stops flowing.
"""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SentimentResult:
    score: float  # -1 (negative) .. +1 (positive)
    confidence: float  # 0..1


class SentimentModel(Protocol):
    name: str

    def score(self, texts: Sequence[str]) -> list[SentimentResult]: ...


_POS = {
    "beat",
    "beats",
    "tops",
    "surge",
    "surges",
    "soar",
    "soars",
    "jump",
    "jumps",
    "rally",
    "rallies",
    "gain",
    "gains",
    "rise",
    "rises",
    "record",
    "growth",
    "upgrade",
    "upgraded",
    "raises",
    "raised",
    "strong",
    "stronger",
    "outperform",
    "bullish",
    "profit",
    "profits",
    "boost",
    "boosts",
    "approval",
    "approved",
    "wins",
    "win",
    "expands",
    "expansion",
    "higher",
    "exceeds",
    "exceeded",
    "optimistic",
    "rebound",
    "rebounds",
    "accelerates",
    "buyback",
    "dividend",
    "breakthrough",
    "partnership",
    "climbs",
    "climb",
    "upbeat",
    "robust",
    "momentum",
}
_NEG = {
    "miss",
    "misses",
    "missed",
    "plunge",
    "plunges",
    "slump",
    "slumps",
    "fall",
    "falls",
    "drop",
    "drops",
    "decline",
    "declines",
    "loss",
    "losses",
    "downgrade",
    "downgraded",
    "cut",
    "cuts",
    "lowers",
    "lowered",
    "weak",
    "weaker",
    "bearish",
    "warning",
    "warns",
    "lawsuit",
    "probe",
    "investigation",
    "recall",
    "layoffs",
    "bankruptcy",
    "default",
    "fraud",
    "slashes",
    "tumble",
    "tumbles",
    "sinks",
    "sink",
    "lower",
    "concern",
    "concerns",
    "risk",
    "risks",
    "halt",
    "halts",
    "suspends",
    "fine",
    "fined",
    "slowdown",
    "underperform",
    "disappoints",
    "disappoint",
    "disappointing",
    "sell-off",
    "selloff",
    "crash",
    "shortfall",
    "delay",
    "delays",
}
_NEGATIONS = {"not", "no", "never", "fails", "failed", "without", "despite"}
_WORD = re.compile(r"[a-z][a-z\-]+")


class LexiconModel:
    """Fast, dependency-free fallback. Counts finance-specific positive/negative words, with
    simple negation handling."""

    name = "lexicon"

    def score(self, texts: Sequence[str]) -> list[SentimentResult]:
        out = []
        for t in texts:
            words = _WORD.findall(t.lower())
            pos = neg = 0
            for i, w in enumerate(words):
                flip = any(x in _NEGATIONS for x in words[max(0, i - 2) : i])
                if w in _POS:
                    neg, pos = (neg + 1, pos) if flip else (neg, pos + 1)
                elif w in _NEG:
                    pos, neg = (pos + 1, neg) if flip else (pos, neg + 1)
            total = pos + neg
            score = (pos - neg) / (total + 1)
            out.append(SentimentResult(round(score, 4), round(min(1.0, total / 3), 4)))
        return out


class FinBertModel:
    """ProsusAI/finbert via Hugging Face transformers (CPU)."""

    name = "finbert"

    def __init__(self, pipeline: Any = None) -> None:
        if pipeline is None:
            from transformers import pipeline as hf_pipeline  # optional dependency

            pipeline = hf_pipeline(
                "text-classification", model="ProsusAI/finbert", top_k=None, truncation=True
            )
        self._pipe = pipeline

    def score(self, texts: Sequence[str]) -> list[SentimentResult]:
        if not texts:
            return []
        results = self._pipe(list(texts), batch_size=16)
        out = []
        for r in results:
            probs = {d["label"].lower(): float(d["score"]) for d in r}
            pos, neg = probs.get("positive", 0.0), probs.get("negative", 0.0)
            out.append(SentimentResult(round(pos - neg, 4), round(max(probs.values()), 4)))
        return out


@lru_cache
def get_model(preferred: str = "finbert") -> SentimentModel:
    if preferred == "finbert":
        try:
            return FinBertModel()
        except Exception as exc:  # missing packages, no network, ...
            log.warning("FinBERT unavailable (%s); using the lexicon model", exc)
    return LexiconModel()
