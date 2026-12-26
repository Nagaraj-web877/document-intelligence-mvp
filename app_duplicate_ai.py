import io
import json
import hashlib
import re
from datetime import datetime

import fitz
import pandas as pd
import pytesseract
import streamlit as st
from PIL import Image

st.set_page_config(page_title='Document Intelligence & Reconciliation', page_icon='📄', layout='wide')
st.title('📄 Autonomous Document Intelligence & Error Reconciliation')
st.caption('MVP: PO + Delivery Note + Invoice → extraction → matching → discrepancy report')
st.info('Rule-based prototype. Findings require human review; this app does not approve payments.')


def read_pdf(data):
    pages = []
    with fitz.open(stream=data, filetype='pdf') as doc:
        for i, page in enumerate(doc):
            text = page.get_text('text').strip()
            method = 'PDF text'
            if not text:
                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
                with Image.open(io.BytesIO(pix.tobytes('png'))) as img:
                    text = pytesseract.image_to_string(img)
                method = 'OCR'
            pages.append((i + 1, text, method))
    return pages


def read_document(uploaded):
    data = uploaded.getvalue()
    suffix = uploaded.name.lower().rsplit('.', 1)[-1]
    if suffix == 'pdf':
        return read_pdf(data)
    if suffix in ('png', 'jpg', 'jpeg', 'tif', 'tiff'):
        with Image.open(io.BytesIO(data)) as img:
            return [(1, pytesseract.image_to_string(img), 'OCR')]
    raise ValueError('Supported formats: PDF, PNG, JPG, TIFF')


# Horizontal whitespace prevents labels from accidentally capturing the next line.
PATTERNS = {
    'document_number': [r'(?:invoice|po|purchase order|delivery note|document)[ \t]*(?:no\.?|number|#)[ \t]*[:\-]?[ \t]*([A-Z0-9\-/]+)'],
    'supplier': [r'(?:supplier|vendor|seller)[ \t]*[:\-][ \t]*(.+)'],
    'po_reference': [r'^[ \t]*(?:po reference|po number|purchase order(?:[ \t]+number)?)[ \t]*[:#-][ \t]*([A-Z0-9][A-Z0-9/-]*)'],
    'quantity': [r'(?:quantity|qty|units|delivered)[ \t]*[:\-]?[ \t]*([0-9]+(?:,[0-9]{3})*)(?![0-9,.])'],
    'unit_price': [r'(?:unit price|price per unit|rate)[ \t]*[:\-]?[ \t]*(?:₹|INR|Rs\.?)?[ \t]*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?)(?![0-9,.])'],
    'total': [r'\b(?:grand total|invoice total|total amount|total)[ \t]*[:\-]?[ \t]*(?:₹|INR|Rs\.?)?[ \t]*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?)(?![0-9,.])'],
}


def extract_fields(pages, filename):
    fields, evidence = {}, {}
    for key, patterns in PATTERNS.items():
        fields[key] = None
        evidence[key] = None
        for page_no, text, method in pages:
            match = None
            for pattern in patterns:
                match = re.search(pattern, text, re.I | re.M)
                if match:
                    break
            if not match:
                continue
            raw = match.group(1).strip()
            try:
                value = (int(raw.replace(',', '')) if key == 'quantity' else
                         float(raw.replace(',', '')) if key in ('unit_price', 'total') else raw)
            except ValueError:
                continue
            start = text.rfind('\n', 0, match.start()) + 1
            end = text.find('\n', match.end())
            if end == -1:
                end = len(text)
            fields[key] = value
            evidence[key] = {'filename': filename, 'page': page_no, 'method': method,
                             'value': value, 'source_text': text[start:end].strip()}
            break
    return fields, evidence


def process_upload(uploaded, role):
    pages = read_document(uploaded)
    fields, evidence = extract_fields(pages, uploaded.name)
    return {**fields, 'role': role, 'filename': uploaded.name, 'pages': len(pages),
            'text_length': sum(len(t) for _, t, _ in pages), 'evidence': evidence,
            'source_pages': pages}


def money(x):
    return f'₹{x:,.2f}' if x is not None else 'Not extracted'


def evidence_text(rec, key):
    e = rec['evidence'].get(key)
    if not e:
        return f"{rec['role']}: {key} not located"
    return f"{e['filename']} p.{e['page']}: {e['source_text']}"


def reconcile(po, dn, inv):
    findings = []
    def add(check, status, detail, evidence):
        findings.append({'Check': check, 'Status': status, 'Finding': detail, 'Evidence': evidence})

    def ev(key, *records):
        return ' | '.join(evidence_text(r, key) for r in records)

    for title, a, b in [('Ordered vs delivered quantity', po, dn),
                         ('Delivered vs invoiced quantity', dn, inv)]:
        x, y = a['quantity'], b['quantity']
        if x is None or y is None:
            add(title, 'MISSING DATA', 'Check quantities in both source documents.', ev('quantity', a, b))
        elif x == y:
            add(title, 'MATCH', f'Both show {x} units.', ev('quantity', a, b))
        else:
            
            if a is po:
                shortfall = x - y
                detail = (f'{x} units ordered and {y} delivered; {shortfall} units short.'
                          if shortfall > 0 else f'{abs(shortfall)} units delivered above the ordered quantity.')
            else:
                difference = y - x
                detail = (f'{x} units delivered and {y} invoiced; {difference} additional units invoiced.'
                          if difference > 0 else f'{abs(difference)} fewer units invoiced than delivered.')
            if a is dn:
                price = inv['unit_price']
                if price is None:
                    detail += ' Indicative amount unavailable (missing invoice unit price).'
                else:
                    detail += f' Absolute difference value: {money(abs(y-x)*price)} before adjustments.'
                    detail += ' Invoiced quantity is ' + ('higher.' if y > x else 'lower.')
            add(title, 'REVIEW', detail, ev('quantity', a, b))

    x, y = po['unit_price'], inv['unit_price']
    if x is None or y is None:
        add('PO vs invoice unit price', 'MISSING DATA', 'Check unit prices.', ev('unit_price', po, inv))
    else:
        add('PO vs invoice unit price', 'MATCH' if abs(x-y) < 0.01 else 'REVIEW',
            f'PO: {money(x)}; invoice: {money(y)}.', ev('unit_price', po, inv))

    x, y = po['supplier'], inv['supplier']
    if not x or not y:
        add('Supplier name', 'MISSING DATA', 'Check supplier names.', ev('supplier', po, inv))
    else:
        same = x.strip().casefold() == y.strip().casefold()
        add('Supplier name', 'MATCH' if same else 'REVIEW', f'PO: {x}; invoice: {y}.', ev('supplier', po, inv))

    def norm(s):
        return s.strip().upper().replace(' ', '') if s else ''
    # A PO's own document number can identify the PO when no reference label exists.
    po_key = 'po_reference' if po['po_reference'] else 'document_number'
    for other in (dn, inv):
        x, y = norm(po[po_key]), norm(other['po_reference'])
        title = f'PO reference: Purchase Order vs {other["role"]}'
        evidence = evidence_text(po, po_key) + ' | ' + evidence_text(other, 'po_reference')
        if not x or not y:
            add(title, 'MISSING DATA', 'Check PO identifiers in both documents.', evidence)
        else:
            add(title, 'MATCH' if x == y else 'REVIEW', f'PO: {x}; {other["role"]}: {y}.', evidence)

    qty, price, total = inv['quantity'], inv['unit_price'], inv['total']
    if any(v is None for v in (qty, price, total)):
        add('Invoice arithmetic validation', 'MISSING DATA', 'Check invoice quantity, price and total.',
            ev('quantity', inv) + ' | ' + ev('unit_price', inv) + ' | ' + ev('total', inv))
    else:
        calculated = qty * price
        same = abs(calculated-total) <= 1.0
        detail = f'Calculated {money(calculated)}; invoice total {money(total)}.'
        if not same:
            detail += ' Check taxes, freight, discounts and other adjustments.'
        add('Invoice arithmetic validation', 'MATCH' if same else 'REVIEW', detail,
            ' | '.join(ev(k, inv) for k in ('quantity', 'unit_price', 'total')))
    x = po['total']
    if x is None or total is None:
        add('PO total vs Invoice total', 'MISSING DATA', 'Check both totals.', ev('total', po, inv))
    else:
        same = abs(x-total) <= 1.0
        detail = f'PO: {money(x)}; invoice: {money(total)}.'
        if not same:
            detail += ' Check taxes, freight, discounts and other adjustments.'
        add('PO total vs Invoice total', 'MATCH' if same else 'REVIEW', detail, ev('total', po, inv))
    return findings


st.sidebar.header('1. Upload transaction documents')
types = ['pdf', 'png', 'jpg', 'jpeg', 'tif', 'tiff']
po_file = st.sidebar.file_uploader('Purchase Order (PO)', type=types, key='po')
dn_file = st.sidebar.file_uploader('Delivery Note', type=types, key='dn')
inv_file = st.sidebar.file_uploader('Supplier Invoice', type=types, key='inv')
files = (po_file, dn_file, inv_file)
signature = tuple((f.name, hashlib.sha256(f.getvalue()).hexdigest()) if f else None for f in files)
if st.session_state.get('signature') != signature:
    st.session_state.pop('records', None)
    st.session_state.pop('review', None)
    st.session_state.pop('review_note', None)
    st.session_state.pop('ai_explanation', None)
if st.sidebar.button('Run reconciliation', type='primary', use_container_width=True):
    st.session_state.pop('records', None)
    st.session_state.pop('duplicate_result', None)
    st.session_state.pop('review', None)
    st.session_state.pop('review_note', None)
    st.session_state.pop('ai_explanation', None)
    if not all(files):
        st.sidebar.error('Please upload all three documents.')
    else:
        try:
            with st.spinner('Extracting and comparing documents...'):
                records = {role: process_upload(f, role) for role, f in
                           zip(('Purchase Order', 'Delivery Note', 'Invoice'), files)}
            st.session_state['records'] = records
            st.session_state['signature'] = signature
            inv_record = records['Invoice']
            supplier = inv_record.get('supplier')
            number = inv_record.get('document_number')
            history = st.session_state.setdefault('invoice_history', {})
            if not supplier or not number:
                duplicate = {'Check': 'Session duplicate invoice', 'Status': 'MISSING DATA',
                             'Finding': 'Supplier or invoice number not extracted; cannot check duplicates.',
                             'Evidence': f'{evidence_text(inv_record, "supplier")} | {evidence_text(inv_record, "document_number")}'}
            else:
                identity = (supplier.strip().casefold(), number.strip().upper())
                if identity in history:
                    previous = history[identity]
                    duplicate = {'Check': 'Session duplicate invoice', 'Status': 'REVIEW',
                                 'Finding': f'Possible repeat of {number} from {supplier}; first processed at {previous["time"]}.',
                                 'Evidence': f'{previous["filename"]} | {evidence_text(inv_record, "supplier")} | {evidence_text(inv_record, "document_number")}'}
                else:
                    duplicate = {'Check': 'Session duplicate invoice', 'Status': 'MATCH',
                                 'Finding': 'No earlier submission with this supplier and invoice number in this session.',
                                 'Evidence': f'{evidence_text(inv_record, "supplier")} | {evidence_text(inv_record, "document_number")}'}
                    history[identity] = {'filename': inv_record['filename'], 'time': datetime.now().isoformat(timespec='seconds')}
            st.session_state['duplicate_result'] = duplicate
        except Exception as e:
            st.error(f'Could not process documents: {e}')
if 'records' not in st.session_state:
    st.subheader('2. Ready for reconciliation')
    st.write('Upload all three documents, then select Run reconciliation. For the first test, use clearly labelled fields such as Quantity: 100, Unit Price: 50000, Supplier: ABC Technologies and PO Number: PO-1001.')
    st.stop()
records = st.session_state['records']
st.subheader('3. Extracted information')
columns = ['role', 'filename', 'document_number', 'supplier', 'po_reference', 'quantity', 'unit_price', 'total', 'pages']
st.dataframe(pd.DataFrame([{k: r.get(k) for k in columns} for r in records.values()]), use_container_width=True, hide_index=True)
po, dn, inv = (records[k] for k in ('Purchase Order', 'Delivery Note', 'Invoice'))
findings = reconcile(po, dn, inv)
if 'duplicate_result' in st.session_state:
    findings.append(st.session_state['duplicate_result'])
st.subheader('4. Reconciliation dashboard')
findings_df = pd.DataFrame(findings)
matched = sum(item['Status'] == 'MATCH' for item in findings)
review_count = sum(item['Status'] == 'REVIEW' for item in findings)
missing_count = sum(item['Status'] == 'MISSING DATA' for item in findings)
metric_cols = st.columns(4)
metric_cols[0].metric('Total checks', len(findings))
metric_cols[1].metric('Matched', matched)
metric_cols[2].metric('Requires review', review_count)
metric_cols[3].metric('Missing data', missing_count)

st.subheader('5. Reconciliation results')
st.dataframe(findings_df, use_container_width=True, hide_index=True)

# Optional local-LLM explanation. The rule-based reconciliation results remain authoritative.
st.subheader('6. AI-assisted explanation')
st.caption(
    'Optional explanation generated locally by Ollama. It does not change reconciliation '
    'statuses or make payment/fraud decisions. Verify all suggestions against the source documents.'
)
if st.button('Generate AI explanation', type='secondary'):
    try:
        from ai_service import generate_ai_explanation

        ai_documents = {}
        for role, rec in records.items():
            ai_documents[role] = {
                key: rec.get(key)
                for key in (
                    'document_number', 'supplier', 'po_reference',
                    'quantity', 'unit_price', 'total', 'filename'
                )
            }
            ai_documents[role]['evidence'] = {
                key: value for key, value in rec.get('evidence', {}).items() if value
            }

        ai_context = {
            'documents': ai_documents,
            'findings': findings,
            'summary': {
                'total_checks': len(findings),
                'matched': matched,
                'review': review_count,
                'missing_data': missing_count,
            },
        }

        with st.spinner('Ollama is preparing an explanation...'):
            st.session_state['ai_explanation'] = generate_ai_explanation(
                json.dumps(ai_context, ensure_ascii=False, indent=2, default=str)
            )
    except Exception as exc:
        st.session_state['ai_explanation'] = f'AI explanation unavailable: {exc}'

if st.session_state.get('ai_explanation'):
    explanation = st.session_state['ai_explanation']
    if explanation.startswith('AI explanation unavailable:'):
        st.error(explanation)
    else:
        st.markdown(explanation)
        st.info(
            'Human review required: this explanation is advisory only. '
            'The original MATCH / REVIEW / MISSING DATA results remain unchanged.'
        )

# Human review remains a recorded reviewer input; the app does not approve payments.
st.subheader('7. Human review')
review = st.radio('Review decision', ['Pending review', 'Approved by reviewer', 'Rejected / needs correction'], horizontal=True, key='review')
note = st.text_area('Reviewer note (optional in this demo)', key='review_note')
report = {'generated_at': datetime.now().isoformat(timespec='seconds'), 'review_decision': review,
          'reviewer_note': note,
          'ai_explanation': st.session_state.get('ai_explanation'),
          'documents': [{k: v for k, v in r.items() if k != 'source_pages'} for r in records.values()],
          'findings': findings}

st.subheader('8. Download reports')
json_bytes = json.dumps(report, indent=2, ensure_ascii=False).encode('utf-8')
st.download_button('Download reconciliation report (JSON)', json_bytes,
                   file_name='reconciliation_report.json', mime='application/json')

# Build an Excel workbook in memory with separate, reviewer-friendly worksheets.
summary_df = pd.DataFrame([
    {'Metric': 'Generated at', 'Value': report['generated_at']},
    {'Metric': 'Review decision', 'Value': review},
    {'Metric': 'Total checks', 'Value': len(findings)},
    {'Metric': 'Matched checks', 'Value': matched},
    {'Metric': 'Checks requiring review', 'Value': review_count},
    {'Metric': 'Missing-data checks', 'Value': missing_count},
    {'Metric': 'Reviewer note', 'Value': note},
    {'Metric': 'AI explanation', 'Value': st.session_state.get('ai_explanation', '')},
])
documents_df = pd.DataFrame([{k: r.get(k) for k in columns} for r in records.values()])
evidence_rows = []
for role, rec in records.items():
    for field, item in rec['evidence'].items():
        if item:
            evidence_rows.append({'Document role': role, 'Filename': item['filename'], 'Field': field,
                                  'Extracted value': item['value'], 'Page': item['page'],
                                  'Extraction method': item['method'], 'Exact source text': item['source_text']})
evidence_df = pd.DataFrame(evidence_rows, columns=['Document role', 'Filename', 'Field', 'Extracted value', 'Page', 'Extraction method', 'Exact source text'])
excel_buffer = io.BytesIO()
with pd.ExcelWriter(excel_buffer, engine='openpyxl') as writer:
    summary_df.to_excel(writer, sheet_name='Summary', index=False)
    documents_df.to_excel(writer, sheet_name='Documents', index=False)
    findings_df.to_excel(writer, sheet_name='Findings', index=False)
    evidence_df.to_excel(writer, sheet_name='Field Evidence', index=False)
    for worksheet in writer.book.worksheets:
        worksheet.freeze_panes = 'A2'
        worksheet.auto_filter.ref = worksheet.dimensions
        for cells in worksheet.columns:
            width = min(max(max(len(str(cell.value or '')) for cell in cells) + 2, 12), 55)
            worksheet.column_dimensions[cells[0].column_letter].width = width
st.download_button('Download reconciliation report (Excel)', excel_buffer.getvalue(),
                   file_name='reconciliation_report.xlsx',
                   mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
with st.expander('View extracted source text by page'):
    for role, rec in records.items():
        st.markdown(f'**{role} — {rec["filename"]}**')
        for page, text, method in rec['source_pages']:
            st.caption(f'Page {page} · {method}')
            st.text(text or 'No text extracted.')
st.caption('Duplicate checks compare supplier and invoice number on explicit submissions in this session only. Re-running the same transaction with the button counts as a repeat. No persistent history. Limitations: first matching field per document, whole-number quantities, single-line-item assumptions. OCR requires Tesseract on the host; verify all values against the originals. No automatic payment approval.')
