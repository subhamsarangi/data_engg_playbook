import pytest

from freight_audit.storage import LocalStore


@pytest.fixture
def store(tmp_path):
    return LocalStore(tmp_path / "lake")
