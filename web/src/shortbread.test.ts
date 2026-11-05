import { describe, expect, it } from "vitest";
import { shortbreadStyle } from "./shortbread";

describe("Shortbread local style", () => {
  it("uses the actual schema, local tiles and local system text without glyph/sprite downloads", () => {
    const style = shortbreadStyle({ id: "local", kind: "base", name: "Shortbread",
      bounds: [7, 43, 8, 44], minzoom: 0, maxzoom: 14, attribution: "OSM",
      layers: ["ocean", "water_polygons", "streets", "buildings", "place_labels"], warnings: [] },
    "http://127.0.0.1:8765/api/library/local/tiles");
    expect(style.glyphs).toBeUndefined();
    expect(style.sprite).toBeUndefined();
    expect(style.sources.base).toMatchObject({
      type: "vector", tiles: ["http://127.0.0.1:8765/api/library/local/tiles/{z}/{x}/{y}.pbf"],
    });
    expect(style.layers.some(layer => layer.type === "symbol")).toBe(true);
    expect(style.layers.filter(layer => "source-layer" in layer)
      .every(layer => ["ocean", "water_polygons", "streets", "buildings", "place_labels"]
        .includes((layer as { "source-layer": string })["source-layer"]))).toBe(true);
  });
});
