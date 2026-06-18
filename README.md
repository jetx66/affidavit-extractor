# Affidavit of Service Extractor

**Candidate:** Hao Gao | WIN: 528195  
**Role:** Systems Officer — Centre of Forensic Sciences, Ministry of the Solicitor General  

---

## Overview

A lightweight Python script that processes scanned Affidavit of Service PDFs and outputs a validated JSON payload. It uses `pdfplumber` for direct text extraction and falls back automatically to Tesseract OCR when extracted text is insufficient (e.g., heavily skewed or low-resolution scans).

---

## Setup

```bash
pip install pdfplumber pdf2image pytesseract pillow
# Tesseract must also be installed on the host OS:
# Ubuntu/Debian: sudo apt install tesseract-ocr
# macOS:         brew install tesseract
```

---

## Usage

```bash
# Basic — outputs JSON to stdout
python extract_affidavit.py Sample_Inbound_Form.pdf

# Save output to file
python extract_affidavit.py Sample_Inbound_Form.pdf --output result.json

# Enable debug logging
python extract_affidavit.py Sample_Inbound_Form.pdf --debug
```

---

## Output Schema

```json
{
  "form_type": "Affidavit of Service",
  "region_jurisdiction": "Central East",
  "deponent_name": "John Doe",
  "witness_served": "Custodian of Records, Datasync Global",
  "personally_delivered": true,
  "badge_number": 4812,
  "division": "Central East Region",
  "_meta": {
    "source_file": "Sample_Inbound_Form.pdf",
    "extraction_method": "direct",
    "validation_warnings": []
  }
}
```

---

## Operational Scenarios

### 1. Infrastructure & Monitoring: Handling a burst of 10,000 document uploads

To handle a sudden burst at scale, I would decouple ingestion from processing using a message queue (e.g., AWS SQS, Azure Service Bus, or a self-hosted RabbitMQ). Uploaded documents would be pushed to the queue immediately on arrival, and a pool of worker processes (containerized via Docker, orchestrated with Kubernetes or ECS) would consume and process jobs concurrently. Auto-scaling policies would spin up additional workers when queue depth exceeds a threshold, and scale back down during idle periods — keeping costs controlled without dropping documents. Failed jobs would be routed to a dead-letter queue for manual review rather than silently discarded.

The three KPIs I would monitor to ensure pipeline health are: **(1) Queue Depth** — rising depth signals worker capacity is falling behind the ingestion rate and triggers a scale-out event; **(2) Processing Latency (p95)** — the 95th-percentile time from document upload to JSON output, ensuring SLA compliance even during bursts; and **(3) Dead-Letter Queue Rate** — the percentage of documents that failed processing and were quarantined, which surfaces systemic extraction failures or unexpected document formats before they become widespread.

---

### 2. Data Integrity & Security: Sensitive data handling and multi-location rollout

All documents contain personally identifiable and legally sensitive information. In transit, files would be encrypted using TLS 1.2+ and stored at rest using AES-256 encryption. Access to the processing pipeline would be restricted via role-based access control (RBAC), with service accounts holding the minimum permissions required. Extracted JSON payloads would be written only to authenticated, access-logged storage endpoints — never to local disk on shared infrastructure. Audit logs would capture every document processed, by which worker, and what output was produced, supporting compliance with Ontario's Freedom of Information and Protection of Privacy Act (FIPPA).

For rolling out updates across locations with legacy hardware, I would use a phased deployment strategy: update one region or cluster at a time, validate output quality against a known-good test document set, then proceed. A version flag in the `_meta` block of every JSON output would allow tracking which script version processed each document, making it straightforward to identify and reprocess any documents processed by a faulty version. For legacy machines that cannot run newer Python runtimes, I would package the script as a self-contained executable using PyInstaller, eliminating dependency conflicts.

---

### 3. Exception Handling: Skewed or illegible documents

Every document processed by the pipeline would receive a confidence score. For direct extraction, confidence is measured by whether the expected fields are populated; for OCR, Tesseract's per-word confidence scores (available via `image_to_data()`) would be averaged across the page. Documents falling below a configurable threshold (e.g., 70% field completeness or OCR confidence) would not be failed outright — they would be flagged and routed to a separate quarantine queue for human review, while the rest of the pipeline continues processing unaffected.

The quarantine record would include the source filename, the confidence score, which fields failed to extract, and a rendered image of the problematic page to assist the reviewer. A monitoring alert would fire if the quarantine queue grows beyond a defined threshold (e.g., more than 5% of daily volume), prompting investigation of whether a new document variant or scanner configuration has been introduced. This approach ensures no document is silently lost, no downstream system receives incomplete data, and the pipeline never stalls waiting on a single unprocessable file.

---

## Design Decisions

- **pdfplumber first, OCR fallback:** Direct text extraction is faster and more accurate when available. OCR is reserved for genuinely unreadable inputs, avoiding unnecessary compute cost.
- **Regex over ML:** For a known, fixed form schema, targeted regular expressions are more predictable, auditable, and maintainable than a general-purpose NLP model. Patterns are documented inline.
- **`_meta` block:** Every output includes extraction method, source filename, and validation warnings — making outputs self-describing for downstream consumers and audit purposes.
- **Validation layer:** Fields are checked after extraction. Warnings are logged and included in output rather than causing hard failures, allowing partial results to be reviewed rather than discarded.
