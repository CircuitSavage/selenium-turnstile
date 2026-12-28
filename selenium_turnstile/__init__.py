"""selenium-turnstile: solve Cloudflare Turnstile in Selenium via Peak.

Public API::

    from selenium_turnstile import solve_turnstile
    token = solve_turnstile(driver, api_key="pk_...")
"""

from __future__ import annotations

from .peak import (
    DEFAULT_API_URL,
    TASK_CLOUDFLARE_5S,
    TASK_TURNSTILE,
    PeakClient,
    PeakError,
    PeakProxyError,
    build_solve_payload,
)
from .solver import (
    inject_token,
    read_sitekey,
    sitekey_from_src,
    solve_turnstile,
    watch_turnstile,
)

__version__ = "0.2.5"

__all__ = [
    "solve_turnstile",
    "watch_turnstile",
    "read_sitekey",
    "sitekey_from_src",
    "inject_token",
    "PeakClient",
    "PeakError",
    "PeakProxyError",
    "build_solve_payload",
    "DEFAULT_API_URL",
    "TASK_TURNSTILE",
    "TASK_CLOUDFLARE_5S",
    "__version__",
]
