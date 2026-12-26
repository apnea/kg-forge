"""CoreNLP over HTTP, standard library only.

The forge's environment has no ``requests`` (ADR-0004: a host or service
component's imports must exist in the forge's own environment, and the runner
carries no HTTP client), so this client uses ``urllib``. As in kg-pilot, it
ignores the proxy settings of the environment: the service runs on this host,
and a proxy must not stand between.

One sentence in, the OpenIE JSON answer out: ``{"sentences": [...]}``.
"""

from __future__ import annotations

import json
import threading
from typing import Any, ClassVar
from urllib.parse import quote


class ServiceError(Exception):
    """CoreNLP did not answer as the contract expects."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


#: The annotators OpenIE needs (Stanford CoreNLP documentation, "OpenIE").
OPENIE_ANNOTATORS = "tokenize,ssplit,pos,lemma,depparse,natlog,openie"

_local = threading.local()


def _opener():
    """One no-proxy opener per thread (``urllib`` reads the environment's
    proxy settings by default; the service is local, none may intervene)."""
    opener = getattr(_local, "opener", None)
    if opener is None:
        import urllib.request

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        _local.opener = opener
    return opener


class CoreNlpClient:
    """CoreNLP over HTTP. ``openie`` sends one text and returns the parsed
    JSON answer."""

    OPENIE_PROPERTIES: ClassVar[dict[str, str]] = {
        "annotators": OPENIE_ANNOTATORS,
        "outputFormat": "json",
    }

    def __init__(self, base_url: str, timeout: float = 300.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def properties(self) -> str:
        return quote(json.dumps(self.OPENIE_PROPERTIES), safe="")

    def openie(self, text: str) -> dict[str, Any]:
        """OpenIE for one sentence: ``{"sentences": [...]}``."""
        import urllib.error
        import urllib.request

        url = f"{self.base_url}/?properties={self.properties()}"
        request = urllib.request.Request(
            url,
            data=text.encode("utf-8"),
            headers={"Content-Type": "text/plain; charset=utf-8"},
            method="POST",
        )
        try:
            with _opener().open(request, timeout=self.timeout) as response:
                body = response.read()
                status = response.status
        except urllib.error.HTTPError as error:
            raise ServiceError(
                f"POST / answered HTTP {error.code}: {error.read()[:200]!r}",
                status_code=error.code,
            ) from error
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise ServiceError(
                f"CoreNLP at {self.base_url} did not answer ({type(error).__name__}: {error})"
            ) from error
        if status != 200:
            raise ServiceError(f"POST / answered HTTP {status}: {body[:200]!r}", status_code=status)
        try:
            answer = json.loads(body)
        except ValueError as error:
            raise ServiceError(f"CoreNLP did not answer JSON: {error}") from error
        if not isinstance(answer, dict) or not isinstance(answer.get("sentences"), list):
            raise ServiceError(f"CoreNLP answer has no 'sentences' list: {str(answer)[:200]}")
        return answer
