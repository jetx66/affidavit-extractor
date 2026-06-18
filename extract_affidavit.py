"""
Affidavit of Service Extractor
Centre of Forensic Sciences - Systems Officer Technical Assessment
Author: Hao Gao | WIN: 528195

Extracts structured fields from scanned Affidavit of Service PDFs and
outputs a validated JSON payload. Falls back to OCR (Tesseract) when
direct text extraction confidence is insufficient.
"""

import re
import json
import sys
import logging
import argparse
from pathlib import Path
from dataclasses import dataclass, asdict

import pdfplumber
from pdf2image import convert_from_path
import pytesseract
from PIL import Image, ImageFilter

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
AFFIDAVIT_PAGE_INDEX = 1          # 0-based; Page 2 of the PDF
MIN_TEXT_LENGTH      = 80         # chars below which we fall back to OCR
OCR_DPI              = 300        # render DPI for OCR
OCR_LANG             = "eng"


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass
class AffidavitPayload:
    form_type:            str  = "Affidavit of Service"
    region_jurisdiction:  str  = ""
    deponent_name:        str  = ""
    witness_served:       str  = ""
    personally_delivered: bool = False
    badge_number:         int  = 0
    division:             str  = ""


# ---------------------------------------------------------------------------
# Text extraction helpers
# ---------------------------------------------------------------------------

def extract_text_direct(pdf_path: Path, page_index: int) -> str:
    """Pull raw text from the target page using pdfplumber."""
    with pdfplumber.open(pdf_path) as pdf:
        if page_index >= len(pdf.pages):
            raise ValueError(f"PDF has {len(pdf.pages)} page(s); index {page_index} out of range.")
        text = pdf.pages[page_index].extract_text() or ""
    log.info(f"Direct extraction yielded {len(text)} characters.")
    return text


def extract_text_ocr(pdf_path: Path, page_index: int) -> str:
    """Render the page to an image and run Tesseract OCR."""
    log.info("Falling back to OCR extraction ...")
    images = convert_from_path(str(pdf_path), dpi=OCR_DPI)
    if page_index >= len(images):
        raise ValueError(f"Cannot render page index {page_index}.")
    img: Image.Image = images[page_index]
    img = img.convert("L")               # greyscale
    img = img.filter(ImageFilter.SHARPEN)
    text = pytesseract.image_to_string(img, lang=OCR_LANG)
    log.info(f"OCR extraction yielded {len(text)} characters.")
    return text


def get_page_text(pdf_path: Path, page_index: int) -> tuple[str, str]:
    """Return (text, method). Falls back to OCR when direct text is thin."""
    text = extract_text_direct(pdf_path, page_index)
    if len(text.strip()) >= MIN_TEXT_LENGTH:
        return text, "direct"
    return extract_text_ocr(pdf_path, page_index), "ocr"


# ---------------------------------------------------------------------------
# Field parsers
# ---------------------------------------------------------------------------

def parse_region_jurisdiction(text: str) -> str:
    """
    Extracts region from pattern: "Central East\n(Region)"
    pdfplumber reads the table cell then the bracketed label on next line.
    """
    # Direct next-line: "Central East\n(Region)" — generator layout, no intervening line
    match = re.search(r"([A-Za-z][A-Za-z ]{3,}?)\s*\n\s*\(Region\)", text)
    if match:
        return match.group(1).strip()
    # One intervening line: "Central East\n<something>\n(Region)"
    match = re.search(r"([A-Za-z][A-Za-z ]{3,}?)\s*\n[^\n]*\n\s*\(Region\)", text)
    if match:
        return match.group(1).strip()
    # Same-line fallback
    match = re.search(r"([A-Za-z][A-Za-z ]{3,}?)\s*\(Region\)", text)
    if match:
        return match.group(1).strip()
    log.warning("Region jurisdiction not found.")
    return ""


def parse_deponent_name(text: str) -> str:
    """
    Extracts name from "I, <Name>,\n" pattern.
    The column layout causes CANADA to appear after the comma on the next line,
    so we capture everything between "I," and the trailing comma on that line.
    """
    match = re.search(r"^I,\s+([A-Za-z][A-Za-z\s\-\.]+?),\s*$", text, re.MULTILINE)
    if match:
        candidate = match.group(1).strip()
        if not candidate.isupper():   # reject all-caps place names
            return candidate
    # Broad fallback
    match = re.search(r"I,\s+([A-Za-z][A-Za-z\s\-\.]{2,30}?),", text)
    if match:
        return match.group(1).strip()
    log.warning("Deponent name not found.")
    return ""


def parse_witness_served(text: str) -> str:
    """
    Extracts served party from layout:
      "} Custodian of Records, Datasync Global,\nCentral East\nthe witness named"
    Strategy: find the line starting with "}" after "serve", or the line
    immediately following "serve" when "}" is in a separate narrow column.
    """
    match = re.search(r"serve\s*\n[}]\s+(.+?)(?:,\s*\n|\n)", text, re.IGNORECASE)
    if match:
        return match.group(1).strip().rstrip(",")
    # Fallback: any line starting with "}"
    match = re.search(r"^[}]\s+(.+)$", text, re.MULTILINE)
    if match:
        return match.group(1).strip().rstrip(",")
    # Generator layout: served party is the line directly after "serve"
    match = re.search(r"serve\s*\n\s*([A-Za-z].+?)(?:,\s*$|,?\s*\n)", text, re.MULTILINE | re.IGNORECASE)
    if match:
        return match.group(1).strip().rstrip(",")
    log.warning("Witness served not found.")
    return ""


def parse_personally_delivered(text: str) -> bool:
    """
    Detects checked checkbox before the personal delivery option.
    pdfplumber renders "[X" on one line and "]" on the next due to table layout.
    """
    # Split checkbox artefact: "[X\n]" or "[X]"
    pattern = r"\[\s*[Xx✓]\s*(?:\n\s*\])?\s*by delivering it to him/her personally"
    return bool(re.search(pattern, text, re.IGNORECASE))


def parse_identification_block(text: str) -> tuple[int, str]:
    """Extracts P.C. No. and Div. from footer."""
    badge = 0
    division = ""
    badge_match = re.search(r"P\.?C\.?\s*No\.?\s*[:\-]?\s*(\d+)", text, re.IGNORECASE)
    if badge_match:
        badge = int(badge_match.group(1))
    else:
        log.warning("Badge number not found.")
    div_match = re.search(r"Div\.?\s*[:\-]?\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
    if div_match:
        division = div_match.group(1).strip()
    else:
        log.warning("Division not found.")
    return badge, division


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate(payload: AffidavitPayload) -> list[str]:
    warnings = []
    if not payload.region_jurisdiction:
        warnings.append("region_jurisdiction is empty")
    if not payload.deponent_name:
        warnings.append("deponent_name is empty")
    if not payload.witness_served:
        warnings.append("witness_served is empty")
    if payload.badge_number == 0:
        warnings.append("badge_number is 0 — may not have been extracted")
    if not payload.division:
        warnings.append("division is empty")
    return warnings


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def process(pdf_path: Path) -> dict:
    log.info(f"Processing: {pdf_path}")
    text, method = get_page_text(pdf_path, AFFIDAVIT_PAGE_INDEX)
    log.info(f"Extraction method used: {method}")

    badge, division = parse_identification_block(text)

    payload = AffidavitPayload(
        region_jurisdiction  = parse_region_jurisdiction(text),
        deponent_name        = parse_deponent_name(text),
        witness_served       = parse_witness_served(text),
        personally_delivered = parse_personally_delivered(text),
        badge_number         = badge,
        division             = division,
    )

    warnings = validate(payload)
    if warnings:
        for w in warnings:
            log.warning(f"Validation warning: {w}")
    else:
        log.info("All fields extracted and validated successfully.")

    result = asdict(payload)
    result["_meta"] = {
        "source_file":         str(pdf_path.name),
        "extraction_method":   method,
        "validation_warnings": warnings,
    }
    return result


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Extract Affidavit of Service fields to JSON.")
    parser.add_argument("pdf", nargs="?", default="Sample_Inbound_Form.pdf",
                        help="Path to the scanned PDF (default: Sample_Inbound_Form.pdf)")
    parser.add_argument("--output", "-o", default=None,
                        help="Output JSON file path (prints to stdout if omitted)")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    args = parser.parse_args()

    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)

    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        log.error(f"File not found: {pdf_path}")
        sys.exit(1)

    result = process(pdf_path)
    output_json = json.dumps(result, indent=2)

    if args.output:
        Path(args.output).write_text(output_json)
        log.info(f"JSON written to {args.output}")
    else:
        print(output_json)


if __name__ == "__main__":
    main()
