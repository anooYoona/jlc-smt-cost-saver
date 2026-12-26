"""Dual-source JLC SMT part catalog: offline snapshot + live JLCPCB API + LCEDA-Pro CLI probe."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .models import ComponentRecord, ReplacementCandidate
from .parsers import _parse_dielectric, _parse_tolerance_pct, _parse_voltage_v
from .specs import infer_category, normalize_package, parse_passive_si, values_match

_DEFAULT_SNAPSHOT_PATH = Path(__file__).resolve().parent / "data" / "basic_parts_snapshot.json"
_JLCPCB_SMT_URL = (
    "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList/v2"
)


@dataclass
class CatalogEntry:
    """Normalized JLC/JLCPCB SMT catalog record."""

    lcsc_id: str
    part_class: str  # "basic" | "preferred" | "extended" | "unknown"
    mount_type: str  # "smd" | "plugin" | "unknown"
    category: str  # "R" | "C" | "L" | "D" | "LED" | "Q" | "U" | "OTHER"
    mpn: str = ""
    package_norm: str = ""
    raw_footprint: str = ""
    value_raw: str = ""
    value_si: Optional[float] = None
    voltage_rating_v: Optional[float] = None
    tolerance_pct: Optional[float] = None
    dielectric: str = ""
    stock_count: Optional[int] = None
    unit_price_cny: Optional[float] = None
    unit_price_usd: Optional[float] = None
    least_patch_number: Optional[int] = None
    pin_names: Dict[str, str] = field(default_factory=dict)
    description: str = ""
    active_family: str = ""  # e.g. "B5819W", "SS34", "2N7002", "BSS138", "AMS1117-3.3"
    source: str = "snapshot"
    fetched_at: str = ""

    def to_candidate(self, fallback_footprint: str = "") -> ReplacementCandidate:
        return ReplacementCandidate(
            lcsc_id=self.lcsc_id,
            mpn=self.mpn,
            footprint=self.package_norm or self.raw_footprint or fallback_footprint,
            part_class=self.part_class,
            mount_type=self.mount_type,
            voltage_rating_v=self.voltage_rating_v,
            tolerance_pct=self.tolerance_pct,
            dielectric=self.dielectric,
            unit_price_cny=self.unit_price_cny,
            stock_count=self.stock_count,
            pin_names=dict(self.pin_names),
        )


def _infer_active_family(mpn: str, desc: str) -> str:
    blob = f"{mpn} {desc}".upper()
    families = (
        ("B5819W", ("B5819W", "1N5819W")),
        ("SS34", ("SS34", "B340A")),
        ("SS14", ("SS14", "1N5819")),
        ("1N4148W", ("1N4148W", "1N4148")),
        ("2N7002", ("2N7002",)),
        ("BSS138", ("BSS138",)),
        ("AO3400", ("AO3400",)),
        ("AO3401", ("AO3401",)),
        ("MMBT3904", ("MMBT3904", "S8050")),
        ("MMBT3906", ("MMBT3906", "S8550")),
        ("AMS1117-3.3", ("AMS1117-3.3", "LM1117-3.3")),
        ("ME6211C33", ("ME6211C33", "AP2112K-3.3", "XC6206P332")),
        ("LED-RED", ("RED", "红色", "KT-0603R")),
        ("LED-GREEN", ("GREEN", "翠绿", "绿色", "KT-0603G", "KT-0805G")),
        ("LED-BLUE", ("BLUE", "蓝色", "KT-0603B")),
    )
    for fam, tokens in families:
        if any(tok in blob for tok in tokens):
            return fam
    return ""


def _parse_jlcpcb_item(item: Dict[str, Any], usd_to_cny: float = 7.25) -> CatalogEntry:
    lcsc = str(item.get("componentCode") or "").strip().upper()
    lib_type = str(item.get("componentLibraryType") or "").strip().lower()
    if lib_type == "base":
        part_class = "basic"
    elif item.get("preferredComponentFlag"):
        part_class = "preferred"
    elif lib_type == "expand":
        part_class = "extended"
    else:
        part_class = "unknown"

    ctype = str(item.get("componentTypeEn") or "").strip().lower()
    raw_fp = str(item.get("componentSpecificationEn") or "").strip()
    if "plugin" in ctype or "through" in ctype:
        mount_type = "plugin"
    elif "smd" in ctype or "surface" in ctype:
        mount_type = "smd"
    else:
        mount_type = "smd"

    mpn = str(item.get("componentModelEn") or "").strip()
    desc = str(item.get("describe") or item.get("componentName") or "").strip()
    first_sort = str(item.get("firstSortName") or "")
    second_sort = str(item.get("secondSortName") or "")
    sort_blob = f"{first_sort} {second_sort} {desc} {mpn}"

    if any(k in sort_blob for k in ("Resistor", "电阻")):
        cat = "R"
    elif any(k in sort_blob for k in ("Capacitor", "电容")):
        cat = "C"
    elif any(k in sort_blob for k in ("Inductor", "电感", "Ferrite", "磁珠")):
        cat = "L"
    elif any(k in sort_blob for k in ("LED", "发光二极管")):
        cat = "LED"
    elif any(k in sort_blob for k in ("Diode", "TVS", "Schottky", "二极管")):
        cat = "D"
    elif any(k in sort_blob for k in ("MOSFET", "Transistor", "BJT", "三极管", "晶体管")):
        cat = "Q"
    elif any(k in sort_blob for k in ("Regulator", "LDO", "IC", "Microcontroller", "Amplifier")):
        cat = "U"
    else:
        cat = infer_category("", sort_blob, raw_fp)

    pkg_norm = normalize_package(raw_fp, category=cat)
    val_si = parse_passive_si(cat, f"{desc} {mpn}")
    voltage = _parse_voltage_v(f"{desc} {mpn}")
    tol = _parse_tolerance_pct(f"{desc} {mpn}")
    diel = _parse_dielectric(f"{desc} {mpn}")

    # Extract lowest-tier unit price (tier 1)
    unit_usd: Optional[float] = None
    prices = item.get("componentPrices") or []
    if isinstance(prices, list) and prices:
        try:
            sorted_p = sorted(prices, key=lambda x: int(x.get("startNumber") or 0))
            unit_usd = float(sorted_p[0].get("productPrice"))
        except (TypeError, ValueError):
            unit_usd = None

    stock_raw = item.get("stockCount")
    stock = int(stock_raw) if isinstance(stock_raw, (int, float)) else None
    least_patch = item.get("leastPatchNumber")

    return CatalogEntry(
        lcsc_id=lcsc,
        part_class=part_class,
        mount_type=mount_type,
        category=cat,
        mpn=mpn,
        package_norm=pkg_norm,
        raw_footprint=raw_fp,
        value_raw=desc.split()[0] if desc else "",
        value_si=val_si,
        voltage_rating_v=voltage,
        tolerance_pct=tol,
        dielectric=diel,
        stock_count=stock,
        unit_price_usd=round(unit_usd, 6) if unit_usd is not None else None,
        unit_price_cny=round(unit_usd * usd_to_cny, 5) if unit_usd is not None else None,
        least_patch_number=int(least_patch) if isinstance(least_patch, (int, float)) else None,
        description=desc,
        active_family=_infer_active_family(mpn, desc),
        source="jlcpcb_api_v2",
        fetched_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


class JlcpcbSmtClient:
    """Polite, rate-limited, retry-capable JLCPCB SMT public catalog API client."""

    def __init__(
        self,
        min_interval_s: float = 0.65,
        timeout_s: float = 12.0,
        max_retries: int = 3,
        usd_to_cny: float = 7.25,
        cache_path: Optional[Path] = None,
    ) -> None:
        self.min_interval_s = min_interval_s
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.usd_to_cny = usd_to_cny
        self.cache_path = cache_path
        self._last_req_ts = 0.0
        self._cache: Dict[str, Dict[str, Any]] = {}
        if cache_path and cache_path.exists():
            try:
                self._cache = json.loads(cache_path.read_text(encoding="utf-8"))
            except Exception:
                self._cache = {}

    def _save_cache(self) -> None:
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self._cache, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _post_json(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) JLC-SMT-Cost-Saver/0.1",
        }
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries):
            elapsed = time.monotonic() - self._last_req_ts
            if elapsed < self.min_interval_s:
                time.sleep(self.min_interval_s - elapsed)
            self._last_req_ts = time.monotonic()
            req = urllib.request.Request(_JLCPCB_SMT_URL, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                last_err = exc
                time.sleep(1.2 * (attempt + 1))
        raise RuntimeError(f"JLCPCB SMT API request failed after {self.max_retries} retries: {last_err}")

    def search(
        self,
        keyword: str,
        basic_only: bool = False,
        page_size: int = 10,
        use_cache: bool = True,
    ) -> List[CatalogEntry]:
        cache_key = f"{'base' if basic_only else 'all'}::{keyword.strip().upper()}::{page_size}"
        if use_cache and cache_key in self._cache:
            return [CatalogEntry(**e) for e in self._cache[cache_key]]

        payload: Dict[str, Any] = {
            "keyword": keyword.strip(),
            "currentPage": 1,
            "pageSize": page_size,
            "searchSource": "search",
        }
        if basic_only:
            payload["componentLibraryType"] = "base"

        raw = self._post_json(payload)
        page_info = (raw.get("data") or {}).get("componentPageInfo") or {}
        items = page_info.get("list") or []
        entries = [_parse_jlcpcb_item(it, usd_to_cny=self.usd_to_cny) for it in items]

        self._cache[cache_key] = [asdict(e) for e in entries]
        self._save_cache()
        return entries

    def lookup_lcsc(self, lcsc_id: str, use_cache: bool = True) -> Optional[CatalogEntry]:
        target = lcsc_id.strip().upper()
        if not target:
            return None
        entries = self.search(target, basic_only=False, page_size=5, use_cache=use_cache)
        for e in entries:
            if e.lcsc_id == target:
                return e
        return None


class LcedaCliDeviceProbe:
    """Data Source A: query local LCEDA-Pro / EasyEDA-Pro CLI `eda.lib_Device.getByLcscIds`."""

    @staticmethod
    def find_executable() -> Optional[Path]:
        candidates: List[Path] = []
        if sys.platform == "darwin":
            candidates = [
                Path("/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro"),
                Path("/Applications/LCEDA-Pro.app/Contents/MacOS/LCEDA-Pro"),
                Path("/Applications/EasyEDA-Pro.app/Contents/MacOS/EasyEDA-Pro"),
            ]
        elif sys.platform == "win32":
            for env_var in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
                root = os.environ.get(env_var)
                if root:
                    for rel in (
                        "Programs/LCEDA-Pro/lceda-pro.exe",
                        "LCEDA-Pro/lceda-pro.exe",
                        "EasyEDA-Pro/easyeda-pro.exe",
                    ):
                        candidates.append(Path(root) / rel)
        else:
            for cmd in ("lceda-pro", "easyeda-pro"):
                hit = shutil.which(cmd)
                if hit:
                    candidates.append(Path(hit))
        for p in candidates:
            if p.exists():
                return p
        return None

    @classmethod
    def check_doctor(cls, timeout_s: float = 10.0) -> Dict[str, Any]:
        exe = cls.find_executable()
        if not exe:
            return {"ok": False, "error": "LCEDA-Pro / EasyEDA-Pro executable not found"}
        env = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
        try:
            proc = subprocess.run(
                [str(exe), "doctor"],
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            return {
                "ok": proc.returncode == 0,
                "executable": str(exe),
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
            }
        except Exception as exc:
            return {"ok": False, "executable": str(exe), "error": str(exc)}


class PartCatalog:
    """Unified offline snapshot + optional live refresh catalog."""

    def __init__(self, entries: Optional[Dict[str, CatalogEntry]] = None, metadata: Optional[Dict[str, Any]] = None) -> None:
        self.entries: Dict[str, CatalogEntry] = entries or {}
        self.metadata: Dict[str, Any] = metadata or {}

    @classmethod
    def load_default(cls, snapshot_path: Optional[str | Path] = None) -> "PartCatalog":
        path = Path(snapshot_path) if snapshot_path else _DEFAULT_SNAPSHOT_PATH
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries: Dict[str, CatalogEntry] = {}
        for item in raw.get("parts", []):
            e = CatalogEntry(**item)
            entries[e.lcsc_id.upper()] = e
        return cls(entries=entries, metadata=raw.get("metadata", {}))

    def save_snapshot(self, path: str | Path, note: str = "") -> None:
        out = {
            "metadata": {
                **self.metadata,
                "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "part_count": len(self.entries),
                "note": note or self.metadata.get("note", ""),
            },
            "parts": [asdict(self.entries[k]) for k in sorted(self.entries)],
        }
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    def get(self, lcsc_id: str) -> Optional[CatalogEntry]:
        if not lcsc_id:
            return None
        return self.entries.get(lcsc_id.strip().upper())

    def upsert(self, entry: CatalogEntry) -> None:
        if entry.lcsc_id:
            existing = self.entries.get(entry.lcsc_id.upper())
            if existing and existing.pin_names and not entry.pin_names:
                entry.pin_names = dict(existing.pin_names)
            if existing and existing.active_family and not entry.active_family:
                entry.active_family = existing.active_family
            self.entries[entry.lcsc_id.upper()] = entry

    def enrich_components(
        self,
        components: List[ComponentRecord],
        live_client: Optional[JlcpcbSmtClient] = None,
    ) -> List[str]:
        """Enrich component stock/price/class from catalog (and optional live API)."""
        notes: List[str] = []
        unique_ids = sorted({c.lcsc_id.upper() for c in components if c.lcsc_id})
        if live_client is not None:
            for lcsc in unique_ids:
                try:
                    entry = live_client.lookup_lcsc(lcsc)
                    if entry:
                        self.upsert(entry)
                except Exception as exc:
                    notes.append(f"Live lookup failed for {lcsc}: {exc}")

        for c in components:
            entry = self.get(c.lcsc_id)
            if not entry:
                continue
            if entry.part_class != "unknown":
                c.part_class = entry.part_class
            if entry.stock_count is not None:
                c.stock_count = entry.stock_count
            if entry.unit_price_cny is not None:
                c.unit_price_cny = entry.unit_price_cny
            if c.voltage_rating_v is None and entry.voltage_rating_v is not None:
                c.voltage_rating_v = entry.voltage_rating_v
            if c.tolerance_pct is None and entry.tolerance_pct is not None:
                c.tolerance_pct = entry.tolerance_pct
            if not c.dielectric and entry.dielectric:
                c.dielectric = entry.dielectric
        return notes

    def find_candidates_for_component(
        self,
        comp: ComponentRecord,
        include_low_spec_for_audit: bool = True,
    ) -> List[CatalogEntry]:
        """Find candidate Basic/Preferred replacements matching category, package, and value/family."""
        cat = infer_category(comp.designator, comp.description, comp.footprint, comp.mpn)
        pkg_norm = normalize_package(comp.footprint, category=cat)
        val_si = (
            parse_passive_si(cat, comp.value)
            or parse_passive_si(cat, comp.comment)
            or parse_passive_si(cat, comp.description)
            or parse_passive_si(cat, comp.mpn)
        )
        fam = _infer_active_family(comp.mpn, f"{comp.comment} {comp.description}")

        matches: List[CatalogEntry] = []
        for entry in self.entries.values():
            if entry.lcsc_id == comp.lcsc_id.upper():
                continue
            if entry.part_class not in ("basic", "preferred"):
                continue
            if entry.category != cat:
                continue
            if pkg_norm and entry.package_norm and entry.package_norm != pkg_norm:
                continue

            if cat in ("R", "C", "L"):
                if val_si is None or not values_match(val_si, entry.value_si):
                    continue
                matches.append(entry)
            elif cat in ("D", "Q", "LED", "U"):
                if fam and entry.active_family == fam:
                    matches.append(entry)
                elif cat == "Q" and fam == "BSS138" and entry.active_family == "2N7002":
                    # Common logic-level N-MOS replacement candidate (still verified by voltage/pinout guard!)
                    matches.append(entry)
                elif cat == "Q" and fam == "MMBT3904" and entry.active_family == "MMBT3904":
                    matches.append(entry)

        # Rank best candidates first: high stock, higher voltage rating, tighter tolerance, lower price
        matches.sort(
            key=lambda e: (
                -(1 if (e.stock_count or 0) > 0 else 0),
                -(e.voltage_rating_v or 0.0),
                e.tolerance_pct if e.tolerance_pct is not None else 99.0,
                e.unit_price_cny if e.unit_price_cny is not None else 999.0,
                -(e.stock_count or 0),
            )
        )
        return matches
