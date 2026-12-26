"""How an open-link visitor is named in sessions, analytics, and the audit log.

An open link has no email address. Each browser still needs a stable identity
so reading time, the NDA, and visits stay apart. The stored value is a
synthetic address that never receives mail; admins see "Anonymous visitor".
"""

import secrets

ANONYMOUS_DOMAIN = "open.snug.invalid"
ANONYMOUS_LABEL = "Anonymous visitor"


def new_anonymous() -> str:
    """A unique identity for one browser opening an open link."""
    return f"anonymous-{secrets.token_hex(8)}@{ANONYMOUS_DOMAIN}"


def is_anonymous(email: str) -> bool:
    address = email.strip().casefold()
    return address.endswith(f"@{ANONYMOUS_DOMAIN}") and address.startswith("anonymous-")


def label(email: str) -> str:
    """What admins read: the address, or Anonymous visitor for an open link."""
    return ANONYMOUS_LABEL if is_anonymous(email) else email


def watermark(email: str) -> str:
    """The name stamped on pages and downloads."""
    return "Open link" if is_anonymous(email) else email
