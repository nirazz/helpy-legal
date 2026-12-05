# Helpy location gazetteer - how it is made

Helpy's location search keeps a small list of places in Israel (cities, towns,
villages and neighbourhoods) so it can still suggest a place when its usual
search service does not answer. The list is derived from OpenStreetMap.

**Data © OpenStreetMap contributors, available under the
[Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/1-0/).**
See https://www.openstreetmap.org/copyright.

This folder is the means to recreate that derived database, offered under ODbL
section 4.6:

1. Run `places.overpass` and `bounds.overpass` against an Overpass API
   endpoint (for example https://overpass-api.de/) and save the JSON answers as
   `places.json` and `bounds.json`.
2. `python3 build_location_gazetteer.py places.json bounds.json > location_gazetteer.sql`

The script keeps named places inside Israel plus Israeli communities in Judea
and Samaria, places each neighbourhood in its municipality by point-in-polygon,
and writes SQL rows. Nothing is added to the OpenStreetMap data except that
placement and the filtering described in the script.

The derived database itself is available under the ODbL on request:
support@help-y.com.
