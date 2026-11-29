#!/usr/bin/env python3
"""radiAr: mapa por ciudad para TODAS las ciudades de mas de 10.000 habitantes (y toda place=city) (Argentina, Paraguay, Brasil).

29 nov 2026 (pedido del dueño: "73 ciudades es poco, quiero todas"). En vez de preguntarle ciudad por ciudad al
servidor Overpass (lento y saturado), GitHub baja el mapa entero de cada pais de Geofabrik (OpenStreetMap, ODbL),
lo achica con osmium y lo recorre una sola vez.

Ciudades: los puntos place=city/town de OpenStreetMap con population >= 50.000. Cada calle, escuela o villa se
asigna a la ciudad mas cercana dentro de un radio que crece con la poblacion (estimado).
No pisa las 73 ciudades que ya arma osm_ciudades.py (esas tienen el contorno oficial del partido y mas detalle).

Salida (mismo formato que osm_ciudades.py, la app no cambia de formato):
  datos/osm/<PAIS>/<slug>.json      ciudad, t, fuente, tierra, vias, inundables, lugares, villas, villa_calles
  datos/osm/<PAIS>/esc_<slug>.json  {"escuelas": [{"c": calle, "h": altura}]}
  datos/osm/<PAIS>/_indice.json     "ciudades" (slugs) y "lista" (nombre, slug, lat, lon, radio_km)

Uso: python osm_pais.py <PAIS> <archivo.osm.pbf>
"""
import json
import math
import os
import re
import subprocess
import sys
import time
import unicodedata

import osmium

MIN_POB = 10000  # 29 nov: el dueño pide mas ciudades (antes 50 mil)
SUP_SET = {"unpaved", "dirt", "ground", "earth", "gravel", "fine_gravel", "compacted", "sand", "mud", "grass",
           "pebblestone", "rock", "grass_paver", "woodchips"}
PREF = ["avenida ", "avda ", "av ", "calle ", "pasaje ", "boulevard ", "bulevar ", "diagonal ", "camino ",
        "rua ", "travessa ", "estrada ", "alameda ", "rodovia ", "ruta "]
ABREV = [("general", "gral"), ("teniente", "tte"), ("mariscal", "mcal"), ("coronel", "cnel"), ("doctor", "dr"),
         ("presidente", "pte"), ("capitan", "cap"), ("sargento", "sgto"), ("ingeniero", "ing"),
         ("comandante", "cte"), ("almirante", "alte"), ("profesor", "prof"), ("santa", "sta"), ("doutor", "dr")]
LUGARES = {"suburb", "quarter", "neighbourhood", "hamlet", "locality", "village"}
MAX_POR_LISTA = 4000


def norm(s):
    """Igual que Alertas.norm de la app."""
    d = unicodedata.normalize("NFD", s or "")
    d = "".join(ch for ch in d if not unicodedata.category(ch).startswith("M"))
    return re.sub(r"[^a-z0-9]+", " ", d.lower()).strip()


def slug(s):
    return norm(s).replace(" ", "_")


def variantes(nombre):
    """Igual que OsmDatos.variantes de la app (y que osm_ciudades.py)."""
    n = norm(nombre)
    if len(n) < 5:
        return []
    out = [n]
    for p in PREF:
        if n.startswith(p):
            resto = n[len(p):]
            if len(resto) >= 6 and not all(c.isdigit() or c == " " for c in resto):
                out.append(resto)
            if p == "avenida ":
                out += ["av " + resto, "avda " + resto]
    for v in list(out):
        a = v
        for largo, corto in ABREV:
            a = (" " + a + " ").replace(" " + largo + " ", " " + corto + " ").strip()
        if a != v:
            out.append(a)
    vistos, r = set(), []
    for v in out:
        if len(v) >= 5 and v not in vistos:
            vistos.add(v)
            r.append(v)
    return r


def poblacion(t):
    m = re.match(r"\d+", (t or "").replace(".", "").replace(",", "").replace(" ", ""))
    return int(m.group()) if m else 0


def radio_km(pob):
    """Radio de la ciudad segun su poblacion (estimado): 50 mil ~ 7 km, 1 millon ~ 20 km, tope 30 km."""
    return max(5.0, min(30.0, 3.0 + math.sqrt(pob) / 60.0))


def km(la1, lo1, la2, lo2):
    x = math.radians(lo2 - lo1) * math.cos(math.radians((la1 + la2) / 2))
    y = math.radians(la2 - la1)
    return 6371.0 * math.hypot(x, y)


class Ciudades(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.c = []

    def node(self, n):
        t = n.tags
        if t.get("place") in ("city", "town") and t.get("name"):
            p = poblacion(t.get("population"))
            # Las "city" de OpenStreetMap entran siempre (aunque no tengan poblacion cargada); las "town" desde 10 mil.
            if p >= MIN_POB or (t.get("place") == "city" and p == 0):
                self.c.append({"n": t.get("name"), "p": p, "la": n.location.lat, "lo": n.location.lon})


class Datos(osmium.SimpleHandler):
    def __init__(self, ciudades):
        super().__init__()
        self.ciudades = ciudades
        self.celdas = {}
        for i, c in enumerate(ciudades):
            c["r"] = radio_km(c["p"])
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    self.celdas.setdefault((int(math.floor(c["la"] * 2)) + dy, int(math.floor(c["lo"] * 2)) + dx),
                                           []).append(i)
        self.res = [{"tierra": set(), "vias": set(), "inundables": set(), "lugares": set(), "villas": set(),
                     "escuelas": set()} for _ in ciudades]

    def cual(self, la, lo):
        mejor, md = None, 1e9
        for i in self.celdas.get((int(math.floor(la * 2)), int(math.floor(lo * 2))), []):
            c = self.ciudades[i]
            d = km(la, lo, c["la"], c["lo"])
            if d <= c["r"] and d < md:
                mejor, md = i, d
        return mejor

    def escuela(self, t, la, lo):
        h = re.match(r"\d+", t.get("addr:housenumber", "") or "")
        calle = t.get("addr:street")
        if not h or not calle or int(h.group()) <= 0:
            return
        i = self.cual(la, lo)
        if i is None:
            return
        for v in variantes(calle):
            self.res[i]["escuelas"].add((v, int(h.group())))

    def node(self, n):
        t = n.tags
        if not n.location.valid():
            return
        la, lo = n.location.lat, n.location.lon
        if t.get("amenity") in ("school", "kindergarten", "college"):
            self.escuela(t, la, lo)
        elif t.get("place") in LUGARES and t.get("name"):
            i = self.cual(la, lo)
            if i is not None:
                v = norm(t.get("name"))
                if len(v) >= 4:
                    self.res[i]["lugares"].add(v)
                if t.get("informal") == "yes":
                    self.res[i]["villas"].add(v)

    def way(self, w):
        t = w.tags
        try:
            loc = w.nodes[len(w.nodes) // 2].location
            if not loc.valid():
                return
            la, lo = loc.lat, loc.lon
        except Exception:
            return
        if t.get("amenity") in ("school", "kindergarten", "college"):
            self.escuela(t, la, lo)
            return
        name = t.get("name")
        informal = (t.get("landuse") == "residential" and t.get("residential") == "informal") or \
                   (t.get("informal") == "yes" and (t.get("landuse") or t.get("place")))
        if informal and name:
            i = self.cual(la, lo)
            if i is not None:
                self.res[i]["villas"].add(norm(name))
            return
        hw = t.get("highway")
        if not hw or not name:
            return
        i = self.cual(la, lo)
        if i is None:
            return
        r = self.res[i]
        if t.get("flood_prone") == "yes":
            r["inundables"].update(variantes(name))
        if hw in ("motorway", "trunk"):
            r["vias"].update(variantes(name))
        elif t.get("surface") in SUP_SET or hw == "track":
            r["tierra"].update(variantes(name))


def main():
    pais, pbf = sys.argv[1], sys.argv[2]
    d = f"datos/osm/{pais}"
    os.makedirs(d, exist_ok=True)
    chico = pbf + ".radiar.pbf"
    # Se queda solo con lo que sirve: calles con nombre, escuelas, lugares y villas (el resto se tira).
    subprocess.run(["osmium", "tags-filter", "--overwrite", "-o", chico, pbf,
                    "n/place", "w/highway", "nw/amenity=school,kindergarten,college",
                    "w/landuse=residential", "nw/informal=yes"], check=True)
    hc = Ciudades()
    hc.apply_file(chico)
    vistos, ciudades = set(), []
    for c in sorted(hc.c, key=lambda x: -x["p"]):
        s = slug(c["n"])
        if s and s not in vistos:
            vistos.add(s)
            ciudades.append(c)
    print(pais, "ciudades de mas de", MIN_POB, "habitantes:", len(ciudades), flush=True)
    hd = Datos(ciudades)
    hd.apply_file(chico, locations=True, idx="flex_mem")
    ahora = int(time.time() * 1000)
    nuevas, salteadas = 0, 0
    lista = []
    for c, r in zip(ciudades, hd.res):
        s = slug(c["n"])
        lista.append({"n": c["n"], "s": s, "la": round(c["la"], 4), "lo": round(c["lo"], 4),
                      "radio_km": round(c["r"], 1), "habitantes": c["p"]})
        ruta = f"{d}/{s}.json"
        if os.path.exists(ruta):
            try:
                with open(ruta, encoding="utf-8") as fh:
                    if json.load(fh).get("fuente") != "OpenStreetMap (ODbL), pais completo":
                        salteadas += 1
                        continue
            except Exception:
                pass
        o = {"ciudad": c["n"], "t": ahora, "fuente": "OpenStreetMap (ODbL), pais completo",
             "radio_km_estimado": round(c["r"], 1),
             "tierra": sorted(r["tierra"])[:MAX_POR_LISTA], "vias": sorted(r["vias"])[:MAX_POR_LISTA],
             "inundables": sorted(r["inundables"])[:MAX_POR_LISTA],
             "lugares": sorted(r["lugares"])[:MAX_POR_LISTA], "villas": sorted(r["villas"])[:MAX_POR_LISTA],
             "villa_calles": []}
        with open(ruta, "w", encoding="utf-8") as fh:
            json.dump(o, fh, ensure_ascii=False, separators=(",", ":"))
        esc = [{"c": a, "h": b} for a, b in sorted(r["escuelas"])][:MAX_POR_LISTA * 2]
        with open(f"{d}/esc_{s}.json", "w", encoding="utf-8") as fh:
            json.dump({"escuelas": esc}, fh, ensure_ascii=False, separators=(",", ":"))
        nuevas += 1
    # indice: todas las ciudades con archivo (las 73 de antes y las nuevas) y la lista con coordenadas
    todas = sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json") and not f.startswith(("esc_", "_")))
    with open(f"{d}/_indice.json", "w", encoding="utf-8") as fh:
        json.dump({"pais": pais, "ciudades": todas, "lista": lista, "min_habitantes": MIN_POB,
                   "fuente": "OpenStreetMap (ODbL)"}, fh, ensure_ascii=False, separators=(",", ":"))
    os.remove(chico)
    print(pais, "archivos nuevos:", nuevas, "| ya hechas por osm_ciudades:", salteadas, "| total:", len(todas),
          flush=True)


if __name__ == "__main__":
    main()
