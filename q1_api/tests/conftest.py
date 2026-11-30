import pytest

from staff_helpers import identities_json


@pytest.fixture(autouse=True)
def configured_unit_staff(monkeypatch):
    monkeypatch.setenv("STAFF_IDENTITIES_JSON", identities_json())
