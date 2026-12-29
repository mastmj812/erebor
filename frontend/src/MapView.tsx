import { useEffect, useRef, useState } from "react";
import maplibregl, {
  type Map as MlMap,
  type MapGeoJSONFeature,
  type MapMouseEvent,
  type StyleSpecification,
} from "maplibre-gl";
import { Protocol } from "pmtiles";
import layers from "protomaps-themes-base";
import "maplibre-gl/dist/maplibre-gl.css";

import {
  INTEL_SOURCE,
  LINES_LAYER,
  LINES_NOBOX_LAYER,
  LINES_SRC_LAYER,
  POINTS_LAYER,
  POINTS_SRC_LAYER,
  STICK_LAYERS,
  colorExpr,
  linesLayer,
  linesNoBoxLayer,
  pointStrokeExpr,
  pointsLayer,
  splitLineFilters,
  stickFilter,
  tileUrl,
} from "./map/sticksLayers";
import { tileEconMetrics } from "./map/screen";
import {
  BOX_STICK_OUT, BOX_STICK_STATUSES, ECON_METRICS, EUR_UNIT, MAP_COVERAGE_LABELS, MAP_COVERAGE_ORDER, TIER_OF_COVERAGE, coverageLabel, deckLabel, forecastWord,
  flowText,
  type EconMetric,
} from "./api/boxMap";
import { DrawingController, bboxToPolygon, type GeoJsonPolygon } from "./map/drawing";
import { choroplethFillColor, padScale } from "./map/highgradeColors";
import { accuracyGridFill, accuracyLineColor } from "./map/accuracyColors";
import { accErrProp, fetchAccSelection } from "./api/accuracy";
import {
  RW_CLASSES, RW_CLASS_LABEL, RW_CUTOFFS, RW_OFF_RAMP, RW_PRODUCER, RW_WEAK_DSU, RW_YEAR_STOPS, rwPvScale, rwYearRange,
  type RwClass, type RwColor, type RwCutoff, type RwDetail,
} from "./api/runway";
import { HG_HIGH, HG_LOW, HG_MID } from "./map/highgradeColors";
import { fmtHgValue, hgAggLabel, hgMetricInfo, hgMetricLabel } from "./api/highgrade";
import { selectByPolygon } from "./api/select";
import { fetchWellProduction } from "./api/production";
import { basinBbox, selectBoxCalibrated, useMapStore, type DealFeature, type OverlayKey } from "./store";

const AOI_SOURCE = "aoi";
const DEALS_SOURCE = "deals";
const HG_SOURCE = "hg-pads";
const HG_FILL = "hg-pads-fill";
const HG_LINE = "hg-pads-line";
const ACC_SOURCE = "acc-wells";
const ACC_LINE = "acc-wells-line";
const ACC_HIT = "acc-wells-hit";
const ACC_GRID_SOURCE = "acc-grid";
const ACC_GRID_FILL = "acc-grid-fill";
const ACC_GRID_LINE = "acc-grid-line";
// Map-tab BOX workup: the clicked location, its named OIL / GAS analogs and the same-bench
// producers nearby that are NOT analogs (api/workup.ts -> geo). The WATER cohort is a different,
// usually wider set of wells: it has its own layer and its own toggle (WK_WATER_LAYERS).
const WK_SOURCE = "workup";
const WK_LAYERS = ["wk-casing", "wk-nearby", "wk-analog", "wk-location", "wk-label"];
const WK_WATER_LAYERS = ["wk-water-casing", "wk-water"];
const WK_WATER_COLOR = "#0d9488"; // teal; the oil / gas cohort is orange
// Runway tab: the chosen operator's DSUs, producers and BOX sticks (api/runway.ts).
const RW_DSU_SOURCE = "rw-dsus";
const RW_DSU_FILL = "rw-dsus-fill";
const RW_DSU_LINE = "rw-dsus-line";
const RW_PROD_SOURCE = "rw-producers";
const RW_PROD_LINE = "rw-producers-line";
const RW_STICK_SOURCE = "rw-sticks";
const RW_STICK_LINE = "rw-sticks-line";
const RW_STICK_DASHED = "rw-sticks-dashed"; // no BOX forecast: dashed, like the Map tab
const RW_STICK_HIT = "rw-sticks-hit";
const RW_DSU_PICKED = "rw-dsus-picked";     // outline of the picked DSUs, drawn over the sticks
const RW_DEAL_LINE = "rw-deals-line";      // the uploaded deal outline, over the runway layers
const RW_DSU_WEAK = "rw-dsus-weak";         // dashed outline: the operator is not from a well in the DSU
const RW_LAYERS = [RW_DSU_FILL, RW_DSU_LINE, RW_DSU_WEAK, RW_PROD_LINE, RW_STICK_LINE, RW_STICK_DASHED, RW_STICK_HIT, RW_DSU_PICKED, RW_DEAL_LINE];
// stick color = its class at the cutoff; `match` on the property, so a missing class is grey, never a color
const rwClassColor = (cut: string) =>
  ["match", ["get", `cls_${cut}`], ...RW_CLASSES.flatMap((c) => [c.key, c.color]), "#a1a1aa"];
// The three color modes. A ramp applies only where it has a value (PV30 per ft: priced sticks that
// clear or do not; year: sticks the drill-out reaches); every other stick is one light grey, so a
// class color is never mistaken for a point on the ramp.
function rwStickColor(mode: RwColor, cut: RwCutoff, detail: RwDetail | null): unknown {
  if (mode === "pv30ft") {
    const sc = detail ? rwPvScale(detail, cut) : null;
    const ramp = sc
      ? ["interpolate", ["linear"], ["to-number", ["get", "pv30_ft"]], sc.lo, HG_LOW, sc.mid, HG_MID, sc.hi, HG_HIGH]
      : HG_MID;
    return ["case", ["all", ["has", "pv30_ft"], ["in", ["get", `cls_${cut}`], ["literal", ["pos", "neg"]]]], ramp, RW_OFF_RAMP];
  }
  if (mode === "year") {
    if (!detail) return RW_OFF_RAMP;
    const yr = rwYearRange(detail, cut);
    return ["case", ["has", `yr_${cut}`],
      ["interpolate", ["linear"], ["to-number", ["get", `yr_${cut}`]],
        yr.first, RW_YEAR_STOPS[0], yr.mid, RW_YEAR_STOPS[1], yr.last, RW_YEAR_STOPS[2]],
      RW_OFF_RAMP];
  }
  return rwClassColor(cut);
}
// View filter of the stick layers: hidden classes and the bench pick. `dashed` = the no-forecast layer.
function rwStickFilter(cut: string, hidden: string[], benches: string[], dashed: boolean | null): unknown {
  const f: unknown[] = ["all"];
  if (dashed != null) f.push([dashed ? "==" : "!=", ["get", `cls_${cut}`], "no_forecast"]);
  if (hidden.length) f.push(["!", ["in", ["get", `cls_${cut}`], ["literal", hidden]]]);
  if (benches.length) f.push(["in", ["get", "bench"], ["literal", benches]]);
  return f;
}
const EMPTY_FC: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

let pmtilesRegistered = false;
function registerPmtilesProtocol() {
  if (pmtilesRegistered) return;
  maplibregl.addProtocol("pmtiles", new Protocol().tile);
  pmtilesRegistered = true;
}

function buildStyle(): StyleSpecification {
  return {
    version: 8,
    glyphs: "https://protomaps.github.io/basemaps-assets/fonts/{fontstack}/{range}.pbf",
    sources: {
      protomaps: {
        type: "vector",
        url: "pmtiles:///api/basemap/permian.pmtiles",
        attribution:
          '<a href="https://protomaps.com">Protomaps</a> © <a href="https://openstreetmap.org">OpenStreetMap</a>',
      },
    },
    layers: layers("protomaps", "light", "en"),
  };
}

// Block / section number label expressions (reused from permian_type_curve —
// tuned for the TX GLO + NM survey GeoJSON; section number is LEVEL3_SUR).
const BLOCK_LABEL = ["coalesce", ["get", "BLOCK_NO"], ["get", "BLOCK"], ["get", "BlockNo"], ["get", "Block"], ["get", "block"], ["get", "BLOCKID"], ""];
const SECTION_LABEL = ["coalesce", ["get", "LEVEL3_SUR"], ["get", "SECTION_NO"], ["get", "SECTION"], ["get", "SEC"], ["get", "SectionNo"], ["get", "Section"], ["get", "section"], ["get", "SECTIONID"], ""];

// Per-basin Novi overlays (refetched + refit on basin change).
const NOVI_KEYS: OverlayKey[] = ["pads", "grid", "outline"];

// GeoJSON overlay definitions (source + layer specs). Source id is `ov-<key>`.
// pads/grid/outline are per-basin Novi layers; blocks/sections are a static
// TX+NM survey grid (basin param ignored) reused from permian_type_curve.
const OVERLAYS: Record<
  OverlayKey,
  { url: (b: string) => string; layers: any[] }
> = {
  pads: {
    url: (b) => `/api/layers/pads.geojson?basin=${b}`,
    layers: [
      { id: "ov-pads-fill", type: "fill", paint: { "fill-color": "#64748b", "fill-opacity": 0.07 } },
      { id: "ov-pads-line", type: "line", paint: { "line-color": "#334155", "line-width": 0.8, "line-opacity": 0.6 } },
    ],
  },
  grid: {
    url: (b) => `/api/layers/land_grid.geojson?basin=${b}`,
    layers: [
      { id: "ov-grid-line", type: "line", minzoom: 8, paint: { "line-color": "#475569", "line-width": 0.5, "line-opacity": 0.45 } },
    ],
  },
  outline: {
    url: (b) => `/api/layers/outline.geojson?basin=${b}`,
    layers: [
      { id: "ov-outline-line", type: "line", paint: { "line-color": "#1f2937", "line-width": 1.5, "line-opacity": 0.7 } },
    ],
  },
  blocks: {
    url: () => `/api/basemap/blocks.geojson`,
    layers: [
      { id: "ov-blocks-line", type: "line", minzoom: 8, paint: { "line-color": "#1e293b", "line-width": 0.9, "line-opacity": 0.55 } },
      {
        id: "ov-blocks-label", type: "symbol", minzoom: 8,
        layout: { "text-field": BLOCK_LABEL, "text-size": 12, "text-font": ["Noto Sans Regular"], "text-allow-overlap": false },
        paint: { "text-color": "#0f172a", "text-halo-color": "rgba(255,255,255,0.9)", "text-halo-width": 1.5 },
      },
    ],
  },
  sections: {
    url: () => `/api/basemap/sections.geojson`,
    layers: [
      { id: "ov-sections-line", type: "line", minzoom: 11, paint: { "line-color": "#475569", "line-width": 0.6, "line-opacity": 0.5 } },
      {
        id: "ov-sections-label", type: "symbol", minzoom: 11,
        layout: { "text-field": SECTION_LABEL, "text-size": 10, "text-font": ["Noto Sans Regular"], "text-allow-overlap": false },
        paint: { "text-color": "#334155", "text-halo-color": "rgba(255,255,255,0.9)", "text-halo-width": 1.25 },
      },
    ],
  },
};

// Remove only the per-basin Novi overlays (called on basin switch). The static
// blocks/sections grid covers both basins, so it's left in place.
function removeNoviOverlays(map: MlMap) {
  for (const key of NOVI_KEYS) {
    for (const l of OVERLAYS[key].layers) {
      if (map.getLayer(l.id)) map.removeLayer(l.id);
    }
    const srcId = `ov-${key}`;
    if (map.getSource(srcId)) map.removeSource(srcId);
  }
}

async function reconcileOverlay(map: MlMap, key: OverlayKey, visible: boolean, basin: string) {
  const def = OVERLAYS[key];
  const srcId = `ov-${key}`;
  if (visible) {
    if (!map.getSource(srcId)) {
      const r = await fetch(def.url(basin));
      if (!r.ok) return;
      map.addSource(srcId, { type: "geojson", data: await r.json() });
      for (const l of def.layers) {
        if (!map.getLayer(l.id)) map.addLayer({ ...l, source: srcId } as any);
      }
    } else {
      for (const l of def.layers) {
        if (map.getLayer(l.id)) map.setLayoutProperty(l.id, "visibility", "visible");
      }
    }
  } else {
    for (const l of def.layers) {
      if (map.getLayer(l.id)) map.setLayoutProperty(l.id, "visibility", "none");
    }
  }
}

export function MapView() {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MlMap | null>(null);
  const popupRef = useRef<maplibregl.Popup | null>(null);
  const drawerRef = useRef<DrawingController | null>(null);
  const [styleLoaded, setStyleLoaded] = useState(false);

  const basin = useMapStore((s) => s.basin);
  const overlays = useMapStore((s) => s.overlays);
  const basinsMeta = useMapStore((s) => s.basinsMeta);
  const loadBasins = useMapStore((s) => s.loadBasins);
  const drawMode = useMapStore((s) => s.drawMode);
  const selection = useMapStore((s) => s.selection);
  const aoi = useMapStore((s) => s.aoi);
  const deals = useMapStore((s) => s.deals);
  const dealZoom = useMapStore((s) => s.dealZoom);
  const lastFitDealsRef = useRef<DealFeature[] | null>(null);
  const excludedFormations = useMapStore((s) => s.excludedFormations);
  const formationFilter = useMapStore((s) => s.formationFilter);
  const unitFilter = useMapStore((s) => s.unitFilter);
  const excludedSticks = useMapStore((s) => s.excludedSticks);
  const colorMode = useMapStore((s) => s.colorMode);
  const eurStream = useMapStore((s) => s.eurStream);
  const econMetric = useMapStore((s) => s.econMetric);
  const mapDeck = useMapStore((s) => s.mapDeck);
  const mapLegend = useMapStore((s) => s.mapLegend);
  const showPdp = useMapStore((s) => s.showPdp);
  const notCoveredShown = useMapStore((s) => s.notCoveredShown);
  const tierFilter = useMapStore((s) => s.tierFilter);
  const proxFilter = useMapStore((s) => s.proxFilter);
  const flowFilter = useMapStore((s) => s.flowFilter);
  const mapRanges = useMapStore((s) => s.mapRanges);
  const appMode = useMapStore((s) => s.appMode);
  const highgrade = useMapStore((s) => s.highgrade);
  const accWells = useMapStore((s) => s.accWells);
  const accTier = useMapStore((s) => s.accTier);
  const accStream = useMapStore((s) => s.accStream);
  const accNorm = useMapStore((s) => s.accNorm);
  const accHorizon = useMapStore((s) => s.accHorizon);
  const accBench = useMapStore((s) => s.accBench);
  const accOperator = useMapStore((s) => s.accOperator);
  const accMapView = useMapStore((s) => s.accMapView);
  const accGrid = useMapStore((s) => s.accGrid);
  const workup = useMapStore((s) => s.workup);
  const workupOnMap = useMapStore((s) => s.workupOnMap);
  const workupWaterOnMap = useMapStore((s) => s.workupWaterOnMap);
  const workupZoom = useMapStore((s) => s.workupZoom);
  const runwayDetail = useMapStore((s) => s.runwayDetail);
  const runwayCutoff = useMapStore((s) => s.runwayCutoff);
  const runwayDsus = useMapStore((s) => s.runwayDsus);
  const runwayColor = useMapStore((s) => s.runwayColor);
  const runwayHidden = useMapStore((s) => s.runwayHidden);
  const runwayBenches = useMapStore((s) => s.runwayBenches);
  const lastFitRunwayRef = useRef<unknown>(null);

  // -------- init map (once) --------
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    registerPmtilesProtocol();
    loadBasins();

    const runSelect = async (poly: GeoJsonPolygon) => {
      const st = useMapStore.getState();
      // The draw tools are mode-aware: on the Accuracy tab a lasso/box selects
      // blind wells for the aggregate forecast-vs-actual modal instead of
      // running the Map tab's stick valuation.
      if (st.appMode === "accuracy") {
        st.setAccSelectionLoading(true);
        try {
          const res = await fetchAccSelection({
            basin: st.basin, aoi: poly, rule: st.selectionRule,
            vintage: st.accVintage,
          });
          useMapStore.getState().setAccSelection(res, poly);
        } catch (e) {
          console.error("accuracy selection failed", e);
          useMapStore.getState().setAccSelection(null, poly);
        }
        return;
      }
      try {
        const result = await selectByPolygon(poly, st.basin, st.selectionRule, st.mapDeck);
        useMapStore.getState().setSelection(result, poly);
      } catch (e) {
        console.error("selection failed", e);
      }
    };

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: buildStyle(),
      center: [-103.2, 31.9],
      zoom: 7,
      minZoom: 3,
      maxZoom: 15,
      hash: true,
    });
    map.addControl(new maplibregl.NavigationControl({ visualizePitch: false }), "bottom-right");
    map.addControl(new maplibregl.ScaleControl({ unit: "imperial" }), "bottom-right");

    const setup = () => {
      if (map.getSource(INTEL_SOURCE)) return;
      map.addSource(INTEL_SOURCE, {
        type: "vector",
        tiles: [tileUrl(useMapStore.getState().basin)],
        minzoom: 3,
        maxzoom: 14,
        promoteId: { intel_points: "stick_id", intel_lines: "stick_id" },
      });
      map.addLayer(linesLayer);
      map.addLayer(linesNoBoxLayer);
      map.addLayer(pointsLayer);

      // Committed AOI (drawn) outline.
      map.addSource(AOI_SOURCE, { type: "geojson", data: EMPTY_FC });
      map.addLayer({
        id: "aoi-fill", type: "fill", source: AOI_SOURCE,
        paint: { "fill-color": "#2563eb", "fill-opacity": 0.06 },
      });
      map.addLayer({
        id: "aoi-line", type: "line", source: AOI_SOURCE,
        paint: { "line-color": "#2563eb", "line-width": 2, "line-dasharray": [2, 1] },
      });

      // Uploaded deals shapefile — display-only reference polygons (orange, so
      // they read apart from the blue drawn AOI). Fill/line sit UNDER the stick
      // layers to keep laterals crisp; labels go on top.
      map.addSource(DEALS_SOURCE, { type: "geojson", data: EMPTY_FC });
      map.addLayer({
        id: "deals-fill", type: "fill", source: DEALS_SOURCE,
        paint: { "fill-color": "#ea580c", "fill-opacity": 0.05 },
      }, LINES_LAYER);
      map.addLayer({
        id: "deals-line", type: "line", source: DEALS_SOURCE,
        paint: { "line-color": "#ea580c", "line-width": 2 },
      }, LINES_LAYER);
      map.addLayer({
        id: "deals-label", type: "symbol", source: DEALS_SOURCE,
        layout: { "text-field": ["get", "label"], "text-size": 12, "text-font": ["Noto Sans Regular"] },
        paint: { "text-color": "#9a3412", "text-halo-color": "rgba(255,255,255,0.9)", "text-halo-width": 1.5 },
      });

      // Highgrade pad choropleth (hidden until the Highgrade tab is active).
      map.addSource(HG_SOURCE, { type: "geojson", data: EMPTY_FC });
      map.addLayer({
        id: HG_FILL, type: "fill", source: HG_SOURCE,
        layout: { visibility: "none" },
        paint: { "fill-color": "#94a3b8", "fill-opacity": 0.72 },
      });
      map.addLayer({
        id: HG_LINE, type: "line", source: HG_SOURCE,
        layout: { visibility: "none" },
        paint: { "line-color": "#1f2937", "line-width": 0.4, "line-opacity": 0.5 },
      });
      const onPadMove = (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        const f = e.features?.[0];
        if (!f) return;
        map.getCanvas().style.cursor = "pointer";
        const hg = useMapStore.getState().highgrade;
        popupRef.current!.setLngLat(e.lngLat).setHTML(padPopupHtml(f.properties, hg?.metric ?? "", hg?.agg ?? "", hg?.econ != null)).addTo(map);
      };
      map.on("mousemove", HG_FILL, onPadMove);
      map.on("mouseleave", HG_FILL, () => { map.getCanvas().style.cursor = ""; popupRef.current?.remove(); });
      // Click a DSU -> open its per-unit gunbarrel (PUD + PDP, offset vs TVD).
      map.on("click", HG_FILL, (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        const pad = e.features?.[0]?.properties?.pad_key as string | undefined;
        if (pad) { popupRef.current?.remove(); useMapStore.getState().openHgGunbarrel(pad); }
      });

      // Accuracy tab: drilled laterals of Novi-blind producers, colored by
      // forecast-vs-actual error (hidden until the Accuracy tab is active).
      // A fat transparent hit layer makes the thin laterals easy to click.
      map.addSource(ACC_SOURCE, { type: "geojson", data: EMPTY_FC });
      map.addLayer({
        id: ACC_LINE, type: "line", source: ACC_SOURCE,
        layout: { visibility: "none" },
        paint: {
          "line-color": "#9ca3af",
          "line-width": ["interpolate", ["linear"], ["zoom"], 6, 1.2, 10, 2.4, 13, 4],
        },
      });
      map.addLayer({
        id: ACC_HIT, type: "line", source: ACC_SOURCE,
        layout: { visibility: "none" },
        paint: { "line-color": "#000000", "line-opacity": 0, "line-width": 10 },
      });
      const onAccMove = (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        const f = e.features?.[0];
        if (!f) return;
        map.getCanvas().style.cursor = "pointer";
        const { accStream: st, accNorm: nm, accHorizon: hz } = useMapStore.getState();
        popupRef.current!.setLngLat(e.lngLat).setHTML(accPopupHtml(f.properties, hz, st, nm)).addTo(map);
      };
      map.on("mousemove", ACC_HIT, onAccMove);
      map.on("mouseleave", ACC_HIT, () => { map.getCanvas().style.cursor = ""; popupRef.current?.remove(); });
      // Click a well -> open its forecast-vs-actual modal (not while drawing).
      map.on("click", ACC_HIT, (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        if (useMapStore.getState().drawMode !== "off") return;
        const api10 = e.features?.[0]?.properties?.api10 as string | undefined;
        if (api10) { popupRef.current?.remove(); useMapStore.getState().openAccWell(api10); }
      });

      // Regional bias grid (Accuracy tab, "Regional grid" view): mean error
      // per map cell. Click a cell -> the aggregate selection modal for its
      // wells (the cell polygon becomes the AOI).
      map.addSource(ACC_GRID_SOURCE, { type: "geojson", data: EMPTY_FC });
      map.addLayer({
        id: ACC_GRID_FILL, type: "fill", source: ACC_GRID_SOURCE,
        layout: { visibility: "none" },
        paint: { "fill-color": "#9ca3af", "fill-opacity": 0.72 },
      });
      map.addLayer({
        id: ACC_GRID_LINE, type: "line", source: ACC_GRID_SOURCE,
        layout: { visibility: "none" },
        paint: { "line-color": "#1f2937", "line-width": 0.4, "line-opacity": 0.45 },
      });
      const onGridMove = (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        const f = e.features?.[0];
        if (!f) return;
        map.getCanvas().style.cursor = "pointer";
        popupRef.current!.setLngLat(e.lngLat).setHTML(gridPopupHtml(f.properties)).addTo(map);
      };
      map.on("mousemove", ACC_GRID_FILL, onGridMove);
      map.on("mouseleave", ACC_GRID_FILL, () => { map.getCanvas().style.cursor = ""; popupRef.current?.remove(); });
      map.on("click", ACC_GRID_FILL, (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        if (useMapStore.getState().drawMode !== "off") return;
        const f = e.features?.[0];
        if (!f || f.geometry.type !== "Polygon") return;
        popupRef.current?.remove();
        const poly = f.geometry as GeoJsonPolygon;
        const st = useMapStore.getState();
        st.setAccSelectionLoading(true);
        fetchAccSelection({
          basin: st.basin, aoi: poly, rule: st.selectionRule,
          vintage: st.accVintage,
        })
          .then((res) => useMapStore.getState().setAccSelection(res, poly))
          .catch((err) => {
            console.error("grid cell selection failed", err);
            useMapStore.getState().setAccSelection(null, poly);
          });
      });

      // Runway tab: DSU polygons under the operator's producers and BOX sticks. A picked DSU
      // (feature-state `picked`, set from the store) is filled and outlined harder.
      map.addSource(RW_DSU_SOURCE, { type: "geojson", data: EMPTY_FC });
      map.addSource(RW_PROD_SOURCE, { type: "geojson", data: EMPTY_FC });
      map.addSource(RW_STICK_SOURCE, { type: "geojson", data: EMPTY_FC });
      const picked = ["boolean", ["feature-state", "picked"], false];
      map.addLayer({
        id: RW_DSU_FILL, type: "fill", source: RW_DSU_SOURCE, layout: { visibility: "none" },
        paint: { "fill-color": "#0ea5e9", "fill-opacity": ["case", picked, 0.3, 0.07] },
      } as never);
      map.addLayer({
        id: RW_DSU_LINE, type: "line", source: RW_DSU_SOURCE, layout: { visibility: "none" },
        paint: { "line-color": "#0369a1", "line-width": 0.7, "line-opacity": 0.8 },
      });
      map.addLayer({
        id: RW_DSU_WEAK, type: "line", source: RW_DSU_SOURCE, layout: { visibility: "none" },
        filter: ["!=", ["get", "source"], "wells"],
        paint: { "line-color": RW_WEAK_DSU, "line-width": 1.6, "line-dasharray": [3, 2] },
      });
      map.addLayer({
        id: RW_PROD_LINE, type: "line", source: RW_PROD_SOURCE, layout: { visibility: "none" },
        paint: { "line-color": RW_PRODUCER, "line-opacity": 0.55, "line-width": ["interpolate", ["linear"], ["zoom"], 6, 0.4, 10, 0.9, 13, 1.8] },
      });
      const rwWidth = ["interpolate", ["linear"], ["zoom"], 6, 0.8, 10, 1.6, 13, 3.2];
      map.addLayer({
        id: RW_STICK_LINE, type: "line", source: RW_STICK_SOURCE, layout: { visibility: "none" },
        filter: ["!=", ["get", "cls_pv10"], "no_forecast"],
        paint: { "line-color": rwClassColor("pv10"), "line-width": rwWidth },
      } as never);
      map.addLayer({
        id: RW_STICK_DASHED, type: "line", source: RW_STICK_SOURCE, layout: { visibility: "none" },
        filter: ["==", ["get", "cls_pv10"], "no_forecast"],
        paint: { "line-color": rwClassColor("pv10"), "line-width": rwWidth, "line-dasharray": [2, 1.5] },
      } as never);
      map.addLayer({
        id: RW_STICK_HIT, type: "line", source: RW_STICK_SOURCE, layout: { visibility: "none" },
        paint: { "line-color": "#000000", "line-opacity": 0, "line-width": 9 },
      });
      map.addLayer({
        id: RW_DSU_PICKED, type: "line", source: RW_DSU_SOURCE, layout: { visibility: "none" },
        paint: { "line-color": "#111827", "line-width": 3, "line-opacity": ["case", picked, 1, 0] },
      } as never);
      // An uploaded deal sits UNDER the Map tab's sticks; the runway layers above would bury it,
      // so this tab draws the outline again on top, and the labels move above everything.
      map.addLayer({
        id: RW_DEAL_LINE, type: "line", source: DEALS_SOURCE, layout: { visibility: "none" },
        paint: { "line-color": "#ea580c", "line-width": 2.5 },
      });
      map.moveLayer("deals-label");
      // Hover: the stick under the cursor, else the DSU. Click a DSU to pick / unpick it.
      map.on("mousemove", RW_DSU_FILL, (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        const f = e.features?.[0];
        if (!f) return;
        map.getCanvas().style.cursor = "pointer";
        const cut = useMapStore.getState().runwayCutoff;
        const stick = map.queryRenderedFeatures(e.point, { layers: [RW_STICK_HIT] })[0];
        popupRef.current!.setLngLat(e.lngLat)
          .setHTML(stick ? rwStickPopupHtml(stick.properties, cut) : rwDsuPopupHtml(f.properties, cut)).addTo(map);
      });
      map.on("mouseleave", RW_DSU_FILL, () => { map.getCanvas().style.cursor = ""; popupRef.current?.remove(); });
      map.on("click", RW_DSU_FILL, (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        // the record DSU polygons do not overlap, so the cursor is over one DSU: pick / unpick it
        const pad = e.features?.[0]?.properties?.pad_key as string | undefined;
        if (pad) useMapStore.getState().toggleRunwayDsu(pad);
      });

      // BOX workup cohort (on top of the sticks): analogs orange, nearby non-analogs violet
      // dashed, the location itself cyan; analog ranks labelled along their laterals.
      map.addSource(WK_SOURCE, { type: "geojson", data: EMPTY_FC });
      // a white casing so the cohort reads apart from ramp-colored sticks underneath
      map.addLayer({
        id: "wk-casing", type: "line", source: WK_SOURCE, filter: ["!=", ["get", "role"], "water_analog"],
        paint: { "line-color": "#ffffff", "line-width": ["case", ["==", ["get", "role"], "location"], 10, 8], "line-opacity": 0.95 },
      });
      // the water cohort: a wide teal line UNDER the oil / gas analogs, so a well in both
      // cohorts reads as orange with a teal edge. Hidden until its toggle is on.
      map.addLayer({
        id: "wk-water-casing", type: "line", source: WK_SOURCE, filter: ["==", ["get", "role"], "water_analog"],
        layout: { visibility: "none", "line-cap": "round" },
        paint: { "line-color": "#ffffff", "line-width": 12, "line-opacity": 0.95 },
      });
      map.addLayer({
        id: "wk-water", type: "line", source: WK_SOURCE, filter: ["==", ["get", "role"], "water_analog"],
        layout: { visibility: "none", "line-cap": "round" },
        paint: { "line-color": WK_WATER_COLOR, "line-width": 8, "line-opacity": 0.9 },
      });
      map.addLayer({
        id: "wk-nearby", type: "line", source: WK_SOURCE, filter: ["==", ["get", "role"], "nearby"],
        paint: { "line-color": "#7c3aed", "line-width": 3, "line-dasharray": [2, 1.5], "line-opacity": 0.9 },
      });
      map.addLayer({
        id: "wk-analog", type: "line", source: WK_SOURCE, filter: ["==", ["get", "role"], "analog"],
        paint: { "line-color": "#ea580c", "line-width": 4, "line-opacity": 0.95 },
      });
      map.addLayer({
        id: "wk-location", type: "line", source: WK_SOURCE, filter: ["==", ["get", "role"], "location"],
        paint: { "line-color": "#06b6d4", "line-width": 6, "line-opacity": 0.9 },
      });
      map.addLayer({
        id: "wk-label", type: "symbol", source: WK_SOURCE, filter: ["==", ["get", "role"], "analog"],
        layout: {
          "symbol-placement": "line-center", "text-field": ["concat", "#", ["to-string", ["get", "rank"]]],
          "text-size": 12, "text-font": ["Noto Sans Regular"], "text-allow-overlap": true,
        },
        paint: { "text-color": "#7c2d12", "text-halo-color": "rgba(255,255,255,0.95)", "text-halo-width": 1.5 },
      });

      // Draw controller: lasso / box -> run selection.
      const drawer = new DrawingController(map, {
        onPolygon: (poly) => void runSelect(poly),
        onBbox: (bbox) => void runSelect(bboxToPolygon(bbox)),
      });
      drawer.install();
      drawerRef.current = drawer;

      popupRef.current = new maplibregl.Popup({
        closeButton: false,
        closeOnClick: false,
        offset: 8,
      });
      const onMove = (e: MapMouseEvent & { features?: MapGeoJSONFeature[] }) => {
        const f = e.features?.[0];
        if (!f) return;
        map.getCanvas().style.cursor = "pointer";
        popupRef.current!.setLngLat(e.lngLat).setHTML(popupHtml(f.properties, useMapStore.getState())).addTo(map);
      };
      const onLeave = () => {
        map.getCanvas().style.cursor = "";
        popupRef.current?.remove();
      };
      for (const id of STICK_LAYERS) {
        map.on("mousemove", id, onMove);
        map.on("mouseleave", id, onLeave);
      }
      // Click a stick (when not drawing) -> overlay its production profile.
      // Query a ±6px box so thin laterals / tiny points are easy to hit.
      const onMapClick = async (e: MapMouseEvent) => {
        if (useMapStore.getState().drawMode !== "off") return;
        const { x, y } = e.point;
        const feats = map.queryRenderedFeatures(
          [[x - 6, y - 6], [x + 6, y + 6]],
          { layers: STICK_LAYERS },
        );
        const name = feats[0]?.properties?.unique_id as string | undefined;
        if (!name) return;
        // A BOX stick location (stick_id > 0) opens its BOX workup; PDP (-(api10)) has none.
        const sid = Number(feats[0]?.properties?.stick_id);
        useMapStore.getState().openWorkup(sid > 0 ? sid : null);
        try {
          const w = await fetchWellProduction(name, useMapStore.getState().basin);
          useMapStore.getState().setWellOverlay(w);
        } catch (err) {
          console.error("well production failed", err);
        }
      };
      map.on("click", onMapClick);
      setStyleLoaded(true);
    };
    map.on("load", setup);
    map.on("styledata", setup);

    mapRef.current = map;
    return () => {
      drawerRef.current?.uninstall();
      drawerRef.current = null;
      map.remove();
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // -------- draw mode --------
  useEffect(() => {
    drawerRef.current?.setMode(drawMode);
  }, [drawMode]);

  // -------- selection -> feature-state highlight --------
  // Highlight only sticks actually in the rollup: not formation-excluded and not culled.
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    for (const sl of [POINTS_SRC_LAYER, LINES_SRC_LAYER]) {
      map.removeFeatureState({ source: INTEL_SOURCE, sourceLayer: sl });
    }
    if (selection) {
      const exForm = new Set(excludedFormations);
      const exStick = new Set(excludedSticks);
      for (const s of selection.sticks) {
        if (exForm.has(s.formation_blueox ?? "(unmapped)") || exStick.has(s.stick_id)) continue;
        for (const sl of [POINTS_SRC_LAYER, LINES_SRC_LAYER]) {
          map.setFeatureState({ source: INTEL_SOURCE, sourceLayer: sl, id: s.stick_id }, { selected: true });
        }
      }
    }
  }, [selection, excludedFormations, excludedSticks, styleLoaded]);

  // -------- committed AOI outline --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const src = map.getSource(AOI_SOURCE) as maplibregl.GeoJSONSource | undefined;
    if (!src) return;
    src.setData(
      aoi
        ? ({ type: "Feature", properties: {}, geometry: aoi } as GeoJSON.Feature)
        : EMPTY_FC,
    );
  }, [aoi, styleLoaded]);

  // -------- uploaded deals shapefile: display + fit once per upload --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const src = map.getSource(DEALS_SOURCE) as maplibregl.GeoJSONSource | undefined;
    if (!src) return;
    src.setData(
      deals
        ? {
            type: "FeatureCollection",
            features: deals.map((d) => ({
              type: "Feature",
              properties: { label: d.label },
              geometry: d.geometry,
            })),
          }
        : EMPTY_FC,
    );
    // Fit to the whole shapefile only when a NEW upload lands (not on style
    // reloads) so later panning/zooming isn't yanked back.
    if (deals && deals.length && lastFitDealsRef.current !== deals) {
      const bb = geomsBbox(deals.map((d) => d.geometry));
      if (bb) map.fitBounds(bb, { padding: 60, duration: 600, maxZoom: 13 });
    }
    lastFitDealsRef.current = deals;
  }, [deals, styleLoaded]);

  // -------- zoom-to-deal (dropdown in Controls) --------
  useEffect(() => {
    if (!styleLoaded || !dealZoom) return;
    const map = mapRef.current;
    if (!map) return;
    const bb = geomsBbox([dealZoom.geometry]);
    if (bb) map.fitBounds(bb, { padding: 60, duration: 600, maxZoom: 13 });
  }, [dealZoom, styleLoaded]);

  // -------- basin change: swap tiles + refit + reset overlays --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    removeNoviOverlays(map);
    const bbox = basinBbox(basinsMeta, basin);
    if (bbox) {
      map.fitBounds([[bbox[0], bbox[1]], [bbox[2], bbox[3]]], { padding: 40, duration: 600 });
    }
    // Re-add whichever per-basin Novi overlays are currently on, for the new
    // basin. Static blocks/sections are untouched (they cover both basins).
    for (const key of NOVI_KEYS) {
      if (overlays[key]) void reconcileOverlay(map, key, true, basin);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [basin, styleLoaded, basinsMeta]);

  // -------- tiles: basin, plus the econ metrics in use (color + ranges) for ONE deck --------
  // With no econ in use every mode shares the plain URL, so switching EUR / coverage / bench
  // reuses tiles. Keyed on the metric SET, so typing a range bound never refetches.
  const econKey = tileEconMetrics(colorMode === "econ" ? econMetric : null, mapRanges).join(",");
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const src = map.getSource(INTEL_SOURCE) as maplibregl.VectorTileSource | undefined;
    const econ = econKey ? (econKey.split(",") as EconMetric[]) : [];
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (src as any)?.setTiles?.([tileUrl(basin, econ, econ.length ? mapDeck : null)]);
  }, [basin, econKey, mapDeck, styleLoaded]);

  // -------- BOX visibility filters on both layers --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const filt = stickFilter({
      showPdp, notCovered: notCoveredShown, tiers: tierFilter, prox: proxFilter, ranges: mapRanges, flow: flowFilter,
      excludedFormations, units: unitFilter, formationFilter,
    });
    const { solid, dashed } = splitLineFilters(filt);
    if (map.getLayer(POINTS_LAYER)) map.setFilter(POINTS_LAYER, filt);
    if (map.getLayer(LINES_LAYER)) map.setFilter(LINES_LAYER, solid);
    if (map.getLayer(LINES_NOBOX_LAYER)) map.setFilter(LINES_NOBOX_LAYER, dashed);
  }, [showPdp, notCoveredShown, tierFilter, proxFilter, flowFilter, mapRanges,
      excludedFormations, formationFilter, unitFilter, styleLoaded]);

  // -------- color mode: BOX EUR/ft, econ, coverage, or Blue Ox bench --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const expr = colorExpr(colorMode, { stream: eurStream, econ: econMetric, legend: mapLegend });
    if (map.getLayer(POINTS_LAYER)) {
      map.setPaintProperty(POINTS_LAYER, "circle-color", expr);
      map.setPaintProperty(POINTS_LAYER, "circle-stroke-color", pointStrokeExpr(expr));
    }
    for (const id of [LINES_LAYER, LINES_NOBOX_LAYER]) {
      if (map.getLayer(id)) map.setPaintProperty(id, "line-color", expr);
    }
  }, [colorMode, eurStream, econMetric, mapLegend, styleLoaded]);

  // -------- overlay toggles --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    for (const key of Object.keys(overlays) as OverlayKey[]) {
      void reconcileOverlay(map, key, overlays[key], basin);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [overlays, styleLoaded]);

  // -------- app mode: one layer set per tab (sticks / hg pads / accuracy) ----
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const show = (ids: string[], on: boolean) => {
      for (const id of ids) {
        if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
      }
    };
    show(STICK_LAYERS, appMode === "map");
    show([HG_FILL, HG_LINE], appMode === "highgrade");
    show(RW_LAYERS, appMode === "runway");
    show([ACC_LINE, ACC_HIT], appMode === "accuracy" && accMapView === "wells");
    show([ACC_GRID_FILL, ACC_GRID_LINE], appMode === "accuracy" && accMapView === "grid");
  }, [appMode, accMapView, styleLoaded]);

  // -------- highgrade result -> choropleth data + color scale --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const src = map.getSource(HG_SOURCE) as maplibregl.GeoJSONSource | undefined;
    if (!src) return;
    if (highgrade) {
      // Keep every pad: one with no BOX-forecast (econ: priced) location is drawn grey, never
      // omitted or zeroed. Stacked-bench pads overlap: draw grey pads first so a valued pad is
      // never hidden under a grey one.
      const features = [...(highgrade.pads.features ?? [])];
      features.sort((a, b) => Number((a.properties?.n_valued ?? 0) > 0) - Number((b.properties?.n_valued ?? 0) > 0));
      src.setData({ type: "FeatureCollection", features });
      map.setPaintProperty(HG_FILL, "fill-color", choroplethFillColor(
        padScale(highgrade), true, hgMetricInfo(highgrade.metric)?.lowIsBetter ?? false));
    } else {
      src.setData(EMPTY_FC);
    }
  }, [highgrade, styleLoaded]);

  // -------- runway: the chosen operator's layers; fit the map to a newly loaded operator --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const put = (id: string, fc: GeoJSON.FeatureCollection | undefined) =>
      (map.getSource(id) as maplibregl.GeoJSONSource | undefined)?.setData(fc ?? EMPTY_FC);
    put(RW_DSU_SOURCE, runwayDetail?.dsus);
    put(RW_PROD_SOURCE, runwayDetail?.producers);
    put(RW_STICK_SOURCE, runwayDetail?.sticks);
    if (runwayDetail && lastFitRunwayRef.current !== runwayDetail) {
      const bb = geomsBbox(runwayDetail.dsus.features.map((f) => f.geometry));
      // clear the operator list and the legend (left) and the summary (right)
      if (bb) map.fitBounds(bb, { padding: { left: 700, right: 420, top: 70, bottom: 40 }, duration: 600, maxZoom: 12 });
    }
    lastFitRunwayRef.current = runwayDetail;
  }, [runwayDetail, styleLoaded]);

  // -------- runway: stick color follows the cutoff; picked DSUs -> feature-state --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const color = rwStickColor(runwayColor, runwayCutoff, runwayDetail) as never;
    for (const id of [RW_STICK_LINE, RW_STICK_DASHED]) {
      if (map.getLayer(id)) map.setPaintProperty(id, "line-color", color);
    }
    // the class and bench picks: a view filter on the three stick layers, nothing else
    const filt = (dashed: boolean | null) => rwStickFilter(runwayCutoff, runwayHidden, runwayBenches, dashed) as never;
    if (map.getLayer(RW_STICK_LINE)) map.setFilter(RW_STICK_LINE, filt(false));
    if (map.getLayer(RW_STICK_DASHED)) map.setFilter(RW_STICK_DASHED, filt(true));
    if (map.getLayer(RW_STICK_HIT)) map.setFilter(RW_STICK_HIT, filt(null));
  }, [runwayCutoff, runwayColor, runwayHidden, runwayBenches, runwayDetail, styleLoaded]);
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map || !map.getSource(RW_DSU_SOURCE)) return;
    try {
      map.removeFeatureState({ source: RW_DSU_SOURCE });
      for (const k of runwayDsus) map.setFeatureState({ source: RW_DSU_SOURCE, id: Number(k) }, { picked: true });
    } catch (e) {
      console.warn("runway DSU highlight skipped", e); // a style still loading (dev hot reload) must not take the map down
    }
  }, [runwayDsus, runwayDetail, styleLoaded]);

  // -------- BOX workup cohort -> layer data (Map tab only, when shown) --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const src = map.getSource(WK_SOURCE) as maplibregl.GeoJSONSource | undefined;
    if (!src) return;
    src.setData(workup?.geo ?? EMPTY_FC);
    const vis = workup && workupOnMap && appMode === "map" ? "visible" : "none";
    for (const id of WK_LAYERS) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", vis);
    const wvis = workup && workupWaterOnMap && appMode === "map" ? "visible" : "none";
    for (const id of WK_WATER_LAYERS) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", wvis);
  }, [workup, workupOnMap, workupWaterOnMap, appMode, styleLoaded]);

  // -------- zoom to the workup cohort (button in the Workup tab) --------
  useEffect(() => {
    if (!styleLoaded || !workupZoom) return;
    const map = mapRef.current;
    const geo = useMapStore.getState().workup?.geo;
    if (!map || !geo) return;
    // the water cohort reaches up to 50 mi: it is in the fit only when its own zoom is asked for
    const water = workupZoom.water;
    const feats = geo.features.filter((f) => {
      const role = f.properties?.role as string | undefined;
      return water ? role === "water_analog" || role === "location" : role !== "water_analog";
    });
    const bb = geomsBbox(feats.map((f) => f.geometry));
    // left padding clears the control panel; the workup window floats and can be dragged
    if (bb) map.fitBounds(bb, { padding: { left: 280, right: 60, top: 80, bottom: 60 }, duration: 600, maxZoom: 13 });
  }, [workupZoom, styleLoaded]);

  // -------- accuracy wells -> layer data --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const src = map.getSource(ACC_SOURCE) as maplibregl.GeoJSONSource | undefined;
    if (!src) return;
    src.setData(accWells ?? EMPTY_FC);
  }, [accWells, styleLoaded]);

  // -------- accuracy regional grid -> cell data + bias paint --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map) return;
    const src = map.getSource(ACC_GRID_SOURCE) as maplibregl.GeoJSONSource | undefined;
    if (!src) return;
    src.setData(accGrid?.cells ?? EMPTY_FC);
    if (map.getLayer(ACC_GRID_FILL)) {
      map.setPaintProperty(ACC_GRID_FILL, "fill-color", accuracyGridFill() as never);
    }
  }, [accGrid, styleLoaded]);

  // -------- accuracy paint (error property) + client-side filters --------
  useEffect(() => {
    if (!styleLoaded) return;
    const map = mapRef.current;
    if (!map || !map.getLayer(ACC_LINE)) return;
    const prop = accErrProp(accHorizon, accStream, accNorm);
    map.setPaintProperty(ACC_LINE, "line-color", accuracyLineColor(prop) as never);
    const clauses: unknown[] = [];
    if (accTier !== "all") clauses.push(["==", ["get", "tier"], accTier]);
    if (accBench.length) clauses.push(["in", ["get", "formation_blueox"], ["literal", accBench]]);
    if (accOperator.length) clauses.push(["in", ["get", "operator"], ["literal", accOperator]]);
    const filt = clauses.length ? (["all", ...clauses] as never) : null;
    for (const id of [ACC_LINE, ACC_HIT]) {
      map.setFilter(id, filt);
    }
  }, [accTier, accStream, accNorm, accHorizon, accBench, accOperator, styleLoaded]);

  return <div ref={containerRef} className="map-root" />;
}

// Combined [SW, NE] bounds of Polygon/MultiPolygon geometries (fitBounds input).
function geomsBbox(geoms: GeoJSON.Geometry[]): [[number, number], [number, number]] | null {
  let minx = Infinity, miny = Infinity, maxx = -Infinity, maxy = -Infinity;
  const walk = (c: unknown): void => {
    if (!Array.isArray(c)) return;
    if (typeof c[0] === "number") {
      const [x, y] = c as [number, number];
      if (x < minx) minx = x;
      if (x > maxx) maxx = x;
      if (y < miny) miny = y;
      if (y > maxy) maxy = y;
      return;
    }
    for (const cc of c) walk(cc);
  };
  for (const g of geoms) {
    if ("coordinates" in g) walk(g.coordinates);
  }
  return Number.isFinite(minx) ? [[minx, miny], [maxx, maxy]] : null;
}

function fmtInt(v: unknown): string {
  if (v == null || !Number.isFinite(Number(v))) return "—";
  return Math.round(Number(v)).toLocaleString();
}
function esc(s: unknown): string {
  if (s == null) return "—";
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] ?? c,
  );
}

function padPopupHtml(p: Record<string, unknown>, metric: string, agg: string, econ: boolean): string {
  const nValued = Number(p.n_valued ?? 0);
  const valStr = nValued === 0 && metric !== "well_count"
    ? (econ ? "no priced location" : "no BOX forecast")
    : fmtHgValue(p.value == null ? null : Number(p.value), metric, agg);
  const metricLabel = metric === "well_count" ? "Locations" : `BOX ${hgMetricLabel(metric)} (${hgAggLabel(agg)})`;
  // why each location in the pad is (not) forecast — one row per non-empty class
  const covRows = MAP_COVERAGE_ORDER
    .filter((k) => Number(p[`nc_${k}`] ?? 0) > 0)
    .map((k) => `<tr><td>${esc(coverageLabel(k, selectBoxCalibrated(useMapStore.getState())))}</td><td>${fmtInt(p[`nc_${k}`])}</td></tr>`)
    .join("");
  // the value's validated / provisional make-up (D105), stated whenever a provisional location is in it
  const nProv = Number(p.nv_provisional ?? 0);
  const tierRow = nValued > 0 && nProv > 0
    ? `<tr><td>valued locations</td><td>${fmtInt(p.nv_validated ?? 0)} validated · ${fmtInt(nProv)} PROVISIONAL</td></tr>`
    : "";
  // the pad's PDP-proximity outcome groups (D113 / D150 words) and the oil factor range of its multi-parent locations
  const npAsIs = Number(p.np_as_is ?? 0), npHc = Number(p.np_haircut ?? 0), npNo = Number(p.np_no_precedent ?? 0);
  const hcRange = npHc > 0 && p.prox_min != null && p.prox_max != null
    ? ` ×${Number(p.prox_min).toFixed(2)}${Number(p.prox_max) !== Number(p.prox_min) ? `–${Number(p.prox_max).toFixed(2)}` : ""}` : "";
  const proxRow = npAsIs + npHc + npNo > 0
    ? `<tr><td>PDP proximity</td><td>${fmtInt(npAsIs)} ≤ 1 parent · ${fmtInt(npHc)} multi-parent${hcRange} · ${fmtInt(npNo)} no precedent</td></tr>`
    : "";
  // flow-unit screen: flagged locations in the DSU and the oil they carry, beside the DSU's forecast oil
  const nFlow = Number(p.n_flow ?? 0);
  const flowRow = nFlow > 0
    ? `<tr><td>Flow-unit screen</td><td>${fmtInt(nFlow)} flagged${p.flow_oil_eur != null && p.pad_oil_eur != null
      ? ` · ${(Number(p.flow_oil_eur) / 1e6).toFixed(2)} of ${(Number(p.pad_oil_eur) / 1e6).toFixed(2)} MMbbl oil` : ""}</td></tr>`
    : "";
  const acresRow = p.acres == null ? "" : `<tr><td>Acres</td><td>${fmtInt(p.acres)}</td></tr>`;
  const nParts = Number(p.n_parts ?? 1);
  const shapeRow = p.geom_source === "stick_hull_330ft"
    ? `<tr><td colspan="2">outline = stick hull + 330 ft${nParts > 1 ? ` (Novi name spans ${nParts} separate groups — split)` : ""}</td></tr>`
    : "";
  return `
    <div>
      <div class="mtt-name">${esc(p.pad_name ?? p.pad_key)}</div>
      <table class="mtt-table">
        <tr><td>${esc(metricLabel)}</td><td>${esc(valStr)}</td></tr>
        ${tierRow}
        <tr><td>Locations</td><td>${fmtInt(p.n_wells)}</td></tr>
        ${acresRow}
        ${shapeRow}
        ${covRows}
        ${proxRow}
        ${flowRow}
      </table>
      <div class="count" style="margin:2px 0 0">click for the BOX workup + gunbarrel</div>
    </div>`;
}

function rwDsuPopupHtml(p: Record<string, unknown>, cut: string): string {
  const cutLabel = RW_CUTOFFS.find((c) => c.value === cut)?.label ?? cut;
  return `
    <div>
      <div class="mtt-name">${esc(p.pad_name ?? p.pad_key)}</div>
      <table class="mtt-table">
        <tr><td>Inventory locations</td><td>${fmtInt(p.locations)}</td></tr>
        <tr><td>Clear ${esc(cutLabel)}</td><td>${fmtInt(p[`pos_${cut}`])}</td></tr>
        <tr><td>Acres</td><td>${fmtInt(p.acres)}</td></tr>
        <tr><td>Operator from</td><td>${esc(p.operator_source)}</td></tr>
      </table>
      <div class="count" style="margin:2px 0 0">click to pick it for a gunbarrel</div>
    </div>`;
}

function rwStickPopupHtml(p: Record<string, unknown>, cut: string): string {
  return `
    <div>
      <div class="mtt-name">BOX stick ${esc(p.stick_id)}</div>
      <table class="mtt-table">
        <tr><td>Bench</td><td>${esc(p.bench)}</td></tr>
        <tr><td>Class</td><td>${esc(RW_CLASS_LABEL[p[`cls_${cut}`] as RwClass] ?? p[`cls_${cut}`])}</td></tr>
        ${p.pv30_ft == null ? "" : `<tr><td>PV30</td><td>${Number(p.pv30_ft) < 0 ? "−" : ""}$${fmtInt(Math.abs(Number(p.pv30_ft)))} / ft (Steven, display only)</td></tr>`}
        ${p[`yr_${cut}`] == null ? "" : `<tr><td>Year drilled</td><td>${esc(p[`yr_${cut}`])} (modelled, best first)</td></tr>`}
        <tr><td>Lateral</td><td>${fmtInt(p.ll_ft)} ft</td></tr>
        <tr><td>Landing TVD</td><td>${fmtInt(p.tvd)} ft</td></tr>
        <tr><td>Nightly status</td><td>${esc(p.status)}</td></tr>
      </table>
    </div>`;
}

function gridPopupHtml(p: Record<string, unknown>): string {
  const bias = typeof p.bias === "number" ? `${p.bias >= 0 ? "+" : ""}${(p.bias * 100).toFixed(0)}%` : "—";
  const mae = typeof p.mae === "number" ? `${(p.mae * 100).toFixed(0)}%` : "—";
  const thin = typeof p.n === "number" && p.n < 3;
  return `
    <div>
      <div class="mtt-name">${fmtInt(p.n)} well${p.n === 1 ? "" : "s"}${thin ? " (thin — grey)" : ""}</div>
      <table class="mtt-table">
        <tr><td>Bias</td><td>${bias}</td></tr>
        <tr><td>MAE</td><td>${mae}</td></tr>
      </table>
      <div style="font-size:10px;color:#71717a">click for well detail</div>
    </div>`;
}

function accPopupHtml(p: Record<string, unknown>, horizon: number, stream: string, norm: string): string {
  const key = `err${horizon}_${stream}${norm === "perft" ? "_perft" : ""}`;
  const err = p[key];
  const errStr =
    typeof err === "number" ? `${err >= 0 ? "+" : ""}${(err * 100).toFixed(0)}%` : "— (insufficient data)";
  return `
    <div>
      <div class="mtt-name">${esc(p.api10)}</div>
      <table class="mtt-table">
        <tr><td>Tier</td><td>${esc(p.tier)}</td></tr>
        <tr><td>Bench</td><td>${esc(p.formation_blueox)}</td></tr>
        <tr><td>Operator</td><td>${esc(p.operator)}</td></tr>
        <tr><td>First prod</td><td>${esc(p.first_prod)}</td></tr>
        <tr><td>Months</td><td>${fmtInt(p.n_months)}</td></tr>
        <tr><td>Err @ ${horizon} mo</td><td>${errStr}</td></tr>
      </table>
    </div>`;
}

// Stick hover: BOX record-run view of one location (app.box_locations tile props).
// Not covered reads "Not covered: <reason>" with no EUR rows — never a zero. Econ rows:
// every one of Steven's metrics the tile carries (the color metric + econ ranges).
function popupHtml(
  p: Record<string, unknown>,
  st: { mapLegend: { case?: { deck_id: string } | null } | null; mapDeck: string | null },
): string {
  const cov = p.coverage as string | undefined;
  const tier = cov ? TIER_OF_COVERAGE[cov] : undefined;
  const perFt = (k: "oil" | "gas" | "water") =>
    p[`${k}_eur_ft`] == null ? "" : `<tr><td>${k[0].toUpperCase() + k.slice(1)} EUR</td><td>${Number(p[`${k}_eur_ft`]).toFixed(1)} ${EUR_UNIT[k]}${
      k === "water" && p.water_tier ? ` (${esc(p.water_tier)})` : ""}</td></tr>`;
  const boxRow = p.category === "PDP"
    ? `<tr><td>BOX</td><td>producing — context only</td></tr>`
    : tier
      ? `<tr><td>BOX</td><td>${selectBoxCalibrated(useMapStore.getState()) ? forecastWord(cov ?? "", true)
          : tier === "validated" ? "forecast — validated" : "forecast — <b>PROVISIONAL</b> tier (D105)"}</td></tr>`
      : `<tr><td>BOX</td><td>Not covered: ${esc(MAP_COVERAGE_LABELS[cov ?? ""] ?? cov)}</td></tr>`;
  const prox = p.prox_outcome
    ? `<tr><td>Proximity</td><td>${esc(String(p.prox_outcome).replaceAll("_", " "))}${p.prox_factor != null ? ` · oil × ${Number(p.prox_factor).toFixed(3)}` : ""}</td></tr>`
    : "";
  const flow = typeof p.flow === "string"
    ? `<tr><td>Flow-unit screen</td><td>${esc(flowText(p.flow, p.flow_over == null ? null : Number(p.flow_over), p.flow_alt == null ? null : String(p.flow_alt)))}</td></tr>`
    : "";
  let econ = "";
  const econShown = ECON_METRICS.filter((m) => `econ_${m.value}` in p);
  if (tier && econShown.length) {
    const deck = st.mapLegend?.case?.deck_id ?? st.mapDeck;
    econ = econShown.map((m) => `<tr><td>${esc(m.label)}</td><td>${Number(p[`econ_${m.value}`]).toFixed(2)} ${esc(m.unit)}</td></tr>`).join("")
      + `<tr><td></td><td style="color:#71717a">Steven${deck ? `, ${esc(deckLabel(deck))}` : ""} · display only</td></tr>`;
  }
  // MVT omits NULL properties: a BOX stick has no operator, a stick the nightly has not judged
  // (and every PDP) has no recon_status. Print a row only for what the tile carries.
  const isPdp = p.category === "PDP";
  const operator = p.operator == null || p.operator === "" ? "" : `<tr><td>Operator</td><td>${esc(p.operator)}</td></tr>`;
  const landing = p.tvd == null ? "" : `<tr><td>Landing TVD</td><td>${fmtInt(p.tvd)} ft</td></tr>`;
  const status = typeof p.recon_status === "string" ? p.recon_status : "";
  const nightly = !isPdp && BOX_STICK_STATUSES.includes(status)
    ? `<tr><td>Nightly status</td><td>${esc(status)}${BOX_STICK_OUT.includes(status) ? " — not drillable" : ""}</td></tr>`
    : "";
  return `
    <div>
      <div class="mtt-name">${esc(p.unique_id)}</div>
      <table class="mtt-table">
        <tr><td>Type</td><td>${isPdp ? "producing well (PDP)" : "BOX stick location"}</td></tr>
        <tr><td>Bench</td><td>${esc(p.formation_blueox ?? "(unmapped)")}</td></tr>
        ${boxRow}
        ${tier ? perFt("oil") + perFt("gas") + perFt("water") : ""}
        ${prox}
        ${flow}
        ${econ}
        ${nightly}
        ${operator}
        ${landing}
        <tr><td>Lateral</td><td>${fmtInt(p.ll_ft)} ft</td></tr>
      </table>
    </div>`;
}
