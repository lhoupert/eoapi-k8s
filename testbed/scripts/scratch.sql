-- Reset the scratch collection used by the write-operation rows: drop every tb-scratch* collection
-- (with its items), then create tb-scratch with one item tb-scratch-item.
\set ON_ERROR_STOP on
SELECT pgstac.delete_collection(id) FROM pgstac.collections WHERE id LIKE 'tb-scratch%';
DELETE FROM pgstac.items WHERE id LIKE 'tb-scratch%';

SELECT pgstac.upsert_collection($json${
  "type": "Collection", "stac_version": "1.0.0", "id": "tb-scratch",
  "description": "Testbed scratch collection, reset before each config",
  "license": "proprietary", "links": [],
  "extent": {"spatial": {"bbox": [[-10, -10, 10, 10]]},
             "temporal": {"interval": [["2026-01-01T00:00:00Z", null]]}}
}$json$::jsonb);

SELECT pgstac.upsert_item($json${
  "type": "Feature", "stac_version": "1.0.0", "id": "tb-scratch-item",
  "collection": "tb-scratch",
  "bbox": [-1, -1, 1, 1],
  "geometry": {"type": "Polygon", "coordinates": [[[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]]]},
  "properties": {"datetime": "2026-01-01T00:00:00Z"},
  "links": [], "assets": {}
}$json$::jsonb);
