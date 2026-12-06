"""Read-only folder browser used by the folder picker dialog (the browser cannot expose real paths)."""
import os
import stat
import string
from pathlib import Path

from fastapi import APIRouter, HTTPException

router = APIRouter()


def _is_hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith(("$", ".")):
        return True
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return True
    return bool(attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)) if attrs else False


def list_roots() -> list[dict]:
    if os.name == "nt":
        drives = [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
    else:
        drives = ["/"]
    return [{"name": d, "path": d} for d in drives]


def list_dirs(path: str) -> dict:
    """Sub-folders of `path` ('' = drive list). Raises ValueError for unusable paths."""
    if not path.strip():
        return {"path": "", "parent": None, "dirs": list_roots()}
    p = Path(path)
    if not p.is_dir():
        raise ValueError("Folder does not exist")
    dirs = []
    try:
        with os.scandir(p) as it:
            for entry in it:
                try:
                    if entry.is_dir() and not _is_hidden(entry):
                        dirs.append({"name": entry.name, "path": str(Path(entry.path))})
                except OSError:
                    continue
    except OSError as exc:
        raise ValueError(f"Cannot read folder: {exc.strerror or exc}")
    dirs.sort(key=lambda d: d["name"].casefold())
    parent = str(p.parent) if p.parent != p else ""  # the drive root's parent is the drive list
    return {"path": str(p), "parent": parent, "dirs": dirs}


@router.get("/api/fs/list")
def fs_list(path: str = ""):
    try:
        return list_dirs(path)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
