"""Original report identity is the exact filename within one batch."""
import re
import unicodedata

MAX_PDFS = 100
MAX_PDF_BYTES = 20_000_000
MAX_BATCH_PDF_BYTES = 200_000_000


def safe_pdf_name(name):
    return (isinstance(name, str) and 4 < len(name) <= 255 and name.lower().endswith('.pdf')
            and name == name.strip() and not any(
                ch in '/\\:*?"<>|' or unicodedata.category(ch) in ('Cc', 'Cf', 'Cs') for ch in name))


def is_pdf(data):
    # Type guard only. Never extract measurements or interpret embedded programs.
    return bool(re.match(rb'%PDF-(?:1\.[0-7]|2\.0)[\r\n]', data)
                and data[-1024:].rstrip().endswith(b'%%EOF') and b' obj' in data)


def fits_limits(files):
    return (len(files) <= MAX_PDFS and sum(f['byte_size'] for f in files) <= MAX_BATCH_PDF_BYTES
            and all(0 < f['byte_size'] <= MAX_PDF_BYTES for f in files))
