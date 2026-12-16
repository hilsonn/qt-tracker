"""Shared helpers for the per-company roadmap JSON files.

Roadmap file shape (roadmaps/<company>.json):
{
  "company": "IonQ", "ticker": "IONQ", "modality": "trapped-ion",
  "as_of": "2026-12-15",                      # last time the file was reviewed
  "roadmap_page": "https://...",              # company's own roadmap page, if any
  "milestones": [
    {
      "id": "ionq-2027-10k-chip",             # stable id, never reused
      "target": "2027",                       # YYYY | YYYY-H1/H2 | YYYY-Q1..Q4 | YYYY-MM | YYYY-MM-DD | null (no date given)
      "achieved_on": null,                    # date it actually happened, when status=achieved
      "status": "planned",                    # planned | achieved | slipped | dropped
      "category": "hardware",                 # hardware | error_correction | product | commercial | manufacturing | funding
      "title": "10,000 physical qubits on a single chip",
      "metrics": {"physical_qubits": 10000},  # any of METRIC_KEYS below, numbers only
      "source": "https://...",
      "source_type": "official_roadmap",      # official_roadmap | investor_presentation | company_press_release | sec_filing | third_party
      "verified": true,                       # false = not yet checked against a primary source
      "history": [{"recorded": "2026-12-15", "target": "2027", "status": "planned"}]
    }
  ]
}
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

STATUSES = {"planned", "achieved", "slipped", "dropped"}
SOURCE_TYPES = {"official_roadmap", "investor_presentation", "company_press_release", "sec_filing", "third_party"}
CATEGORIES = {"hardware", "error_correction", "product", "commercial", "manufacturing", "funding"}
METRIC_KEYS = {
    "physical_qubits", "logical_qubits", "two_qubit_fidelity", "logical_fidelity",
    "logical_error_rate", "operations", "revenue_usd", "funding_usd", "systems",
}
_TARGET = re.compile(r"^(\d{4})(?:-(H[12]|Q[1-4]|\d{2})(?:-(\d{2}))?)?$")


def parse_target(target: str | None) -> tuple[float, float] | None:
    """Return (midpoint, end) as decimal years, or None when no date was given."""
    if not target:
        return None
    m = _TARGET.match(target)
    if not m:
        raise ValueError(f"bad target {target!r}")
    year, part, day = int(m.group(1)), m.group(2), m.group(3)
    if part is None:
        return year + 0.5, year + 1.0
    if part.startswith("H"):
        h = int(part[1])
        return year + (h - 0.5) / 2, year + h / 2
    if part.startswith("Q"):
        q = int(part[1])
        return year + (q - 0.5) / 4, year + q / 4
    month = int(part)
    if day is None:
        return year + (month - 0.5) / 12, year + month / 12
    d = dt.date(year, month, int(day))
    frac = year + (d.timetuple().tm_yday - 1) / 365.25
    return frac, frac


def decimal_year(date: dt.date) -> float:
    return date.year + (date.timetuple().tm_yday - 1) / 365.25


def load_all(root: Path) -> dict[str, dict]:
    out = {}
    for path in sorted((root / "roadmaps").glob("*.json")):
        out[path.stem] = json.loads(path.read_text())
    return out


def validate(doc: dict, today: dt.date) -> tuple[list[str], list[str]]:
    """Return (errors, notices). Notices include planned milestones now past their target."""
    errors, notices = [], []
    for key in ("company", "ticker", "as_of", "milestones"):
        if key not in doc:
            errors.append(f"missing {key}")
    seen = set()
    for m in doc.get("milestones", []):
        mid = m.get("id", "?")
        if mid in seen:
            errors.append(f"{mid}: duplicate id")
        seen.add(mid)
        if m.get("status") not in STATUSES:
            errors.append(f"{mid}: status {m.get('status')!r}")
        if m.get("source_type") not in SOURCE_TYPES:
            errors.append(f"{mid}: source_type {m.get('source_type')!r}")
        elif m["source_type"] == "third_party":
            notices.append(f"{doc.get('ticker')} {mid}: third-party source; replace with the company's own release or remove")
        if m.get("category") not in CATEGORIES:
            errors.append(f"{mid}: category {m.get('category')!r}")
        for k, v in (m.get("metrics") or {}).items():
            if k not in METRIC_KEYS:
                errors.append(f"{mid}: unknown metric {k}")
            elif not isinstance(v, (int, float)):
                errors.append(f"{mid}: metric {k} is not a number")
        try:
            span = parse_target(m.get("target"))
        except ValueError as e:
            errors.append(f"{mid}: {e}")
            continue
        if m.get("status") == "achieved" and not (m.get("achieved_on") or m.get("target")):
            errors.append(f"{mid}: achieved without a date")
        if m.get("status") == "planned" and span and span[1] < decimal_year(today):
            notices.append(f"{doc.get('ticker')} {mid}: target {m['target']} has passed; check whether it was met, slipped or dropped")
        if not m.get("verified", False):
            notices.append(f"{doc.get('ticker')} {mid}: not yet verified against a primary source")
    return errors, notices
