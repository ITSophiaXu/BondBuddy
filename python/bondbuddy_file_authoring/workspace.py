"""Phase 1: resolve host-declared names without allowing caller-selected roots."""
import hashlib
import json
import re
import stat
from pathlib import Path


def _regular(path, limit):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit
            or path.resolve() != path):
        raise ValueError('AUTHORING_SHARED_INPUT_UNSAFE')
    return path


def shared_input(root, logical):
    root = Path(root).absolute()
    manifest = root / 'shared-inputs.json'
    if not manifest.exists() and not manifest.is_symlink():
        return None  # Legacy workspace, or trusted host replay in a private directory.
    task = root.parent.parent.name == 'tasks' and root.name.startswith('attempt-')
    validation = root.parent.parent.name == 'host' and root.parent.name == 'validation' and root.name.startswith('bb-word-quality-')
    if (not (task or validation)
            or root != root.resolve() or not isinstance(logical, str)
            or not re.fullmatch(r'materials/m\d+\.[a-z0-9]+|knowledge/k\d+\.md|data/direct-material-index\.jsonl', logical)):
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
    return _regular(root.parents[2] / 'shared' / logical, 100 << 20)
