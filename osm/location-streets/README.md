# Helpy street list - the data and how it is made

Helpy's location search keeps a list of the streets of Israel, so a street can be
found by its name in Hebrew. This folder holds the list itself and the script that
makes it.

**Contains data © OpenStreetMap contributors. The list is available under the
[Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/1-0/).**
See https://www.openstreetmap.org/copyright.

The street and town names come from the official registers on
[data.gov.il](https://data.gov.il); the points come from OpenStreetMap.

- `location_streets.csv.gz` - the list. Columns, in order: id, town, street, street in
  English, latitude, longitude, exact, minor (numbered lanes, industrial zones), all names. `exact` is False
  when the map has no point for the street: the point is then the centre of its town.
- `build_location_streets.py` - the script. Its first lines say which files it needs,
  where to get them and how to run it.

Questions: support@help-y.com.
