"""Build the import bookmarklet for this site's origin.

The bookmarklet source and build script live in browser-extension/, so the
next-role UI serves exactly what the standalone build produces.
"""

import importlib.util
from functools import lru_cache

from django.conf import settings

BUILD_SCRIPT = settings.BASE_DIR / "browser-extension" / "build_bookmarklet.py"


@lru_cache(maxsize=1)
def _builder():
    spec = importlib.util.spec_from_file_location("build_bookmarklet", BUILD_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=8)
def bookmarklet_url(origin):
    return _builder().build_url(origin)
