import os

from django.conf import settings


ALLOWED_EXTENSIONS = {'.pdf', '.csv', '.tsv', '.xlsx', '.xls'}

ALLOWED_CONTENT_TYPES = {
    '.pdf': {'application/pdf', 'application/x-pdf', 'application/octet-stream'},
    '.csv': {
        'text/csv',
        'text/plain',
        'application/csv',
        'application/vnd.ms-excel',
        'application/octet-stream',
    },
    '.tsv': {
        'text/tab-separated-values',
        'text/plain',
        'application/octet-stream',
    },
    '.xlsx': {
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'application/octet-stream',
        'application/zip',
    },
    '.xls': {
        'application/vnd.ms-excel',
        'application/octet-stream',
    },
}

_BINARY_SIGNATURES = (
    b'%PDF',
    b'MZ',
    b'\x7fELF',
    b'PK\x03\x04',
    b'\xd0\xcf\x11\xe0',
    b'\x89PNG',
    b'\xff\xd8\xff',
    b'GIF8',
)


class UploadValidationError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def validate_statement_upload(file_obj):
    """
    Validate uploaded bank statement size, extension, MIME type, and file signature.
    Raises UploadValidationError with an HTTP status code on invalid input.
    """
    if not file_obj:
        raise UploadValidationError('Please select a file to upload.', status_code=400)

    size = getattr(file_obj, 'size', None)
    max_bytes = getattr(settings, 'MAX_UPLOAD_SIZE_BYTES', 25 * 1024 * 1024)
    if size is None or size <= 0:
        raise UploadValidationError('The uploaded file is empty.', status_code=400)
    if size > max_bytes:
        max_mb = max_bytes // (1024 * 1024) or 1
        raise UploadValidationError(
            f'File size exceeds the maximum allowed limit of {max_mb} MB.',
            status_code=413,
        )

    filename = getattr(file_obj, 'name', '') or ''
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadValidationError(
            'Unsupported file type. Please upload a PDF, CSV, TSV, XLSX, or XLS bank statement.',
            status_code=400,
        )

    content_type = (getattr(file_obj, 'content_type', '') or '').split(';', 1)[0].strip().lower()
    if content_type and content_type not in ALLOWED_CONTENT_TYPES[ext]:
        raise UploadValidationError(
            'Unsupported file content type for the selected bank statement.',
            status_code=400,
        )

    try:
        header = file_obj.read(8192)
    finally:
        if hasattr(file_obj, 'seek'):
            file_obj.seek(0)

    if not header:
        raise UploadValidationError('The uploaded file is empty.', status_code=400)

    if ext == '.pdf' and not header.startswith(b'%PDF'):
        raise UploadValidationError('Invalid PDF file. Please upload a genuine bank statement PDF.', status_code=400)

    if ext == '.xlsx' and not header.startswith(b'PK\x03\x04'):
        raise UploadValidationError('Invalid Excel (.xlsx) file.', status_code=400)

    if ext == '.xls' and not header.startswith(b'\xd0\xcf\x11\xe0'):
        raise UploadValidationError('Invalid Excel (.xls) file.', status_code=400)

    if ext in ('.csv', '.tsv'):
        if header.startswith(_BINARY_SIGNATURES) or b'\x00' in header:
            raise UploadValidationError('Invalid text statement file.', status_code=400)
