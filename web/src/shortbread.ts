import type { LayerSpecification, StyleSpecification } from "maplibre-gl";

export type BaseArchive = { id: string; name: string; kind: "base" | "obf"; bounds: number[];
  minzoom?: number; maxzoom?: number; layers?: string[]; attribution: string; warnings: string[];
  schema?: string; version?: number; indexes?: { name: string; levels: { minzoom: number; maxzoom: number }[] }[] };

export function shortbreadStyle(base: BaseArchive, endpoint: string): StyleSpecification {
  const layers: LayerSpecification[] = [
    { id: "background", type: "background", paint: { "background-color": "#f0eee4" } },
  ];
  for (const id of base.layers ?? []) {
    const water = /ocean|water|pier|dam/.test(id);
    const road = /street|bridges|ferries|aerialways/.test(id);
    const color = water ? "#8abacc" : id === "buildings" ? "#b9ad9e"
      : id === "land" ? "#c2d3ac" : road ? "#faf7e9" : "#cbd2b9";
    layers.push({
      id: `${id}-fill`, type: "fill", source: "base", "source-layer": id,
      filter: ["==", ["geometry-type"], "Polygon"],
      paint: { "fill-color": id === "land" ? ["match", ["get", "kind"],
        ["wood", "forest"], "#b3c99e", ["grass", "meadow", "park", "village_green"], "#d0dfb6",
        ["residential", "commercial", "industrial", "retail"], "#e2ddd1",
        ["sand", "beach"], "#e9dbad", color] : color, "fill-opacity": id === "sites" ? 0.4 : 1 },
    });
    layers.push({
      id: `${id}-line`, type: "line", source: "base", "source-layer": id,
      filter: ["==", ["geometry-type"], "LineString"],
      paint: { "line-color": water ? "#619eb7" : road ? "#c6ac80" : "#8a927a",
        "line-width": ["interpolate", ["linear"], ["zoom"], 5, 0.6, 14, road ? 3 : 1.2] },
    });
    layers.push({
      id: `${id}-point`, type: "circle", source: "base", "source-layer": id,
      filter: ["==", ["geometry-type"], "Point"],
      paint: { "circle-color": water ? "#487d96" : "#5c7560", "circle-radius": 2.5 },
    });
    if (/labels|pois|public_transport|addresses/.test(id)) layers.push({
      id: `${id}-label`, type: "symbol", source: "base", "source-layer": id,
      layout: { "text-field": ["coalesce", ["get", "name"], ["get", "name_en"], ["get", "housenumber"], ""],
        "text-font": ["Segoe UI"], "text-size": id === "place_labels" ? 14 : 11,
        "text-offset": [0, 0.6], "text-anchor": "top",
        "symbol-placement": id === "street_labels" || id === "water_lines_labels" ? "line" : "point" },
      paint: { "text-color": "#334c43", "text-halo-color": "#faf9ef", "text-halo-width": 1.5 },
    });
  }
  const polygonOrder = ["ocean", "land", "water_polygons", "sites", "street_polygons",
    "dam_polygons", "pier_polygons", "bridges", "buildings"];
  const order = { background: 0, fill: 1, line: 2, circle: 3, symbol: 4 };
  layers.sort((a, b) => {
    const rank = (layer: LayerSpecification) => order[layer.type as keyof typeof order] ?? 2;
    if (rank(a) !== rank(b)) return rank(a) - rank(b);
    if (a.type === "fill" && b.type === "fill") {
      return polygonOrder.indexOf(a["source-layer"] ?? "") - polygonOrder.indexOf(b["source-layer"] ?? "");
    }
    return 0;
  });
  return {
    version: 8, name: "Fieldwork Shortbread 1.0",
    sources: { base: { type: "vector", tiles: [`${endpoint}/{z}/{x}/{y}.pbf`],
      minzoom: base.minzoom, maxzoom: base.maxzoom, attribution: base.attribution } },
    layers,
  };
}
