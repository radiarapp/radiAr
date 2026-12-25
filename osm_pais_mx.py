#!/usr/bin/env python3
"""radiAr: mapa de Mexico. Archivo aparte: usa osm_pais.py sin cambiarlo.

Entran las city, town y village de OpenStreetMap, con o sin poblacion cargada,
primero las de mas habitantes, hasta MAXIMO nombres distintos.

24 dic (noche): con 13 mil pueblos, cada calle iba al pueblo mas cercano y las ciudades grandes quedaban casi
vacias (Guadalajara tenia una sola via rapida). Ahora cada calle, barrio y escuela va al pueblo mas cercano Y a la
ciudad grande que la contiene, y las vias rapidas a todas las ciudades grandes que cruzan.

Uso: python osm_pais_mx.py <archivo.osm.pbf>
"""
import json
import os
import re
import sys

import osm_pais

MAXIMO = 20000
GRANDE = 20000  # habitantes: desde aca una ciudad recibe tambien lo que esta mas cerca de un pueblo vecino
osm_pais.MIN_POB_PUEBLO = 0  # solo para esta corrida (Mexico)
# El nombre corto que usa la app. Sin esto "Queretaro" era un pueblo homonimo de otro estado.
NOMBRES = {"Santiago de Querétaro": "Querétaro"}

# Como abrevia las calles la oferta: "Blvd. Díaz Ordaz", "Perif. Pte. Manuel Gómez Morín", "Calz. Tlalpan", "Carr. Mérida".
CORTAS = {"boulevard": "blvd", "bulevar": "blvd", "bulevard": "blvd", "avenida": "av", "calzada": "calz",
          "carretera": "carr", "autopista": "autop", "periferico": "perif", "libramiento": "lib",
          "norte": "nte", "poniente": "pte", "oriente": "ote", "general": "gral", "licenciado": "lic",
          "ingeniero": "ing", "doctor": "dr", "presidente": "pdte", "gobernador": "gob"}
HOMONIMAS = {}  # archivo -> nombre verdadero
# Una via rapida solo cuenta con su tipo adelante: "acueducto" o "adolfo lopez mateos" sueltos tambien son colonias.
TIPOS_VIA = {"avenida", "av", "avda", "boulevard", "blvd", "bulevar", "bulevard", "calzada", "calz", "carretera", "carr",
             "autopista", "autop", "periferico", "perif", "anillo", "libramiento", "lib", "viaducto", "circuito", "eje",
             "via", "vialidad", "paseo", "distribuidor", "puente", "arco", "acceso", "corredor", "autovia",
             "supercarretera", "prolongacion"}
_variantes = osm_pais.variantes


def variantes_mx(nombre):
    base = _variantes(nombre)
    out = list(base)
    for v in base:
        # "anillo periferico norte manuel gomez morin" -> tambien sin "anillo"
        s = v[7:] if v.startswith("anillo periferico ") else v
        for x in (s, " ".join(CORTAS.get(p, p) for p in s.split())):
            if len(x) >= 5 and x not in out:
                out.append(x)
    return out


osm_pais.variantes = variantes_mx


class CiudadesMX(osm_pais.Ciudades):
    def apply_file(self, *args, **kwargs):
        super().apply_file(*args, **kwargs)
        vistos, elegidas, repetidas = set(), [], {}
        for c in self.c:
            c["n"] = NOMBRES.get(c["n"], c["n"])
        for c in sorted(self.c, key=lambda x: -x["p"]):
            s = osm_pais.slug(c["n"])
            if s and s in vistos and c["p"] >= GRANDE:
                # Ciudades que se llaman igual en otro estado (Guadalupe, Zacatecas): entran con un numero en el archivo.
                k = repetidas[s] = repetidas.get(s, 1) + 1
                HOMONIMAS["%s_%d" % (s, k)] = c["n"]
                c["n"] = "%s %d" % (c["n"], k)
                s = osm_pais.slug(c["n"])
            if s and s not in vistos:
                vistos.add(s)
                elegidas.append(c)
        print("MX ciudades homonimas:", len(HOMONIMAS), flush=True)
        print("MX lugares con nombre distinto:", len(elegidas), flush=True)
        self.c = elegidas[:MAXIMO]


class DatosMX(osm_pais.Datos):
    def __init__(self, ciudades):
        super().__init__(ciudades)
        self.segunda = False
        self.primera_ciudad = None
        # Las ciudades grandes aparte: se recorren por celdas de un grado y medio alrededor.
        self.grandes = {}
        for i, c in enumerate(ciudades):
            if c["p"] >= GRANDE:
                for y in range(int(c["la"] * 2) - 1, int(c["la"] * 2) + 3):
                    for x in range(int(c["lo"] * 2) - 3, int(c["lo"] * 2) + 3):
                        self.grandes.setdefault((y, x), []).append(i)

    def _grandes(self, la, lo):
        import math
        r = []
        for i in self.grandes.get((int(math.floor(la * 2)), int(math.floor(lo * 2))), []):
            c = self.ciudades[i]
            d = osm_pais.km(la, lo, c["la"], c["lo"])
            if d <= c["r"]:
                r.append((d, i))
        return [i for _, i in sorted(r)]

    def cual(self, la, lo):
        if not self.segunda:
            self.primera_ciudad = super().cual(la, lo)
            return self.primera_ciudad
        g = self._grandes(la, lo)
        return g[0] if g and g[0] != self.primera_ciudad else None

    def guardar_nombre(self, w, name):
        if not self.segunda:
            super().guardar_nombre(w, name)

    def _dos_veces(self, fn, obj):
        self.segunda = False
        self.primera_ciudad = None
        fn(obj)
        # Sin ciudad asignada no hace falta la segunda vuelta (no era un dato, o no hay ninguna cerca).
        if self.primera_ciudad is not None:
            self.segunda = True
            try:
                fn(obj)
            finally:
                self.segunda = False

    def calcular_tierra(self):
        super().calcular_tierra()
        for r in self.res:
            r["vias"] = {v for v in r["vias"] if " " in v and v.split()[0] in TIPOS_VIA}

    def node(self, n):
        if not len(n.tags):
            return
        self._dos_veces(super().node, n)

    def way(self, w):
        self._dos_veces(super().way, w)
        t = w.tags
        if t.get("highway") in ("motorway", "trunk") and (t.get("name") or t.get("alt_name")):
            formas = set()
            for k in ("name", "alt_name", "official_name", "short_name"):
                for x in re.split(r"[;/]", t.get(k) or ""):
                    if x.strip():
                        formas.update(variantes_mx(x))
            n = len(w.nodes)
            for k in {0, n // 2, n - 1}:
                lc = w.nodes[k].location
                if lc.valid():
                    for i in self._grandes(lc.lat, lc.lon):
                        self.res[i]["vias"].update(formas)


osm_pais.Ciudades = CiudadesMX
osm_pais.Datos = DatosMX

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "MX", sys.argv[1]]
    osm_pais.main()
    # Adentro del archivo va el nombre verdadero: es el que el celular busca en la direccion de la oferta.
    for s, n in HOMONIMAS.items():
        for ruta in ("datos/osm/MX/%s.json" % s, "datos/osm/MX/cal_%s.json" % s):
            if os.path.exists(ruta):
                with open(ruta, encoding="utf-8") as f:
                    d = json.load(f)
                d["ciudad"] = n
                with open(ruta, "w", encoding="utf-8") as f:
                    json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
