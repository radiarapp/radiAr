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
MIN_POB_PUEBLO = 5000  # village de OpenStreetMap: solo si tiene poblacion cargada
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
        if t.get("place") in ("city", "town", "village") and t.get("name"):
            p = poblacion(t.get("population"))
            # 29 nov (el dueño: "en Paraguay hay muchos pueblos"): city y town entran siempre, aunque no tengan
            # poblacion cargada (radio chico, estimado). Los village solo desde 5 mil habitantes cargados.
            lugar = t.get("place")
            if lugar in ("city", "town") or p >= MIN_POB or (lugar == "village" and p >= MIN_POB_PUEBLO):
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


# ---------------- 29 nov: aeropuertos, terminales y estaciones de tren (todo el pais) ----------------
GENERICAS = {"aeropuerto", "aeroporto", "aeroparque", "aerodromo", "internacional", "international", "airport",
             "terminal", "omnibus", "onibus", "buses", "micros", "omnibuses", "rodoviaria", "rodoviario",
             "estacion", "estacao", "ferroviaria", "ferroviario", "station", "de", "do", "da", "del", "dos", "das",
             "el", "la", "los", "las", "o", "a"}
TIPO_AERO = {"international", "public", "regional", "internacional"}


def sin_genericas(n):
    """Saca las palabras genericas del principio: "aeropuerto internacional ministro pistarini" -> "ministro pistarini"."""
    p = n.split()
    while p and p[0] in GENERICAS:
        p.pop(0)
    return " ".join(p)


class Transporte(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.aero, self.term, self.est = {}, {}, {}
        self.ciudades = set()
        self.peaje = set()

    def mirar(self, t):
        name = t.get("name")
        if t.get("place") in ("city", "town", "village") and name:
            self.ciudades.add(norm(name))
        if not name:
            return
        # Rutas y autopistas con peaje (toll=yes) y cabinas de peaje con nombre.
        if t.get("highway") and t.get("toll") == "yes":
            self.peaje.update(v for v in variantes(name) if len(v.split()) >= 2)
        if t.get("barrier") == "toll_booth":
            s = sin_genericas(norm(name).replace("peaje ", "", 1))
            if len(s) >= 4:
                self.peaje.update({"peaje " + s, "pedagio " + s})
        crudos = [name] + [t.get(k) for k in ("official_name", "alt_name", "name:es", "name:pt") if t.get(k)]
        # "Retiro (Linea Mitre)" -> tambien "Retiro"
        nombres = crudos + [re.sub(r"\s*\(.*?\)", "", x) for x in crudos if "(" in x]
        if t.get("aeroway") == "aerodrome":
            # Solo aeropuertos con vuelos comerciales o publicos (codigo IATA o tipo publico): no los aeroclubes.
            if t.get("iata") or t.get("aerodrome") in TIPO_AERO or t.get("aerodrome:type") in TIPO_AERO:
                self.aero.setdefault(norm(name), set()).update(norm(x) for x in nombres)
        elif t.get("amenity") == "bus_station":
            self.term.setdefault(norm(name), set()).update(norm(x) for x in nombres)
        elif t.get("railway") in ("station", "halt") and t.get("station") != "subway" and t.get("subway") != "yes":
            self.est.setdefault(norm(name), set()).update(norm(x) for x in nombres)

    def node(self, n):
        self.mirar(n.tags)

    def way(self, w):
        self.mirar(w.tags)

    def relation(self, r):
        self.mirar(r.tags)


def items_aero(d, ciudades):
    out = []
    for k, ns in sorted(d.items()):
        claves = set()
        for n in ns:
            if len(n) >= 8 and len(n.split()) >= 2:
                claves.add(n)
            s = sin_genericas(n)
            # El nombre propio solo (ministro pistarini, jorge newbery) si no es el nombre de una ciudad.
            if len(s) >= 8 and s not in ciudades:
                claves.add(s)
                claves.add("aeropuerto " + s)
                claves.add("aeroporto " + s)
        if claves:
            out.append({"nombre": k, "claves": sorted(claves)})
    return out


def items_terminal(d):
    out = []
    for k, ns in sorted(d.items()):
        claves = set()
        for n in ns:
            p = n.split()
            # Nombre completo solo si dice que es una terminal (asi "Centro" o "Plaza" sueltos no alertan).
            if len(p) >= 2 and any(w in GENERICAS for w in p[:2]) and sin_genericas(n):
                claves.add(n)
            s = sin_genericas(n)
            if len(s) >= 4:
                claves.update({"terminal " + s, "terminal de omnibus " + s, "rodoviaria " + s,
                               "rodoviaria de " + s})
        if claves:
            out.append({"nombre": k, "claves": sorted(claves)})
    return out


def items_estacion(d):
    out = []
    for k, ns in sorted(d.items()):
        claves = set()
        for n in ns:
            s = sin_genericas(n)
            if len(s) < 3:
                continue
            # Nunca el nombre solo (Bernal, Quilmes tambien son ciudades): siempre "estacion X".
            claves.update({"estacion " + s, "estacion de " + s, "estacao " + s, "estacao de " + s,
                           "estacion ferrocarril " + s, "estacao ferroviaria " + s})
        if claves:
            out.append({"nombre": k, "claves": sorted(claves)})
    return out


def guardar_transporte(pais, archivo_pbf):
    h = Transporte()
    h.apply_file(archivo_pbf)
    d = "datos/transporte"
    os.makedirs(d, exist_ok=True)
    nota = "Lugares de OpenStreetMap (ODbL). La app avisa si la oferta nombra el lugar."
    for nombre, items in (("aeropuertos", items_aero(h.aero, h.ciudades)),
                          ("terminales", items_terminal(h.term)),
                          ("estaciones", items_estacion(h.est)),
                          ("peajes", [{"claves": [v]} for v in sorted(h.peaje)])):
        with open(f"{d}/{nombre}_{pais}.json", "w", encoding="utf-8") as fh:
            json.dump({"schema_version": 1, "pais": pais, "fuente": "OpenStreetMap (ODbL)", "nota": nota,
                       "total": len(items), "items": items}, fh, ensure_ascii=False, separators=(",", ":"))
        print(pais, nombre + ":", len(items), flush=True)


def main():
    pais, pbf = sys.argv[1], sys.argv[2]
    d = f"datos/osm/{pais}"
    os.makedirs(d, exist_ok=True)
    chico = pbf + ".radiar.pbf"
    # Se queda solo con lo que sirve: calles con nombre, escuelas, lugares y villas (el resto se tira).
    subprocess.run(["osmium", "tags-filter", "--overwrite", "-o", chico, pbf,
                    "n/place", "w/highway", "nw/amenity=school,kindergarten,college",
                    "w/landuse=residential", "nw/informal=yes",
                    "nwr/aeroway=aerodrome", "nw/amenity=bus_station", "nw/railway=station,halt",
                    "n/barrier=toll_booth"], check=True)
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
    guardar_transporte(pais, chico)
    os.remove(chico)
    print(pais, "archivos nuevos:", nuevas, "| ya hechas por osm_ciudades:", salteadas, "| total:", len(todas),
          flush=True)


if __name__ == "__main__":
    main()
