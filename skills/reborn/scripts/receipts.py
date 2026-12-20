"""Strict receipt boundary shared by CLI workers and host reports."""

import json
import re
import subprocess

RESULT = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "status": {"type": "string", "enum": ["passed", "failed", "blocked"]},
        "summary": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["status", "summary", "evidence"],
}


class InvalidReceipt(ValueError):
    pass


class AmbiguousReceipt(InvalidReceipt):
    pass


def worker_answer(worker, text):
    try:
        return parse_answer(text)
    except InvalidReceipt as exc:
        exc.worker = worker
        raise


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise AmbiguousReceipt("duplicate JSON key")
    return obj


def parse_answer(text):
    if not isinstance(text, str):
        raise InvalidReceipt("expected JSON text")
    text = text.strip().removeprefix("\ufeff").strip()
    fence = re.fullmatch(
        r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", text, re.IGNORECASE | re.DOTALL
    )
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text, object_pairs_hook=unique)
    except (json.JSONDecodeError, RecursionError) as exc:
        if re.search(r"failed|blocked|status|失败|阻塞", text, re.IGNORECASE):
            raise AmbiguousReceipt("unparseable verdict") from exc
        raise InvalidReceipt("invalid JSON receipt") from exc


def valid_text(v):
    return (
        isinstance(v, str)
        and 0 < len(v.strip())
        and len(v) <= 16000
        and not re.search(r"[\ud800-\udfff]", v)
    )


def normalize(raw):
    if not isinstance(raw, dict):
        raise InvalidReceipt("bad result fields")
    result = raw.copy()
    changes = []
    if "evidence_note" in result and result["evidence_note"] is None:
        del result["evidence_note"]
        changes.append("ignored_null_evidence_note")
    if set(result) != set(RESULT["required"]):
        raise InvalidReceipt("bad result fields")
    if result["status"] not in RESULT["properties"]["status"]["enum"] or not valid_text(
        result["summary"]
    ):
        raise InvalidReceipt("bad verdict or summary")
    evidence = result["evidence"]
    if not (
        isinstance(evidence, list)
        and len(evidence) <= 100
        and all(valid_text(x) for x in evidence)
        and (result["status"] != "passed" or evidence)
    ):
        raise InvalidReceipt("invalid or missing evidence")
    return result, changes


class ProviderError(ValueError):
    def __init__(self, code):
        self.code = code if type(code) is int else None
        super().__init__(
            "opencode provider or session error"
            + (f" HTTP {self.code}" if self.code else "")
        )


def classify(exc):
    if isinstance(exc, ProviderError):
        if exc.code in (401, 403):
            return "authentication"
        if exc.code == 402:
            return "billing"
        if exc.code in (408, 429, 500, 502, 503, 504):
            return "transient_provider"
        return "provider"
    if isinstance(exc, AmbiguousReceipt):
        return "ambiguous_receipt"
    if isinstance(exc, InvalidReceipt):
        return "receipt"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timeout"
    if isinstance(exc, FileNotFoundError):
        return "missing_dependency"
    if isinstance(exc, PermissionError):
        return "permission"
    return "dispatch"
