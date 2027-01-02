#!/usr/bin/env python3
"""Zero-dependency packager for the EasyEDA Pro / JLCEDA Pro `.eext` extension.

Syncs the verified offline snapshot into `iframe/catalog_data.js`, generates a crisp
512x512 PNG logo using Python stdlib (`zlib`/`struct`), validates `extension.json`
against official EasyEDA Pro schema rules, and builds `build/dist/jlc-smt-cost-saver_v<ver>.eext`.
"""

from __future__ import annotations

import json
import re
import struct
import zipfile
import zlib
from pathlib import Path
from typing import List, Optional

EXT_ROOT = Path(__file__).resolve().parent
REPO_ROOT = EXT_ROOT.parent
SNAPSHOT_SRC = REPO_ROOT / "src" / "jlc_smt_saver" / "data" / "basic_parts_snapshot.json"
RULES_SRC = REPO_ROOT / "src" / "jlc_smt_saver" / "data" / "rules_cn_calibrated.json"
CATALOG_JS_OUT = EXT_ROOT / "iframe" / "catalog_data.js"
RULES_JS_OUT = EXT_ROOT / "iframe" / "rules_data.js"
LOGO_OUT = EXT_ROOT / "images" / "logo.png"
DIST_DIR = EXT_ROOT / "build" / "dist"


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def generate_logo_png(out_path: Path, size: int = 512) -> None:
    """Generate a crisp 1:1 512x512 emerald/navy circuit-shield PNG logo (zero deps)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw_rows = bytearray()
    cx = cy = size / 2.0
    r_outer = size * 0.42
    r_inner = size * 0.34

    for y in range(size):
        raw_rows.append(0)  # PNG filter type 0
        dy = y - cy
        for x in range(size):
            dx = x - cx
            dist = (dx * dx + dy * dy) ** 0.5
            # Deep navy background (#0b1120)
            r, g, b, a = 11, 17, 32, 255
            # Subtle PCB grid lines
            if (x % 32 == 0 or y % 32 == 0) and dist > r_outer:
                r, g, b = 22, 34, 58
            # Outer emerald ring (#10b981)
            if r_inner <= dist <= r_outer:
                r, g, b = 16, 185, 129
            elif dist < r_inner:
                r, g, b = 17, 29, 53
                # Stylized '¥' symbol + PCB traces in bright emerald/amber
                nx, ny = dx / r_inner, dy / r_inner
                # Top V arms of ¥
                on_left_arm = (-0.52 <= ny <= -0.02) and abs(nx + (ny * -0.82 + 0.02)) < 0.095
                on_right_arm = (-0.52 <= ny <= -0.02) and abs(nx - (ny * -0.82 + 0.02)) < 0.095
                # Vertical stem of ¥
                on_stem = (-0.05 <= ny <= 0.56) and abs(nx) < 0.095
                # Two horizontal bars of ¥
                on_bar1 = abs(ny - 0.06) < 0.065 and abs(nx) <= 0.38
                on_bar2 = abs(ny - 0.28) < 0.065 and abs(nx) <= 0.38
                if on_left_arm or on_right_arm or on_stem or on_bar1 or on_bar2:
                    r, g, b = 52, 211, 153
                # Corner golden PCB via dots
                for vx, vy in ((-0.52, -0.52), (0.52, -0.52), (-0.52, 0.52), (0.52, 0.52)):
                    vd = ((nx - vx) ** 2 + (ny - vy) ** 2) ** 0.5
                    if vd < 0.08:
                        r, g, b = 245, 158, 11
            raw_rows.extend((r, g, b, a))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    out_path.write_bytes(png)


def sync_catalog_js() -> int:
    data = json.loads(SNAPSHOT_SRC.read_text(encoding="utf-8"))
    js = "// Auto-generated from src/jlc_smt_saver/data/basic_parts_snapshot.json\n"
    js += "window.JLC_SMT_SNAPSHOT = " + json.dumps(data, ensure_ascii=False) + ";\n"
    CATALOG_JS_OUT.write_text(js, encoding="utf-8")
    return len(data.get("parts", []))


def sync_rules_js() -> str:
    data = json.loads(RULES_SRC.read_text(encoding="utf-8"))
    js = "// Auto-generated verbatim from src/jlc_smt_saver/data/rules_cn_calibrated.json (single source of truth)\n"
    js += "window.JLC_SMT_RULES = " + json.dumps(data, ensure_ascii=False) + ";\n"
    RULES_JS_OUT.write_text(js, encoding="utf-8")
    return str(data.get("rule_version", "unknown"))


def validate_manifest() -> dict:
    manifest = json.loads((EXT_ROOT / "extension.json").read_text(encoding="utf-8"))
    name = manifest.get("name", "")
    if not re.match(r"^[a-z0-9-]{5,30}$", name):
        raise ValueError(f"Invalid extension name '{name}' (must be 5-30 chars of a-z0-9-)")
    uuid = manifest.get("uuid", "")
    if not re.match(r"^[a-z0-9]{32}$", uuid):
        raise ValueError(f"Invalid extension uuid '{uuid}' (must be 32 lowercase a-z0-9 chars)")
    version = manifest.get("version", "")
    if not re.match(r"^\d+\.\d+\.\d+$", version):
        raise ValueError(f"Invalid semver version '{version}'")

    entry_js = EXT_ROOT / (manifest["entry"].lstrip("./") + ".js")
    if not entry_js.exists():
        raise FileNotFoundError(f"Entry file missing: {entry_js}")
    entry_src = entry_js.read_text(encoding="utf-8")

    # Verify EasyEDA Pro IIFE global export format (`var edaEsbuildExportName = ...`)
    # Raw ES Module `export function` fails silently in EasyEDA Pro's extension host loader!
    if "var edaEsbuildExportName" not in entry_src:
        raise ValueError(
            f"Entry file {entry_js} must use EasyEDA Pro IIFE wrapper (`var edaEsbuildExportName = ...`)"
        )
    if re.search(r"^\s*export\s+(?:async\s+)?function\b", entry_src, re.MULTILINE):
        raise ValueError(
            f"Entry file {entry_js} must NOT use raw ES Module `export function` syntax"
        )

    # Verify every headerMenus registerFn is both exposed in edaEsbuildExportName and defined
    reg_fns: List[str] = []
    for env_items in (manifest.get("headerMenus") or {}).values():
        for top in env_items:
            if top.get("registerFn"):
                reg_fns.append(top["registerFn"])
            for sub in top.get("menuItems") or []:
                if sub.get("registerFn"):
                    reg_fns.append(sub["registerFn"])
    for fn in sorted(set(reg_fns)):
        if not re.search(rf"\b{re.escape(fn)}\s*:\s*\(\)\s*=>\s*{re.escape(fn)}\b", entry_src):
            raise ValueError(
                f"Registered menu function '{fn}' is not exported in edaEsbuildExportName in {entry_js}"
            )
        if not re.search(rf"(?:async\s+)?function\s+{re.escape(fn)}\b", entry_src):
            raise ValueError(f"Registered menu function '{fn}' definition missing in {entry_js}")
    return manifest


def build_eext(dist_dir: Optional[Path] = None) -> Path:
    part_count = sync_catalog_js()
    rule_version = sync_rules_js()
    generate_logo_png(LOGO_OUT, size=512)
    manifest = validate_manifest()

    target_dir = Path(dist_dir) if dist_dir is not None else DIST_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    out_file = target_dir / f"{manifest['name']}_v{manifest['version']}.eext"

    include_files = [
        EXT_ROOT / "extension.json",
        EXT_ROOT / "README.md",
        EXT_ROOT / "dist" / "index.js",
        EXT_ROOT / "iframe" / "rules_data.js",
        EXT_ROOT / "iframe" / "catalog_data.js",
        EXT_ROOT / "images" / "logo.png",
        REPO_ROOT / "LICENSE",
    ]
    # Inline rules_data.js and catalog_data.js into the archived panel.html so IndexedDB
    # virtual-storage path resolution in EasyEDA Pro V2/V3/V4 never fails to load offline data.
    panel_html = (EXT_ROOT / "iframe" / "panel.html").read_text(encoding="utf-8")
    rules_js = RULES_JS_OUT.read_text(encoding="utf-8")
    catalog_js = CATALOG_JS_OUT.read_text(encoding="utf-8")
    inlined_panel_html = panel_html.replace(
        '<script src="./rules_data.js"></script>',
        f"<script>\n{rules_js}\n</script>",
    ).replace(
        '<script src="./catalog_data.js"></script>',
        f"<script>\n{catalog_js}\n</script>",
    )

    with zipfile.ZipFile(out_file, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in include_files:
            arcname = "LICENSE" if f == REPO_ROOT / "LICENSE" else str(f.relative_to(EXT_ROOT))
            zf.write(f, arcname=arcname)
        zf.writestr("iframe/panel.html", inlined_panel_html.encode("utf-8"))

    print(
        f"Built {out_file} ({out_file.stat().st_size} bytes, {part_count} embedded verified parts, rules={rule_version})"
    )
    return out_file


if __name__ == "__main__":
    build_eext()
