import pytest

from shorts_engine.semantic import HeuristicSemanticAnalyzer, OllamaVLMAnalyzer, create_semantic_backend


def test_heuristic_semantic_backend_is_structured(tmp_path):
    result = HeuristicSemanticAnalyzer().analyze_contact_sheet(tmp_path / "unused.jpg", "motion sequence")
    assert result.event_type == "generic_dynamic"
    assert result.description == "motion sequence"


def test_ollama_backend_requires_explicit_model():
    with pytest.raises(ValueError):
        create_semantic_backend("ollama")
    assert isinstance(create_semantic_backend("ollama", model="small-vlm"), OllamaVLMAnalyzer)
