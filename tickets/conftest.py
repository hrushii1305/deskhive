"""
Shared pytest setup for every test in the tickets app.
pytest loads this file automatically before running tests in this folder.
"""
import pytest


@pytest.fixture(autouse=True)
def default_ai_settings(monkeypatch):
    """
    Tests must not depend on the developer's terminal.
    Even if someone ran `set AI_PROVIDER=gemini`, every test starts
    with Ollama and NO real API key, so a real LLM can never be called.
    Tests that need Gemini set it themselves with monkeypatch.setenv(...).
    """
    monkeypatch.setenv("AI_PROVIDER", "ollama")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)