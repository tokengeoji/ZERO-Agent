"""Local OCR with conservative text redaction; no cloud upload or source retention."""

from __future__ import annotations

import io
import re
import shutil
import warnings
from typing import Literal

from zero_agent.models import StrictModel

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000


class OcrResult(StrictModel):
    status: Literal["ok", "not_available", "error"]
    text: str = ""
    redactions: list[str] = []
    warnings: list[str] = []
    engine: str = "tesseract-local"
    language: str = "kor+eng"
    message: str = ""


REDACTION_PATTERNS = (
    ("email", re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)),
    ("resident_id", re.compile(r"(?<!\d)\d{6}\s*-?\s*[1-8]\d{6}(?!\d)")),
    ("phone", re.compile(r"(?<!\d)(?:\+82[- .]?)?0?1[016789][- .]?\d{3,4}[- .]?\d{4}(?!\d)")),
    ("labelled_identifier", re.compile(
        r"((?:쿠폰\s*(?:번호|코드)|상품권\s*(?:번호|코드)|계좌\s*번호|인증\s*(?:번호|코드)|"
        r"coupon\s*(?:number|code)|account\s*(?:number|no\.? )|barcode)\s*[:：#]?\s*)"
        r"[A-Z0-9][A-Z0-9 -]{5,30}(?![A-Z0-9])", re.IGNORECASE)),
    ("long_numeric_identifier", re.compile(r"(?<![\d,])(?:\d[- ]?){9,24}\d(?![\d,])")),
)


def redact_sensitive_text(text: str) -> tuple[str, list[str]]:
    """Mask common identifiers, not a guarantee that all personal data is removed."""
    found: list[str] = []
    for name, pattern in REDACTION_PATTERNS:
        replacement = rf"\1[{name.upper()}_REDACTED]" if name == "labelled_identifier" else f"[{name.upper()}_REDACTED]"
        text, count = pattern.subn(replacement, text)
        if count:
            found.append(name)
    return text, found


def extract_redacted_text(image_bytes: bytes, language: str = "kor+eng") -> OcrResult:
    """Decode an image in memory; pytesseract may use short-lived local temp files."""
    if not isinstance(image_bytes, bytes) or not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
        return OcrResult(status="error", language=language, message="이미지는 비어 있지 않은 5 MiB 이하 PNG/JPEG이어야 합니다.")
    if not re.fullmatch(r"[a-z_]+(?:\+[a-z_]+)*", language) or len(language) > 40:
        return OcrResult(status="error", message="지원하지 않는 OCR 언어 설정입니다.")
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError:
        return OcrResult(status="not_available", language=language,
                         message="이 환경에서는 이미지 OCR을 설치하지 않았습니다. 공고 텍스트를 add_opportunity로 등록하세요.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(image_bytes)) as probe:
                if probe.format not in {"PNG", "JPEG"}:
                    return OcrResult(status="error", language=language, message="PNG/JPEG 이미지만 처리합니다.")
                width, height = probe.size
                if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                    return OcrResult(status="error", language=language, message="이미지는 2천만 픽셀 이하이어야 합니다.")
                probe.verify()
            with Image.open(io.BytesIO(image_bytes)) as opened:
                image = ImageOps.exif_transpose(opened).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        return OcrResult(status="error", language=language, message="이미지 형식을 확인할 수 없거나 안전한 크기 제한을 넘었습니다.")
    try:
        if not shutil.which("tesseract"):
            return OcrResult(status="not_available", language=language, message="로컬 Tesseract 실행 파일이 없습니다. OCR 설치 안내를 확인하세요.")
        try:
            import pytesseract
        except ImportError:
            return OcrResult(status="not_available", language=language, message="pytesseract 패키지가 없습니다. OCR 선택 의존성을 설치하세요.")
        available = set(pytesseract.get_languages(config=""))
        if not set(language.split("+")).issubset(available):
            return OcrResult(status="not_available", language=language, message="요청한 OCR 언어 데이터가 설치되지 않았습니다. kor/eng 학습 데이터를 설치하세요.")
        raw_text = pytesseract.image_to_string(image, lang=language, timeout=20)
        if len(raw_text) > 20000:
            return OcrResult(status="error", language=language, message="추출 텍스트가 20,000자를 넘습니다. 이미지를 나누어 입력하세요.")
        text, redactions = redact_sensitive_text(raw_text)
        return OcrResult(
            status="ok", text=text.strip(), language=language, redactions=redactions,
            warnings=["OCR 결과는 오인식될 수 있습니다. 금액·기한·상품권 종류를 원본과 대조하세요.",
                      "자동 가림은 이름·주소·모든 쿠폰 코드와 바코드를 보장하지 않습니다. 외부 AI로 보내기 전에 직접 검토하세요."],
            message="로컬 OCR을 완료했습니다. 원본 이미지와 가리지 않은 텍스트는 애플리케이션에 저장하지 않았습니다.",
        )
    except (RuntimeError, OSError):
        return OcrResult(status="error", language=language, message="로컬 OCR 실행에 실패했거나 제한 시간 20초를 초과했습니다.")
    finally:
        image.close()
