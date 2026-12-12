import pytest


@pytest.fixture
def fast_kdf():
    """Быстрые параметры Argon2id, только для тестов."""
    return {"time_cost": 1, "memory_cost": 8, "parallelism": 1}
