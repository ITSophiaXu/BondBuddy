"""Small shared helpers (host side)."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

# Package root: knowledge/, schemas/ and agent/ live next to the modules.
ROOT = Path(__file__).resolve().parent
SCHEMAS = ROOT / "schemas"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _check(data: Any, schema: dict, where: str) -> None:
    """The subset of JSON Schema used by schemas/*.json: type, enum, required, properties, items."""
    kinds = schema.get("type")
    if kinds is not None:
        kinds = kinds if isinstance(kinds, list) else [kinds]
        ok = any((k == "integer" and isinstance(data, int) and not isinstance(data, bool))
                 or (k == "number" and isinstance(data, (int, float)) and not isinstance(data, bool))
                 or (k in _TYPES and isinstance(data, _TYPES[k])) for k in kinds)
        if not ok:
            raise ValueError(f"{where}: expected {'/'.join(kinds)}")
    if "enum" in schema and data not in schema["enum"]:
        raise ValueError(f"{where}: {data!r} not in {schema['enum']}")
    if isinstance(data, dict):
        for key in schema.get("required", []):
            if key not in data:
                raise ValueError(f"{where}: missing {key}")
        for key, sub in (schema.get("properties") or {}).items():
            if key in data:
                _check(data[key], sub, f"{where}.{key}")
    if isinstance(data, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(data):
            _check(item, schema["items"], f"{where}[{i}]")


def validate(data: Any, schema_name: str) -> None:
    """Validate an artifact against schemas/<name>.schema.json (raises ValueError).
    No third-party dependency: only the keywords these schemas use are checked."""
    _check(data, read_json(SCHEMAS / f"{schema_name}.schema.json"), schema_name)


CN_NUM = "零一二三四五六七八九十"


def norm_space(text: str) -> str:
    return re.sub(r"[\s\u3000]+", "", text or "")


def iso(d: date) -> str:
    return d.isoformat()
