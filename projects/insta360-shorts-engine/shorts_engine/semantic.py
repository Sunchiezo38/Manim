from __future__ import annotations

import base64
import json
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path

from pydantic import BaseModel, Field


class SemanticResult(BaseModel):
    description: str
    event_type: str
    context: str = "unknown"
    action: str = "unknown"
    important_objects: list[str] = Field(default_factory=list)
    subject: str = "unknown"
    event_summary: str = ""
    start_state: str = "unknown"
    end_state: str = "unknown"
    confidence: float = 0.0


class SemanticAnalyzer(ABC):
    """Candidate-only semantic backend; never called for every source frame."""

    name: str

    @abstractmethod
    def analyze_contact_sheet(self, image: Path, temporal_hint: str = "") -> SemanticResult:
        raise NotImplementedError


class HeuristicSemanticAnalyzer(SemanticAnalyzer):
    name = "heuristics"

    def analyze_contact_sheet(self, image: Path, temporal_hint: str = "") -> SemanticResult:
        return SemanticResult(description=temporal_hint or "Visual activity candidate",
                              event_type="generic_dynamic", action="visual activity",
                              event_summary=temporal_hint or "Visual activity candidate", confidence=.25)


class OllamaVLMAnalyzer(SemanticAnalyzer):
    """Small local/quantized VLM adapter using Ollama's structured JSON API."""

    name = "ollama_vlm"

    def __init__(self, model: str, endpoint: str = "http://localhost:11434/api/generate", timeout: float = 90):
        self.model, self.endpoint, self.timeout = model, endpoint, timeout

    def analyze_contact_sheet(self, image: Path, temporal_hint: str = "") -> SemanticResult:
        prompt = ("Analyze this chronological contact sheet from a sequence of video clips. "
                  "Return short JSON only with description, event_type, context, action, important_objects, subject, "
                  "event_summary, start_state, end_state, confidence. "
                  "Do not claim a legally specific road maneuver. " + temporal_hint)
        payload = {"model": self.model, "prompt": prompt, "stream": False, "format": "json",
                   "images": [base64.b64encode(image.read_bytes()).decode("ascii")]}
        request = urllib.request.Request(self.endpoint, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            envelope = json.loads(response.read())
        return SemanticResult.model_validate_json(envelope["response"])


def create_semantic_backend(kind: str = "heuristics", *, model: str = "") -> SemanticAnalyzer:
    if kind == "heuristics":
        return HeuristicSemanticAnalyzer()
    if kind == "ollama":
        if not model:
            raise ValueError("An Ollama vision model name is required")
        return OllamaVLMAnalyzer(model)
    raise ValueError(f"Unknown semantic backend: {kind}")
