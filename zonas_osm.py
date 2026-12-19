#!/usr/bin/env python3
"""radiAr: contornos de asentamientos informales de OpenStreetMap para un pais (Paraguay).

19 dic 2026 (el dueño: "quiero Brasil y Paraguay completos"). Paraguay no tiene un registro oficial de contornos
publicado como archivo; TECHO Paraguay donó sus poligonos de asentamientos a OpenStreetMap, y los colaboradores
suman mas. Este script baja el mapa entero del pais (Geofabrik, ODbL), toma los poligonos marcados como
asentamiento informal (landuse=residential + residential=informal, o informal=yes con landuse/place) y los guarda
en datos/zonas/zona_alerta_<PAIS>.json con su contorno simplificado (hasta 15 puntos), su centro y su radio.
Son datos de la comunidad: fuente_tipo "medio" y "estimado". No borra los items de otras listas.

Uso: python zonas_osm.py <PAIS> <archivo.osm.pbf>
"""
import json
import math
import os
import sys
from datetime import datetime, timezone

import osmium
from shapely.geometry import Polygon

PREFIJO = "osm: "
FUENTE = "OpenStreetMap (colaboradores, incluye datos donados por TECHO Paraguay)"
NOMBRES = {"PY": "Paraguay", "BR": "Brasil", "AR": "Argentina"}


def informal(t):
    return (t.get("landuse") == "residential" and t.get("residential") == "informal") or \
           (t.get("informal") == "yes" and (t.get("landuse") or t.get("place")))


def contorno(p):
    """Contorno simplificado: [lat, lon, lat, lon, ...] con 15 puntos o menos."""
    s = p
    for tol in (0.00003, 0.00006, 0.0001, 0.0002, 0.0004, 0.0008):
        s = p.simplify(tol, preserve_topology=True)
        if hasattr(s, "exterior") and len(s.exterior.coords) <= 15:
            break
    if not hasattr(s, "exterior"):
        return []
    plano = []
    for x, y in s.exterior.coords:
        plano += [round(y, 5), round(x, 5)]
    return plano if len(plano) >= 8 else []


def radio(p):
    c = p.centroid
    k = math.cos(math.radians(c.y))
    pts = list(p.convex_hull.exterior.coords)
    m = max(math.hypot((x - c.x) * 111320.0 * k, (y - c.y) * 110540.0) for x, y in pts)
    return int(round(max(m, 30)))


class Asentamientos(osmium.SimpleHandler):
    def __init__(self, pais):
        super().__init__()
        self.pais = pais
        self.items = []
        self.cuenta = {"residential=informal": 0, "informal=yes": 0, "landuse=residential": 0, "nombre asentamiento": 0}

    def area(self, a):
        t = a.tags
        try:
            if t.get("landuse") == "residential":
                self.cuenta["landuse=residential"] += 1
            if t.get("residential") == "informal":
                self.cuenta["residential=informal"] += 1
            if t.get("informal") == "yes":
                self.cuenta["informal=yes"] += 1
            nom = (t.get("name") or "").lower()
            nombrado = "asentamiento" in nom
            if nombrado:
                self.cuenta["nombre asentamiento"] += 1
            if not (informal(t) or nombrado):
                return
            for ring in a.outer_rings():
                pts = [(n.lon, n.lat) for n in ring if n.location.valid()]
                if len(pts) < 4:
                    continue
                p = Polygon(pts)
                if not p.is_valid:
                    p = p.buffer(0)
                if p.is_empty or not hasattr(p, "exterior"):
                    continue
                poly = contorno(p)
                if not poly:
                    continue
                c = p.centroid
                nombre = (t.get("name") or "asentamiento").strip()
                self.items.append({
                    "zona": f"{PREFIJO}{nombre} ({self.pais})", "claves": [], "fuente": FUENTE,
                    "fuente_tipo": "medio", "estimado": True,
                    "centro": [round(c.y, 5), round(c.x, 5)], "r": radio(p), "poly": [poly],
                })
        except Exception as e:
            print("error en area:", e, flush=True)
            return


def main():
    if len(sys.argv) < 3:
        print("uso: python zonas_osm.py <PAIS> <archivo.osm.pbf>")
        sys.exit(1)
    pais, pbf = sys.argv[1].upper(), sys.argv[2]
    h = Asentamientos(pais)
    h.apply_file(pbf, locations=True)
    print("etiquetas vistas:", h.cuenta, flush=True)
    if not h.items:
        print("sin asentamientos: no se toca el archivo", flush=True)
        sys.exit(0)
    salida = f"datos/zonas/zona_alerta_{pais}.json"
    try:
        with open(salida, encoding="utf-8") as f:
            obj = json.load(f)
    except Exception:
        obj = {"schema_version": 1, "pais": pais, "etiqueta": "ZONA ALERTA", "nota": "", "items": []}
    previos = [i for i in obj.get("items", []) if not str(i.get("zona", "")).startswith(PREFIJO)]
    obj["items"] = previos + h.items
    obj["generado"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    obj["osm_asentamientos"] = {"poligonos": len(h.items)}
    os.makedirs("datos/zonas", exist_ok=True)
    with open(salida, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print("OSM asentamientos:", len(h.items), "| total items:", len(obj["items"]),
          "| bytes:", os.path.getsize(salida), flush=True)


if __name__ == "__main__":
    main()
