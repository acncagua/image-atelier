"""TLS configuration and certificate diagnostics for OpenAI requests."""
from contextlib import contextmanager
import json
import logging
import ssl
import sys
import threading
import time

import httpx

from local_config import openai_ca_store
from persistence import now


CERTIFICATE_ERROR_MESSAGE = (
    'OpenAIへのTLS証明書の検証に失敗しました。リクエストは未送信です。'
    'Windowsの信頼済み証明書とAtelierの接続設定を確認してください。'
)
_log_lock = threading.Lock()


class OpenAICertificateError(Exception):
    """The TLS handshake failed before sending the HTTP request."""


def _certificate_error(error):
    while error is not None:
        if isinstance(error, ssl.SSLCertVerificationError):
            return error
        error = error.__cause__
    return None


@contextmanager
def openai_client(*, timeout, log_dir, operation, job_id=None):
    ca_store = openai_ca_store()
    verify = True
    if ca_store == 'windows':
        if sys.platform != 'win32':
            raise ValueError('openai_ca_storeのwindowsはWindowsでのみ利用できます。')
        verify = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        verify.load_default_certs(ssl.Purpose.SERVER_AUTH)

    certificate_error = None
    started = time.monotonic()

    def trace(event, info):
        nonlocal certificate_error
        if event == 'connection.start_tls.failed':
            # Capture the original TLS error before transport exception mapping.
            certificate_error = _certificate_error(info.get('exception'))

    try:
        with httpx.Client(timeout=timeout, verify=verify, trust_env=False, follow_redirects=False) as client:
            yield client, {'trace': trace}
    except httpx.ConnectError as error:
        certificate_error = certificate_error or _certificate_error(error)
        if certificate_error is None:
            raise
        entry = {
            'timestamp': now(),
            'operation': operation,
            'stage': 'tls_handshake',
            'ca_store': ca_store,
            'verify_code': getattr(certificate_error, 'verify_code', None),
            'verify_message': getattr(certificate_error, 'verify_message', None),
            'elapsed_ms': round((time.monotonic() - started) * 1000, 1),
        }
        if job_id is not None:
            entry['job_id'] = job_id
        line = json.dumps(entry, ensure_ascii=False)
        try:
            with _log_lock, (log_dir / 'openai-tls.log').open('a', encoding='utf-8') as log:
                log.write(line + '\n')
        except OSError:
            logging.getLogger(__name__).warning('openai-tls.logへの記録に失敗しました。%s', line)
        raise OpenAICertificateError(CERTIFICATE_ERROR_MESSAGE) from error
