#!/usr/bin/env python3
"""radiAr: suma a ZONA ALERTA TODOS los barrios populares (villas y asentamientos) de la Argentina.

28 nov 2026 (el dueño: "esto debe estar re contra completo, toda Argentina"). Fuente oficial: Registro Nacional
de Barrios Populares (RENABAP), que trae el nombre, el partido y el contorno de cada villa o asentamiento.

Corre DESPUES de zonas_alerta.py y agrega sus items a datos/zonas/zona_alerta_AR.json (no borra los demas):
- "ciudad": el partido (o la localidad si el partido es "Capital"; CABA = "autonoma de buenos aires";
  General Pueyrredon = "mar del plata"). La app exige que la oferta nombre esa ciudad.
- "claves": las calles que quedan casi enteras adentro de la villa (solo en los partidos donde trabaja la app,
  porque pide el mapa de calles a OpenStreetMap) y el nombre del barrio si es distintivo (no es una calle del
  partido ni un nombre comun).
- "centro": el centro del barrio; "poly": su contorno simplificado (hasta 15 puntos por parte) para medir la distancia al borde.
Es un dato de ubicacion, no un juicio sobre las personas. En pantalla solo dice ZONA ALERTA.
Necesita: pip install shapely. Usa las funciones de zonas_alerta.py.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import zonas_alerta as za

SALIDA = "datos/zonas/zona_alerta_AR.json"
TOPE_MIN = 100  # 19 dic: pasado este tiempo ya no se piden calles; los contornos siempre se escriben (el paso de GitHub corta a los 150 min)
PREFIJO = "renabap: "
FUENTE = "Registro Nacional de Barrios Populares (RENABAP, Ministerio de Desarrollo Social / Capital Humano)"

# Partidos y departamentos donde la app trabaja: ahi se piden las calles para saber cuales quedan adentro.
CON_CALLES = [
    "comuna", "quilmes", "berazategui", "florencio varela", "avellaneda", "lanus", "lomas de zamora",
    "almirante brown", "esteban echeverria", "ezeiza", "la matanza", "moron", "merlo", "moreno", "hurlingham",
    "ituzaingo", "tres de febrero", "general san martin", "vicente lopez", "san isidro", "san fernando", "tigre",
    "san miguel", "jose c paz", "malvinas argentinas", "pilar", "escobar", "la plata", "ensenada", "berisso",
    "general pueyrredon", "rosario", "la capital", "capital", "godoy cruz", "guaymallen", "las heras",
    "presidente peron", "san vicente", "marcos paz", "general rodriguez", "canuelas",
]

# Nombres que tambien son calles o palabras comunes: no sirven solos (darian alertas falsas).
COMUNES = {
    "san martin", "belgrano", "sarmiento", "rivadavia", "mitre", "moreno", "alberdi", "urquiza", "lavalle",
    "libertad", "progreso", "esperanza", "porvenir", "centro", "norte", "sur", "este", "oeste", "union",
    "san jose", "san jorge", "santa rosa", "san cayetano", "santa lucia", "san pedro", "san pablo", "san juan",
    "san antonio", "san francisco", "san vicente", "san miguel", "san roque", "santa maria", "santa ana",
    "la paz", "las flores", "los pinos", "los aromos", "las rosas", "el progreso", "la esperanza", "el porvenir",
    "nueva esperanza", "el ceibo", "los paraisos", "las palmeras", "1 de mayo", "primero de mayo", "25 de mayo",
    "9 de julio", "17 de octubre", "8 de octubre", "11 de septiembre", "malvinas", "malvinas argentinas",
    "evita", "eva peron", "peron", "juan domingo peron", "independencia", "republica", "democracia", "patria",
    "barrio nuevo", "villa nueva", "nuevo", "nueva", "las americas", "america", "argentina", "virgen de lujan",
}


def ciudad_de(partido, localidad):
    p = za.norm(partido)
    l = za.norm(localidad)
    if p.startswith("comuna") or "autonoma" in p or "autonoma" in l:
        return "autonoma de buenos aires"
    if "pueyrredon" in p:
        return "mar del plata"
    if p in ("capital", "la capital", "") and l:
        return l
    return p or l


def con_calles(partido):
    p = za.norm(partido)
    return any(p == c or p.startswith(c + " ") or (c == "comuna" and p.startswith("comuna")) for c in CON_CALLES)


def nombre_util(n, calles):
    """El nombre del barrio solo sirve como clave si es distintivo."""
    if len(n) < 6 or n in COMUNES or n in calles:
        return False
    if re.match(r"^\d", n):
        return False
    resto = za.barrio(n)
    if resto in COMUNES or resto in calles:
        return False
    # "Villa Azul", "Villa Tala": la palabra "villa" ya lo hace distintivo aunque el resto sea corto.
    if n.startswith("villa ") and len(resto) >= 3:
        return True
    return len(resto) >= 5


def calles_dentro(barrios, bbox):
    """{indice de barrio: set de calles casi enteras adentro} y el set de todas las calles del recuadro."""
    from shapely.geometry import Point
    from shapely.strtree import STRtree
    s, w, n, e = bbox
    js = za.overpass(f'[out:json][timeout:300];\nway["highway"]["name"]({s},{w},{n},{e});\nout center tags;')
    if not js:
        return {}, set()
    geoms = [b["geom"] for b in barrios]
    arbol = STRtree(geoms)
    total, dentro, todas = {}, {}, set()
    for el in js.get("elements", []):
        nombre, cen = za.calle(el.get("tags", {}).get("name", "")), el.get("center")
        if not nombre or not cen:
            continue
        todas.add(nombre)
        total[nombre] = total.get(nombre, 0) + 1
        pt = Point(cen["lon"], cen["lat"])
        for i in arbol.query(pt):
            i = int(i)
            if geoms[i].contains(pt):
                dentro.setdefault(nombre, {})
                dentro[nombre][i] = dentro[nombre].get(i, 0) + 1
                break
    por = {}
    for nombre, cuenta in dentro.items():
        if sum(cuenta.values()) / total[nombre] >= 0.8:
            por.setdefault(max(cuenta, key=cuenta.get), set()).add(nombre)
    return por, todas


def radio(g):
    """Radio del barrio en metros: del centro al punto mas lejano del contorno (estimado)."""
    import math
    try:
        c = g.centroid
        h = g.convex_hull
        pts = list(h.exterior.coords) if hasattr(h, "exterior") else list(h.coords)
        k = math.cos(math.radians(c.y))
        m = 0.0
        for x, y in pts:
            d = math.hypot((x - c.x) * 111320.0 * k, (y - c.y) * 110540.0)
            m = max(m, d)
        return int(round(m))
    except Exception:
        return 150

def contorno(g):
    """Contorno simplificado del barrio: hasta 3 partes, cada una con 15 puntos o menos, [lat, lon, lat, lon, ...].
    19 dic (el dueño: exactitud a 100 m): la app mide la distancia al borde real y no a un circulo."""
    try:
        partes = list(g.geoms) if hasattr(g, "geoms") else [g]
        partes = sorted([p for p in partes if getattr(p, "area", 0) > 0], key=lambda p: -p.area)[:3]
        anillos = []
        for p in partes:
            s = p
            for tol in (0.00003, 0.00006, 0.0001, 0.0002, 0.0004, 0.0008):
                s = p.simplify(tol, preserve_topology=True)
                if hasattr(s, "exterior") and len(s.exterior.coords) <= 15:
                    break
            if not hasattr(s, "exterior"):
                continue
            plano = []
            for x, y in s.exterior.coords:
                plano += [round(y, 5), round(x, 5)]
            if len(plano) >= 8:
                anillos.append(plano)
        return anillos
    except Exception:
        return []


def main():
    inicio = time.time()
    lista = za.renabap()
    if not lista:
        print("RENABAP no respondio: no se toca el archivo", flush=True)
        sys.exit(0)
    try:
        with open(SALIDA, encoding="utf-8") as f:
            obj = json.load(f)
    except Exception:
        obj = {"schema_version": 1, "pais": "AR", "etiqueta": "ZONA ALERTA", "nota": "", "items": []}
    # Se sacan los de una corrida anterior y se ven los barrios que ya estan (listas de choferes y fuentes).
    previos = [i for i in obj.get("items", []) if not str(i.get("zona", "")).startswith(PREFIJO)]
    ya = set()
    for i in previos:
        nom = str(i.get("zona", "")).split(": ", 1)[-1]
        ya.add((i.get("ciudad", ""), za.barrio(nom)))

    por_partido = {}
    for b in lista:
        por_partido.setdefault(za.norm(b["partido"]), []).append(b)
    print("partidos con barrios populares:", len(por_partido), "| barrios:", len(lista), flush=True)

    nuevos, con_calle = [], 0
    for partido, barrios in sorted(por_partido.items()):
        claves_por, calles = {}, set()
        if con_calles(partido) and time.time() - inicio < TOPE_MIN * 60:
            xs = [g.bounds for g in (b["geom"] for b in barrios)]
            bbox = (min(x[1] for x in xs) - 0.005, min(x[0] for x in xs) - 0.005,
                    max(x[3] for x in xs) + 0.005, max(x[2] for x in xs) + 0.005)
            try:
                claves_por, calles = calles_dentro(barrios, bbox)
                print("calles", partido, "barrios con calles adentro:", len(claves_por), flush=True)
            except Exception as e:
                print("calles fallo", partido, str(e)[:150], flush=True)
            time.sleep(8)
        for i, b in enumerate(barrios):
            nombre = str(b["nombre"] or "").strip()
            gate = ciudad_de(b["partido"], b.get("localidad", ""))
            if not nombre or not gate or (gate, za.barrio(nombre)) in ya:
                continue
            claves = set(claves_por.get(i, set()))
            n = za.norm(nombre)
            if nombre_util(n, calles):
                claves.add(n)
            # 4 dic (el dueño: alertar por cercania, a 1 o 2 cuadras): TODOS los barrios van, con centro y radio,
            # aunque no tengan calles ni nombre distintivo. La app ubica la direccion de la oferta y mide la distancia.
            if claves_por.get(i):
                con_calle += 1
            c = b["geom"].centroid
            nuevos.append({"zona": f"{PREFIJO}{nombre} ({b['partido']})", "ciudad": gate, "claves": sorted(claves),
                           "fuente": FUENTE, "fuente_tipo": "oficial", "estimado": True,
                           "centro": [round(c.y, 5), round(c.x, 5)], "r": radio(b["geom"])})
            pol = contorno(b["geom"])
            if pol:
                nuevos[-1]["poly"] = pol
    obj["items"] = previos + nuevos
    obj["generado"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    obj["renabap"] = {"barrios": len(lista), "cargados": len(nuevos), "con_calles": con_calle}
    os.makedirs("datos/zonas", exist_ok=True)
    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print("RENABAP cargados:", len(nuevos), "| con calles adentro:", con_calle,
          "| total items:", len(obj["items"]), "| bytes:", os.path.getsize(SALIDA), flush=True)


if __name__ == "__main__":
    main()
