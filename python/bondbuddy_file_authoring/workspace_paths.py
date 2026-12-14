"""Paths of host inputs inside a task cwd (same rule as apps/worker/src/workspace-paths.ts).

A task cwd either holds its inputs itself (legacy layout) or reaches the run's read-only shared/ directory
through links the HOST created and declared in cwd/.workspace.json. The agent cannot change that file or the
links (cwd is read-only in the Codex permission profile), so an input is accepted when:
  * it is relative, has no '.'/'..' component, and
  * its first component is a declared link whose real path equals the declared target inside a declared read
    root, every later component is a real (non-link) entry, and the final path resolves to itself; or
  * there is no declared link for it and it resolves inside cwd without any link (the old rule).
"""
from __future__ import annotations

import json
from pathlib import Path

MANIFEST = '.workspace.json'


class WorkspacePathError(ValueError):
    pass


def _manifest(root: Path) -> dict | None:
    """cwd/.workspace.json (host-written, read-only), or None for a legacy cwd without shared inputs."""
    path = root / MANIFEST
    if not path.exists() and not path.is_symlink():
        return None
    st = path.lstat()
    if path.is_symlink() or not path.is_file() or st.st_nlink != 1 or st.st_size > 64 * 1024:
        raise WorkspacePathError('工作台声明文件无效')
    data = json.loads(path.read_text(encoding='utf-8'))
    if data.get('version') != 'run-workspace-v1' or not isinstance(data.get('links'), dict) \
            or not isinstance(data.get('read_roots'), list):
        raise WorkspacePathError('工作台声明文件无效')
    return data


def shared_links(root: Path) -> dict[str, Path]:
    """Declared link name -> real target; every target must lie inside a declared read root."""
    data = _manifest(root)
    if not data:
        return {}
    roots = [Path(r).resolve() for r in data['read_roots'] if isinstance(r, str) and Path(r).is_absolute()]
    links = {}
    for name, target in data['links'].items():
        if not isinstance(name, str) or not name.replace('_', '').replace('-', '').isalnum() \
                or not isinstance(target, str) or not Path(target).is_absolute():
            raise WorkspacePathError('工作台声明文件无效')
        real = Path(target).resolve()
        if not any(real == r or real.is_relative_to(r) for r in roots):
            raise WorkspacePathError('共享目录越界')
        links[name] = real
    return links


def resolve_input(root: Path, relative: str) -> Path:
    """Real path of an input named relative to the task cwd; raises WorkspacePathError when unsafe."""
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or '\\' in relative:
        raise WorkspacePathError('工作台相对路径无效')
    parts = relative.split('/')
    if any(p in ('', '.', '..') for p in parts):
        raise WorkspacePathError('工作台相对路径无效')
    root = root.resolve()
    # A declared link (materials/, knowledge/) must still resolve to its declared shared target; the walk then
    # continues from that target. Anything else keeps the old rule and starts at the task cwd.
    declared = shared_links(root).get(parts[0]) if len(parts) > 1 else None
    if declared is not None:
        link = root / parts[0]
        if link.resolve() != declared:
            raise WorkspacePathError('共享目录链接被替换')
        base, rest = declared, parts[1:]
    else:
        base, rest = root, parts
    # No further component may be a link, and the final path must resolve to itself inside its base.
    current = base
    for part in rest:
        current = current / part
        if current.is_symlink():
            raise WorkspacePathError('路径越出工作台')
    if current.resolve() != current or not current.resolve().is_relative_to(base):
        raise WorkspacePathError('路径越出工作台')
    return current


def material_index(root: Path) -> Path:
    """The direct material index: the task's own scratch copy (restored snapshots) or the shared one."""
    own = root / 'scratch' / 'direct-material-index.jsonl'
    if own.exists() or own.is_symlink():
        return own
    data = _manifest(root)
    shared = data.get('material_index') if data else None
    if isinstance(shared, str) and Path(shared).is_absolute():
        target = Path(shared)
        roots = [Path(r).resolve() for r in data['read_roots'] if isinstance(r, str)]
        if not target.is_symlink() and target.is_file() and any(target.resolve().is_relative_to(r) for r in roots):
            return target
    return own
