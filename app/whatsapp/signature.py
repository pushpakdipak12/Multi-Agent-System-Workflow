"""Twilio's webhook signature (X-Twilio-Signature).

Twilio takes the full URL it called, appends every POST parameter as name+value sorted by
name, signs that with HMAC-SHA1 using the account's Auth Token, and sends it Base64-encoded.
This follows twilio-python's RequestValidator (a test checks the two agree when the twilio
package is installed), including trying the URL with and without the port.
"""
import base64
import hashlib
import hmac
from urllib.parse import urlparse, urlunparse


def compute(token: str, url: str, params: dict[str, str]) -> str:
    s = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), s.encode("utf-8"), hashlib.sha1).digest()).decode()


def _port_variants(url: str) -> list[str]:
    p = urlparse(url)
    host = p.hostname or ""
    port = p.port or (443 if p.scheme == "https" else 80)
    return list(dict.fromkeys([url, urlunparse(p._replace(netloc=host)),
                               urlunparse(p._replace(netloc=f"{host}:{port}"))]))


def valid_signature(token: str | None, urls: list[str], params: dict[str, str], header: str | None) -> bool:
    """True if the header matches the signature for any of the candidate URLs."""
    if not token or not header:
        return False
    for url in urls:
        for u in _port_variants(url):
            if hmac.compare_digest(compute(token, u, params), header.strip()):
                return True
    return False


def sign(token: str, url: str, params: dict[str, str]) -> str:
    """For tests and the local simulator."""
    return compute(token, url, params)
