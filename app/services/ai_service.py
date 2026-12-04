"""AIService: all outbound Gemini calls. Never writes application data tables."""

import json
import re
import time
from pathlib import Path

from flask import current_app
from jinja2 import Environment, FileSystemLoader

from app.config import DEFAULT_GEMINI_MODEL
from app.services.ai_quota import QuotaGuard

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
REQUEST_TIMEOUT_SECONDS = 20
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = (1, 2)
RETRYABLE_STATUSES = {429, 503}
_PROMPT_NAME_RE = re.compile(r"^[a-z_]+$")

_env = Environment(loader=FileSystemLoader(str(PROMPT_DIR)), autoescape=False)


class AIUnavailableError(Exception):
    """Raised when the provider failed on every attempt."""

    def __init__(self, message="The spirits are quiet right now. Please try again in a moment."):
        super().__init__(message)
        self.message = message


class ProviderError(Exception):
    """Provider failure. status is an HTTP-like code, or None for timeouts/connection errors."""

    def __init__(self, status=None, retry_after=None, message=""):
        super().__init__(message or f"provider error {status}")
        self.status = status
        self.retry_after = retry_after


def render_prompt(prompt_name, context):
    if not _PROMPT_NAME_RE.match(prompt_name or ""):
        raise ValueError("invalid prompt name")
    return _env.get_template(f"{prompt_name}.jinja2").render(**(context or {}))


def _retry_after_from(exc):
    headers = getattr(exc, "headers", None) or getattr(
        getattr(exc, "response", None), "headers", None
    )
    if headers:
        for key in ("Retry-After", "retry-after"):
            try:
                value = headers.get(key)
            except AttributeError:
                value = None
            if value is not None:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    return None
    return None


def _call_provider(prompt, model, api_key, timeout):
    """Single Gemini request (google-genai SDK); returns the response text.

    `timeout` is in seconds; the SDK's HttpOptions.timeout is in milliseconds.
    Raises ProviderError for any SDK/network failure or an empty response.
    """
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                http_options=types.HttpOptions(timeout=int(timeout * 1000)),
            ),
        )
        text = response.text
    except ProviderError:
        raise
    except Exception as exc:  # SDK/network exceptions vary; map to ProviderError
        status = getattr(exc, "code", None)
        if isinstance(status, bool) or not isinstance(status, int):
            status = getattr(exc, "status_code", None)
        if isinstance(status, bool) or not isinstance(status, int):
            status = None
        detail = getattr(exc, "message", None) or type(exc).__name__
        message = _scrub(f"{type(exc).__name__}: {detail}", api_key)
        raise ProviderError(status, _retry_after_from(exc), message) from None
    if not text or not text.strip():
        raise ProviderError(None, None, "empty response from provider")
    return text


def _scrub(message, api_key):
    message = str(message)
    if api_key:
        message = message.replace(api_key, "[redacted]")
    return message

class AIService:
    @staticmethod
    def call(prompt_name, context_dict, schema_validator, session_id):
        """Quota-check once, then call the provider with up to 3 attempts.

        Returns the validated dict. Raises QuotaExhaustedError or AIUnavailableError.
        """
        QuotaGuard.check_and_record(session_id)
        prompt = render_prompt(prompt_name, context_dict)
        model = current_app.config.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
        api_key = current_app.config.get("GEMINI_API_KEY")

        for attempt in range(MAX_ATTEMPTS):
            if attempt > 0:
                QuotaGuard.record_attempt(session_id)
            delay = None
            n = attempt + 1
            text = None
            try:
                text = _call_provider(prompt, model, api_key, REQUEST_TIMEOUT_SECONDS)
                data = json.loads(text)
                if schema_validator is not None:
                    result = schema_validator(data)
                    if result is not None:
                        data = result
                return data
            except ProviderError as exc:
                current_app.logger.warning(
                    "AI call failed: prompt=%s attempt=%d provider error status=%s: %s",
                    prompt_name, n, exc.status, _scrub(exc, api_key),
                )
                if exc.status in (400, 403) or (
                    exc.status is not None and exc.status not in RETRYABLE_STATUSES
                    and exc.status < 500 and exc.status != 408
                ):
                    break
                delay = exc.retry_after if exc.status == 429 else None
            except (ValueError, TypeError) as exc:
                # JSON parse failure or schema violation: retryable.
                if isinstance(exc, json.JSONDecodeError):
                    current_app.logger.warning(
                        "AI call failed: prompt=%s attempt=%d JSON parse error %s, response length=%d",
                        prompt_name, n, type(exc).__name__, len(text or ""),
                    )
                elif type(exc).__name__ == "AIResponseInvalidError":
                    # Validator messages hold only field paths and limits.
                    current_app.logger.warning(
                        "AI call failed: prompt=%s attempt=%d schema validation failed: %s",
                        prompt_name, n, _scrub(exc, api_key),
                    )
                else:
                    current_app.logger.warning(
                        "AI call failed: prompt=%s attempt=%d unexpected %s, response length=%d",
                        prompt_name, n, type(exc).__name__, len(text or ""),
                    )
            except Exception as exc:
                if type(exc).__name__ != "AIResponseInvalidError":
                    raise
                current_app.logger.warning(
                    "AI call failed: prompt=%s attempt=%d schema validation failed: %s",
                    prompt_name, n, _scrub(exc, api_key),
                )
            if attempt < MAX_ATTEMPTS - 1:
                time.sleep(delay if delay is not None else BACKOFF_SECONDS[attempt])
        current_app.logger.warning(
            "AI call gave up: AIUnavailableError raised for prompt=%s", prompt_name
        )
        raise AIUnavailableError()
