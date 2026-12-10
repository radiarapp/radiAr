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
  datos/osm/<PAIS>/cal_<slug>.json  {"calles": [...]}  todas las calles con nombre de la ciudad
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
# 10 dic (el dueño): todas las calles con nombre de cada ciudad, en un archivo aparte.
# Sirve para entender donde pasa algo cuando el chofer lo dice hablando, sin que tenga que
# decir "avenida" o "calle". El archivo va aparte para no engordar el que ya baja el celular.
CALLES_MAX = 20000
# 29 nov (el dueño: "da muchas alertas de TIERRA"): una calle es de tierra solo si la mayor parte de sus metros
# en la ciudad es de tierra y hay mas de 300 m de tierra (unas 3 cuadras, pedido del dueño). Antes bastaba un
# tramo suelto. Las avenidas nunca.
TIERRA_MIN_M = 300.0
TIERRA_MIN_PCT = 0.5
CALLES_HW = {"residential", "unclassified", "tertiary", "secondary", "primary", "living_street", "track", "road",
             "tertiary_link", "secondary_link", "primary_link"}
NUNCA_TIERRA_HW = {"primary", "secondary", "primary_link", "secondary_link"}
REGLA_TIERRA = "mayoria de los metros y 300 m (29 nov)"
# Palabras de ruta: un peaje por calle con toll=yes solo cuenta si el nombre es de autopista o ruta.
PALABRAS_RUTA = {"autopista", "autovia", "ruta", "acceso", "camino", "rodovia", "au", "rn", "rp", "br", "sp",
                 "ruta nacional", "ruta provincial", "rodoanel", "via", "variante", "circunvalacion", "puente"}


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
        self.largos = [{} for _ in ciudades]  # nombre -> [metros tierra, metros total, avenida]
        # 10 dic: los nombres de calle de cada ciudad, aparte. No toca el calculo de la tierra.
        self.nombres = [set() for _ in ciudades]
        self.res = [{"tierra": set(), "vias": set(), "inundables": set(), "lugares": set(), "villas": set(),
                     "escuelas": set(), "epos": set(), "vpos": set()} for _ in ciudades]

    def cual(self, la, lo):
        mejor, md = None, 1e9
        for i in self.celdas.get((int(math.floor(la * 2)), int(math.floor(lo * 2))), []):
            c = self.ciudades[i]
            d = km(la, lo, c["la"], c["lo"])
            if d <= c["r"] and d < md:
                mejor, md = i, d
        return mejor

    def todas(self, la, lo):
        """Todas las ciudades que tienen ese punto adentro. Una avenida del conurbano cae en varias."""
        out = []
        for i in self.celdas.get((int(math.floor(la * 2)), int(math.floor(lo * 2))), []):
            c = self.ciudades[i]
            if km(la, lo, c["la"], c["lo"]) <= c["r"]:
                out.append(i)
        return out

    def guardar_nombre(self, w, name):
        """Anota el nombre de la calle en TODOS los partidos que cruza.

        10 dic (el dueño): antes se tomaba un solo punto, el del medio, y se la daba a la ciudad
        mas cercana. Una avenida larga como Calchaqui quedaba en una sola, o en ninguna si ese punto
        caia fuera de todos los radios. Ahora se recorre a lo largo y se anota donde toque.
        """
        n = norm(name)
        if len(n) < 4:
            return
        formas = set(variantes(n))
        for p in PREF:
            if n.startswith(p) and len(n) - len(p) >= 4:
                formas.add(n[len(p):])
                break
        if not formas:
            return
        try:
            nodos = w.nodes
            total = len(nodos)
        except Exception:
            return
        if total == 0:
            return
        paso = max(1, total // 10)
        vistos = set()
        k = 0
        while k < total:
            try:
                lc = nodos[k].location
                if lc.valid():
                    for i in self.todas(lc.lat, lc.lon):
                        if i not in vistos:
                            vistos.add(i)
                            self.nombres[i].update(formas)
            except Exception:
                pass
            k += paso
        # el ultimo nodo tambien, que es donde termina la avenida
        try:
            lc = nodos[total - 1].location
            if lc.valid():
                for i in self.todas(lc.lat, lc.lon):
                    if i not in vistos:
                        vistos.add(i)
                        self.nombres[i].update(formas)
        except Exception:
            pass

    def escuela(self, t, la, lo):
        i = self.cual(la, lo)
        if i is None:
            return
        # 4 dic (el dueño: "todo por cercania, a 1 cuadra"): la posicion de TODAS las escuelas.
        self.res[i]["epos"].add((round(la, 5), round(lo, 5)))
        h = re.match(r"\d+", t.get("addr:housenumber", "") or "")
        calle = t.get("addr:street")
        if not h or not calle or int(h.group()) <= 0:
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
                    self.res[i]["vpos"].add((round(la, 5), round(lo, 5), 150))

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
        if informal:
            i = self.cual(la, lo)
            if i is not None:
                if name:
                    self.res[i]["villas"].add(norm(name))
                # 4 dic: centro y tamaño del contorno (para alertar a una cuadra).
                try:
                    pts = [(nd.location.lat, nd.location.lon) for nd in w.nodes if nd.location.valid()]
                    if pts:
                        las = [p[0] for p in pts]
                        los = [p[1] for p in pts]
                        cla, clo = (min(las) + max(las)) / 2, (min(los) + max(los)) / 2
                        r = max(km(cla, clo, a, b) for a, b in pts) * 1000.0
                        self.res[i]["vpos"].add((round(cla, 5), round(clo, 5), int(min(r, 1500))))
                except Exception:
                    pass
            return
        hw = t.get("highway")
        if not hw or not name:
            return
        # Primero se anota el nombre en todos los partidos que cruza. Va antes del corte de abajo
        # a proposito: una calle que no cae en ninguna ciudad por su punto del medio igual sirve.
        if hw in CALLES_HW or hw in ("motorway", "trunk"):
            self.guardar_nombre(w, name)
        i = self.cual(la, lo)
        if i is None:
            return
        r = self.res[i]
        if t.get("flood_prone") == "yes":
            r["inundables"].update(variantes(name))
        if hw in ("motorway", "trunk"):
            r["vias"].update(variantes(name))
        elif hw in CALLES_HW:
            m = 0.0
            try:
                pa = None
                for nd in w.nodes:
                    lc = nd.location
                    if not lc.valid():
                        continue
                    if pa is not None:
                        m += km(pa[0], pa[1], lc.lat, lc.lon) * 1000.0
                    pa = (lc.lat, lc.lon)
            except Exception:
                m = 0.0
            if m <= 0.0:
                return
            n = norm(name)
            a = self.largos[i].setdefault(n, [0.0, 0.0, False])
            a[1] += m
            if t.get("surface") in SUP_SET or (hw == "track" and not t.get("surface")):
                a[0] += m
            if hw in NUNCA_TIERRA_HW or n.startswith(("avenida ", "av ", "avda ", "boulevard ", "bulevar ")):
                a[2] = True

    def calcular_tierra(self):
        for i, lg in enumerate(self.largos):
            for n, (mt, mtot, avenida) in lg.items():
                if not avenida and mt >= TIERRA_MIN_M and mt >= mtot * TIERRA_MIN_PCT:
                    self.res[i]["tierra"].update(variantes(n))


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
        self.peaje_via = set()
        # 4 dic: posicion de cada lugar (para alertar a una cuadra): nombre -> (lat, lon).
        self.pos = {"aero": {}, "term": {}, "est": {}, "peaje": []}
        self._loc = None

    def mirar(self, t):
        name = t.get("name")
        if t.get("place") in ("city", "town", "village") and name:
            self.ciudades.add(norm(name))
        if not name:
            return
        # Rutas y autopistas con peaje (toll=yes) y cabinas de peaje con nombre.
        if t.get("highway") and t.get("toll") == "yes":
            # 29 nov (el dueño: viaje a Monte Grande marco PEAJE): solo nombres de autopista o ruta, o con numero.
            for v in variantes(name):
                p = v.split()
                if len(p) >= 2 and (any(w in PALABRAS_RUTA for w in p) or any(ch.isdigit() for ch in v)):
                    self.peaje_via.add(v)
        if t.get("barrier") == "toll_booth":
            if self._loc:
                self.pos["peaje"].append([round(self._loc[0], 5), round(self._loc[1], 5)])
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
                if self._loc:
                    self.pos["aero"].setdefault(norm(name), self._loc)
        elif t.get("amenity") == "bus_station":
            self.term.setdefault(norm(name), set()).update(norm(x) for x in nombres)
            if self._loc:
                self.pos["term"].setdefault(norm(name), self._loc)
        elif t.get("railway") in ("station", "halt") and t.get("station") != "subway" and t.get("subway") != "yes":
            self.est.setdefault(norm(name), set()).update(norm(x) for x in nombres)
            if self._loc:
                self.pos["est"].setdefault(norm(name), self._loc)

    def node(self, n):
        self._loc = (n.location.lat, n.location.lon) if n.location.valid() else None
        self.mirar(n.tags)

    def way(self, w):
        self._loc = None
        try:
            pts = [(nd.location.lat, nd.location.lon) for nd in w.nodes if nd.location.valid()]
            if pts:
                self._loc = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
        except Exception:
            self._loc = None
        self.mirar(w.tags)

    def relation(self, r):
        self._loc = None
        self.mirar(r.tags)


def con_pos(items, pos):
    """4 dic: suma la posicion (la, lo) a cada item que la tenga."""
    for it in items:
        p = pos.get(it.get("nombre", ""))
        if p:
            it["la"], it["lo"] = round(p[0], 5), round(p[1], 5)
    return items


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
    h.apply_file(archivo_pbf, locations=True, idx="flex_mem")
    d = "datos/transporte"
    os.makedirs(d, exist_ok=True)
    nota = "Lugares de OpenStreetMap (ODbL). La app avisa si la oferta nombra el lugar."
    for nombre, items in (("aeropuertos", con_pos(items_aero(h.aero, h.ciudades), h.pos["aero"])),
                          ("terminales", con_pos(items_terminal(h.term), h.pos["term"])),
                          ("estaciones", con_pos(items_estacion(h.est), h.pos["est"])),
                          ("peajes", [{"claves": [v]} for v in sorted(h.peaje | {x for x in h.peaje_via
                                                                                    if x not in h.ciudades})] +
                           [{"claves": [], "la": p[0], "lo": p[1]} for p in h.pos["peaje"]])):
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
    hd.calcular_tierra()
    ahora = int(time.time() * 1000)
    nuevas, salteadas = 0, 0
    lista = []
    for i_c, (c, r) in enumerate(zip(ciudades, hd.res)):
        s = slug(c["n"])
        # Las calles ya estaban contadas para saber cuales son de tierra: aca solo se guardan.
        # Se guarda el nombre y tambien el nombre sin "avenida"/"calle" adelante, igual que hace
        # la app, asi engancha lo mismo diga el chofer "avenida Mitre" o "Mitre".
        cal = set(hd.nombres[i_c])
        for nombre in list(hd.largos[i_c].keys()) + list(r["vias"]):
            n = norm(nombre)
            for v in variantes(n):
                cal.add(v)
            # variantes() no corta el "avenida" de los nombres cortos ("avenida Mitre"), y el chofer
            # dice "Mitre" a secas. Aca si se guarda tambien el nombre pelado.
            for p in PREF:
                if n.startswith(p) and len(n) - len(p) >= 4:
                    cal.add(n[len(p):])
                    break
        with open(f"{d}/cal_{s}.json", "w", encoding="utf-8") as fh:
            json.dump({"ciudad": c["n"], "t": ahora, "fuente": "OpenStreetMap (ODbL)",
                       "calles": sorted(cal)[:CALLES_MAX]}, fh, ensure_ascii=False,
                      separators=(",", ":"))
        lista.append({"n": c["n"], "s": s, "la": round(c["la"], 4), "lo": round(c["lo"], 4),
                      "radio_km": round(c["r"], 1), "habitantes": c["p"]})
        ruta = f"{d}/{s}.json"
        if os.path.exists(ruta):
            try:
                with open(ruta, encoding="utf-8") as fh:
                    viejo = json.load(fh)
                if viejo.get("fuente") != "OpenStreetMap (ODbL), pais completo":
                    # Ciudades de osm_ciudades.py: se deja todo y solo se cambia la tierra por la regla nueva.
                    viejo["tierra"] = sorted(r["tierra"])[:MAX_POR_LISTA]
                    viejo["tierra_regla"] = REGLA_TIERRA
                    if "villas_pos" not in viejo:
                        viejo["villas_pos"] = sorted(list(x) for x in r["vpos"])
                    with open(ruta, "w", encoding="utf-8") as fh:
                        json.dump(viejo, fh, ensure_ascii=False, separators=(",", ":"))
                    salteadas += 1
                    continue
            except Exception:
                pass
        o = {"ciudad": c["n"], "t": ahora, "fuente": "OpenStreetMap (ODbL), pais completo",
             "radio_km_estimado": round(c["r"], 1), "tierra_regla": REGLA_TIERRA,
             "tierra": sorted(r["tierra"])[:MAX_POR_LISTA], "vias": sorted(r["vias"])[:MAX_POR_LISTA],
             "inundables": sorted(r["inundables"])[:MAX_POR_LISTA],
             "lugares": sorted(r["lugares"])[:MAX_POR_LISTA], "villas": sorted(r["villas"])[:MAX_POR_LISTA],
             "villa_calles": [], "villas_pos": sorted(list(x) for x in r["vpos"])}
        with open(ruta, "w", encoding="utf-8") as fh:
            json.dump(o, fh, ensure_ascii=False, separators=(",", ":"))
        esc = [{"c": a, "h": b} for a, b in sorted(r["escuelas"])][:MAX_POR_LISTA * 2]
        with open(f"{d}/esc_{s}.json", "w", encoding="utf-8") as fh:
            json.dump({"escuelas": esc, "pos": sorted(list(x) for x in r["epos"])}, fh, ensure_ascii=False,
                      separators=(",", ":"))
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
  datos/osm/<PAIS>/cal_<slug>.json  {"calles": [...]}  todas las calles con nombre de la ciudad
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
# 10 dic (el dueño): todas las calles con nombre de cada ciudad, en un archivo aparte.
# Sirve para entender donde pasa algo cuando el chofer lo dice hablando, sin que tenga que
# decir "avenida" o "calle". El archivo va aparte para no engordar el que ya baja el celular.
CALLES_MAX = 20000
# 29 nov (el dueño: "da muchas alertas de TIERRA"): una calle es de tierra solo si la mayor parte de sus metros
# en la ciudad es de tierra y hay mas de 300 m de tierra (unas 3 cuadras, pedido del dueño). Antes bastaba un
# tramo suelto. Las avenidas nunca.
TIERRA_MIN_M = 300.0
TIERRA_MIN_PCT = 0.5
CALLES_HW = {"residential", "unclassified", "tertiary", "secondary", "primary", "living_street", "track", "road",
             "tertiary_link", "secondary_link", "primary_link"}
NUNCA_TIERRA_HW = {"primary", "secondary", "primary_link", "secondary_link"}
REGLA_TIERRA = "mayoria de los metros y 300 m (29 nov)"
# Palabras de ruta: un peaje por calle con toll=yes solo cuenta si el nombre es de autopista o ruta.
PALABRAS_RUTA = {"autopista", "autovia", "ruta", "acceso", "camino", "rodovia", "au", "rn", "rp", "br", "sp",
                 "ruta nacional", "ruta provincial", "rodoanel", "via", "variante", "circunvalacion", "puente"}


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
        self.largos = [{} for _ in ciudades]  # nombre -> [metros tierra, metros total, avenida]
        self.res = [{"tierra": set(), "vias": set(), "inundables": set(), "lugares": set(), "villas": set(),
                     "escuelas": set(), "epos": set(), "vpos": set()} for _ in ciudades]

    def cual(self, la, lo):
        mejor, md = None, 1e9
        for i in self.celdas.get((int(math.floor(la * 2)), int(math.floor(lo * 2))), []):
            c = self.ciudades[i]
            d = km(la, lo, c["la"], c["lo"])
            if d <= c["r"] and d < md:
                mejor, md = i, d
        return mejor

    def escuela(self, t, la, lo):
        i = self.cual(la, lo)
        if i is None:
            return
        # 4 dic (el dueño: "todo por cercania, a 1 cuadra"): la posicion de TODAS las escuelas.
        self.res[i]["epos"].add((round(la, 5), round(lo, 5)))
        h = re.match(r"\d+", t.get("addr:housenumber", "") or "")
        calle = t.get("addr:street")
        if not h or not calle or int(h.group()) <= 0:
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
                    self.res[i]["vpos"].add((round(la, 5), round(lo, 5), 150))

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
        if informal:
            i = self.cual(la, lo)
            if i is not None:
                if name:
                    self.res[i]["villas"].add(norm(name))
                # 4 dic: centro y tamaño del contorno (para alertar a una cuadra).
                try:
                    pts = [(nd.location.lat, nd.location.lon) for nd in w.nodes if nd.location.valid()]
                    if pts:
                        las = [p[0] for p in pts]
                        los = [p[1] for p in pts]
                        cla, clo = (min(las) + max(las)) / 2, (min(los) + max(los)) / 2
                        r = max(km(cla, clo, a, b) for a, b in pts) * 1000.0
                        self.res[i]["vpos"].add((round(cla, 5), round(clo, 5), int(min(r, 1500))))
                except Exception:
                    pass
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
        elif hw in CALLES_HW:
            m = 0.0
            try:
                pa = None
                for nd in w.nodes:
                    lc = nd.location
                    if not lc.valid():
                        continue
                    if pa is not None:
                        m += km(pa[0], pa[1], lc.lat, lc.lon) * 1000.0
                    pa = (lc.lat, lc.lon)
            except Exception:
                m = 0.0
            if m <= 0.0:
                return
            n = norm(name)
            a = self.largos[i].setdefault(n, [0.0, 0.0, False])
            a[1] += m
            if t.get("surface") in SUP_SET or (hw == "track" and not t.get("surface")):
                a[0] += m
            if hw in NUNCA_TIERRA_HW or n.startswith(("avenida ", "av ", "avda ", "boulevard ", "bulevar ")):
                a[2] = True

    def calcular_tierra(self):
        for i, lg in enumerate(self.largos):
            for n, (mt, mtot, avenida) in lg.items():
                if not avenida and mt >= TIERRA_MIN_M and mt >= mtot * TIERRA_MIN_PCT:
                    self.res[i]["tierra"].update(variantes(n))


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
        self.peaje_via = set()
        # 4 dic: posicion de cada lugar (para alertar a una cuadra): nombre -> (lat, lon).
        self.pos = {"aero": {}, "term": {}, "est": {}, "peaje": []}
        self._loc = None

    def mirar(self, t):
        name = t.get("name")
        if t.get("place") in ("city", "town", "village") and name:
            self.ciudades.add(norm(name))
        if not name:
            return
        # Rutas y autopistas con peaje (toll=yes) y cabinas de peaje con nombre.
        if t.get("highway") and t.get("toll") == "yes":
            # 29 nov (el dueño: viaje a Monte Grande marco PEAJE): solo nombres de autopista o ruta, o con numero.
            for v in variantes(name):
                p = v.split()
                if len(p) >= 2 and (any(w in PALABRAS_RUTA for w in p) or any(ch.isdigit() for ch in v)):
                    self.peaje_via.add(v)
        if t.get("barrier") == "toll_booth":
            if self._loc:
                self.pos["peaje"].append([round(self._loc[0], 5), round(self._loc[1], 5)])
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
                if self._loc:
                    self.pos["aero"].setdefault(norm(name), self._loc)
        elif t.get("amenity") == "bus_station":
            self.term.setdefault(norm(name), set()).update(norm(x) for x in nombres)
            if self._loc:
                self.pos["term"].setdefault(norm(name), self._loc)
        elif t.get("railway") in ("station", "halt") and t.get("station") != "subway" and t.get("subway") != "yes":
            self.est.setdefault(norm(name), set()).update(norm(x) for x in nombres)
            if self._loc:
                self.pos["est"].setdefault(norm(name), self._loc)

    def node(self, n):
        self._loc = (n.location.lat, n.location.lon) if n.location.valid() else None
        self.mirar(n.tags)

    def way(self, w):
        self._loc = None
        try:
            pts = [(nd.location.lat, nd.location.lon) for nd in w.nodes if nd.location.valid()]
            if pts:
                self._loc = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
        except Exception:
            self._loc = None
        self.mirar(w.tags)

    def relation(self, r):
        self._loc = None
        self.mirar(r.tags)


def con_pos(items, pos):
    """4 dic: suma la posicion (la, lo) a cada item que la tenga."""
    for it in items:
        p = pos.get(it.get("nombre", ""))
        if p:
            it["la"], it["lo"] = round(p[0], 5), round(p[1], 5)
    return items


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
    h.apply_file(archivo_pbf, locations=True, idx="flex_mem")
    d = "datos/transporte"
    os.makedirs(d, exist_ok=True)
    nota = "Lugares de OpenStreetMap (ODbL). La app avisa si la oferta nombra el lugar."
    for nombre, items in (("aeropuertos", con_pos(items_aero(h.aero, h.ciudades), h.pos["aero"])),
                          ("terminales", con_pos(items_terminal(h.term), h.pos["term"])),
                          ("estaciones", con_pos(items_estacion(h.est), h.pos["est"])),
                          ("peajes", [{"claves": [v]} for v in sorted(h.peaje | {x for x in h.peaje_via
                                                                                    if x not in h.ciudades})] +
                           [{"claves": [], "la": p[0], "lo": p[1]} for p in h.pos["peaje"]])):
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
    hd.calcular_tierra()
    ahora = int(time.time() * 1000)
    nuevas, salteadas = 0, 0
    lista = []
    for i_c, (c, r) in enumerate(zip(ciudades, hd.res)):
        s = slug(c["n"])
        # Las calles ya estaban contadas para saber cuales son de tierra: aca solo se guardan.
        # Se guarda el nombre y tambien el nombre sin "avenida"/"calle" adelante, igual que hace
        # la app, asi engancha lo mismo diga el chofer "avenida Mitre" o "Mitre".
        cal = set()
        for nombre in list(hd.largos[i_c].keys()) + list(r["vias"]):
            n = norm(nombre)
            for v in variantes(n):
                cal.add(v)
            # variantes() no corta el "avenida" de los nombres cortos ("avenida Mitre"), y el chofer
            # dice "Mitre" a secas. Aca si se guarda tambien el nombre pelado.
            for p in PREF:
                if n.startswith(p) and len(n) - len(p) >= 4:
                    cal.add(n[len(p):])
                    break
        with open(f"{d}/cal_{s}.json", "w", encoding="utf-8") as fh:
            json.dump({"ciudad": c["n"], "t": ahora, "fuente": "OpenStreetMap (ODbL)",
                       "calles": sorted(cal)[:CALLES_MAX]}, fh, ensure_ascii=False,
                      separators=(",", ":"))
        lista.append({"n": c["n"], "s": s, "la": round(c["la"], 4), "lo": round(c["lo"], 4),
                      "radio_km": round(c["r"], 1), "habitantes": c["p"]})
        ruta = f"{d}/{s}.json"
        if os.path.exists(ruta):
            try:
                with open(ruta, encoding="utf-8") as fh:
                    viejo = json.load(fh)
                if viejo.get("fuente") != "OpenStreetMap (ODbL), pais completo":
                    # Ciudades de osm_ciudades.py: se deja todo y solo se cambia la tierra por la regla nueva.
                    viejo["tierra"] = sorted(r["tierra"])[:MAX_POR_LISTA]
                    viejo["tierra_regla"] = REGLA_TIERRA
                    if "villas_pos" not in viejo:
                        viejo["villas_pos"] = sorted(list(x) for x in r["vpos"])
                    with open(ruta, "w", encoding="utf-8") as fh:
                        json.dump(viejo, fh, ensure_ascii=False, separators=(",", ":"))
                    salteadas += 1
                    continue
            except Exception:
                pass
        o = {"ciudad": c["n"], "t": ahora, "fuente": "OpenStreetMap (ODbL), pais completo",
             "radio_km_estimado": round(c["r"], 1), "tierra_regla": REGLA_TIERRA,
             "tierra": sorted(r["tierra"])[:MAX_POR_LISTA], "vias": sorted(r["vias"])[:MAX_POR_LISTA],
             "inundables": sorted(r["inundables"])[:MAX_POR_LISTA],
             "lugares": sorted(r["lugares"])[:MAX_POR_LISTA], "villas": sorted(r["villas"])[:MAX_POR_LISTA],
             "villa_calles": [], "villas_pos": sorted(list(x) for x in r["vpos"])}
        with open(ruta, "w", encoding="utf-8") as fh:
            json.dump(o, fh, ensure_ascii=False, separators=(",", ":"))
        esc = [{"c": a, "h": b} for a, b in sorted(r["escuelas"])][:MAX_POR_LISTA * 2]
        with open(f"{d}/esc_{s}.json", "w", encoding="utf-8") as fh:
            json.dump({"escuelas": esc, "pos": sorted(list(x) for x in r["epos"])}, fh, ensure_ascii=False,
                      separators=(",", ":"))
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
