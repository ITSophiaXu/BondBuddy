"""Write the review bundle without replacing an earlier result."""
import hashlib
import json
import os
import tempfile
from pathlib import Path


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode()


def jsonlines(rows):
    return b''.join(encoded(row) for row in rows)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def publish(directory, ledger_name, artifacts):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    # The per-case lock covers all files. The ledger is the final publication marker.
    for name, data in artifacts.items():
        path = directory / name
        if path.exists() and path.read_bytes() != data:
            raise ValueError('EVIDENCE_EXISTING_BUNDLE_DIFFERS')
    for name in [key for key in artifacts if key != ledger_name] + [ledger_name]:
        path = directory / name
        if path.exists():
            continue
        path.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            handle.write(artifacts[name])
        try:
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)
