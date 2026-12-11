"""Synthetic in-memory image tests; no private images or live OCR outcomes."""

import io
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from zero_agent.connectors.ocr import MAX_IMAGE_BYTES, extract_redacted_text, redact_sensitive_text


def image_bytes(fmt="PNG"):
    stream = io.BytesIO()
    with Image.new("RGB", (50, 30), "white") as im:
        im.save(stream, format=fmt)
    return stream.getvalue()


def test_redaction_masks_common_identifiers_but_keeps_amount_and_deadline():
    raw = "test@example.com 010-1234-5678 900101-1234567 쿠폰번호 ABCD1234-5678 가격 10,000원 기한 2026-12-11"
    redacted, found = redact_sensitive_text(raw)
    assert "test@example.com" not in redacted
    assert "010-1234-5678" not in redacted
    assert "900101-1234567" not in redacted
    assert "ABCD1234-5678" not in redacted
    assert "10,000원" in redacted and "2026-12-11" in redacted
    assert {"email", "phone", "resident_id", "labelled_identifier"}.issubset(found)


@pytest.mark.parametrize("data", [b"", b"not-an-image", b"x" * (MAX_IMAGE_BYTES + 1)])
def test_bad_image_rejected_without_ocr(data):
    result = extract_redacted_text(data)
    assert result.status == "error" and not result.text


def test_unsupported_format_rejected():
    result = extract_redacted_text(image_bytes("GIF"))
    assert result.status == "error" and "PNG/JPEG" in result.message


def test_language_cannot_be_command_flags():
    result = extract_redacted_text(image_bytes(), language="eng --psm 0")
    assert result.status == "error"


def test_unavailable_tesseract_does_not_return_fake_text(monkeypatch):
    monkeypatch.setattr("zero_agent.connectors.ocr.shutil.which", lambda _: None)
    result = extract_redacted_text(image_bytes())
    assert result.status == "not_available" and not result.text


def test_missing_korean_language_is_explicit(monkeypatch):
    monkeypatch.setattr("zero_agent.connectors.ocr.shutil.which", lambda _: "/test/tesseract")
    monkeypatch.setitem(sys.modules, "pytesseract", SimpleNamespace(get_languages=lambda **_: ["eng"]))
    result = extract_redacted_text(image_bytes())
    assert result.status == "not_available" and not result.text


def test_mock_ocr_returns_only_redacted_text(monkeypatch):
    monkeypatch.setattr("zero_agent.connectors.ocr.shutil.which", lambda _: "/test/tesseract")
    module = SimpleNamespace(get_languages=lambda **_: ["kor", "eng"], image_to_string=lambda *_, **__: "쿠폰번호 1234-5678-9012\n잔액 5,000원")
    monkeypatch.setitem(sys.modules, "pytesseract", module)
    result = extract_redacted_text(image_bytes())
    assert result.status == "ok"
    assert "1234-5678-9012" not in result.model_dump_json()
    assert "5,000원" in result.text
    assert result.warnings


def test_ocr_timeout_returns_error_without_exception_text(monkeypatch):
    monkeypatch.setattr("zero_agent.connectors.ocr.shutil.which", lambda _: "/test/tesseract")
    def timeout(*args, **kwargs):
        raise RuntimeError("private document content must not leak")
    monkeypatch.setitem(sys.modules, "pytesseract", SimpleNamespace(get_languages=lambda **_: ["eng"], image_to_string=timeout))
    result = extract_redacted_text(image_bytes(), language="eng")
    assert result.status == "error" and "private" not in result.model_dump_json()


def test_text_only_installation_returns_actionable_alternative(monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)
    result = extract_redacted_text(b"test")
    assert result.status == "not_available"
    assert "add_opportunity" in result.message
