"""LCEDA-Pro / EasyEDA-Pro CLI project extractor for .eprj2 and .eprj3 projects."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .catalog import LcedaCliDeviceProbe

_EXTRACT_JS_PATH = Path(__file__).resolve().parent / "scripts" / "extract_project.js"


@dataclass
class ExtractedBoard:
    project_title: str
    board_name: str
    bom_path: Optional[Path]
    pnp_path: Optional[Path]
    netlist_path: Optional[Path]
    pcb_comp_count: int
    errors: List[str]


def _clean_env() -> Dict[str, str]:
    env = dict(os.environ)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    return env


def _run_lceda(cli: Path, args: List[str], timeout_s: int = 90) -> Dict[str, Any]:
    proc = subprocess.run(
        [str(cli), *args],
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    stdout = proc.stdout.strip()
    data = None
    for line in reversed(stdout.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                data = json.loads(s)
                break
            except json.JSONDecodeError:
                pass
    if data is None and stdout:
        idx = stdout.find("{")
        if idx != -1:
            try:
                data = json.loads(stdout[idx:])
            except json.JSONDecodeError:
                pass
    if data is None:
        return {
            "ok": False,
            "error": stdout or proc.stderr or f"exit={proc.returncode}",
        }
    return data


def _safe_slug(name: str) -> str:
    slug = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", (name or "board").strip())
    return slug.strip("_") or "board"


def list_open_sessions(cli: Optional[Path] = None) -> List[Dict[str, Any]]:
    exe = cli or LcedaCliDeviceProbe.find_executable()
    if not exe:
        return []
    res = _run_lceda(exe, ["session", "list"], timeout_s=15)
    return list(res.get("value") or []) if res.get("ok") else []


def extract_project_boards(
    project_path: Optional[str | Path] = None,
    output_dir: str | Path = ".",
    session_id: Optional[str] = None,
    cli: Optional[Path] = None,
    timeout_ms: int = 90000,
) -> List[ExtractedBoard]:
    """Extract BOM, PnP, and netlist.json for every PCB in an EasyEDA Pro project.

    Supports either opening a `.eprj2`/`.eprj3` headlessly (guaranteed `--destroy` cleanup)
    or reading an already-open user session read-only without closing it.
    """
    exe = cli or LcedaCliDeviceProbe.find_executable()
    if not exe:
        raise FileNotFoundError("LCEDA-Pro / EasyEDA-Pro CLI binary not found")

    opened_by_us = False
    sid = session_id

    if not sid:
        if not project_path:
            raise ValueError("Provide either project_path or session_id")
        p = Path(project_path).resolve()
        if p.is_dir():
            hits = sorted(p.glob("*.eprj3"))
            if not hits:
                raise FileNotFoundError(f"No .eprj3 file found inside directory: {p}")
            p = hits[0]
        # Reuse existing open user session ONLY when an .eprj2 file matches an open GUI window
        if p.suffix.lower() == ".eprj2":
            for sess in list_open_sessions(exe):
                title = str(sess.get("title") or "")
                if p.stem and p.stem in title and sess.get("status") == "alive":
                    sid = str(sess["sessionId"])
                    opened_by_us = False
                    break
        if not sid:
            open_res = _run_lceda(
                exe, ["open", "--path", str(p), "--headless", "true"], timeout_s=45
            )
            if not open_res.get("ok"):
                raise RuntimeError(f"Failed to open {p}: {open_res}")
            sid = str((open_res.get("value") or {}).get("sessionId") or "")
            if not sid:
                raise RuntimeError(f"No sessionId returned when opening {p}: {open_res}")
            opened_by_us = True

    try:
        inv = _run_lceda(
            exe,
            [
                "invoke",
                "--session",
                sid,
                "--code-file",
                str(_EXTRACT_JS_PATH),
                "--timeout",
                str(timeout_ms),
            ],
            timeout_s=max(30, timeout_ms // 1000 + 15),
        )
        if not inv.get("ok"):
            raise RuntimeError(f"Extraction invoke failed: {inv}")
        val = inv.get("value") or {}
    finally:
        if opened_by_us and sid:
            _run_lceda(exe, ["session", "close", "--session", sid, "--destroy"], timeout_s=20)

    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    proj_title = str(val.get("projectTitle") or (Path(project_path).stem if project_path else "Project"))
    netlists = val.get("netlists") or []
    boards_raw = val.get("boards") or []

    extracted: List[ExtractedBoard] = []
    for idx, b in enumerate(boards_raw):
        bname = str(b.get("pcbName") or f"PCB_{idx + 1}")
        bdir = out_root / f"{idx + 1:02d}_{_safe_slug(bname)}"
        bdir.mkdir(parents=True, exist_ok=True)

        bom_path: Optional[Path] = None
        if b.get("bomB64"):
            bom_path = bdir / "BOM.csv"
            bom_path.write_bytes(base64.b64decode(b["bomB64"]))

        pnp_path: Optional[Path] = None
        if b.get("pnpB64"):
            pnp_path = bdir / "PnP.csv"
            pnp_path.write_bytes(base64.b64decode(b["pnpB64"]))

        # Prefer schematic netlist (carries full pinInfoMap pin names like G/D/S, A/K and props);
        # fall back to PCB netlist only when schematic netlist is absent.
        net_text = ""
        if idx < len(netlists) and netlists[idx].get("netlistJson"):
            net_text = netlists[idx]["netlistJson"]
        elif len(netlists) == 1 and netlists[0].get("netlistJson"):
            net_text = netlists[0]["netlistJson"]
        if not net_text:
            net_text = b.get("pcbNetlistJson") or ""

        net_path: Optional[Path] = None
        if net_text:
            net_path = bdir / "netlist.json"
            net_path.write_text(net_text, encoding="utf-8")

        extracted.append(
            ExtractedBoard(
                project_title=proj_title,
                board_name=bname,
                bom_path=bom_path,
                pnp_path=pnp_path,
                netlist_path=net_path,
                pcb_comp_count=int(b.get("pcbCompCount") or 0),
                errors=list(b.get("errors") or []),
            )
        )

    return extracted
