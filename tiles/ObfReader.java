// SPDX-License-Identifier: GPL-3.0-or-later
import com.google.gson.Gson;
import com.google.gson.JsonObject;
import java.io.BufferedWriter;
import java.io.File;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import net.osmand.ResultMatcher;
import net.osmand.binary.BinaryMapDataObject;
import net.osmand.binary.BinaryMapIndexReader;
import net.osmand.util.MapUtils;

/** Separate GPL-licensed CLI adapter to the official OsmAnd Java map-index reader. */
public class ObfReader {
  private static final Gson JSON = new Gson();
  private static long count;
  private static long bytes;
  private static final long LIMIT = 250_000;

  private static List<Double> coordinate(int x, int y) {
    return List.of(MapUtils.get31LongitudeX(x), MapUtils.get31LatitudeY(y));
  }

  private static List<List<Double>> ring(int[] points) {
    var result = new ArrayList<List<Double>>();
    for (int i = 0; i < points.length; i += 2) result.add(coordinate(points[i], points[i + 1]));
    if (!result.isEmpty() && !result.get(0).equals(result.get(result.size() - 1))) {
      result.add(result.get(0));
    }
    return result;
  }

  private static Map<String, Object> feature(BinaryMapDataObject obj, String index) {
    var points = new ArrayList<List<Double>>();
    for (int i = 0; i < obj.getPointsLength(); i++) {
      points.add(coordinate(obj.getPoint31XTile(i), obj.getPoint31YTile(i)));
    }
    if (points.isEmpty()) throw new IllegalStateException("OBF map object has no coordinates");
    var geometry = new LinkedHashMap<String, Object>();
    var inner = obj.getPolygonInnerCoordinates();
    if (obj.isArea() || (inner != null && inner.length > 0)) {
      var rings = new ArrayList<List<List<Double>>>();
      rings.add(ring(obj.getCoordinates()));
      if (inner != null) for (var hole : inner) rings.add(ring(hole));
      geometry.put("type", "Polygon");
      geometry.put("coordinates", rings);
    } else {
      geometry.put("type", points.size() == 1 ? "Point" : "LineString");
      geometry.put("coordinates", points.size() == 1 ? points.get(0) : points);
    }
    var tags = new LinkedHashMap<String, Object>();
    var dictionary = new ArrayList<Map<String, Object>>();
    for (var types : new int[][] {obj.getTypes(), obj.getAdditionalTypes()}) {
      if (types == null) continue;
      for (int type : types) {
        var pair = obj.getMapIndex().decodeType(type);
        if (pair == null) throw new IllegalStateException("Unknown OBF type " + type);
        tags.put(pair.tag, pair.value);
        var entry = new LinkedHashMap<String, Object>();
        entry.put("type_id", type);
        entry.put("tag", pair.tag);
        entry.put("value", pair.value);
        entry.put("additional", types == obj.getAdditionalTypes());
        dictionary.add(entry);
      }
    }
    var names = obj.getObjectNames();
    if (names != null) {
      for (int key : names.keys()) {
        var pair = obj.getMapIndex().decodeType(key);
        if (pair == null) throw new IllegalStateException("Unknown OBF name type " + key);
        tags.put(pair.tag, names.get(key));
        dictionary.add(Map.of("type_id", key, "tag", pair.tag, "name", names.get(key)));
      }
    }
    tags.put("_obf_id", Long.toString(obj.getId()));
    tags.put("_obf_index", index);
    tags.put("_obf_dictionary", dictionary);
    return Map.of("type", "Feature", "geometry", geometry, "properties", tags);
  }

  public static void main(String[] args) throws Exception {
    var request = JSON.fromJson(Files.readString(Path.of(args[0]), StandardCharsets.UTF_8),
        JsonObject.class);
    File file = new File(request.get("input").getAsString());
    var reader = new BinaryMapIndexReader(new RandomAccessFile(file, "r"), file);
    try {
      if (reader.getVersion() != 2) throw new IllegalArgumentException("Only OBF version 2 is supported");
      if (!reader.containsMapData()) {
        throw new IllegalArgumentException("OBF has no map index. Routing/POI/address-only OBFs are not supported");
      }
      var indexes = new ArrayList<Map<String, Object>>();
      for (var index : reader.getMapIndexes()) {
        var roots = new ArrayList<Map<String, Object>>();
        for (var root : index.getRoots()) {
          roots.add(Map.of("minzoom", root.getMinZoom(), "maxzoom", root.getMaxZoom(),
              "bounds", List.of(MapUtils.get31LongitudeX(root.getLeft()),
                  MapUtils.get31LatitudeY(root.getBottom()),
                  MapUtils.get31LongitudeX(root.getRight()),
                  MapUtils.get31LatitudeY(root.getTop()))));
        }
        indexes.add(Map.of("name", index.getName(), "levels", roots));
      }
      if (request.has("output")) {
        var bounds = request.getAsJsonArray("bounds");
        int zoom = request.get("zoom").getAsInt();
        try (BufferedWriter output = Files.newBufferedWriter(Path.of(request.get("output").getAsString()),
            StandardCharsets.UTF_8)) {
          for (var index : reader.getMapIndexes()) {
            var search = BinaryMapIndexReader.buildSearchRequest(
                MapUtils.get31TileNumberX(bounds.get(0).getAsDouble()),
                MapUtils.get31TileNumberX(bounds.get(2).getAsDouble()),
                MapUtils.get31TileNumberY(bounds.get(3).getAsDouble()),
                MapUtils.get31TileNumberY(bounds.get(1).getAsDouble()),
                zoom, (types, map) -> true, new ResultMatcher<BinaryMapDataObject>() {
                  public boolean isCancelled() { return false; }
                  public boolean publish(BinaryMapDataObject obj) {
                    if (++count > LIMIT) throw new IllegalArgumentException(
                        "OBF selection exceeds 250000 map objects. Select a smaller region");
                    try {
                      String encoded = JSON.toJson(feature(obj, index.getName()));
                      bytes += encoded.getBytes(StandardCharsets.UTF_8).length + 1;
                      if (bytes > 100L * 1024 * 1024) throw new IllegalArgumentException(
                          "Decoded OBF objects exceed 100 MiB. Select a smaller region");
                      output.write(encoded);
                      output.newLine();
                    } catch (java.io.IOException error) {
                      throw new java.io.UncheckedIOException(error);
                    }
                    return false;
                  }
                });
            reader.searchMapIndex(search, index);
          }
        }
      }
      System.out.println(JSON.toJson(Map.of("version", reader.getVersion(),
          "created", reader.getDateCreated(), "indexes", indexes, "features", count,
          "unsupported", List.of("routing", "POI index", "address index", "transport", "elevation",
              "OsmAnd rendering rules", "original OSM topology"))));
    } finally {
      reader.close();
    }
  }
}
