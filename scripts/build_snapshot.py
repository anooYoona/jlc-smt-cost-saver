#!/usr/bin/env python3
"""Build a live-verified offline Basic Parts & target-board snapshot via JLCPCB SMT API v2."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from jlc_smt_saver.catalog import CatalogEntry, JlcpcbSmtClient, PartCatalog

# Verified standard EasyEDA pinout templates (confirmed against real EasyEDA Pro netlists)
KNOWN_PINOUTS = {
    "C8545": {"1": "G", "2": "S", "3": "D"},       # 2N7002 SOT-23-3
    "C20917": {"1": "G", "2": "S", "3": "D"},      # AO3400A SOT-23-3
    "C15127": {"1": "G", "2": "S", "3": "D"},      # AO3401A SOT-23-3
    "C20526": {"1": "B", "2": "E", "3": "C"},      # MMBT3904 SOT-23-3
    "C8598": {"1": "K", "2": "A"},                 # B5819W SOD-123
    "C8678": {"1": "K", "2": "A"},                 # SS34 SMA
    "C2128": {"1": "K", "2": "A"},                 # 1N4148W SOD-123
    "C2286": {"1": "A", "2": "K"},                 # KT-0603R (Pin 1=A, Pin 2=K!)
    "C2297": {"1": "A", "2": "K"},                 # KT-0805G (Pin 1=A, Pin 2=K!)
    "C72043": {"1": "C", "2": "A"},                # 19-217/GHC (Pin 1=Cathode, Pin 2=Anode!)
    "C72041": {"1": "C", "2": "A"},                # 19-217/BHC (Pin 1=Cathode, Pin 2=Anode!)
}

# Popular JLC Basic Parts to include in the offline reproducible index
CURATED_BASIC_IDS = [
    # 0603 1% Resistors (UNI-ROYAL Basic)
    "C21189", "C23345", "C22775", "C21190", "C22975", "C23162", "C23186",
    "C25804", "C31850", "C25819", "C25803", "C22935", "C22807",
    # 0402 1% Resistors (UNI-ROYAL Basic)
    "C17168", "C25076", "C11702", "C25900", "C25905", "C25744", "C25792", "C25741",
    # 0805 1% Resistors (UNI-ROYAL Basic)
    "C17477", "C17513", "C17673", "C17414", "C17407",
    # 0603 / 0402 / 0805 / 1206 MLCC Capacitors (Basic)
    "C1653", "C1648", "C1588", "C57112", "C14663", "C15849", "C15850", "C45783", "C13585",
    "C1555", "C1525", "C52923", "C1591", "C19702",
    # Basic Diodes, MOSFETs, BJTs, LEDs, LDOs
    "C8598", "C8678", "C2128", "C8545", "C20917", "C15127", "C20526",
    "C2286", "C2297", "C2290", "C84256", "C72043", "C72041", "C6186",
]


def collect_workspace_lcsc_ids() -> list[str]:
    workspace = ROOT.parent
    ids: set[str] = set(CURATED_BASIC_IDS)
    for p in workspace.glob("*/netlist.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        for comp in data.get("components", {}).values():
            lcsc = str((comp.get("props") or {}).get("Supplier Part") or "").strip().upper()
            if lcsc.startswith("C") and lcsc[1:].isdigit():
                ids.add(lcsc)
    return sorted(ids)


def main() -> int:
    cache_path = ROOT / ".cache" / "smt_live_cache.json"
    client = JlcpcbSmtClient(min_interval_s=0.65, cache_path=cache_path)
    snapshot_path = ROOT / "src" / "jlc_smt_saver" / "data" / "basic_parts_snapshot.json"
    catalog = PartCatalog.load_default(snapshot_path)

    ids = collect_workspace_lcsc_ids()
    print(f"Querying {len(ids)} LCSC IDs via JLCPCB SMT API v2 (throttled 0.65s/req)...")
    found = 0
    missing: list[str] = []
    for idx, lcsc in enumerate(ids, 1):
        try:
            entry = client.lookup_lcsc(lcsc)
            if entry:
                if lcsc in KNOWN_PINOUTS:
                    entry.pin_names = dict(KNOWN_PINOUTS[lcsc])
                catalog.upsert(entry)
                found += 1
                print(
                    f"[{idx:3d}/{len(ids)}] {lcsc:10s} | {entry.part_class:8s} | {entry.mount_type:6s} | "
                    f"stock={str(entry.stock_count):8s} | pkg={entry.package_norm:10s} | {entry.mpn}"
                )
            else:
                missing.append(lcsc)
                print(f"[{idx:3d}/{len(ids)}] {lcsc:10s} | NOT IN SMT CATALOG")
        except Exception as exc:
            print(f"[{idx:3d}/{len(ids)}] {lcsc:10s} | ERROR: {exc}", file=sys.stderr)

    catalog.save_snapshot(
        snapshot_path,
        note=(
            "Live-verified JLC/JLCPCB SMT catalog snapshot (selectSmtComponentList/v2) "
            "covering curated Basic Parts and workspace target boards."
        ),
    )
    print(f"\nDone! Saved {len(catalog.entries)} verified entries to {snapshot_path} ({found} hit, {len(missing)} not in SMT catalog: {missing})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
