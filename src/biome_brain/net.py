"""HTTPS downloads with a certificate list that is up to date.

On Windows, Python's ssl loads the trusted roots from the Windows certificate
store, and a store that also holds expired ones (old Let's Encrypt
cross-signs such as DST Root CA X3) makes OpenSSL build a chain through an
expired certificate and refuse sites Windows itself accepts ("certificate
verify failed: certificate has expired" from Geofabrik). Checking against
certifi's current list avoids that, and is what requests (osmnx's Overpass
client) already does.

Certificates are always verified. If certifi's list rejects a site (a company
proxy whose root is only in the Windows store), the system list is tried
once. Setting SSL_CERT_FILE uses that file instead, as usual.
"""

from __future__ import annotations

import os
import ssl
import urllib.error
import urllib.request

_ctx: ssl.SSLContext | None = None


def _certifi_context() -> ssl.SSLContext | None:
    global _ctx
    if _ctx is None:
        if os.environ.get("SSL_CERT_FILE"):
            return None                     # the user's own choice wins
        try:
            import certifi
        except ImportError:
            return None
        _ctx = ssl.create_default_context(cafile=certifi.where())
    return _ctx


def urlopen(req, timeout: float = 60):
    """urllib.request.urlopen, verified against certifi's roots (then the
    system's, if certifi's reject the site)."""
    ctx = _certifi_context()
    if ctx is None:
        return urllib.request.urlopen(req, timeout=timeout)
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=ctx)
    except urllib.error.URLError as e:
        if not isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
            raise
        return urllib.request.urlopen(req, timeout=timeout)
