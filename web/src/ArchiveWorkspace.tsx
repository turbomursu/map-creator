import { useEffect, useRef, useState } from "react";
import maplibregl, { type Map as LibreMap, type GeoJSONSource } from "maplibre-gl";
import { TerraDraw, TerraDrawPolygonMode, TerraDrawRectangleMode, TerraDrawSelectMode } from "terra-draw";
import { TerraDrawMapLibreGLAdapter } from "terra-draw-maplibre-gl-adapter";
import type { Geometry, Polygon, FeatureCollection } from "geojson";
import { overview } from "./style";
import { shortbreadStyle, type BaseArchive } from "./shortbread";

type Spec = { name: string; geometry: Geometry; base: string; overlays: string[];
  minzoom: number; maxzoom: number; obf_zoom: number };
type Review = { review_id: string; warnings: string[]; errors: string[]; area_km2: number };
type Job = { id: string; name: string; state: string; error: string | null;
  spec: Spec & { workflow?: string; format?: string }; };
type Manifest = { obf_features: number; obf_geometry_repairs: number; limitations: string[]; selection: Geometry };
const terminal = new Set(["ready", "failed", "cancelled", "interrupted"]);
const empty: FeatureCollection = { type: "FeatureCollection", features: [] };
const extent = (bounds: number[]): Polygon => ({ type: "Polygon", coordinates: [[
  [bounds[0], bounds[1]], [bounds[2], bounds[1]], [bounds[2], bounds[3]],
  [bounds[0], bounds[3]], [bounds[0], bounds[1]],
]] });

export function ArchiveWorkspace() {
  const container = useRef<HTMLDivElement>(null);
  const map = useRef<LibreMap | null>(null);
  const drawing = useRef<TerraDraw | null>(null);
  const geometryRef = useRef<Geometry | null>(null);
  const token = useRef("");
  const [library, setLibrary] = useState<BaseArchive[]>([]);
  const [baseId, setBaseId] = useState("");
  const [overlays, setOverlays] = useState<string[]>([]);
  const [geometry, setGeometry] = useState<Geometry | null>(null);
  const [name, setName] = useState("My local region");
  const [minzoom, setMinzoom] = useState(0);
  const [maxzoom, setMaxzoom] = useState(14);
  const [obfZoom, setObfZoom] = useState(15);
  const [review, setReview] = useState<Review | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selected, setSelected] = useState<Job | null>(null);
  const [previewJob, setPreviewJob] = useState<Job | null>(null);
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  const [events, setEvents] = useState<string[]>([]);
  const [inspected, setInspected] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [visible, setVisible] = useState({ base: 0, obf: 0 });
  const [obfVisible, setObfVisible] = useState(true);
  const base = library.find(item => item.id === baseId);
  geometryRef.current = geometry;

  async function api<T>(url: string, options: RequestInit = {}): Promise<T> {
    const response = await fetch(url, { ...options, headers: {
      "Content-Type": "application/json", "X-Map-Token": token.current, ...options.headers,
    } });
    if (!response.ok) {
      const body = await response.json().catch(() => ({ detail: response.statusText }));
      throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail));
    }
    return response.json();
  }
  async function action(work: () => Promise<void>) {
    setBusy(true); setError("");
    try { await work(); } catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setBusy(false); }
  }
  function chooseRegion(value: Geometry | null) {
    setGeometry(value); setReview(null);
  }
  function spec(): Spec {
    if (!geometry || !base) throw new Error("Choose a base map and a region first.");
    return { name, geometry, base: base.id, overlays, minzoom, maxzoom, obf_zoom: obfZoom };
  }
  function fit(bounds: number[]) {
    map.current?.fitBounds([[bounds[0], bounds[1]], [bounds[2], bounds[3]]], { padding: 60, duration: 0 });
  }
  async function importFiles(kind: "base" | "obf") {
    const imported = await api<BaseArchive[]>(`/api/library/import/${kind}`, { method: "POST" });
    const all = await api<BaseArchive[]>("/api/library");
    setLibrary(all);
    if (!imported.length) return;
    setPreviewJob(null); setManifest(null); setReview(null);
    if (kind === "base") {
      const item = imported[0];
      setBaseId(item.id); setMinzoom(item.minzoom ?? 0); setMaxzoom(item.maxzoom ?? 14);
      chooseRegion(extent(item.bounds)); fit(item.bounds);
    } else {
      setOverlays(previous => [...new Set([...previous, ...imported.map(item => item.id)])]);
    }
  }
  useEffect(() => {
    void action(async () => {
      const session = await api<{ token: string }>("/api/session");
      token.current = session.token;
      setLibrary(await api("/api/library"));
      setJobs(await api<Job[]>("/api/jobs"));
    });
  }, []);
  useEffect(() => {
    if (!container.current) return;
    const instance = new maplibregl.Map({ container: container.current, style: overview(),
      center: [22, 61], zoom: 3, renderWorldCopies: false });
    map.current = instance;
    instance.addControl(new maplibregl.NavigationControl(), "bottom-right");
    instance.on("error", event => setError(event.error.message));
    instance.on("data", () => { if (instance.isStyleLoaded() && instance.areTilesLoaded()) setLoaded(true); });
    instance.on("idle", () => {
      const features = instance.queryRenderedFeatures();
      setVisible({ base: features.filter(feature => feature.source === "base").length,
        obf: features.filter(feature => feature.source === "obf").length });
    });
    instance.on("style.load", () => {
      instance.addSource("region", { type: "geojson", data: geometryRef.current
        ? { type: "Feature", geometry: geometryRef.current, properties: {} } : empty });
      instance.addLayer({ id: "selection-fill", type: "fill", source: "region",
        paint: { "fill-color": "#236e5c", "fill-opacity": 0.08 } });
      instance.addLayer({ id: "selection-line", type: "line", source: "region",
        paint: { "line-color": "#236e5c", "line-width": 2, "line-dasharray": [3, 2] } });
      const draw = new TerraDraw({
        adapter: new TerraDrawMapLibreGLAdapter({ map: instance, coordinatePrecision: 6 }),
        modes: [new TerraDrawPolygonMode(), new TerraDrawRectangleMode(), new TerraDrawSelectMode({
          flags: { polygon: { feature: { draggable: true, coordinates: {
            draggable: true, midpoints: true, deletable: true } } } },
        })],
      });
      draw.start(); draw.setMode("select"); drawing.current = draw; setReady(true);
      draw.on("finish", () => {
        const polygons = draw.getSnapshot().filter(feature => feature.geometry.type === "Polygon");
        if (polygons.length) chooseRegion({ type: "MultiPolygon",
          coordinates: polygons.map(feature => (feature.geometry as Polygon).coordinates) });
      });
    });
    instance.on("click", event => {
      const features = instance.queryRenderedFeatures(event.point).filter(feature =>
        feature.source === "base" || feature.source === "obf");
      if (features.length) setInspected(JSON.stringify(features[0].properties, null, 2));
    });
    return () => { drawing.current?.stop(); instance.remove(); map.current = null; };
  }, []);
  useEffect(() => {
    if (!base || !map.current || !ready) return;
    const instance = map.current;
    drawing.current?.stop(); drawing.current = null; setLoaded(false);
    const endpoint = previewJob ? `/api/library/exports/${previewJob.id}/tiles`
      : `/api/library/${base.id}/tiles`;
    instance.setStyle(shortbreadStyle(previewJob ? { ...base,
      minzoom: previewJob.spec.minzoom, maxzoom: previewJob.spec.maxzoom } : base,
    `${location.origin}${endpoint}`), { diff: false });
    if (previewJob) instance.once("style.load", () => void action(async () => {
      const features = await api<FeatureCollection>(`/api/library/exports/${previewJob.id}/overlay.geojson`);
      instance.addSource("obf", { type: "geojson", data: features });
      instance.addLayer({ id: "obf-area", type: "fill", source: "obf",
        filter: ["==", ["geometry-type"], "Polygon"], paint: { "fill-color": "#bd527b", "fill-opacity": 0.25 } });
      instance.addLayer({ id: "obf-line", type: "line", source: "obf",
        filter: ["==", ["geometry-type"], "LineString"], paint: { "line-color": "#a23868", "line-width": 2 } });
      instance.addLayer({ id: "obf-point", type: "circle", source: "obf",
        filter: ["==", ["geometry-type"], "Point"], paint: { "circle-color": "#a23868", "circle-radius": 4,
          "circle-stroke-color": "#fff", "circle-stroke-width": 1 } });
    }));
  }, [base, previewJob, ready]);
  useEffect(() => {
    const source = map.current?.getSource("region") as GeoJSONSource | undefined;
    source?.setData(geometry ? { type: "Feature", properties: {}, geometry } : empty);
  }, [geometry]);
  useEffect(() => { setReview(null); }, [baseId, overlays, minzoom, maxzoom, obfZoom, name]);
  useEffect(() => {
    for (const id of ["obf-area", "obf-line", "obf-point"]) {
      if (map.current?.getLayer(id)) map.current.setLayoutProperty(id, "visibility", obfVisible ? "visible" : "none");
    }
  }, [obfVisible]);
  useEffect(() => {
    if (!selected || terminal.has(selected.state)) return;
    let active = true;
    const timer = setInterval(() => void (async () => {
      try {
        const job = await api<Job>(`/api/jobs/${selected.id}`);
        const log = await api<{ message: string }[]>(`/api/jobs/${selected.id}/events`);
        if (!active) return;
        setSelected(job); setEvents(log.map(item => item.message));
        setJobs(await api<Job[]>("/api/jobs"));
      } catch (reason) { if (active) setError(String(reason)); }
    })(), 1000);
    return () => { active = false; clearInterval(timer); };
  }, [selected?.id, selected?.state]);

  return <div className="app">
    <header className="topbar"><div className="brand"><div className="brand-icon">f</div>
      <strong>fieldwork<span>LOCAL MAP WORKSPACE</span></strong></div>
      <div className="top-note"><span className="online-dot" />Shortbread + OsmAnd<i />No external map loading</div>
      <span className="version">0.2.0</span></header>
    <aside className="sidebar">
      <div className="intro"><span className="eyebrow">YOUR MAPS, ALREADY OFFLINE</span>
        <h1>A closer look<br />at your world.</h1><p>Open local Shortbread MBTiles. Add decoded OsmAnd map features.
          Select a region and export the pieces you need.</p></div>
      {error && <div role="alert" className="notice error">{error}
        <button className="text-button" onClick={() => setError("")}>Dismiss</button></div>}
      <section className="section"><span className="step">01 / LOCAL BASE MAP</span><h2>Start with Shortbread.</h2>
        <button className="secondary wide" disabled={busy || !ready}
          onClick={() => void action(() => importFiles("base"))}>Open Shortbread MBTiles</button>
        <label className="field">Base archive<select aria-label="Base archive" value={baseId}
          onChange={event => {
            const item = library.find(source => source.id === event.target.value);
            if (!item) return;
            setBaseId(item.id); setPreviewJob(null); setManifest(null);
            setMinzoom(item.minzoom ?? 0); setMaxzoom(item.maxzoom ?? 14);
            chooseRegion(extent(item.bounds)); fit(item.bounds);
          }}><option value="">Choose an imported map</option>
          {library.filter(item => item.kind === "base").map(item =>
            <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <p className="hint">Shortbread 1.0 vector archives only. .mbt is accepted when it is valid SQLite MBTiles.
          Originals are read-only; no raw OSM processing.</p>
        {base && <p className="hint">{base.schema} · {base.layers?.length} layers ·
          zooms {base.minzoom}-{base.maxzoom}</p>}
      </section>
      <section className="section"><span className="step">02 / ADDITIONAL FEATURES</span><h2>Add OsmAnd map objects.</h2>
        <button className="secondary wide" disabled={busy}
          onClick={() => void action(() => importFiles("obf"))}>Add local OBF</button>
        {library.filter(item => item.kind === "obf").map(item => <label className="row hint" key={item.id}>
          <input type="checkbox" checked={overlays.includes(item.id)} onChange={event => setOverlays(previous =>
            event.target.checked ? [...previous, item.id] : previous.filter(id => id !== item.id))} />{item.name}
        </label>)}
        <label className="field">OBF detail zoom<input type="number" min="0" max="22"
          value={obfZoom} onChange={event => setObfZoom(Number(event.target.value))} /></label>
        <p className="hint">Map-index points, lines and encoded areas only. Routing, separate POI/address/transport
          indexes and elevation are not supported. Features appear after building the region workspace.
          OBF detail is independent of the base tile zoom.</p>
      </section>
      <section className="section"><span className="step">03 / SELECT & EXPORT</span><h2>Take a region with you.</h2>
        <div className="segmented">{["rectangle", "polygon", "select"].map(mode =>
          <button key={mode} disabled={!ready} onClick={() => drawing.current?.setMode(mode)}>
            {mode === "select" ? "Edit" : mode === "rectangle" ? "Rectangle" : "Polygon"}</button>)}</div>
        <div className="row"><label className="file-button">Import region GeoJSON<input type="file" accept=".json,.geojson"
          onChange={event => void action(async () => {
            const file = event.target.files?.[0]; if (!file) return;
            const value = JSON.parse(await file.text());
            const region = value.type === "Feature" ? value.geometry : value;
            if (!["Polygon", "MultiPolygon"].includes(region.type)) throw new Error("Import a Polygon or MultiPolygon.");
            drawing.current?.clear(); chooseRegion(region);
            const coordinates = region.type === "Polygon" ? region.coordinates.flat() : region.coordinates.flat(2);
            const bounds = new maplibregl.LngLatBounds();
            coordinates.forEach((point: [number, number]) => bounds.extend(point));
            map.current?.fitBounds(bounds, { padding: 60, duration: 0 });
          })} /></label>
          <button className="text-button" onClick={() => { drawing.current?.clear(); chooseRegion(null); }}>Clear region</button></div>
        <p className="hint">{geometry ? "Region selected · ready to review" : "Draw or import a region"}</p>
        <label className="field">Map name<input value={name} onChange={event => setName(event.target.value)} /></label>
        <div className="row fields"><label className="field">Min zoom<input type="number" min="0" max="14" value={minzoom}
          onChange={event => setMinzoom(Number(event.target.value))} /></label>
          <label className="field">Max zoom<input type="number" min="0" max="14" value={maxzoom}
            onChange={event => setMaxzoom(Number(event.target.value))} /></label></div>
        <p className="hint">Base: whole intersecting tiles, not exact feature clipping. OBF: decoded geometry clipped
          to your polygon, including holes. Export ZIP contains MBTiles, overlay GeoJSON, selection and provenance.</p>
        <button className="primary wide" disabled={busy || !base || !geometry} onClick={() => void action(async () =>
          setReview(await api("/api/library/review", { method: "POST", body: JSON.stringify(spec()) })))}>
          Review region export</button>
        {review && <div className="review"><strong>LOCAL EXPORT REVIEW</strong>
          <p>{review.area_km2.toFixed(2)} km² · {overlays.length} OBF source(s) · no downloads</p>
          {review.warnings.map(value => <p key={value}>{value}</p>)}
          {review.errors.map(value => <p className="error-text" key={value}>{value}</p>)}
          <button className="primary wide" disabled={busy || review.errors.length > 0}
            onClick={() => void action(async () => {
              const job = await api<Job>("/api/library/exports", { method: "POST",
                body: JSON.stringify({ spec: spec(), review_id: review.review_id }) });
              setSelected(job); setReview(null); setEvents([]);
            })}>Build region workspace</button></div>}
      </section>
      <section className="section history"><h2>Region workspaces.</h2>
        {jobs.map(job => <button key={job.id} className="job-card" onClick={() => setSelected(job)}>
          <strong>{job.name}{job.spec.workflow !== "archive" ? " (legacy)" : ""}</strong><em>{job.state}</em></button>)}</section>
      <footer>OpenStreetMap contributors · Shortbread · OsmAnd<br />Text uses local Windows fonts. No external glyph service.</footer>
    </aside>
    <main className="map-panel"><div ref={container} className="map" />
      <div className="map-caption"><span>{previewJob ? "EXPORTED REGION" : "LOCAL BASE MAP"}</span>
        <strong>{base?.name ?? "Open a Shortbread archive"}</strong>
        <small>{loaded && base ? "Local archive tiles loaded" : "Bundled overview"}
          {manifest ? ` · ${manifest.obf_features} OBF features` : ""}</small>
        {base && <small data-testid="visible-base">{visible.base} base features visible</small>}
        {manifest && <small data-testid="visible-obf">{visible.obf} OBF features visible ·
          {manifest.obf_geometry_repairs} geometry repairs recorded</small>}
        {manifest && <label className="overlay-toggle"><input type="checkbox" checked={obfVisible}
          onChange={event => setObfVisible(event.target.checked)} />Show OBF overlay</label>}</div>
      {inspected && <pre className="inspect">{inspected}</pre>}
      {selected && <section className="job-panel"><div className="job-heading"><h2>{selected.name}</h2>
        <span className="state">{selected.state}</span></div>
        {selected.error && <p className="error-text">{selected.error}</p>}
        <div className="job-actions">
          {!terminal.has(selected.state) && <button className="secondary" onClick={() => void action(async () => {
            await api(`/api/jobs/${selected.id}/cancel`, { method: "POST" });
          })}>Cancel</button>}
          {selected.state === "ready" && selected.spec.workflow !== "archive" && <>
            <a className="primary" href={`/api/jobs/${selected.id}/artifact`}>Export legacy {selected.spec.format}</a>
            <a className="text-button" href={`/api/jobs/${selected.id}/manifest`}>Provenance</a>
          </>}
          {selected.state === "ready" && selected.spec.workflow === "archive" && <>
            <button className="secondary" onClick={() => void action(async () => {
              const original = library.find(item => item.id === selected.spec.base);
              if (!original) throw new Error("Reimport the original base to preview this workspace.");
              setBaseId(original.id);
              const metadata = await api<Manifest>(`/api/jobs/${selected.id}/manifest`);
              setManifest(metadata); setObfVisible(true); setPreviewJob(selected);
              chooseRegion(metadata.selection);
              const polygons = metadata.selection.type === "Polygon"
                ? (metadata.selection as Polygon).coordinates
                : metadata.selection.type === "MultiPolygon" ? metadata.selection.coordinates.flat() : [];
              const bounds = new maplibregl.LngLatBounds();
              polygons.flat().forEach(point => bounds.extend(point as [number, number]));
              map.current?.fitBounds(bounds, { padding: 80, duration: 0 });
            })}>Preview workspace</button>
            <a className="primary" href={`/api/jobs/${selected.id}/artifact`}>Export ZIP</a>
            <a className="text-button" href={`/api/library/exports/${selected.id}/overlay.geojson`}>OBF GeoJSON</a>
            <a className="text-button" href={`/api/library/exports/${selected.id}/map.mbtiles`}>Base MBTiles</a>
            <a className="text-button" href={`/api/jobs/${selected.id}/manifest`}>Provenance</a>
          </>}
        </div><details><summary>Processing log</summary><pre>{events.join("\n")}</pre></details>
      </section>}
    </main>
  </div>;
}
