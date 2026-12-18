import { useEffect, useMemo, useRef, useState } from "react";

import { PDP_COLOR } from "../api/boxMap";
import { fmtHgValue } from "../api/highgrade";
import {
  RW_CLASSES, RW_CLASS_COLOR, RW_CLASS_LABEL, RW_CUTOFFS, RW_NOT_INVENTORY, fetchRunwayGunbarrel, type RwClass,
} from "../api/runway";
import { useMapStore, type GunbarrelPad, type GunbarrelWell } from "../store";
import { PadChart } from "./GunbarrelView";

const NO_EXFORM = new Set<string>();
type Loaded = GunbarrelPad | "loading" | "failed";

// One gunbarrel per picked DSU, side by side: BOX sticks (colored by their class at the cutoff)
// against the producers in the unit. The chart and the endpoint are Highgrade's; the class comes
// from the operator's stick list, so the window and the map always agree.
export function RunwayGunbarrelWindow() {
  const open = useMapStore((s) => s.runwayGbOpen);
  const dsus = useMapStore((s) => s.runwayDsus);
  const detail = useMapStore((s) => s.runwayDetail);
  const cut = useMapStore((s) => s.runwayCutoff);
  const basin = useMapStore((s) => s.basin);
  const close = () => useMapStore.getState().setRunwayGbOpen(false);
  const [pads, setPads] = useState<Record<string, Loaded>>({});
  const [pos, setPos] = useState({ x: 430, y: 70 }); // right of the operator list, so the cutoff switch stays in reach
  const [dragging, setDragging] = useState(false);
  const offset = useRef({ dx: 0, dy: 0 });

  // Load each picked DSU once per basin + cutoff (the per-location value is that PV).
  const scope = `${basin}:${cut}`;
  useEffect(() => { setPads({}); }, [scope]);
  useEffect(() => {
    if (!open) return;
    let live = true;
    for (const k of dsus) {
      if (pads[k] !== undefined) continue;
      setPads((p) => ({ ...p, [k]: "loading" }));
      fetchRunwayGunbarrel(basin, k, cut)
        .then((d) => { if (live) setPads((p) => ({ ...p, [k]: d })); })
        .catch((e) => { console.error("runway gunbarrel failed", e); if (live) setPads((p) => ({ ...p, [k]: "failed" })); });
    }
    return () => { live = false; };
    // `pads` is read, not watched: a finished load must not restart the others
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, dsus, scope]);

  useEffect(() => {
    if (!dragging) return;
    const onMove = (e: MouseEvent) => setPos({ x: e.clientX - offset.current.dx, y: e.clientY - offset.current.dy });
    const onUp = () => setDragging(false);
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => { window.removeEventListener("mousemove", onMove); window.removeEventListener("mouseup", onUp); };
  }, [dragging]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const clsOf = useMemo(() => {
    const m = new Map<number, RwClass>();
    for (const f of detail?.sticks.features ?? []) m.set(Number(f.properties?.stick_id), f.properties?.[`cls_${cut}`] as RwClass);
    return m;
  }, [detail, cut]);

  if (!open || !dsus.length) return null;
  const colorOf = (w: GunbarrelWell) =>
    w.category === "PDP" ? PDP_COLOR : RW_CLASS_COLOR[clsOf.get(w.stick_id) as RwClass] ?? RW_NOT_INVENTORY;
  const statusOf = (w: GunbarrelWell) => {
    if (w.category === "PDP") return "producing well: context";
    const k = clsOf.get(w.stick_id);
    return k ? RW_CLASS_LABEL[k] : "not inventory (crowded or in conflict with a producer)";
  };
  const cutLabel = RW_CUTOFFS.find((x) => x.value === cut)?.label ?? cut;
  const metricLabel = `${cut.toUpperCase()} (Steven, display only)`;

  return (
    <div className="floatwin rw-gb-win" style={{ left: pos.x, top: pos.y }}>
      <div className="win-head" onMouseDown={(e) => { offset.current = { dx: e.clientX - pos.x, dy: e.clientY - pos.y }; setDragging(true); e.preventDefault(); }}>
        <span className="win-title">⠿ {detail?.summary.operator ?? ""} · {dsus.length} DSU{dsus.length === 1 ? "" : "s"} · {cutLabel}</span>
        <button className="hg-gb-close" aria-label="Close" onMouseDown={(e) => e.stopPropagation()} onClick={close}>×</button>
      </div>
      <div className="win-body">
        <div className="gb-grid">
          {dsus.map((k) => {
            const p = pads[k];
            if (p === undefined || p === "loading") return <div key={k} className="count rw-gb-cell">Loading DSU {k}…</div>;
            if (p === "failed") return <div key={k} className="count rw-gb-cell">DSU {k}: the gunbarrel did not load.</div>;
            if (!p.wells.length) return <div key={k} className="count rw-gb-cell">DSU {k}: no stick or producer with a landing depth.</div>;
            return (
              <PadChart key={k} pad={p} exForm={NO_EXFORM} width={dsus.length === 1 ? 880 : 436} height={dsus.length === 1 ? 420 : 300}
                isMuted={(w) => w.category !== "PDP" && !clsOf.has(w.stick_id)} colorOf={colorOf} statusOf={statusOf}
                metricLabel={metricLabel} formatMetric={(v) => fmtHgValue(v, cut)} />
            );
          })}
        </div>
      </div>
      <div className="hg-gb-foot">
        ○ BOX stick (one per leg of a U-turn, legs tied ○┄○) &nbsp; ● producer
        {RW_CLASSES.map((k) => (
          <span key={k.key} style={{ marginLeft: 10, whiteSpace: "nowrap" }}>
            <span className="swatch" style={{ background: k.color, width: 9, height: 9, marginRight: 4 }} />{k.label}
          </span>
        ))}
        <span style={{ marginLeft: 10, whiteSpace: "nowrap" }}>grey dashed = not inventory</span>
      </div>
    </div>
  );
}
