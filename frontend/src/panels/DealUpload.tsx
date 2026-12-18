import { useRef, useState } from "react";

import { uploadDeals } from "../api/select";
import { useMapStore } from "../store";

// Upload a deal outline (.gpkg or zipped shapefile) and draw it on the map. Display only on every
// tab: the polygons are never clickable and never select anything (rule 13). `note` says what the
// tab does with it; the zoom list and the remove button appear once a file is loaded.
export function DealUpload({ note }: { note: string }) {
  const deals = useMapStore((s) => s.deals);
  const setDeals = useMapStore((s) => s.setDeals);
  const setDealZoom = useMapStore((s) => s.setDealZoom);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onUpload = async (file: File) => {
    setBusy(true);
    setError(null);
    try {
      setDeals(await uploadDeals(file)); // MapView draws the polygons and fits the view to them
    } catch (e) {
      setError(`Deal upload failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  return (
    <>
      <input ref={fileRef} type="file" accept=".zip,.gpkg" disabled={busy} style={{ fontSize: 12, width: "100%" }}
        onChange={(e) => { const f = e.target.files?.[0]; if (f) void onUpload(f); }} />
      <div style={{ fontSize: 11, color: "#71717a", margin: "4px 0 6px" }}>{busy ? "Reading deal file…" : note}</div>
      {error && <div className="caveat">{error}</div>}
      {deals && deals.length > 0 && (
        <div className="row" style={{ marginBottom: 8 }}>
          <label htmlFor="deal-pick" style={{ fontSize: 12 }}>Zoom to:</label>
          <select id="deal-pick" style={{ flex: 1, fontSize: 12, minWidth: 0 }} value=""
            onChange={(e) => {
              const d = deals.find((x) => x.index === Number(e.target.value));
              if (d) setDealZoom(d.geometry);
            }}>
            <option value="" disabled>{deals.length} polygon{deals.length > 1 ? "s" : ""}…</option>
            {deals.map((d) => <option key={d.index} value={d.index}>{d.label}</option>)}
          </select>
          <button type="button" title="Remove the uploaded deal from the map" style={{ fontSize: 11, cursor: "pointer" }}
            onClick={() => setDeals(null)}>✕</button>
        </div>
      )}
    </>
  );
}
