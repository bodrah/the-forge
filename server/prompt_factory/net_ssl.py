"""One TLS setup for the web calls made with urllib (CivitAI, Hugging Face).

Python's urllib trusts the PC's own (Windows) certificate list. Windows adds a
new root certificate only when a browser asks for it, so a PC can hold an old,
expired root that the browser never uses: then a valid site fails here with
"certificate has expired" while the browser shows it fine. certifi (installed
with requests) carries an up-to-date list - the one requests already uses for
the file downloads - so these calls use it too.
"""
from __future__ import annotations

import ssl

_ctx: ssl.SSLContext | None = None


def context() -> ssl.SSLContext:
    global _ctx
    if _ctx is None:
        try:
            import certifi

            _ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:  # noqa: BLE001 - no certifi: the PC's own list
            _ctx = ssl.create_default_context()
    return _ctx


def explain(err: object) -> str:
    """The error text, plus what to check when the certificate check failed."""
    s = str(err)
    if "CERTIFICATE_VERIFY_FAILED" in s or "certificate verify failed" in s:
        s += (" - Check this PC's date and time (Windows: Settings > Time & language > "
              "Set time automatically). An antivirus that scans web traffic (\"web shield\", "
              "\"HTTPS scanning\") can also cause this.")
    return s
