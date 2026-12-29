"""
Project-wide pytest setup (applies to every app's tests).
"""
import pytest


@pytest.fixture(autouse=True)
def clear_cache():
    """Rate-limit counters are stored in the cache: start every test at zero."""
    from django.core.cache import cache
    cache.clear()
    yield
    cache.clear()
