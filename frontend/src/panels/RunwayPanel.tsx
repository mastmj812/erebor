import { useEffect, useMemo, useState } from "react";

import {
  RW_CLASSES, RW_CUTOFFS, RW_PRODUCER, fetchRunwayOperator, fetchRunwayOperators, fmtMMft, fmtYears, rwEconLabel,
  type RwCut, type RwCutoff, type RwTally,
} from "../api/runway";
import { useMapStore } from "../store";
import { DealUpload } from "./DealUpload";

type SortKey = "operator" | "n" | "ft" | "pace" | "years";
const HEADS: { key: SortKey; label: string; title: string }[] = [
  { key: "operator", label: "Operator", title: "Operator of the latest well in each DSU (a proxy, not leasehold)" },
  { key: "n", label: "Loc", title: "Locations that clear the cutoff" },
  { key: "ft", label: "MMft", title: "Their completed lateral footage, million ft" },
  { key: "pace", label: "Pace", title: "Lateral ft brought on production per year, million ft" },
  { key: "years", label: "Years", title: "Footage / pace. A range runs from priced sticks that clear, up to those plus the unpriced ones" },
];

function sortValue(r: RwTally & { operator?: string }, c: RwCut, key: SortKey): number | string {
  if (key === "operator") return r.operator ?? "";
  if (key === "n") return c.n.pos;
  if (key === "ft") return c.ft.pos;
  if (key === "pace") return r.pace_ft;
  return c.years_low ?? -1; // no pace: last when sorted high to low, and never ahead of a real zero
}

function Cells({ r, cut }: { r: RwTally; cut: RwCutoff }) {
  const c = r.cutoffs[cut];
  return (
    <>
      <td className="num">{c.n.pos.toLocaleString()}</td>
      <td className="num">{fmtMMft(c.ft.pos)}</td>
      <td className="num">{r.pace_ft > 0 ? fmtMMft(r.pace_ft) : "—"}</td>
      <td className="num">{fmtYears(c)}</td>
    </>
  );
}

// Left panel: basin + cutoff switches, what the numbers are, and the sortable operator list
// with the basin total pinned above it. Click an operator to draw it.
export function RunwayPanel() {
  const basin = useMapStore((s) => s.basin);
  const setBasin = useMapStore((s) => s.setBasin);
  const cut = useMapStore((s) => s.runwayCutoff);
  const setCut = useMapStore((s) => s.setRunwayCutoff);
  const list = useMapStore((s) => s.runwayList);
  const operator = useMapStore((s) => s.runwayOperator);
  const setOperator = useMapStore((s) => s.setRunwayOperator);
  const [error, setError] = useState<string | null>(null);
  const [find, setFind] = useState("");
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "pace", desc: true });

  useEffect(() => {
    let live = true;
    setError(null);
    fetchRunwayOperators(basin)
      .then((l) => { if (live) useMapStore.getState().setRunwayList(l); })
      .catch((e) => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, [basin]);

  // The chosen operator's map data, for this basin.
  useEffect(() => {
    if (!operator) return;
    let live = true;
    fetchRunwayOperator(basin, operator)
      .then((d) => {
        if (!live) return;
        if (d) useMapStore.getState().setRunwayDetail(d);
        else useMapStore.getState().setRunwayOperator(null); // nothing in this basin
      })
      .catch((e) => { if (live) { setError(String(e)); useMapStore.getState().setRunwayDetail(null); } });
    return () => { live = false; };
  }, [basin, operator]);

  const rows = useMemo(() => {
    if (!list) return [];
    const q = find.trim().toLowerCase();
    const out = list.operators.filter((r) => !q || r.operator.toLowerCase().includes(q));
    const dir = sort.desc ? -1 : 1;
    return out.sort((a, b) => {
      const va = sortValue(a, a.cutoffs[cut], sort.key), vb = sortValue(b, b.cutoffs[cut], sort.key);
      const d = typeof va === "string" ? va.localeCompare(vb as string) : va - (vb as number);
      return d !== 0 ? d * dir : a.operator.localeCompare(b.operator);
    });
  }, [list, find, sort, cut]);

  const head = (h: (typeof HEADS)[number]) => (
    <th key={h.key} className={h.key === "operator" ? "" : "num"} title={h.title}
      onClick={() => setSort((s) => ({ key: h.key, desc: s.key === h.key ? !s.desc : h.key !== "operator" }))}>
      {h.label}{sort.key === h.key ? (sort.desc ? " ▾" : " ▴") : ""}
    </th>
  );

  return (
    <div className="panel runway">
      <div className="seg">
        <button className={basin === "delaware" ? "active" : ""} onClick={() => setBasin("delaware")}>Delaware</button>
        <button className={basin === "midland" ? "active" : ""} onClick={() => setBasin("midland")}>Midland</button>
      </div>
      <div className="seg sm" style={{ marginBottom: 8 }}>
        {RW_CUTOFFS.map((c) => (
          <button key={c.value} className={cut === c.value ? "active" : ""} style={{ flex: 1, textTransform: "none" }}
            onClick={() => setCut(c.value)}>{c.label}</button>
        ))}
      </div>
      {list?.price_note && <div className="caveat">{list.price_note}</div>}
      <div className="count">
        Remaining BOX inventory by operator: locations that clear the cutoff, their lateral footage, and years =
        footage ÷ pace ({list ? list.pace_years.join("–") : "…"} average, benches BOX covers). Operator = the latest
        well in each DSU, a proxy, not leasehold. {list ? rwEconLabel(list.econ) : ""}
      </div>
      {list != null && list.not_in_run > 100 && (
        <div className="caveat">
          {list.not_in_run.toLocaleString()} inventory sticks have no row in the BOX record run: the stick set and the
          run do not match, so "No BOX forecast" is overstated.
        </div>
      )}
      {error && <div className="caveat">{error}</div>}
      {!list && !error && <div className="count">Loading operators…</div>}
      {list && (
        <>
          <input className="rw-find" placeholder="Find an operator" value={find} onChange={(e) => setFind(e.target.value)} />
          <div className="rw-list">
            <table className="val-table bench-table rw-table">
              <thead><tr>{HEADS.map(head)}</tr></thead>
              <tbody>
                <tr className="rw-basin" title="Every operator and Unassigned together">
                  <td>{basin === "midland" ? "Midland" : "Delaware"} total</td>
                  <Cells r={list.basin_total} cut={cut} />
                </tr>
                {rows.map((r) => (
                  <tr key={r.operator} className={r.operator === operator ? "rw-row on" : "rw-row"}
                    onClick={() => setOperator(r.operator === operator ? null : r.operator)}>
                    <td className="rw-name" title={r.operator}>{r.operator}</td>
                    <Cells r={r} cut={cut} />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="count" style={{ margin: "6px 0 0" }}>
            {rows.length} of {list.operators.length} operators · Pace "—" = no well on production in those years in a
            covered bench, so no years · click a row to map it
          </div>
          <h3 style={{ marginTop: 8 }}>Deal outline</h3>
          <DealUpload note="Upload a deal GeoPackage (.gpkg) or zipped shapefile to see it over the operator's DSUs and sticks. Display only." />
        </>
      )}
    </div>
  );
}

// Map legend: the five classes with the chosen operator's counts at the cutoff.
export function RunwayLegend() {
  const detail = useMapStore((s) => s.runwayDetail);
  const cut = useMapStore((s) => s.runwayCutoff);
  if (!detail) return null;
  const c = detail.summary.cutoffs[cut];
  return (
    <div className="panel legend rw-legend">
      <h3>BOX sticks · {RW_CUTOFFS.find((x) => x.value === cut)?.label}</h3>
      {RW_CLASSES.map((k) => (
        <div className="item" key={k.key} title={k.note}>
          <span className={k.key === "no_forecast" ? "swatch dashed" : "swatch"}
            style={k.key === "no_forecast" ? { borderColor: k.color } : { background: k.color }} />
          <span className="legend-label">{k.label}</span>
          <span className="legend-count">{c.n[k.key].toLocaleString()}</span>
        </div>
      ))}
      <div className="item">
        <span className="swatch" style={{ background: RW_PRODUCER, height: 3 }} />
        <span className="legend-label">Its producers</span>
        <span className="legend-count">{detail.producers.features.length.toLocaleString()}</span>
      </div>
      <div className="count" style={{ margin: "4px 0 0" }}>Click DSUs to pick them for gunbarrels.</div>
    </div>
  );
}
