# -*- coding: utf-8 -*-
"""Shared atomic file-write helpers.

Writes are made atomic by writing to a temp file in the SAME directory, then
renaming onto the target. This is the standard read-after-write contract:
a reader never observes an empty or partially-written target, and a crash
or Ctrl+C mid-write leaves the previous file intact.

Usage::

    from atomic_write import atomic_write_text, atomic_write_bytes, atomic_write_json
    atomic_write_text(path, content)
"""

import os
import tempfile
from pathlib import Path


def _atomic_path(path):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def atomic_write_bytes(path, payload):
    p = _atomic_path(path)
    fd, tmp = tempfile.mkstemp(prefix=f'.{p.name}.tmp-', dir=p.parent)
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)  # atomic on POSIX and Windows
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(path, content, encoding='utf-8'):
    if isinstance(content, bytes):
        content = content.decode(encoding)
    atomic_write_bytes(path, content.encode(encoding))


def atomic_write_json(path, obj, indent=2, ensure_ascii=False):
    import json
    content = json.dumps(obj, indent=indent, ensure_ascii=ensure_ascii) + '\n'
    atomic_write_text(path, content)
