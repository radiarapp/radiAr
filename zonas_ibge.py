#!/usr/bin/env python3
"""radiAr: suma a ZONA ALERTA todas las favelas y comunidades urbanas de Brasil (IBGE, Censo 2022).

28 nov 2026 (el dueño: "toda Latam, re contra completo"). Fuente oficial: IBGE, Favelas e Comunidades Urbanas,
poligonos del Censo Demografico 2022 (12.348 en 656 municipios).
Agrega sus items a datos/zonas/zona_alerta_BR.json (no borra los de las otras listas):
- "ciudad": el municipio. La app exige que la oferta nombre ese municipio.
- "claves": el nombre de la favela si es distintivo (no es un nombre comun de barrio o calle).
Es un dato de ubicacion, no un juicio sobre las personas. En pantalla solo dice ZONA ALERTA.
Necesita: pip install pyshp shapely
"""
import io
import json
import os
import re
import sys
import unicodedata
import urllib.request
import zipfile
from datetime import datetime, timezone

URL = ("https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Favelas_e_comunidades_urbanas_Resultados_do_universo/"
       "arquivos_vetoriais/poligonos_FCUs_shp.zip")
SALIDA = "datos/zonas/zona_alerta_BR.json"
PREFIJO = "ibge: "
FUENTE = "IBGE, Favelas e Comunidades Urbanas (Censo 2022)"
PREFIJOS = {"comunidade", "favela", "morro", "complexo", "conjunto", "vila", "parque", "jardim", "nucleo",
            "loteamento", "ocupacao", "da", "do", "de", "das", "dos", "a", "o"}
COMUNES = {
    "sao jose", "sao joao", "sao pedro", "sao paulo", "sao francisco", "santo antonio", "santa rosa", "santa maria",
    "santa luzia", "santa cruz", "boa vista", "boa esperanca", "esperanca", "progresso", "liberdade", "uniao",
    "nova esperanca", "bela vista", "vista alegre", "centro", "norte", "sul", "leste", "oeste", "primavera",
    "independencia", "paraiso", "planalto", "alvorada", "nova", "novo", "vila nova", "jardim", "parque",
    "sao jorge", "sao sebastiao", "sao vicente", "santa rita", "santa clara", "sao luiz", "sao lucas",
    "bom jesus", "nossa senhora", "aparecida", "tiradentes", "santos dumont", "getulio vargas",
}


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def nucleo(n):
    p = n.split()
    while len(p) > 1 and p[0] in PREFIJOS:
        p.pop(0)
    return " ".join(p)


def nombre_util(n):
    if len(n) < 6 or n in COMUNES or re.match(r"^\d", n):
        return False
    r = nucleo(n)
    if r in COMUNES or len(r) < 4:
        return False
    return True


def columna(campos, patrones):
    for c in campos:
        n = norm(c)
        if any(re.search(p, n) for p in patrones):
            return c
    return None


def contorno(g):
    """Contorno simplificado (hasta 3 partes, 15 puntos o menos cada una), [lat, lon, lat, lon, ...]."""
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


def radio(g):
    """Metros del centro al punto mas lejano del barrio (circulo de respaldo)."""
    import math
    try:
        c = g.centroid
        k = math.cos(math.radians(c.y))
        h = g.convex_hull
        pts = list(h.exterior.coords) if hasattr(h, "exterior") else []
        m = max(math.hypot((x - c.x) * 111320.0 * k, (y - c.y) * 110540.0) for x, y in pts)
        return int(round(max(m, 30)))
    except Exception:
        return 150


def main():
    import shapefile
    from shapely.geometry import shape
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "radiAr-datos/1.0 (github actions)"})
        with urllib.request.urlopen(req, timeout=900) as r:
            z = zipfile.ZipFile(io.BytesIO(r.read()))
    except Exception as e:
        print("IBGE no respondio:", str(e)[:200], "| no se toca el archivo", flush=True)
        sys.exit(0)
    base = next((n[:-4] for n in z.namelist() if n.lower().endswith(".shp")), None)
    if not base:
        print("sin .shp en el zip:", z.namelist()[:10], flush=True)
        sys.exit(0)

    def parte(ext):
        nombre = next(n for n in z.namelist() if n.lower() == (base + ext).lower())
        return io.BytesIO(z.read(nombre))

    sf = shapefile.Reader(shp=parte(".shp"), dbf=parte(".dbf"), encoding="utf-8", encodingErrors="replace")
    campos = [f[0] for f in sf.fields[1:]]
    cn = columna(campos, [r"^nm fcu", r"nome.*fcu", r"^nm ", r"nome"])
    cm = columna(campos, [r"^nm mun", r"municip"])
    cu = columna(campos, [r"sigla uf", r"^uf$", r"sg uf"])
    print("campos:", campos, "| nombre:", cn, "| municipio:", cm, "| uf:", cu, flush=True)
    if not cn or not cm:
        sys.exit(0)

    try:
        with open(SALIDA, encoding="utf-8") as f:
            obj = json.load(f)
    except Exception:
        obj = {"schema_version": 1, "pais": "BR", "etiqueta": "ZONA ALERTA", "nota": "", "items": []}
    previos = [i for i in obj.get("items", []) if not str(i.get("zona", "")).startswith(PREFIJO)]
    ya = {(i.get("ciudad", ""), nucleo(norm(str(i.get("zona", "")).split(": ", 1)[-1]))) for i in previos}

    nuevos, total = [], 0
    for sr in sf.iterShapeRecords():
        total += 1
        rec = sr.record.as_dict()
        nombre = str(rec.get(cn) or "").strip()
        muni = norm(rec.get(cm))
        n = norm(nombre)
        if not nombre or not muni or (muni, nucleo(n)) in ya:
            continue
        item = {"zona": f"{PREFIJO}{nombre} ({rec.get(cm)}{'-' + str(rec.get(cu)) if cu else ''})", "ciudad": muni,
                "claves": [n] if nombre_util(n) else [], "fuente": FUENTE, "fuente_tipo": "oficial", "estimado": True}
        try:
            g = shape(sr.shape.__geo_interface__)
            c = g.centroid
            item["centro"] = [round(c.y, 5), round(c.x, 5)]
            item["r"] = radio(g)
            pol = contorno(g)
            if pol:
                item["poly"] = pol
        except Exception:
            pass
        nuevos.append(item)
    obj["items"] = previos + nuevos
    obj["generado"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    obj["ibge"] = {"favelas": total, "cargadas": len(nuevos)}
    os.makedirs("datos/zonas", exist_ok=True)
    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print("IBGE favelas:", total, "| cargadas:", len(nuevos), "| total items:", len(obj["items"]),
          "| bytes:", os.path.getsize(SALIDA), flush=True)


if __name__ == "__main__":
    main()
