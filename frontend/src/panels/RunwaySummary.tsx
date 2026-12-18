import { RW_CLASSES, RW_CUTOFFS, RW_SOURCES, fmtMMft, fmtYears } from "../api/runway";
import { useMapStore } from "../store";

const kft = (ft: number) => (ft > 0 ? Math.round(ft / 1000).toLocaleString() : "—");

// Right panel: the chosen operator's inventory by class, pace, years as a range beside the
// basin's, the bench split, and the DSUs picked for gunbarrels.
export function RunwaySummary() {
  const operator = useMapStore((s) => s.runwayOperator);
  const detail = useMapStore((s) => s.runwayDetail);
  const loading = useMapStore((s) => s.runwayLoading);
  const list = useMapStore((s) => s.runwayList);
  const cut = useMapStore((s) => s.runwayCutoff);
  const dsus = useMapStore((s) => s.runwayDsus);
  const toggleDsu = useMapStore((s) => s.toggleRunwayDsu);
  const clearDsus = useMapStore((s) => s.clearRunwayDsus);
  const setGbOpen = useMapStore((s) => s.setRunwayGbOpen);
  if (!operator) return null;
  if (!detail || detail.summary.operator !== operator) {
    return <div className="panel results rw-summary"><h3>{operator}</h3><div className="count">{loading ? "Loading…" : "No data."}</div></div>;
  }
  const s = detail.summary;
  const c = s.cutoffs[cut];
  const cutLabel = RW_CUTOFFS.find((x) => x.value === cut)?.label ?? cut;
  const total = RW_CLASSES.reduce((a, k) => a + c.ft[k.key], 0);
  const basinCut = list?.basin_total.cutoffs[cut];
  const years = detail.pace_years;
  const names = new Map(detail.dsus.features.map((f) => [String(f.properties?.pad_key), String(f.properties?.pad_name ?? "")]));
  const ranged = c.years_low != null && c.years_high != null && c.years_high - c.years_low >= 0.05;

  return (
    <div className="panel results rw-summary">
      <h3>{operator}</h3>
      <div className="cat-row">
        <div className="cat-pill"><span className="cat-name">Years at {cutLabel}</span><span className="cat-n">{fmtYears(c)}</span></div>
        <div className="cat-pill"><span className="cat-name">{detail.basin === "midland" ? "Midland" : "Delaware"} total</span>
          <span className="cat-n">{basinCut ? fmtYears(basinCut) : "—"}</span></div>
      </div>
      <div className="count">
        {c.years_low == null
          ? `No well on production in ${years.join("–")} in a bench BOX covers here, so there is no pace to divide by.`
          : ranged
            ? "Low end = priced sticks that clear the cutoff. High end adds the unpriced ones, whose value is unknown."
            : "No unpriced sticks, so the range is one number."}
      </div>

      <table className="val-table bench-table">
        <thead><tr><th>Inventory ({s.dsus.toLocaleString()} DSUs)</th><th className="num">Loc</th><th className="num">MMft</th></tr></thead>
        <tbody>
          {RW_CLASSES.map((k) => (
            <tr key={k.key} title={k.note}>
              <td><span className="swatch" style={{ background: k.color }} />{k.label}</td>
              <td className="num">{c.n[k.key].toLocaleString()}</td>
              <td className="num">{fmtMMft(c.ft[k.key])}</td>
            </tr>
          ))}
          <tr className="total"><td>All inventory sticks</td><td className="num">{s.locations.toLocaleString()}</td><td className="num">{fmtMMft(total)}</td></tr>
        </tbody>
      </table>

      <table className="val-table bench-table">
        <thead><tr><th>Pace (lateral ft on production)</th><th className="num">MMft / yr</th></tr></thead>
        <tbody>
          {years.map((y) => <tr key={y}><td>{y}</td><td className="num">{fmtMMft(s.pace_by_year[String(y)] ?? 0)}</td></tr>)}
          <tr className="total"><td>{years.join("–")} average</td><td className="num">{fmtMMft(s.pace_ft)}</td></tr>
          {s.pace_excluded_ft > 0 && (
            <tr title="Benches that hold no BOX inventory in this basin"><td>Left out: benches BOX does not cover</td>
              <td className="num">{fmtMMft(s.pace_excluded_ft)}</td></tr>
          )}
        </tbody>
      </table>

      <table className="val-table bench-table">
        <thead>
          <tr><th>Bench</th><th className="num" title="Locations that clear the cutoff">Loc</th>
            <th className="num" title="Unpriced locations">Unpr</th><th className="num">MMft</th>
            <th className="num" title="Thousand lateral ft per year">Pace kft</th><th className="num">Years</th></tr>
        </thead>
        <tbody>
          {detail.benches.map((b) => {
            const bc = b.cutoffs[cut];
            return (
              <tr key={b.bench} style={b.covered ? undefined : { color: "#a1a1aa" }}
                title={b.covered ? undefined : "BOX holds no inventory in this bench here: its wells are left out of the pace"}>
                <td>{b.bench}</td>
                <td className="num">{b.covered ? bc.n.pos.toLocaleString() : "—"}</td>
                <td className="num">{b.covered ? bc.n.unpriced.toLocaleString() : "—"}</td>
                <td className="num">{b.covered ? fmtMMft(bc.ft.pos) : "—"}</td>
                <td className="num">{kft(b.covered ? b.pace_ft : b.pace_excluded_ft)}</td>
                <td className="num">{b.covered ? fmtYears(bc) : "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <table className="val-table bench-table">
        <thead>
          <tr><th title="What the operator of each DSU rests on. A well in the DSU is the firmest.">Operator from</th>
            <th className="num">Loc</th><th className="num">MMft</th><th className="num">Share</th></tr>
        </thead>
        <tbody>
          {RW_SOURCES.filter((k) => s.by_source[k.key].n > 0).map((k) => (
            <tr key={k.key}>
              <td>{k.label}</td>
              <td className="num">{s.by_source[k.key].n.toLocaleString()}</td>
              <td className="num">{fmtMMft(s.by_source[k.key].ft)}</td>
              <td className="num">{total > 0 ? `${Math.round((100 * s.by_source[k.key].ft) / total)}%` : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="count">A bench with inventory and no pace shows "—" years: the operator did not bring a well on there in {years.join("–")}.</div>

      {(detail.undrawn.sticks > 0 || detail.undrawn.dsus > 0) && (
        <div className="caveat">Not drawn on the map (no geometry): {detail.undrawn.sticks} sticks, {detail.undrawn.dsus} DSUs. They are in the counts.</div>
      )}

      <h3 style={{ marginTop: 8 }}>Gunbarrels</h3>
      {dsus.length === 0
        ? <div className="count">Click one or several DSUs on the map.</div>
        : (
          <>
            <div className="hg-chips" style={{ marginBottom: 6 }}>
              {dsus.map((k) => (
                <button key={k} className="hg-chip on" title="Remove" onClick={() => toggleDsu(k)}>{names.get(k) || `DSU ${k}`} ×</button>
              ))}
            </div>
            <div className="row">
              <button className="rw-go" onClick={() => setGbOpen(true)}>Show {dsus.length} gunbarrel{dsus.length === 1 ? "" : "s"}</button>
              <button className="link" onClick={clearDsus}>clear</button>
            </div>
          </>
        )}
    </div>
  );
}
