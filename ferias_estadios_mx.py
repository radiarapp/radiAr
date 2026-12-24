#!/usr/bin/env python3
"""radiAr: ferias (tianguis) y estadios de Mexico. Archivo aparte: usa los programas de AR sin cambiarlos.
Salida: datos/ferias/ferias_MX.json y datos/estadios_MX.json (OpenStreetMap y Wikidata)."""
import ferias_osm
import estadios_datos

ferias_osm.PAISES = {"MX": {"area": 'area["ISO3166-1"="MX"][admin_level=2]->.a;', "bboxes": [None]}}
estadios_datos.PAISES = {"MX": "Q96"}

def tianguis():
    """Tianguis oficiales de la Ciudad de Mexico (SEDECO), copia publica en GitHub: el portal corta las bajadas."""
    import json, re, urllib.request
    ruta = "datos/ferias/ferias_MX.json"
    url = "https://raw.githubusercontent.com/danmondra/mapatianguis/HEAD/data/commerce/tianguis.json"
    # calles que se repiten en casi todo Mexico: si las dos son de estas, no sirve para avisar
    comunes = {"morelos", "zapata", "emiliano zapata", "hidalgo", "juarez", "benito juarez", "madero", "allende",
               "guerrero", "independencia", "reforma", "revolucion", "constitucion", "aldama", "matamoros", "5 de mayo"}
    with urllib.request.urlopen(url, timeout=120) as r:
        filas = json.load(r)
    nuevos = []
    for f in filas:
        dias = [d for d in (ferias_osm.norm(x) for x in str(f.get("dia") or "").split(",")) if d]
        h = re.findall(r"(\d{1,2}):(\d{2})", str(f.get("horario") or ""))
        p = re.split(r"\s+(?:ENTRE|ESQUINA CON|ESQUINA|ESQ\.?|CASI)\s+", str(f.get("ubicacion") or "").upper(), maxsplit=1)
        if not dias or len(p) < 2:
            continue
        base = ferias_osm.calle(p[0])
        cruces = [ferias_osm.calle(c) for c in re.split(r"\s+Y\s+|\s*,\s*", p[1])]
        todas = [[base, c] for c in cruces if len(c) >= 4 and c != base and not (base in comunes and c in comunes)]
        if len(base) < 4 or not todas:
            continue
        desde, hasta = ("%02d:%s" % (int(h[0][0]), h[0][1]), "%02d:%s" % (int(h[1][0]), h[1][1])) if len(h) >= 2 else ("08:00", "17:00")
        la, lo = float(f.get("lat") or 0), float(f.get("lon") or 0)
        if not (19.0 < la < 19.7 and -99.4 < lo < -98.9):
            la, lo = 0, 0
        nuevos.append({"nombre": "Tianguis %s" % str(f.get("colonia") or "").title(),
                       "horarios": [{"dias": dias, "desde": desde, "hasta": hasta}], "claves": [], "todas": todas,
                       "la": round(la, 5), "lo": round(lo, 5),
                       "fuente": "SEDECO CDMX, tianguis (datos abiertos)", "fuente_tipo": "oficial", "estimado": False})
    if len(nuevos) < 500:
        raise RuntimeError("pocos tianguis: %d" % len(nuevos))
    with open(ruta, encoding="utf-8") as fh:
        d = json.load(fh)
    d["items"] = [i for i in d["items"] if not str(i.get("fuente", "")).startswith("SEDECO")] + nuevos
    d["total"] = len(d["items"])
    with open(ruta, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, separators=(",", ":"))
    print("TIANGUIS", len(nuevos), "total ferias", d["total"], flush=True)


def tianguis_zapopan():
    """Tianguis de Zapopan, lista municipal (ZapopanLab, ultima de 2017). Sin horario: se usa 08 a 17, estimado."""
    import csv, io, json, re, urllib.request
    ruta = "datos/ferias/ferias_MX.json"
    url = "https://raw.githubusercontent.com/ZapopanLab/datasets/master/tianguis_por_colonia.csv"
    with urllib.request.urlopen(url, timeout=120) as r:
        crudo = r.read()
    try:
        texto = crudo.decode("utf-8")
    except UnicodeDecodeError:
        texto = crudo.decode("latin-1")
    validos = {"lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"}
    nuevos, vistos = [], set()
    for f in csv.reader(io.StringIO(texto)):
        if len(f) < 5:
            continue
        dias = []
        for d in re.split(r"[^a-z]+", ferias_osm.norm(f[4])):
            d = d if d in validos else d.rstrip("s")
            if d in validos and d not in dias:
                dias.append(d)
        p = re.split(r"\s+(?:ENTRE|ESQUINA CON|ESQUINA|ESQ\.?|CASI)\s+", " ".join(f[3].split()).upper(), maxsplit=1)
        if not dias or len(p) < 2:
            continue
        base = ferias_osm.calle(p[0])
        cruces = [ferias_osm.calle(c) for c in re.split(r"\s+[YE]\s+|\s*,\s*", p[1])]
        todas = [[base, c] for c in cruces if len(c) >= 4 and c != base]
        llave = (base, str(todas), str(dias))
        if len(base) < 4 or not todas or llave in vistos:
            continue
        vistos.add(llave)
        nuevos.append({"nombre": "Tianguis %s, Zapopan" % f[1].strip(),
                       "horarios": [{"dias": dias, "desde": "08:00", "hasta": "17:00"}], "claves": [], "todas": todas,
                       "la": 0, "lo": 0, "fuente": "ZapopanLab, tianguis por colonia (2017)",
                       "fuente_tipo": "oficial", "estimado": True})
    if len(nuevos) < 50:
        raise RuntimeError("pocos tianguis de Zapopan: %d" % len(nuevos))
    with open(ruta, encoding="utf-8") as fh:
        d = json.load(fh)
    d["items"] = [i for i in d["items"] if not str(i.get("fuente", "")).startswith("ZapopanLab")] + nuevos
    d["total"] = len(d["items"])
    with open(ruta, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, separators=(",", ":"))
    print("TIANGUIS ZAPOPAN", len(nuevos), "total ferias", d["total"], flush=True)


if __name__ == "__main__":
    fallas = 0
    for programa in (ferias_osm, estadios_datos):
        try:
            programa.main()
        except SystemExit as e:
            fallas += 1 if e.code else 0
        except Exception as e:
            print("fallo", programa.__name__, e, flush=True)
            fallas += 1
    try:
        tianguis()
    except Exception as e:
        print("fallo tianguis", e, flush=True)
    try:
        tianguis_zapopan()
    except Exception as e:
        print("fallo tianguis Zapopan", e, flush=True)
    raise SystemExit(1 if fallas == 2 else 0)
