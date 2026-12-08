"""Document ingestion package exports."""

from ingestion.document_processor import DocumentProcessor, ProcessedDocumentOutput
from ingestion.excel_reader import ExcelExtractionResult, extract_excel
from ingestion.ocr_service import OCRResult, OCRService
from ingestion.pdf_reader import PDFExtractionResult, extract_pdf
from ingestion.word_reader import DocxExtractionResult, extract_word

__all__ = [
    "DocumentProcessor",
    "DocxExtractionResult",
    "ExcelExtractionResult",
    "OCRResult",
    "OCRService",
    "PDFExtractionResult",
    "ProcessedDocumentOutput",
    "extract_excel",
    "extract_pdf",
    "extract_word",
]
