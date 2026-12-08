"""Optional local OCR adapter using Tesseract when installed."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OCRResult:
    """Result of attempting OCR on a page or image."""

    attempted: bool
    succeeded: bool
    text: str
    method: str
    warning: str | None = None


class OCRService:
    """Thin optional wrapper around local Tesseract CLI (never fakes OCR)."""

    def __init__(self) -> None:
        self.tesseract_path: str | None = shutil.which("tesseract")

    @property
    def is_available(self) -> bool:
        return self.tesseract_path is not None

    def ocr_image_file(self, image_path: Path) -> OCRResult:
        """Run local Tesseract on an image file if available."""
        if not self.is_available or not self.tesseract_path:
            return OCRResult(
                attempted=False,
                succeeded=False,
                text="",
                method="ocr_unavailable",
                warning="Local Tesseract binary is not installed; OCR skipped.",
            )
        try:
            proc = subprocess.run(
                [self.tesseract_path, str(image_path), "stdout", "--psm", "6"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0:
                return OCRResult(
                    attempted=True,
                    succeeded=False,
                    text="",
                    method="tesseract_cli",
                    warning=f"Tesseract exited with code {proc.returncode}.",
                )
            extracted = (proc.stdout or "").strip()
            return OCRResult(
                attempted=True,
                succeeded=bool(extracted),
                text=extracted,
                method="tesseract_cli",
                warning=None if extracted else "Tesseract returned empty text.",
            )
        except Exception as exc:
            return OCRResult(
                attempted=True,
                succeeded=False,
                text="",
                method="tesseract_cli",
                warning=f"OCR execution failed: {type(exc).__name__}",
            )

    def report_scanned_pdf_page(self, page_number: int) -> OCRResult:
        """Return explicit status for scanned PDF pages when rasterizer/OCR is absent."""
        if not self.is_available:
            return OCRResult(
                attempted=False,
                succeeded=False,
                text="",
                method="ocr_unavailable",
                warning=(
                    f"Page {page_number} has little or no digital text (likely scanned). "
                    "Local Tesseract OCR is not installed."
                ),
            )
        return OCRResult(
            attempted=False,
            succeeded=False,
            text="",
            method="pdf_rasterizer_unavailable",
            warning=(
                f"Page {page_number} has little or no digital text; lightweight PDF reader "
                "requires external image rasterization before Tesseract OCR."
            ),
        )
