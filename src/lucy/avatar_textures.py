"""Lighter textures for phones (plan V6 A1).

Live2D models often ship 4096 or 8192 px textures. A phone downloads and decodes all of them, which is slow and can run
out of GPU memory. This makes a down-scaled copy of each big texture in a hidden folder INSIDE the model folder:

    lucy_avatar/models/<model>/.tex2048/<same relative path as the original>.png
    lucy_avatar/models/<model>/.tex2048/manifest.json     {"size": 2048, "textures": {"<rel>": {...}}}

The original files are never touched (the 2wintails rule). The renderer uses the copies only when its page is opened
with ?tex=2048 (Lucy does that on phone-sized screens) and only for textures listed in the manifest; anything missing
falls back to the original. UVs are relative, so a smaller texture fits the same mesh.

    .\\lucy.ps1 avatar textures            build or refresh the copies of the current model (also runs on avatar start)
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

FOLDER = ".tex2048"
SIZE = 2048
VERSION = 1                                             # bump when the way copies are made changes: forces a rebuild


def _textures(model_dir: Path) -> list[str]:
    """The texture paths named by the model's .model3.json (relative, forward slashes)."""
    for m3 in sorted(Path(model_dir).glob("*.model3.json")):
        try:
            refs = json.loads(m3.read_text(encoding="utf-8-sig")).get("FileReferences") or {}
        except (OSError, ValueError):
            continue
        return [str(t).replace("\\", "/") for t in (refs.get("Textures") or []) if isinstance(t, str)]
    return []


def _safe_rel(rel: str) -> bool:
    parts = rel.split("/")
    return bool(rel) and not rel.startswith("/") and ".." not in parts and ":" not in rel


def manifest_path(model_dir: Path) -> Path:
    return Path(model_dir) / FOLDER / "manifest.json"


def _read_manifest(model_dir: Path) -> dict:
    try:
        m = json.loads(manifest_path(model_dir).read_text(encoding="utf-8"))
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def _stamp(p: Path) -> dict:
    st = p.stat()
    return {"src_bytes": st.st_size, "src_mtime": int(st.st_mtime)}


def _shrink(src: Path, dst: Path, size: int) -> tuple[int, int]:
    from PIL import Image
    with Image.open(src) as im:
        w, h = im.size
        f = size / max(w, h)
        nw, nh = max(1, round(w * f)), max(1, round(h * f))
        rgba = im.convert("RGBA")
        # premultiplied resize: transparent pixels (often black) must not bleed dark edges into the drawn parts
        small = rgba.convert("RGBa").resize((nw, nh), Image.LANCZOS).convert("RGBA")
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(dst.suffix + ".tmp")
        small.save(tmp, format="PNG", optimize=False, compress_level=6)
        tmp.replace(dst)
        return nw, nh


def up_to_date(model_dir: Path, size: int = SIZE) -> bool:
    """True when every big texture has a current copy (cheap: file stats only, no image is opened)."""
    model_dir = Path(model_dir)
    man = _read_manifest(model_dir)
    if man.get("size") != size or man.get("version") != VERSION:
        return False
    done = man.get("textures") or {}
    small = set(man.get("small") or [])
    for rel in _textures(model_dir):
        src = model_dir / rel
        if not src.is_file():
            continue
        if rel in small:
            if man.get("small_stamps", {}).get(rel) != _stamp(src):
                return False
            continue
        e = done.get(rel)
        if not e or {k: e.get(k) for k in ("src_bytes", "src_mtime")} != _stamp(src) \
                or not (model_dir / FOLDER / rel).is_file():
            return False
    return True


def build(model_dir: Path, size: int = SIZE, log=print) -> dict:
    """Make or refresh the copies. Returns {"made": n, "kept": n, "small": n, "failed": [...], "manifest": path}."""
    from PIL import Image
    model_dir = Path(model_dir)
    old = _read_manifest(model_dir)
    same_rules = old.get("size") == size and old.get("version") == VERSION
    out = {"size": size, "version": VERSION, "textures": {}, "small": [], "small_stamps": {}}
    rep = {"made": 0, "kept": 0, "small": 0, "failed": [], "manifest": str(manifest_path(model_dir))}
    for rel in _textures(model_dir):
        src = model_dir / rel
        if not _safe_rel(rel) or not src.is_file():
            rep["failed"].append(rel)
            continue
        stamp = _stamp(src)
        dst = model_dir / FOLDER / rel
        prev = (old.get("textures") or {}).get(rel) if same_rules else None
        if prev and {k: prev.get(k) for k in stamp} == stamp and dst.is_file():
            out["textures"][rel] = prev
            rep["kept"] += 1
            continue
        try:
            with Image.open(src) as im:
                w, h = im.size
            if max(w, h) <= size:                       # already light enough: the phone uses the original
                out["small"].append(rel)
                out["small_stamps"][rel] = stamp
                rep["small"] += 1
                continue
            nw, nh = _shrink(src, dst, size)
            out["textures"][rel] = {**stamp, "from": [w, h], "to": [nw, nh]}
            rep["made"] += 1
            log(f"  {rel}: {w}x{h} -> {nw}x{nh}")
        except Exception as e:                          # noqa: BLE001 - one bad file must not stop the others
            rep["failed"].append(rel)
            log(f"  {rel}: could not shrink ({e})")
    mp = manifest_path(model_dir)
    mp.parent.mkdir(parents=True, exist_ok=True)
    tmp = mp.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=1), encoding="utf-8")
    tmp.replace(mp)
    # copies of textures the model no longer names
    keep = {(model_dir / FOLDER / r).resolve() for r in out["textures"]}
    for p in (model_dir / FOLDER).rglob("*.png"):
        if p.resolve() not in keep:
            try:
                p.unlink()
            except OSError:
                pass
    return rep


def ensure(model_dir: Optional[Path], size: int = SIZE, log=lambda *_: None) -> Optional[dict]:
    """Build only when something changed (used on avatar start, in a background thread)."""
    if not model_dir or not Path(model_dir).is_dir() or up_to_date(model_dir, size):
        return None
    return build(model_dir, size, log)
