"""Exercises the real _call_provider with the google-genai network layer mocked."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from google.genai import errors

from app.services.ai_service import ProviderError, _call_provider

KEY = "SECRET-KEY-123"
ROOT = Path(__file__).resolve().parents[2]


def _client(text=None, exc=None):
    client = MagicMock()
    if exc is not None:
        client.models.generate_content.side_effect = exc
    else:
        client.models.generate_content.return_value = SimpleNamespace(text=text)
    return client


def _api_error(code, headers=None):
    resp = httpx.Response(code, headers=headers or {}, request=httpx.Request("POST", "https://x"))
    body = {"error": {"code": code, "message": f"bad key {KEY}", "status": "X"}}
    cls = errors.ClientError if code < 500 else errors.ServerError
    return cls(code, body, resp)


def test_import_works_against_installed_sdk():
    from google import genai  # noqa: F401

    assert hasattr(genai, "Client")


def test_success_passes_model_mime_and_timeout_ms():
    client = _client(text='{"a": 1}')
    with patch("google.genai.Client", return_value=client) as ctor:
        out = _call_provider("hello", "my-model", KEY, 20)
    assert out == '{"a": 1}'
    ctor.assert_called_once_with(api_key=KEY)
    kwargs = client.models.generate_content.call_args.kwargs
    assert kwargs["model"] == "my-model"
    assert kwargs["contents"] == "hello"
    assert kwargs["config"].response_mime_type == "application/json"
    assert kwargs["config"].http_options.timeout == 20000


@pytest.mark.parametrize("code", [429, 503, 500, 400, 403])
def test_api_error_status_mapped(code):
    with patch("google.genai.Client", return_value=_client(exc=_api_error(code))):
        with pytest.raises(ProviderError) as ei:
            _call_provider("p", "m", KEY, 20)
    assert ei.value.status == code
    assert KEY not in str(ei.value)


def test_retry_after_header_extracted():
    err = _api_error(429, {"Retry-After": "7"})
    with patch("google.genai.Client", return_value=_client(exc=err)):
        with pytest.raises(ProviderError) as ei:
            _call_provider("p", "m", KEY, 20)
    assert ei.value.retry_after == 7.0


def test_generic_exception_has_no_status_and_no_key():
    with patch("google.genai.Client", return_value=_client(exc=RuntimeError(f"boom {KEY}"))):
        with pytest.raises(ProviderError) as ei:
            _call_provider("p", "m", KEY, 20)
    assert ei.value.status is None
    assert KEY not in str(ei.value)


@pytest.mark.parametrize("text", [None, "", "   "])
def test_empty_text_raises_provider_error(text):
    with patch("google.genai.Client", return_value=_client(text=text)):
        with pytest.raises(ProviderError) as ei:
            _call_provider("p", "m", KEY, 20)
    assert ei.value.status is None


def test_requirements_pin_new_sdk_only():
    text = (ROOT / "requirements.txt").read_text()
    assert "google-genai==" in text
    assert "google-generativeai" not in text
