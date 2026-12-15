"""Read-side check for shared inputs linked into a File Authoring attempt.

The host (apps/worker/src/file-authoring-workspace.ts) creates the run workspace,
prepares shared/ once per lease, links materials/, knowledge/ and data/ into each
attempt directory, and removes everything when the lease ends. This module does
none of that: it runs inside the attempt (agent tools and helper scripts) and
decides whether a relative name such as ``materials/m0.docx`` may be read through
one of those links.

Most tools refuse any path that leaves the attempt directory or passes through a
link. ``shared_input`` is the single exception, and only for a name that is
declared with its hash in ``shared-inputs.json``, pinned in ``input.json``, and
reached through a host link that still points at the run's ``shared/`` directory.
It returns ``None`` in a flat workspace (no binding file), where callers keep
their existing checks.
"""
import hashlib
import json
import os
import re
import stat
from pathlib import Path

BINDING_FILE = 'shared-inputs.json'
LINKS = ('materials', 'knowledge', 'data')
NAME = re.compile(r'materials/m\d+\.[a-z0-9]+|knowledge/[^\\:\x00-\x1f\x7f]+\.md|data/direct-material-index\.jsonl')


def _regular(path, limit):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit
            or path.resolve() != path):
        raise ValueError('AUTHORING_SHARED_INPUT_UNSAFE')
    return path


def _linked_directory(root, name):
    """Resolve root/<name>, which must be a host link to <run>/shared/<name>."""
    link = root / name
    if name not in LINKS or not (link.is_symlink() or (hasattr(link, 'is_junction') and link.is_junction())):
        raise ValueError('AUTHORING_SHARED_INPUT_UNSAFE')
    # Attempts live at <run>/tasks/<task>/attempt-*, so the run root is parents[2].
    target = Path(os.path.realpath(link))
    if target != (root.parents[2] / 'shared' / name).resolve() or not target.is_dir():
        raise ValueError('AUTHORING_SHARED_INPUT_UNSAFE')
    return target


def shared_input(root, logical):
    root = Path(root).absolute()
    manifest = root / BINDING_FILE
    if not manifest.exists() and not manifest.is_symlink():
        return None  # Flat workspace: the caller's own checks apply.
    if (not (root.parent.parent.name == 'tasks' and root.name.startswith('attempt-'))
            or root != root.resolve() or not isinstance(logical, str) or len(logical) > 1040
            or not NAME.fullmatch(logical)
            or any(not part or part in ('.', '..') or part.endswith(('.', ' ')) for part in logical.split('/'))):
        raise ValueError('AUTHORING_SHARED_INPUT_UNSAFE')
    mapping = json.loads(_regular(manifest, 2 << 20).read_bytes())
    locked = _regular(root / 'input.json', 32 << 20).read_bytes()
    if (mapping.get('version') != 'authoring-shared-v1'
            or mapping.get('input_sha256') != hashlib.sha256(locked).hexdigest()
            or not re.fullmatch('[a-f0-9]{64}', mapping['files'].get(logical, ''))):
        raise ValueError('AUTHORING_SHARED_INPUT_UNBOUND')
    if not logical.startswith('data/'):
        data = json.loads(locked)
        group, key = ('materials', 'path') if logical.startswith('materials/') else ('knowledge', 'local_path')
        if not any(item.get(key) == logical and item.get('sha256') == mapping['files'][logical]
                   for item in data.get(group, [])):
            raise ValueError('AUTHORING_SHARED_INPUT_UNBOUND')
    directory, name = logical.split('/', 1)
    return _regular(_linked_directory(root, directory) / name, 100 << 20)
