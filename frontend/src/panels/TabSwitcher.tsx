import { useMapStore } from "../store";

export function TabSwitcher() {
  const appMode = useMapStore((s) => s.appMode);
  const setAppMode = useMapStore((s) => s.setAppMode);
  return (
    <div className="tabswitch seg">
      <button className={appMode === "map" ? "active" : ""} onClick={() => setAppMode("map")}>Map</button>
      <button className={appMode === "highgrade" ? "active" : ""} onClick={() => setAppMode("highgrade")}>Highgrade</button>
      <button className={appMode === "runway" ? "active" : ""} onClick={() => setAppMode("runway")}
        title="Remaining BOX inventory life by operator">Runway</button>
      <button
        className={appMode === "accuracy" ? "active" : ""}
        onClick={() => setAppMode("accuracy")}
        title="Novi Intelligence forecast vs realized actuals (reference). A BOX hindcast is a later step."
      >
        Novi accuracy (ref)
      </button>
    </div>
  );
}
