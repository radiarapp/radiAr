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
    raise SystemExit(1 if fallas == 2 else 0)
