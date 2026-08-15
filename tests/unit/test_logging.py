import json
import logging

from nexus_core.logging import JsonFormatter
from nexus_core.request_context import bind_request_id, reset_request_id


def test_json_logging_redacts_secret_fields() -> None:
    formatter = JsonFormatter()
    token = bind_request_id("req-test-1")
    try:
        record = logging.LogRecord(
            name="nexus.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="provider configured",
            args=(),
            exc_info=None,
        )
        sentinel = "".join(["not", "-", "a", "-", "real", "-", "secret"])
        record.payload = {"api_key": sentinel, "provider": "example"}
        parsed = json.loads(formatter.format(record))
    finally:
        reset_request_id(token)

    assert parsed["request_id"] == "req-test-1"
    assert parsed["context"]["payload"]["api_key"] == "[REDACTED]"
    assert sentinel not in json.dumps(parsed)


def test_json_logging_redacts_secret_text() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="nexus.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Authorization: Bearer " + "".join(["fake", "-", "token"]),
        args=(),
        exc_info=None,
    )
    rendered = formatter.format(record)
    assert "fake-token" not in rendered
    assert "[REDACTED]" in rendered
