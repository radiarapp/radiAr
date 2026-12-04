# -*- coding: utf-8 -*-
"""
radiAr - Boliches (discotecas) de Latinoamerica, de OpenStreetMap (amenity=nightclub).
4 dic 2026 (pedido del dueño): "todos los boliches registrados de LATAM", una sola bajada con wifi.
Fuente: OpenStreetMap (datos abiertos, ODbL). Nunca se inventan lugares: solo lo que esta cargado en el mapa.
Salida: datos/boliches/boliches_<PAIS>.json
  {"pais", "t", "fuente", "boliches": [{"n": nombre, "c": calle, "h": altura, "ciudad": ciudad, "la", "lo"}]}
La app avisa BOLICHE solo de noche y solo si la direccion de la oferta queda a una cuadra (altura +-100).
"""
import json
import os
import time
import urllib.parse
import urllib.request

PAISES = ["AR", "PY", "BR", "UY", "CL", "BO", "PE", "CO", "EC", "VE", "MX",
          "CR", "PA", "GT", "DO", "SV", "HN", "NI"]
SERVIDORES = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
SALIDA = os.path.join("datos", "boliches")


def consulta(pais):
    return (
        '[out:json][timeout:900];'
        'area["ISO3166-1"="%s"][admin_level=2]->.a;'
        '(nwr["amenity"="nightclub"](area.a););'
        'out center tags;' % pais
    )


def pedir(q):
    datos = urllib.parse.urlencode({"data": q}).encode("utf-8")
    ultimo = None
    for intento in range(3):
        for url in SERVIDORES:
            try:
                req = urllib.request.Request(url, data=datos, headers={"User-Agent": "radiAr-datos/1.0"})
                with urllib.request.urlopen(req, timeout=960) as r:
                    return json.loads(r.read().decode("utf-8"))
            except Exception as e:  # se prueba el siguiente servidor
                ultimo = e
                time.sleep(20)
    raise RuntimeError("Overpass no respondio: %s" % ultimo)


def altura(v):
    if not v:
        return None
    n = ""
    for ch in str(v):
        if ch.isdigit():
            n += ch
        elif n:
            break
    return int(n) if n and len(n) <= 5 else None


def armar(pais):
    js = pedir(consulta(pais))
    vistos = set()
    out = []
    for el in js.get("elements", []):
        t = el.get("tags", {}) or {}
        nombre = (t.get("name") or "").strip()
        calle = (t.get("addr:street") or "").strip()
        h = altura(t.get("addr:housenumber"))
        ciudad = (t.get("addr:city") or t.get("addr:suburb") or "").strip()
        la = el.get("lat") or (el.get("center") or {}).get("lat")
        lo = el.get("lon") or (el.get("center") or {}).get("lon")
        if not nombre and not (calle and h):
            continue
        clave = (nombre.lower(), calle.lower(), h)
        if clave in vistos:
            continue
        vistos.add(clave)
        o = {"n": nombre}
        if calle and h:
            o["c"] = calle
            o["h"] = h
        if ciudad:
            o["ciudad"] = ciudad
        if la is not None and lo is not None:
            o["la"] = round(float(la), 6)
            o["lo"] = round(float(lo), 6)
        out.append(o)
    return out


def main():
    os.makedirs(SALIDA, exist_ok=True)
    for p in PAISES:
        try:
            lista = armar(p)
        except Exception as e:
            print(p, "error:", e)
            continue
        doc = {
            "pais": p,
            "t": int(time.time() * 1000),
            "fuente": "OpenStreetMap (amenity=nightclub), ODbL",
            "boliches": lista,
        }
        with open(os.path.join(SALIDA, "boliches_%s.json" % p), "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
        con_dir = sum(1 for b in lista if "c" in b)
        print(p, len(lista), "boliches,", con_dir, "con calle y altura")
        time.sleep(15)


if __name__ == "__main__":
    main()
