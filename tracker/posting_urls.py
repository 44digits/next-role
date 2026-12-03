"""Normalize job posting URLs before duplicate checks.

Mirrors nextRoleCleanPostingUrl in browser-extension/src/extract/extract.js:
remove tracking query parameters and plain fragments, but keep hash routes
such as ``#/jobs/42`` that identify the page. Untouched parameters keep their
original encoding and order, so URLs without tracking parameters are
returned unchanged apart from a dropped fragment.
"""

from urllib.parse import unquote_plus, urlsplit, urlunsplit

TRACKING_PARAMS = frozenset(
    name.lower()
    for name in (
        "gclid",
        "fbclid",
        "msclkid",
        "dclid",
        "mc_cid",
        "mc_eid",
        "_hsenc",
        "_hsmi",
        "gh_src",
        "lever-source",
        "lever-origin",
        "trk",
        "trackingId",
        "refId",
    )
)


def is_tracking_param(name):
    name = name.lower()
    return name.startswith("utm_") or name in TRACKING_PARAMS


def normalize_posting_url(url):
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        return url.strip()
    query = "&".join(
        segment
        for segment in parts.query.split("&")
        if segment and not is_tracking_param(unquote_plus(segment.split("=", 1)[0]))
    )
    fragment = parts.fragment
    if not (fragment.startswith("/") or fragment.startswith("!")):
        fragment = ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, fragment))
