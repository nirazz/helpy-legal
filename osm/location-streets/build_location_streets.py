#!/usr/bin/env python3
"""Build the street list for geocode-search (public.location_street_import).

Every street of the official register, with the point OpenStreetMap has for it; a
street the map does not know gets its town's centre (exact = false). Streets only the
map knows are added. Same input -> same output, byte for byte.

Needs: pip install osmium shapely. Inputs (fetched by hand):
  il.osm.pbf   https://download.geofabrik.de/asia/israel-and-palestine-latest.osm.pbf  (ODbL)
  streets.json data.gov.il "רחובות בישראל", datastore_search dump (code + name per town)
  towns.json   data.gov.il "רשימת ישובים בישראל", datastore_search dump (the sub-district of each town)
  syn*.json    data.gov.il street synonyms, datastore_search dump

Usage: python3 scripts/build_location_streets.py il.osm.pbf streets.json out.csv.gz towns.json syn.json [syn2.json]
Output: gzipped CSV in the column order of location_street_import.
"""
import collections
import csv
import gzip
import io
import json
import math
import re
import sys

import osmium
from shapely import wkb
from shapely.geometry import Point
from shapely.strtree import STRtree

PLACE = {"city": 0, "town": 1, "village": 2, "hamlet": 3, "isolated_dwelling": 4}
ALT = ("alt_name", "old_name", "alt_name:he", "short_name", "official_name")
MINOR = re.compile(r"^(ש|שכ|שכונ\S*|א\"ת|אזור|בי\"ס|ביס|בי\"ח|ביח|אכסנ\S*|מתחם|אתר|מחנה|בית אבות)[ '\-]|\d")


# Towns the register spells unlike the map and unlike people (checked one by one on the map)
SPELLED = {
    "סח'נין": "סכנין", "דאלית אל-כרמל": "דלית אל-כרמל", "אכסאל": "איכסל", "בועיינה-נוג'ידאת": "בעינה נג'ידת",
    "נאעורה": "נעורה", "צנדלה": "סנדלה", "מרחביה (קיבוץ)": "קיבוץ מרחביה", "מרחביה (מושב)": "מושב מרחביה",
    "כפר ראש הנקרה": "ראש הנקרה", "כפר רוזנואלד (זרעית)": "זרעית", "פקיעין חדשה": "פקיעין החדשה", "חלוץ": "הר חלוץ",
}
# Sub-districts of a handful of towns are judged with their neighbours
JOINED = {"חולון": "תל אביב", "רמת גן": "תל אביב"}
WIDE = ("באר שבע", "גולן", "שכם", "חברון", "טול כרם")


def real(at):
    """32.0853, 34.7818 (4 decimals) is the app's "no location yet" - and the map's centre
    of Tel Aviv. A street saved there would read as no location: move it 600 m to Rabin Square."""
    return (34.7806, 32.0809) if (round(at[0], 4), round(at[1], 4)) == (34.7818, 32.0853) else at


def town_name(r):
    name = r["שם_ישוב"].strip()
    return SPELLED.get(name, name)


def read_map(path):
    streets, addresses, places, bounds = [], [], [], []
    factory = osmium.geom.WKBFactory()

    class Handler(osmium.SimpleHandler):
        def node(self, n):
            g = n.tags
            if not n.location.valid():
                return
            if "addr:street" in g:
                addresses.append((g["addr:street"], n.location.lon, n.location.lat))
            if g.get("place") in PLACE and "name" in g:
                places.append((PLACE[g["place"]], g.get("name:he") or g["name"], n.location.lon, n.location.lat))

        def way(self, w):
            g = w.tags
            name = g.get("name:he") or g.get("name")
            pts = [(n.lon, n.lat) for n in w.nodes if n.location.valid()] if "highway" in g or "addr:street" in g else []
            if not pts:
                return
            if "highway" in g and name:
                if g["highway"] not in ("motorway", "motorway_link", "trunk", "trunk_link"):
                    x, y = pts[len(pts) // 2]
                    streets.append((w.id, name, g.get("name:en") or "", [g[k] for k in ALT if k in g], x, y))
            elif "addr:street" in g:
                addresses.append((g["addr:street"], *pts[0]))

        def area(self, a):
            g = a.tags
            if g.get("boundary") == "administrative" and g.get("admin_level") == "8" and "name" in g:
                try:
                    bounds.append((g.get("name:he") or g["name"], wkb.loads(factory.create_multipolygon(a), hex=True)))
                except Exception:  # a broken polygon: the nearest place names those streets
                    pass

    Handler().apply_file(path, locations=True)
    return sorted(streets), sorted(addresses), sorted(places), sorted(bounds, key=lambda b: (b[0], b[1].wkt[:80]))


def norm(s):
    s = re.sub(r"[\u0591-\u05bd\u05bf-\u05c7'\"\u05f3\u05f4\u2018\u2019\u201c\u201d`]", "", s)
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[\s\u05be\u2010-\u2015.,()|/-]+", " ", s).strip()
    return re.sub(r"^(רחוב|רח|שדרות|שד|סמטת|סמ|דרך|כיכר|ככר|משעול|שביל|מעלה)\s+(?=\S)", "", s)


def loose(s):
    return re.sub("[יו]", "", s)


def full_kind(s):  # the register's abbreviations, as people read them
    for short, full in (("שכ", "שכונת"), ("שד", "שדרות"), ("סמ", "סמטת"), ("ככר", "כיכר"), ("רח", "רחוב")):
        s = re.sub(r"^%s'?\s+(?=[א-ת]{2})" % short, full + " ", s)
    return s


def key(s):  # word order does not matter: "ז'בוטינסקי זאב" = "זאב ז'בוטינסקי"
    return frozenset(loose(t) or t for t in norm(s).split())


def inside_out(k, o):  # "דיזנגוף" / "מאיר דיזנגוף": one name inside the other, sharing a real word
    return bool(o and k and (o < k or k < o) and max(len(t) for t in o & k) >= 3)


def main():
    pbf, register, out = sys.argv[1:4]
    records = lambda p: json.load(open(p))["result"]["records"]

    # Spelling does not matter in a town's name (קריית / קרית אונו) - unless two real towns
    # differ by nothing else: אודם in the Golan is not אודים by Netanya.
    alike = collections.defaultdict(set)
    for r in records(register):
        alike[loose(norm(town_name(r)))].add(norm(town_name(r)))

    def town_key(name):
        name = norm(name)
        return name if len(alike[loose(name)]) > 1 else loose(name)

    streets, addresses, places, bounds = read_map(pbf)
    tree = STRtree([g for _, g in bounds])
    grid = collections.defaultdict(list)
    for _, name, x, y in places:
        grid[(int(x * 20), int(y * 20))].append((name, x, y))
    memo = {}

    def towns_at(x, y):
        """(municipalities that contain the point, places within 3.5 km, nearest first)"""
        at = (round(x, 3), round(y, 3))
        if at not in memo:
            p, near = Point(*at), []
            inside = sorted({town_key(bounds[i][0]) for i in tree.query(p) if bounds[i][1].contains(p)})
            for i in (-1, 0, 1):
                for j in (-1, 0, 1):
                    for name, a, b in grid[(int(x * 20) + i, int(y * 20) + j)]:
                        d = math.hypot((a - x) * 94, (b - y) * 111)
                        if d < 3.5:
                            near.append((d, name))
            memo[at] = inside, [town_key(z) for _, z in sorted(near)[:3]]
        return memo[at]

    # A street belongs to the municipality it lies in - never to the town across the road
    # (ויצמן in Givatayim is not ויצמן in Tel Aviv). Only in the open country, where the
    # map has no town borders, to the nearest place that has none either.
    bordered = {town_key(b[0]) for b in bounds} & {town_key(p[1]) for p in places}

    def town_of(x, y):
        inside, near = towns_at(x, y)
        cities = [c for c in inside if c in bordered]
        return cities or [c for c in near if c not in bordered][:1]

    by_town, by_address = collections.defaultdict(dict), collections.defaultdict(dict)
    shown = {}
    for _, name, en, alts, x, y in streets:
        shown.setdefault((x, y), (name, en))
        for c in town_of(x, y):
            by_town[c].setdefault(key(name), (x, y))
    for _, name, en, alts, x, y in streets:  # a street's own name before another's old name
        for c in town_of(x, y):
            for v in alts:
                by_town[c].setdefault(key(v), (x, y))
    for name, x, y in addresses:
        for c in town_of(x, y):
            by_address[c].setdefault(key(name), (x, y))
    centre = collections.defaultdict(list)  # every place of that name: there are two called עראבה
    for _, name, x, y in places:
        centre[town_key(name)].append((x, y))
    known = sorted(set(by_town) | set(by_address))

    synonyms = collections.defaultdict(set)
    for path in sys.argv[5:]:
        for r in records(path):
            synonyms[(int(r["city_code"]), int(r["official_code"] or 0))].add(r["street_name"].strip())

    register_of = collections.defaultdict(list)
    for r in sorted(records(register), key=lambda r: (r["סמל_ישוב"], r["סמל_רחוב"], r["_id"])):
        if r["סמל_רחוב"] < 9000:  # 9000 = the town itself
            register_of[town_name(r)].append((r["שם_רחוב"].strip(), synonyms[(r["סמל_ישוב"], r["סמל_רחוב"])]))

    register_towns = {town_key(t) for t in register_of}  # איילת השחר is not a part of אילת
    # Which of the places of one name is the town? The one that stands among the other
    # towns of its official sub-district (עראבה: of עכו, not beside Jenin). None does: no
    # centre, and streets of a town we cannot place are left out rather than misplaced.
    district = {town_name(r): JOINED.get(r["שם_נפה"].strip(), r["שם_נפה"].strip()) for r in records(sys.argv[4])}
    apart = lambda a, b: math.hypot((a[0] - b[0]) * 94, (a[1] - b[1]) * 111)
    around = collections.defaultdict(set)
    for t, d in district.items():
        around[d] |= {(town_key(t), at) for at in centre.get(town_key(t), [])}

    def town_at(town, names):
        d = district.get(town)
        fit = []
        for rank, c in enumerate(names):
            for at in centre.get(c, []):
                near = sorted(apart(at, other) for name, other in around[d] if name != c)[:3]
                if len(near) == 3 and near[2] <= (35 if d in WIDE else 15):
                    fit.append((rank, near[2], at))
        return min(fit)[2] if fit else None

    unplaced, middle = [], {}
    rows, have = [], set()
    for town, listed in register_of.items():
        k = town_key(re.sub(r"\s*-\s*יפו", "", town))
        plain = town_key(town)
        same = [plain] if plain in known else [
            i for i in known if i and i not in register_towns and (i.startswith(plain + " ") or len(i) >= 4 and plain.startswith(i + " ") or set(i.split()) == set(plain.split()))]
        table = {}
        for c in same:
            table.update(by_address.get(c, {}))
        for c in same:
            table.update(by_town.get(c, {}))
        mid = middle[plain] = town_at(town, [plain, k] + same)
        if not mid:
            unplaced.append(f"{town} ({len(listed)})")
            continue
        table = {n: at for n, at in table.items() if apart(at, mid) <= 15}
        # 1. the street's own name  2. a spelling variant that is no other street's name
        # 3. a name inside the other, only when nobody else could mean it: a shared first
        #    name (יעקב דורי / הופמן יעקב) is not the same street
        points, taken = {}, {key(name) for name, _ in listed}
        for i, (name, _) in enumerate(listed):
            points[i] = key(name) if key(name) in table else None
        for i, (_, variants) in enumerate(listed):
            points[i] = points[i] or next((v for v in sorted({key(z) for z in variants}, key=sorted) if v in table and v not in taken), None)
        used = set(points.values())
        spare = [o for o in table if o not in used and o not in taken]
        could = {i: [o for o in spare if inside_out(key(name), o)] for i, (name, _) in enumerate(listed) if not points[i]}
        wanted = collections.Counter(o for os in could.values() for o in os)
        for i, os in could.items():
            if len(os) == 1 and wanted[os[0]] == 1:
                points[i] = os[0]
        # two streets on one point: it belongs to the one the map calls by that name
        sharing = collections.defaultdict(list)
        for i in range(len(listed)):
            if points[i]:
                sharing[table[points[i]]].append(i)
        for at, group in sharing.items():
            names = {key(listed[i][0]) for i in group}
            if len(names) > 1:
                for i in group:
                    if key(listed[i][0]) != key(shown.get(at, ("", ""))[0]):
                        points[i] = None
        for i, (name, variants) in enumerate(listed):
            point = table[points[i]] if points[i] else None
            if not (point or mid):
                continue
            own, (label, en) = key(name), shown.get(point, ("", ""))
            # the map's name for people - when it is this name, not a synonym of it
            if not (point and label and (key(label) == own or inside_out(own, key(label)))):
                label, en = full_kind(name), ""
            have |= {(plain, key(z)) for z in {name, label} | variants}
            rows.append((town, label, en, point or mid, bool(point), bool(MINOR.search(name)), sorted({name, label} | variants)))

    official = {town_key(t): t for t in sorted(register_of)}
    for _, name, en, alts, x, y in streets:
        if not re.search("[א-ת]", name) or re.search(r"\d", name):
            continue
        c = next((z for z in town_of(x, y) if z in official), None)
        if c and middle.get(c) and apart((x, y), middle[c]) <= 15 and (c, key(name)) not in have:
            have.add((c, key(name)))
            rows.append((official[c], name, en, (x, y), True, False, sorted({name, *alts})))

    text = io.StringIO()
    w = csv.writer(text, lineterminator="\n")
    pg = lambda a: "{" + ",".join('"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"' for s in a) + "}"
    for i, (town, label, en, at, exact, minor, names) in enumerate(rows, 1):
        x, y = real(at)
        w.writerow([i, town, label, en, round(y, 5), round(x, 5), exact, minor, pg(names)])
    with open(out, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", mtime=0, filename="") as z:
        z.write(text.getvalue().encode())
    print("towns left out (streets):", ", ".join(unplaced))
    print(len(rows), "streets,", sum(r[4] for r in rows), "with their own point")


if __name__ == "__main__":
    main()
