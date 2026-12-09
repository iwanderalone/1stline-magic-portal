"""Admin → Settings: pasted values are trimmed, and a secret that carries
text copied around it (terminal borders, words) is refused."""
import pytest
from fastapi import HTTPException

from app.api.settings import _clean
from app.core.config import Settings
from app.core.settings_registry import SETTINGS_REGISTRY, SETTINGS_BY_KEY

TOKEN = SETTINGS_BY_KEY["YANDEX_RUPTLY_DIRECTORY_TOKEN"]


def test_every_setting_is_a_config_field_with_a_known_shape():
    for f in SETTINGS_REGISTRY:
        assert f["key"] in Settings.model_fields, f["key"]
        assert f["type"] in ("str", "int", "bool")


def test_secret_is_trimmed():
    assert _clean(TOKEN, "  y0__abc-DEF_123\n") == "y0__abc-DEF_123"


@pytest.mark.parametrize("bad", ["│ y0__abc", "y0__abc, и он есть", "y0_ abc"])
def test_secret_with_surrounding_text_is_refused(bad):
    with pytest.raises(HTTPException) as e:
        _clean(TOKEN, bad)
    assert "copied together" in e.value.detail


def test_int_must_be_a_number():
    with pytest.raises(HTTPException):
        _clean(SETTINGS_BY_KEY["MAILBOX_BACKUP_ZSTD_LEVEL"], "ten")
    assert _clean(SETTINGS_BY_KEY["MAILBOX_BACKUP_ZSTD_LEVEL"], " 10 ") == "10"


def test_empty_clears():
    assert _clean(TOKEN, "") == "" and _clean(TOKEN, None) is None
