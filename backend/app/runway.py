"""Remaining BOX inventory by operator: the pure rules behind the Runway tab (no database).

Ported from engineering_db's remaining-inventory report (box/runway/operators.py and tables.py), so
the tab and the report use one set of definitions. Change both or neither.

Operator of a DSU = a PROXY for who will drill its BOX sticks; not leasehold, working interest or
depth rights. It is the operator of the latest horizontal among the DSU's member wells, else the Novi
DSU operator tag, else the latest horizontal with 30 % or more of its lateral inside the DSU, else
UNASSIGNED (never guessed from a neighbour).

Classes: every inventory stick is in exactly one, and all of them are always reported:
  pos           BOX forecast, priced, the chosen PV is above zero (clears the cutoff)
  neg           BOX forecast, priced, the chosen PV is zero or less
  unpriced      BOX forecast, no price from Steven: UNKNOWN, the upper end of the range
  flow_flagged  the flow-unit screen flags its bench row as over-dense: left out
  no_forecast   BOX declined to forecast it: not unknown, so not in the upper end

Pace = completed lateral ft of horizontals by first-production year, credited to the CURRENT operator,
averaged over PACE_YEARS, only in benches that hold BOX inventory in that basin.
Years = footage / pace: plain division, no drilling order and no price or cost change. The PV is
Steven's and is used as a sign only.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, NamedTuple

UNASSIGNED = "Unassigned"
NO_TAG = {"", "UNKNOWN OPERATOR"}
NOT_EVIDENCE: tuple[str, ...] = ("Permit Cancelled", "Abandoned")
PACE_YEARS: tuple[int, ...] = (2024, 2025)
CUTOFFS: tuple[str, ...] = ("pv10", "pv20", "pv30")
CLASSES: tuple[str, ...] = ("pos", "neg", "unpriced", "flow_flagged", "no_forecast")

# Spelling variants of ONE name. Key = upper-cased vendor string.
SPELLING = {
    "EXXONMOBIL": "Exxon Mobil",
    "CPX ENERGY": "CPX Energy",
    "PBX": "PBX",
    "MDC": "MDC",
    "MCM": "MCM Energy",
    "MCM ENERGY": "MCM Energy",
    "EQV OPERATING": "EQV Operating",
    "TXO PARTNERS": "TXO Partners",
}
# Two names treated as one company (approved by Michael with the report, 2026-12-15).
MERGED = {
    "CONTINENTAL RESOURCES FBE": "Continental Resources",
    "FIREBIRD ENERGY II": "Continental Resources",
    "SAXUM OPCO": "Saxum Energy",
    "BLACK SWAN OPCO": "Black Swan",
    "VTX ENERGY": "Verde Operating Resources",
    "3R OPERATING": "Permian Resources",
    "UPCURVE ENERGY": "Perun Energy",
    "RP OPERATING": "Riverbend Permian",
}
SOURCES = {
    "wells": "latest well in the DSU",
    "tag": "Novi tag (no well in the DSU)",
    "overlap": "latest well crossing the DSU (30 % or more of its lateral inside)",
    "none": "no well and no Novi tag",
}


class Well(NamedTuple):
    """A horizontal that belongs to a DSU. date = first production, else completion, else spud."""

    operator: str | None
    date: dt.date | None
    lateral_ft: float = 0.0


class Stick(NamedTuple):
    """One inventory stick. forecast = carries a BOX forecast; pv = Steven's values by cutoff (None = unpriced)."""

    stick_id: int
    pad_id: int | None
    bench: str
    ft: float
    forecast: bool
    flagged: bool
    pv: tuple[float | None, ...]


class Completion(NamedTuple):
    """A horizontal that came on production in a pace year."""

    operator: str | None
    bench: str
    year: int
    ft: float


def normalize(name: str | None) -> str | None:
    """One spelling per company; None for no operator."""
    if not isinstance(name, str):
        return None
    s = " ".join(name.split())
    key = s.upper()
    if key in NO_TAG:
        return None
    return MERGED.get(key) or SPELLING.get(key) or s


def latest_operator(wells: Iterable[Well]) -> str | None:
    """Operator of the most recent dated well; undated permits count only when nothing is dated. A tie
    goes to the operator with more lateral footage in the DSU, then to the name, never to row order."""
    named = [(op, w) for w in wells if (op := normalize(w.operator))]
    if not named:
        return None
    ft: dict[str, float] = defaultdict(float)
    for op, w in named:
        ft[op] += w.lateral_ft or 0.0
    best = max(w.date or dt.date.min for _, w in named)
    tied = {op for op, w in named if (w.date or dt.date.min) == best}
    return min(tied, key=lambda op: (-ft[op], op))


def assign(tag: str | None, members: Iterable[Well], crossing: Iterable[Well] = ()) -> tuple[str, str]:
    """(operator, source code) of a DSU."""
    if last := latest_operator(members):
        return last, "wells"
    if t := normalize(tag):
        return t, "tag"
    if last := latest_operator(crossing):
        return last, "overlap"
    return UNASSIGNED, "none"


def classify(s: Stick, cutoff: int) -> str:
    """The stick's one class at CUTOFFS[cutoff]. Same precedence as the report: declined, then
    flagged, then unpriced, then the sign."""
    if not s.forecast:
        return "no_forecast"
    if s.flagged:
        return "flow_flagged"
    pv = s.pv[cutoff]
    if pv is None:
        return "unpriced"
    return "pos" if pv > 0 else "neg"


def years(ft: float, pace: float) -> float | None:
    """None when there is no pace to divide by: not zero years, not endless ones."""
    return ft / pace if pace > 0 else None


@dataclass
class Tally:
    """Footage and locations per class at every cutoff, and the pace beside them."""

    n: dict[str, dict[str, int]] = field(default_factory=lambda: {c: dict.fromkeys(CLASSES, 0) for c in CUTOFFS})
    ft: dict[str, dict[str, float]] = field(default_factory=lambda: {c: dict.fromkeys(CLASSES, 0.0) for c in CUTOFFS})
    pace_ft: dict[int, float] = field(default_factory=lambda: dict.fromkeys(PACE_YEARS, 0.0))
    pace_excluded_ft: float = 0.0  # ft in the pace years in benches BOX does not cover here
    sticks: int = 0

    def add_stick(self, s: Stick) -> None:
        self.sticks += 1
        for i, c in enumerate(CUTOFFS):
            k = classify(s, i)
            self.n[c][k] += 1
            self.ft[c][k] += s.ft

    def add_completion(self, w: Completion, covered: set[str]) -> None:
        if w.bench in covered:
            self.pace_ft[w.year] += w.ft
        else:
            self.pace_excluded_ft += w.ft

    def out(self) -> dict[str, Any]:
        pace = sum(self.pace_ft.values()) / len(PACE_YEARS)
        return {
            "locations": self.sticks,
            "pace_ft": pace,
            "pace_by_year": {str(y): v for y, v in self.pace_ft.items()},
            "pace_excluded_ft": self.pace_excluded_ft / len(PACE_YEARS),
            "cutoffs": {c: {
                "n": self.n[c],
                "ft": self.ft[c],
                # priced sticks that clear the cutoff, up to those plus the unpriced ones
                "years_low": years(self.ft[c]["pos"], pace),
                "years_high": years(self.ft[c]["pos"] + self.ft[c]["unpriced"], pace),
            } for c in CUTOFFS},
        }


@dataclass
class Snapshot:
    """One basin's inputs with every DSU given an operator."""

    sticks: list[Stick]
    completions: list[Completion]
    dsu_operator: dict[int, tuple[str, str]]  # pad_id -> (operator, source code)

    def __post_init__(self) -> None:
        self.covered = {s.bench for s in self.sticks}

    def operator_of(self, s: Stick) -> str:
        return self.dsu_operator.get(s.pad_id, (UNASSIGNED, "none"))[0] if s.pad_id is not None else UNASSIGNED

    def names(self) -> set[str]:
        return {self.operator_of(s) for s in self.sticks} | {normalize(w.operator) or UNASSIGNED for w in self.completions}


def build_snapshot(sticks: list[Stick], completions: list[Completion],
                   tags: dict[int, str | None], members: dict[int, list[Well]],
                   crossing: dict[int, list[Well]] | None = None) -> Snapshot:
    crossing = crossing or {}
    return Snapshot(sticks, completions, {p: assign(t, members.get(p, ()), crossing.get(p, ())) for p, t in tags.items()})


def bare_dsus(sticks: list[Stick], tags: dict[int, str | None], members: dict[int, list[Well]]) -> list[int]:
    """DSUs that hold inventory and have neither a member well with an operator nor a tag."""
    pads = {s.pad_id for s in sticks if s.pad_id is not None}
    return sorted(p for p in pads if assign(tags.get(p), members.get(p, ()))[1] == "none")


def by_operator(snap: Snapshot) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(one row per operator, the basin total). Operators with a pace and no inventory keep their row,
    and so do those with inventory and no pace; only benches BOX covers make a pace."""
    ops: dict[str, Tally] = defaultdict(Tally)
    pads: dict[str, set[int | None]] = defaultdict(set)
    total = Tally()
    for s in snap.sticks:
        op = snap.operator_of(s)
        ops[op].add_stick(s)
        pads[op].add(s.pad_id)
        total.add_stick(s)
    for w in snap.completions:
        ops[normalize(w.operator) or UNASSIGNED].add_completion(w, snap.covered)
        total.add_completion(w, snap.covered)
    rows = [{"operator": op, "dsus": len(pads[op]), **t.out()} for op, t in ops.items()]
    rows.sort(key=lambda r: (-r["pace_ft"], -r["locations"], r["operator"]))
    return rows, {"dsus": sum(len(p) for p in pads.values()), **total.out()}


def by_bench(snap: Snapshot, operator: str | None) -> list[dict[str, Any]]:
    """One row per bench for `operator` (None = the whole basin), largest footage first."""
    b: dict[str, Tally] = defaultdict(Tally)
    for s in snap.sticks:
        if operator is None or snap.operator_of(s) == operator:
            b[s.bench].add_stick(s)
    for w in snap.completions:
        if operator is None or (normalize(w.operator) or UNASSIGNED) == operator:
            b[w.bench].add_completion(w, snap.covered)
    rows = [{"bench": k, "covered": k in snap.covered, **t.out()} for k, t in b.items()]
    rows.sort(key=lambda r: (-sum(r["cutoffs"][CUTOFFS[0]]["ft"].values()), -r["pace_ft"], r["bench"]))
    return rows
