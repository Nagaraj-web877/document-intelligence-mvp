# Autonomous Document Intelligence & Error Reconciliation (MVP)

## What it does
- Uploads a Purchase Order, Delivery Note and Invoice.
- Extracts common fields from digital PDFs and images.
- Compares quantity, unit price and supplier name.
- Flags missing or mismatched values.
- Displays evidence snippets and exports a JSON reconciliation report.
- Includes a human-review decision; it does not approve payments.

## Run locally
1. Install Python 3.10 or newer.
2. (Optional but recommended for scanned PDFs/images) Install Tesseract OCR:
   - Windows: install the Tesseract OCR application and add its install folder to PATH.
   - Ubuntu: `sudo apt-get install tesseract-ocr`
   - macOS: `brew install tesseract`
3. Open a terminal in this folder:
   ```bash
   python -m venv .venv
   # Windows: .venv\\Scripts\\activate
   # macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   streamlit run app.py
   ```
4. Open the local URL printed by Streamlit (usually http://localhost:8501).

## Demo document format
For reliable first testing, create three text-based PDFs with labels:
- `Supplier: ABC Technologies`
- `PO Number: PO-1001`
- `Quantity: 100`
- `Unit Price: 50000`
- `Total Amount: 5000000`

Use different quantities in the delivery note/invoice to test discrepancy detection.

## Deploy free
Push this folder to a GitHub repository, then create a Streamlit Community Cloud app:
- Main file: `app.py`
- Requirements: `requirements.txt`
- System packages: `packages.txt`

For a first demo, use non-confidential sample documents. Do not upload real company financial documents to a public demo.
