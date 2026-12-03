-- Testbed data, seeded through the database (never through a gated path). Idempotent.
-- Two collections with one item each (asset: the synthetic COG mounted at /data/tb.tif in the
-- raster pod), one PostGIS table for the vector API, and an empty write-target collection.
-- The chart's own samples are loaded by the chart (pgstacBootstrap.settings.loadSamples).
\set ON_ERROR_STOP on

SELECT pgstac.upsert_collection($json${
  "type": "Collection", "stac_version": "1.0.0", "id": "public-demo",
  "description": "Testbed collection readable by any authorised member",
  "license": "proprietary", "links": [],
  "extent": {"spatial": {"bbox": [[-10, -10, 10, 10]]},
             "temporal": {"interval": [["2026-01-01T00:00:00Z", null]]}}
}$json$::jsonb);

SELECT pgstac.upsert_collection($json${
  "type": "Collection", "stac_version": "1.0.0", "id": "confidential-demo",
  "description": "Testbed collection that must never be served anonymously",
  "license": "proprietary", "links": [],
  "extent": {"spatial": {"bbox": [[-10, -10, 10, 10]]},
             "temporal": {"interval": [["2026-01-01T00:00:00Z", null]]}}
}$json$::jsonb);

SELECT pgstac.upsert_collection($json${
  "type": "Collection", "stac_version": "1.0.0", "id": "testbed-writes",
  "description": "Testbed write target (starts empty)",
  "license": "proprietary", "links": [],
  "extent": {"spatial": {"bbox": [[-10, -10, 10, 10]]},
             "temporal": {"interval": [["2026-01-01T00:00:00Z", null]]}}
}$json$::jsonb);

SELECT pgstac.upsert_item($json${
  "type": "Feature", "stac_version": "1.0.0", "id": "public-demo-item",
  "collection": "public-demo",
  "bbox": [-10, -10, 10, 10],
  "geometry": {"type": "Polygon", "coordinates": [[[-10, -10], [10, -10], [10, 10], [-10, 10], [-10, -10]]]},
  "properties": {"datetime": "2026-01-01T00:00:00Z"},
  "links": [],
  "assets": {"data": {"href": "/data/tb.tif",
                      "type": "image/tiff; application=geotiff; profile=cloud-optimized",
                      "roles": ["data"]}}
}$json$::jsonb);

SELECT pgstac.upsert_item($json${
  "type": "Feature", "stac_version": "1.0.0", "id": "confidential-demo-item",
  "collection": "confidential-demo",
  "bbox": [-10, -10, 10, 10],
  "geometry": {"type": "Polygon", "coordinates": [[[-10, -10], [10, -10], [10, 10], [-10, 10], [-10, -10]]]},
  "properties": {"datetime": "2026-01-01T00:00:00Z"},
  "links": [],
  "assets": {"data": {"href": "/data/tb.tif",
                      "type": "image/tiff; application=geotiff; profile=cloud-optimized",
                      "roles": ["data"]}}
}$json$::jsonb);

CREATE TABLE IF NOT EXISTS public.spike_points (
  id integer PRIMARY KEY,
  name text NOT NULL,
  geom geometry(Point, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS spike_points_geom_idx ON public.spike_points USING gist (geom);
INSERT INTO public.spike_points (id, name, geom) VALUES
  (1, 'alpha', ST_SetSRID(ST_MakePoint(1, 1), 4326)),
  (2, 'bravo', ST_SetSRID(ST_MakePoint(-2, 3), 4326)),
  (3, 'charlie', ST_SetSRID(ST_MakePoint(4, -5), 4326))
ON CONFLICT (id) DO NOTHING;

SELECT (SELECT count(*) FROM pgstac.collections) AS collections,
       (SELECT count(*) FROM pgstac.items) AS items,
       (SELECT count(*) FROM public.spike_points) AS points;
