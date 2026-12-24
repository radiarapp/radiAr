#!/usr/bin/env python3
"""radiAr: da contorno a las zonas de choferes que no lo tienen.
Lee fuentes/zonas_contornos_extra_AR.json y SOLO agrega poly, centro y r a zonas que no tienen ninguno.
No cambia nombres ni claves, no toca otras zonas y saltea las dudosas ("seguro": false o "aproximado": true).
Uso: python zonas_contornos.py argentina.osm.pbf    Necesita: pip install osmium shapely"""
import json
import math
import sys

import zonas_alerta as za
import zonas_renabap as zr

SALIDA = "datos/zonas/zona_alerta_AR.json"
EXTRA = "fuentes/zonas_contornos_extra_AR.json"
# Recuadro (sur, oeste, norte, este) donde buscar las calles de cada zona.
RECUADROS = {
    "quilmes_choferes: Triángulo de Bernal": (-34.760, -58.340, -34.680, -58.260),
    "caba_choferes: Piedrabuena": (-34.700, -58.495, -34.655, -58.450),
    "caba_choferes: Pavón y Salta": (-34.645, -58.395, -34.615, -58.370),
    "quilmes_choferes: Acceso Sudeste en Bernal": (-34.735, -58.335, -34.670, -58.260),
}


def calles_del_mapa(pbf, pedidos):
    """{zona: {calle: [lineas]}} con las calles pedidas que pasan por el recuadro de cada zona."""
    import osmium
    from shapely.geometry import LineString
    sal = {z: {c: [] for c in calles} for z, calles in pedidos.items()}
    buscadas = {c: za.calle(c).split() for calles in pedidos.values() for c in calles}
    vistos = set()
    for o in osmium.FileProcessor(pbf).with_locations():
        if not o.is_way() or "highway" not in o.tags:
            continue
        nombres = [za.calle(o.tags.get(k, "")) for k in ("name", "alt_name", "official_name")]
        halladas = [c for c, t in buscadas.items() if any(coincide(t, n.split()) for n in nombres if n)]
        vistos.update(n for n in nombres if "acceso" in n or "sudeste" in n or "sud este" in n)
        if not halladas:
            continue
        pts = [(n.location.lon, n.location.lat) for n in o.nodes if n.location.valid()]
        if len(pts) < 2:
            continue
        for zona, calles in pedidos.items():
            s, w, n, e = RECUADROS[zona]
            if any(w <= x <= e and s <= y <= n for x, y in pts):
                for c in halladas:
                    if c in calles:
                        sal[zona][c].append(LineString(pts))
    print("nombres con acceso o sudeste (todo el pais):", len(vistos), sorted(n for n in vistos if "sud" in n or "sur" in n), flush=True)
    return sal


def coincide(buscada, nombre):
    """La calle buscada aparece como palabras seguidas (o pegadas: "Piedra Buena" y "Piedrabuena")."""
    meta = "".join(buscada)
    for i in range(len(nombre)):
        junto = ""
        for palabra in nombre[i:]:
            junto += palabra
            if junto == meta:
                return True
    return False


def metros(a, b):
    k = math.cos(math.radians(a.y))
    return math.hypot((a.x - b.x) * 111320.0 * k, (a.y - b.y) * 110540.0)


def esquinas(zona, calles, tol=60):
    from shapely.geometry import box
    from shapely.ops import nearest_points, unary_union
    s, w, n, e = RECUADROS[zona]
    u = {c: unary_union(l).intersection(box(w, s, e, n)) for c, l in calles.items() if l}
    nombres, sal = list(u), []
    for i, a in enumerate(nombres):
        for b in nombres[i + 1:]:
            if u[a].is_empty or u[b].is_empty:
                continue
            p, q = nearest_points(u[a], u[b])
            print("  ", zona, a, "x", b, round(metros(p, q)), "m", flush=True)
            if metros(p, q) <= tol:
                sal.append(p)
    return sal


def circulo(lat, lon, r):
    from shapely.geometry import Polygon
    k = math.cos(math.radians(lat))
    return Polygon([(lon + r * math.cos(2 * math.pi * i / 14) / (111320.0 * k),
                     lat + r * math.sin(2 * math.pi * i / 14) / 110540.0) for i in range(14)])


def poner(item, poly, centro, r, fuente):
    item["poly"] = poly
    item["centro"] = [round(centro[0], 5), round(centro[1], 5)]
    item["r"] = int(r)
    item["contorno_fuente"] = fuente


def main(pbf):
    from shapely.geometry import MultiPoint, box
    from shapely.ops import unary_union
    with open(SALIDA, encoding="utf-8") as f:
        obj = json.load(f)
    with open(EXTRA, encoding="utf-8") as f:
        extra = json.load(f)
    por_zona = {i.get("zona"): i for i in obj["items"]}

    def libre(e):
        i = por_zona.get(e["zona"])
        if not i or i.get("poly") or i.get("centro") or e.get("seguro") is False or e.get("aproximado"):
            return None
        return i

    hechas, quitadas = [], []
    for z in extra.get("quitar", []):
        i = por_zona.get(z)
        # Solo se quita un contorno puesto por este mismo script (tiene "contorno_fuente").
        if i and i.pop("contorno_fuente", None):
            for k in ("poly", "centro", "r"):
                i.pop(k, None)
            quitadas.append(z)
    for e in extra.get("del_registro", []):
        i = libre(e)
        if i:
            o = por_zona.get(e["igual_a"], {})
            if o.get("poly"):
                poner(i, o["poly"], o["centro"], o["r"], e["igual_a"])
                hechas.append(e["zona"])
    for e in extra.get("por_punto", []):
        i = libre(e)
        if i:
            g = circulo(e["centro"][0], e["centro"][1], e["r"])
            poner(i, zr.contorno(g), e["centro"], e["r"], e["fuente"] + " (estimado)")
            hechas.append(e["zona"])

    calles = [e for e in extra.get("por_calles", []) if libre(e) and e["zona"] in RECUADROS]
    puntos = [e for e in extra.get("por_esquina", []) if libre(e) and e["zona"] in RECUADROS]
    tramos = [e for e in extra.get("por_tramo", []) if libre(e) and e["zona"] in RECUADROS]
    pedidos = {e["zona"]: e["calles"] for e in calles}
    pedidos.update({e["zona"]: e["esquina"] for e in puntos})
    pedidos.update({e["zona"]: [e["calle"]] for e in tramos})
    mapa = calles_del_mapa(pbf, pedidos) if pedidos else {}

    for e in calles:
        z = e["zona"]
        pts = esquinas(z, mapa[z], e.get("tolerancia", 60))
        g = MultiPoint(pts).convex_hull if len(pts) >= 3 else None
        km2 = g.area * 111.32 * 110.54 * math.cos(math.radians(g.centroid.y)) if g is not None else 0
        if not 0.02 <= km2 <= 4:
            print("SIN CONTORNO", z, "esquinas:", len(pts), "km2:", round(km2, 3),
                  "calles:", {c: len(l) for c, l in mapa[z].items()}, flush=True)
            continue
        poner(por_zona[z], zr.contorno(g), [g.centroid.y, g.centroid.x], zr.radio(g), e["fuente"] + " (estimado)")
        hechas.append(z)
    for e in puntos:
        z = e["zona"]
        pts = esquinas(z, mapa[z])
        if not pts:
            print("SIN CONTORNO", z, "no hay esquina", {c: len(l) for c, l in mapa[z].items()}, flush=True)
            continue
        c = [pts[0].y, pts[0].x]
        poner(por_zona[z], zr.contorno(circulo(c[0], c[1], e["r"])), c, e["r"], e["fuente"] + " (estimado)")
        hechas.append(z)
    for e in tramos:
        z = e["zona"]
        s, w, n, este = RECUADROS[z]
        lineas = mapa[z][e["calle"]]
        g = unary_union(lineas).intersection(box(w, s, este, n)) if lineas else None
        if g is None or g.is_empty:
            print("SIN CONTORNO", z, "no se hallo la calle", flush=True)
            continue
        g = g.buffer(0.001, 4)  # unos 100 m a cada lado (estimado)
        c = g.centroid
        poner(por_zona[z], zr.contorno(g), [c.y, c.x], zr.radio(g), e["fuente"] + " (estimado)")
        hechas.append(z)

    print("contornos agregados:", len(hechas), hechas, flush=True)
    print("contornos quitados:", quitadas, flush=True)
    if hechas or quitadas:
        with open(SALIDA, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main(sys.argv[1])
