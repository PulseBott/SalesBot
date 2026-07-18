"""
neurosales/agents/base.py
──────────────────────────
Abstract BaseAgent all specialized agents inherit from.
Handles: prompt building, LLM calling, evidence tracking,
confidence scoring, error handling.
"""

import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, List

from pydantic import BaseModel

from neurosales.core.config import settings
from neurosales.core.llm import call_llm_parsed
from neurosales.schemas.models import Evidence
from neurosales.tools.scraper import PageData
from neurosales.tools.search import SearchResult
from neurosales.utils import make_evidence


class AgentResult(BaseModel):
    agent_name: str
    output:     Dict[str, Any] = {}
    evidence:   List[Evidence] = []
    confidence: float          = 0.0
    reasoning:  str            = ""
    gaps:       List[str]      = []
    success:    bool           = True
    error:      str            = ""


class BaseAgent(ABC):
    name:       str = "base"
    model:      str = None   # None → falls back to settings.model_fast
    max_tokens: int = 1000

    def __init__(self, company: str, domain: str):
        self.company = company
        self.domain  = domain
        self._log    = logging.getLogger(f"NeuroSales.{self.__class__.__name__}")

    # ── Abstract interface ────────────────────────────────────────────

    @abstractmethod
    def build_context(
        self,
        search_results: List[SearchResult],
        pages: List[PageData],
    ) -> str:
        pass

    @abstractmethod
    def get_system_prompt(self) -> str:
        pass

    @abstractmethod
    def get_user_prompt(self, context: str) -> str:
        pass

    # ── Default run() ─────────────────────────────────────────────────

    def run(
        self,
        search_results: List[SearchResult],
        pages: List[PageData],
    ) -> AgentResult:
        self._log.info(f"🤖 {self.name} running...")
        try:
            context  = self.build_context(search_results, pages)
            messages = [
                {"role": "system", "content": self.get_system_prompt()},
                {"role": "user",   "content": self.get_user_prompt(context)},
            ]
            model  = self.model or settings.model_fast
            output = call_llm_parsed(messages, model=model, max_tokens=self.max_tokens)
            evidence   = self._extract_evidence(search_results, pages)
            confidence = self._compute_confidence(output, evidence)
            gaps       = output.get("missing_data", [])
            self._log.info(
                f"   ✅ {self.name} done — conf={confidence:.2f}, gaps={len(gaps)}"
            )
            return AgentResult(
                agent_name=self.name,
                output=output,
                evidence=evidence,
                confidence=confidence,
                reasoning=output.get("reasoning", ""),
                gaps=gaps,
                success=True,
            )
        except Exception as e:
            if "402" in str(e):
                self._log.warning("OpenRouter credits limit reached.")
                return AgentResult(
                    agent_name=self.name,
                    success=False,
                    error="Insufficient credits or token limit exceeded",
                    confidence=0.1,
                )
            self._log.error(f"   ❌ {self.name} failed: {e}")
            return AgentResult(
                agent_name=self.name,
                success=False,
                error=str(e),
                confidence=0.1,
            )

    # ── Helpers ───────────────────────────────────────────────────────

    def _extract_evidence(
        self,
        results: List[SearchResult],
        pages: List[PageData],
    ) -> List[Evidence]:
        evidence = [r.to_evidence() for r in results[:5]]
        evidence += [p.to_evidence() for p in pages if p.success]
        return evidence

    def _compute_confidence(
        self,
        output: Dict,
        evidence: List[Evidence],
    ) -> float:
        if not output:
            return 0.1
        if evidence:
            avg_weight     = sum(e.weight for e in evidence) / len(evidence)
            evidence_score = min(1.0, avg_weight / 1.5)
        else:
            evidence_score = 0.2

        non_empty    = sum(1 for v in output.values() if v and v != [] and v != {})
        completeness = non_empty / max(1, len(output))

        ai_conf = output.get("confidence", output.get("overall_confidence", 0.5))
        ai_conf = float(ai_conf) if isinstance(ai_conf, (int, float)) else 0.5

        return round(0.35 * evidence_score + 0.35 * completeness + 0.30 * ai_conf, 3)
