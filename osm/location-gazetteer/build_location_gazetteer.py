#!/usr/bin/env python3
"""Build the location_gazetteer seed (Israel places from OpenStreetMap).

The gazetteer is geocode-search's LAST fallback: when Photon (and, for 1.1.36+,
Geoapify) does not answer, a city / town / village / neighbourhood is still
found in our own table. Data (c) OpenStreetMap contributors, ODbL - the app
shows that credit under the search results.

Inputs (Overpass JSON, fetched by hand - see the PR):
  places.json  nwr[place~city|town|village|suburb|neighbourhood|quarter|hamlet|borough][name]
               in bbox 29.45,34.2,33.40,35.92, `out center tags`
  bounds.json  admin_level=8 municipalities + Israel (admin_level=2) in the same bbox, `out geom`

Usage: python3 -I scripts/build_location_gazetteer.py places.json bounds.json > out.sql
Output: SQL that replaces the table's rows in one transaction.
"""
import json
import sys

KINDS = {"city", "town", "village", "suburb", "neighbourhood", "quarter", "hamlet", "borough"}
# A place belongs to a city only when it is part of one.
CITY_PART = {"suburb", "neighbourhood", "quarter", "borough"}

# Judea and Samaria, coarse (Israeli communities only - see the filter below). Its WEST edge runs inside Israel on purpose (a place
# there is kept anyway by the Israel polygon), so only the east edge matters:
# the Jordan River and the Dead Sea. Gaza (west of 34.6) stays out.
JUDEA_SAMARIA = [
    (34.85, 32.56), (35.40, 32.56), (35.57, 32.40), (35.56, 32.10), (35.54, 31.87),
    (35.57, 31.76), (35.47, 31.50), (35.40, 31.35), (34.85, 31.35), (34.85, 32.56),
]


def hebrew(s):
    return any("א" <= ch <= "ת" for ch in s or "")


def segments_of(rel):
    segs = []
    for m in rel.get("members", []):
        if m.get("type") != "way" or m.get("role") not in ("outer", "inner", ""):
            continue
        g = m.get("geometry") or []
        for a, b in zip(g, g[1:]):
            if a and b:
                segs.append((a["lon"], a["lat"], b["lon"], b["lat"]))
    return segs


def inside(segs, x, y):
    # even-odd over every ring's segments: no ring stitching needed
    c = False
    for x1, y1, x2, y2 in segs:
        if (y1 > y) != (y2 > y):
            if x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                c = not c
    return c


def bbox(segs):
    xs = [s[0] for s in segs] + [s[2] for s in segs]
    ys = [s[1] for s in segs] + [s[3] for s in segs]
    return min(xs), min(ys), max(xs), max(ys)


QUOTES = "'\"`" + "".join(chr(c) for c in (0x05F3, 0x05F4, 0x2018, 0x2019, 0x201C, 0x201D, 0x02BC))


def same_name(a, b):
    """Two names are one when they differ only by quote marks (ג'ת / ג’ת)."""
    t = str.maketrans("", "", QUOTES)
    return (a or "").translate(t).strip() == (b or "").translate(t).strip()


def loose_key(s):
    """A name with dashes / maqaf / spaces folded ("תל אביב–יפו" == "תל־אביב–יפו")."""
    return "".join(ch for ch in (s or "") if ch.isalnum())


def q(v):
    if v is None or v == "":
        return "null"
    return "'" + str(v).replace("'", "''") + "'"


def main(places_path, bounds_path):
    places = json.load(open(places_path, encoding="utf-8"))["elements"]
    bounds = json.load(open(bounds_path, encoding="utf-8"))["elements"]

    israel = None
    munis = []
    for r in bounds:
        segs = segments_of(r)
        if not segs:
            continue
        if r["tags"].get("admin_level") == "2":
            if r["tags"].get("ISO3166-1") == "IL":
                israel = segs
            continue
        munis.append((bbox(segs), segs, r["tags"]))
    if not israel:
        sys.exit("no Israel boundary in bounds.json")
    js = [(a[0], a[1], b[0], b[1]) for a, b in zip(JUDEA_SAMARIA, JUDEA_SAMARIA[1:])]

    rows = []
    placeholder_pop = {}
    for e in places:
        t = e.get("tags", {})
        kind = t.get("place")
        if kind not in KINDS:
            continue
        c = e if "lat" in e else e.get("center")
        if not c:
            continue
        lat, lng = c["lat"], c["lon"]
        # The app's Tel Aviv placeholder (32.0853, 34.7818) means "no location" to it
        # (profile_has_real_location / geocode-search): never offer a place sitting on it.
        if round(lat * 1e4) == 320853 and round(lng * 1e4) == 347818:
            # Tel Aviv's own node sits on it and carries the population: hand it to
            # the same-named row we keep, or Tel Aviv ranks below Tel Sheva for "תל"
            pop = (t.get("population") or "")
            if pop.isdigit():
                placeholder_pop[loose_key(t.get("name:he") or t.get("name"))] = int(pop)
            continue
        name = (t.get("name") or "").strip()
        # name:he is sometimes filled with Latin letters ("Ahdut"): trust it only in Hebrew
        tag_he = (t.get("name:he") or "").strip()
        name_he = tag_he if hebrew(tag_he) else (name if hebrew(name) else "")
        name_en = (t.get("name:en") or "").strip()
        if not name:
            continue
        in_il = inside(israel, lng, lat)
        # outside Israel: only Israeli communities in Judea and Samaria (product decision -
        # Palestinian Authority towns stay out of the fallback). OSM's local `name` tells
        # them apart: Hebrew for אריאל / אפרת / עפרה, Arabic for رام الله / طولكرم, even
        # when the latter carry a name:he. Gaza is outside the polygon either way.
        if not in_il and not (hebrew(name) and inside(js, lng, lat)):
            continue
        muni = None
        for (x0, y0, x1, y1), segs, mt in munis:
            if x0 <= lng <= x1 and y0 <= lat <= y1 and inside(segs, lng, lat):
                muni = mt
                break
        # A regional council is an AREA, never a city (product rule: a city or nothing).
        council = bool(muni) and (
            (muni.get("name:he") or muni.get("name") or "").startswith("מועצה אזורית")
            or "regional council" in (muni.get("name:en") or "").lower())
        city_tags = muni if kind in CITY_PART and not council else None
        if kind in CITY_PART and muni is None:
            continue  # a neighbourhood we cannot place at all is not worth a wrong label
        # a village / hamlet: its municipality (usually a regional council) is the
        # sublabel that tells two villages of one name apart (טמרה in the Jezreel
        # Valley vs the town). Never the `city` - a council is not a city.
        area = area_he = area_en = None
        if (kind in ("village", "hamlet") or council) and muni:
            ahe = muni.get("name:he") or ""
            area = muni.get("name")
            area_he = ahe if hebrew(ahe) else (area if hebrew(area) else None)
            area_en = muni.get("name:en")
            if same_name(area_he or area, name_he or name):
                area = area_he = area_en = None
        alts = []
        for k in ("alt_name:he", "alt_name", "old_name:he", "short_name:he", "short_name", "official_name:he",
                  "alt_name:en", "short_name:en"):
            for v in (t.get(k) or "").split(";"):
                v = v.strip()
                if v and v not in alts and v not in (name, name_he, name_en):
                    alts.append(v)
        pop = t.get("population", "")
        pop = int(pop) if pop.isdigit() else None
        city_he = city_en = city = None
        if city_tags:
            city = city_tags.get("name")
            mhe = city_tags.get("name:he") or ""
            city_he = mhe if hebrew(mhe) else (city if hebrew(city) else None)
            city_en = city_tags.get("name:en")
            if same_name(city_he or city, name_he or name):
                city_he = city_en = city = None
        ref = e["type"][0] + str(e["id"])
        rows.append((ref, kind, name, name_he, name_en, alts, city, city_he, city_en, round(lat, 6), round(lng, 6), pop,
                     area, area_he, area_en))

    rows = [r if r[11] is not None or loose_key(r[3] or r[2]) not in placeholder_pop
            else r[:11] + (placeholder_pop[loose_key(r[3] or r[2])],) + r[12:] for r in rows]
    rows.sort()
    out = ["-- location_gazetteer seed. Data (c) OpenStreetMap contributors, ODbL.",
           f"-- {len(rows)} places. Generated by scripts/build_location_gazetteer.py.",
           "begin;", "delete from public.location_gazetteer;"]
    for i in range(0, len(rows), 500):
        chunk = rows[i:i + 500]
        vals = ",\n".join(
            "(" + ",".join([q(r[0]), q(r[1]), q(r[2]), q(r[3]), q(r[4]),
                            "array[" + ",".join(q(a) for a in r[5]) + "]::text[]",
                            q(r[6]), q(r[7]), q(r[8]), str(r[9]), str(r[10]),
                            "null" if r[11] is None else str(r[11]), q(r[12]), q(r[13]), q(r[14])]) + ")"
            for r in chunk)
        out.append("insert into public.location_gazetteer "
                   "(osm_ref, kind, name, name_he, name_en, alt_names, city, city_he, city_en, lat, lng, population, "
                   "area, area_he, area_en) values\n"
                   + vals + ";")
    out.append("commit;")
    print("\n".join(out))
    print(f"rows={len(rows)}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
