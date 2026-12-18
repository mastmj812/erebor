import { useEffect, useRef, useState } from "react";

import { RW_CUTOFFS, RW_ZONE_COLORS, type RwSkyBlock } from "../api/runway";
import { useMapStore } from "../store";

// Same proportions as the report's skyline (engineering_db box/runway/skyline.py).
const W = 860, H = 330, L = 56, T = 40, B = 40;

// A round step that cuts v into about n parts.
function nice(v: number, n = 5): number {
  const raw = v / n;
  const p = 10 ** Math.floor(Math.log10(raw));
  return p * ([1, 2, 2.5, 5, 10].find((m) => m * p >= raw) ?? 10);
}
const steps = (from: number, to: number, step: number): number[] => {
  const out: number[] = [];
  for (let v = from; v <= to + step / 2; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
  return out;
};
const usd = (v: number) => `${v < 0 ? "−" : ""}$${Math.abs(Math.round(v)).toLocaleString()}`;

// One owner's sticks that clear the cutoff, in drilling order (best PV30 per ft first): footage
// across, PV30 per ft up. Each block is one zone group inside an equal slice of the ordered footage.
// Footage in MMft along the bottom, years at the operator's pace along the top (the same axis).
function Skyline({ blocks, paceFt }: { blocks: RwSkyBlock[]; paceFt: number }) {
  const total = blocks.reduce((a, b) => a + b.ft, 0);
  const hi = Math.max(...blocks.map((b) => b.pv_ft));
  const lo = Math.min(0, ...blocks.map((b) => b.pv_ft));
  const step = nice(Math.max(hi - lo, 1));
  const top = Math.max(Math.ceil(hi / step) * step, step), bot = Math.floor(lo / step) * step;
  const h = H - T - B;
  const px = (ft: number) => L + ((W - L) * ft) / total;
  const py = (v: number) => T + (h * (top - v)) / (top - bot);
  const sx = nice(total / 1e6, 8);
  const yearsTotal = paceFt > 0 ? total / paceFt : 0;
  const sy = Math.max(nice(Math.max(yearsTotal, 1e-9), 10), 1);

  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" style={{ width: "100%", height: "auto", display: "block" }}>
      {steps(bot, top, step).map((v) => (
        <g key={`y${v}`}>
          <line x1={L} x2={W} y1={py(v)} y2={py(v)} stroke={v === 0 ? "#52525b" : "#e4e4e7"} strokeWidth={v === 0 ? 1 : 0.7} />
          <text x={L - 6} y={py(v) + 4} textAnchor="end" fontSize="11" fill="#52525b">{v < 0 ? "−" : ""}{Math.abs(v).toLocaleString()}</text>
        </g>
      ))}
      {blocks.map((b) => {
        const x0 = px(b.x0_ft), x1 = px(b.x0_ft + b.ft);
        const [y0, y1] = [py(0), py(b.pv_ft)].sort((p, q) => p - q);
        return (
          <rect key={`${b.slice}-${b.slot}`} x={x0} y={y0} width={Math.max(x1 - x0 - 0.35, 0.3)} height={Math.max(y1 - y0, 0.8)}
            fill={RW_ZONE_COLORS[b.slot] ?? RW_ZONE_COLORS[RW_ZONE_COLORS.length - 1]}>
            <title>{`${b.zone}: ${usd(b.pv_ft)} per ft, ${(b.ft / 1e6).toFixed(2)} MMft, ${b.n.toLocaleString()} locations`}</title>
          </rect>
        );
      })}
      {steps(0, total / 1e6, sx).map((v) => (
        <text key={`x${v}`} x={px(v * 1e6)} y={H - B + 18} textAnchor="middle" fontSize="11" fill="#52525b">{Number(v.toFixed(2))}</text>
      ))}
      <text x={(W + L) / 2} y={H - 4} textAnchor="middle" fontSize="11" fill="#52525b">Lateral footage in drilling order, MMft</text>
      {paceFt > 0 && (
        <>
          <line x1={L} x2={W} y1={T - 8} y2={T - 8} stroke="#e4e4e7" />
          {steps(0, yearsTotal, sy).map((v) => (
            <g key={`t${v}`}>
              <line x1={px(v * paceFt)} x2={px(v * paceFt)} y1={T - 12} y2={T - 8} stroke="#71717a" />
              <text x={px(v * paceFt)} y={T - 16} textAnchor="middle" fontSize="11" fill="#52525b">{v}</text>
            </g>
          ))}
          <text x={L - 14} y={T - 16} textAnchor="end" fontSize="11" fill="#52525b">Years</text>
        </>
      )}
    </svg>
  );
}

// Floating window: the chosen operator's skyline in the basin on screen, at the cutoff switch. It
// is the report's chart for that operator; the map's class and bench filters do not touch it.
export function RunwaySkylineWindow() {
  const open = useMapStore((s) => s.runwaySkyOpen);
  const detail = useMapStore((s) => s.runwayDetail);
  const cut = useMapStore((s) => s.runwayCutoff);
  const close = () => useMapStore.getState().setRunwaySkyOpen(false);
  const [pos, setPos] = useState({ x: 430, y: 70 });
  const [dragging, setDragging] = useState(false);
  const offset = useRef({ dx: 0, dy: 0 });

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

  if (!open || !detail) return null;
  const blocks = detail.skyline[cut];
  const cutLabel = RW_CUTOFFS.find((x) => x.value === cut)?.label ?? cut;
  const basin = detail.basin === "midland" ? "Midland" : "Delaware";
  // legend: the zone groups present, shallow to deep
  const zones = [...new Map(blocks.map((b) => [b.slot, b.zone])).entries()].sort((a, b) => a[0] - b[0]);

  return (
    <div className="floatwin rw-sky-win" style={{ left: pos.x, top: pos.y }}>
      <div className="win-head" onMouseDown={(e) => { offset.current = { dx: e.clientX - pos.x, dy: e.clientY - pos.y }; setDragging(true); e.preventDefault(); }}>
        <span className="win-title">⠿ {detail.summary.operator} · {basin} · Skyline: PV30 per foot, $, best first · {cutLabel}</span>
        <button className="hg-gb-close" aria-label="Close" onMouseDown={(e) => e.stopPropagation()} onClick={close}>×</button>
      </div>
      <div className="win-body">
        {blocks.length === 0
          ? <div className="count">No location of this operator clears {cutLabel} in the {basin}.</div>
          : (
            <>
              <div className="rw-sky-key">
                {zones.map(([slot, name]) => (
                  <span key={slot}><span className="swatch" style={{ background: RW_ZONE_COLORS[slot] ?? RW_ZONE_COLORS[RW_ZONE_COLORS.length - 1] }} />{name}</span>
                ))}
              </div>
              <Skyline blocks={blocks} paceFt={detail.summary.pace_ft} />
            </>
          )}
      </div>
      <div className="hg-gb-foot">
        Each block is one zone group within an equal slice of the ordered footage; hover for its numbers. Below zero,
        locations clear the cutoff but not a 30% return. PV30 is Steven's, display only.
        {detail.summary.pace_ft > 0 ? " Years along the top use this operator's pace." : " No pace here, so there is no years axis."}
        {" "}The map filters do not change this chart.
      </div>
    </div>
  );
}
