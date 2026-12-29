#!/usr/bin/env python3
"""radiAr: vias rapidas por ciudad (29 dic 2026, pedido del dueño: "chequea si hay mas vias rapidas").

Archivo aparte: no cambia osm_ciudades.py ni osm_pais.py. Solo reescribe la lista "vias" de cada ciudad.
Dos problemas que corrige:
  - sobraban avenidas comunes (OpenStreetMap marca "trunk" a muchas avenidas con semaforos);
  - faltaban las rutas que en el mapa solo tienen numero (RN 2, BR-116, PY02) y otras maneras de escribirlas.

Que cuenta como via rapida:
  - highway=motorway: siempre;
  - highway=trunk: si el nombre dice que es ruta, autopista, acceso... o si la maxima cargada es de 80 o mas.
Mexico ya se filtra en osm_pais_mx.py: ahi solo se suman las carreteras por numero.

Uso:
  python vias_rapidas.py armar <PAIS> <archivo.osm.pbf>   lee el mapa, guarda fuentes/vias/<PAIS>.json y aplica
  python vias_rapidas.py aplicar                          vuelve a aplicar lo guardado (sin bajar nada)
"""
import json
import math
import os
import re
import subprocess
import sys
import unicodedata

ABREV = [("general", "gral"), ("teniente", "tte"), ("mariscal", "mcal"), ("coronel", "cnel"), ("doctor", "dr"),
         ("presidente", "pte"), ("capitan", "cap"), ("ingeniero", "ing"), ("almirante", "alte"), ("santa", "sta"),
         ("doutor", "dr"), ("engenheiro", "eng"), ("governador", "gov"), ("professor", "prof"), ("prefeito", "pref")]
# El nombre EMPIEZA asi...
TIPOS = {"autopista", "autovia", "autoestrada", "au", "ruta", "acceso", "acesso", "carretera", "rodovia", "rod",
         "marginal", "rodoanel", "contorno", "ramal", "variante", "corredor", "br", "sp", "rj", "mg", "pr", "sc", "rs",
         "ba", "pe", "ce", "go", "df", "es", "linha", "eixao", "supercarretera"}
# ...o tiene adentro una de estas.
ADENTRO = ["circunvalacion", "via expressa", "via expresa", "via rapida", "anel rodoviario", "anel viario",
           "autopista", "buen ayre", "general paz", "costanera norte", "marginal"]
# Otra manera de escribir el mismo camino.
ALIAS = {"AR": [("ricchieri", ["autopista riccheri", "autopista richieri", "autopista ricchieri", "au riccheri"]),
                ("autopista doctor ricardo balbin", ["autopista buenos aires la plata", "au buenos aires la plata",
                                                     "autopista la plata buenos aires", "autopista balbin"]),
                ("acceso norte", ["panamericana", "autopista panamericana", "au panamericana"]),
                ("autopista doctor luis dellepiane", ["autopista dellepiane", "au dellepiane"]),
                ("luis dellepiane", ["autopista dellepiane", "au dellepiane"]),
                ("hector jose campora", ["autopista campora", "au campora"]),
                ("arturo illia", ["autopista illia", "au illia"]),
                ("buen ayre", ["camino del buen ayre", "autopista del buen ayre"]),
                ("general paz", ["general paz", "gral paz", "av general paz", "avenida general paz", "av gral paz"])]}
MAX = 4000
CERCA_KM = 15.0  # estimado: el indice trae 5 km para Quilmes, que es mucho mas grande
FRENO = 0.10  # si un pais queda con menos de esta parte de ciudades con vias, algo salio mal: no se guarda


def norm(s):
    d = unicodedata.normalize("NFD", s or "")
    d = "".join(ch for ch in d if not unicodedata.category(ch).startswith("M"))
    return re.sub(r"[^a-z0-9]+", " ", d.lower()).strip()


def rapida_por_nombre(n):
    p = n.split()
    return bool(p) and (p[0] in TIPOS or any((" " + a + " ") in (" " + n + " ") for a in ADENTRO))


def formas(nombre):
    """El nombre completo y sus abreviaturas. Nunca suelto: "autopista 25 de mayo" no puede marcar la calle 25 de mayo."""
    n = norm(nombre)
    if len(n) < 5 or " " not in n:
        return {n} if n in ("rodoanel", "panamericana", "circunvalacion") else set()
    out = {n}
    if n.startswith("avenida "):
        out.add("av " + n[8:])
    if n.startswith("autopista "):
        out.update(("au " + n[10:], "autop " + n[10:]))
    if n.startswith("rodovia "):
        out.add("rod " + n[8:])
    for v in list(out):
        a = " " + v + " "
        for largo, corto in ABREV:
            a = a.replace(" " + largo + " ", " " + corto + " ")
        out.add(a.strip())
    return out


def por_numero(pais, ref):
    """"RN2;RP36" -> ruta 2, ruta nacional 2, rn2... Sin prefijo claro no se usa."""
    out = set()
    for r in re.split(r"[;,/]", ref or ""):
        m = re.match(r"^\s*([A-Za-z]{1,4})[\s\-.]*0*(\d{1,4})\s*[A-Za-z]?\s*$", r)
        if not m:
            continue
        red, num = m.group(1).upper(), m.group(2)
        if pais == "AR" and red in ("RN", "RP"):
            largo = "nacional" if red == "RN" else "provincial"
            out.update((f"ruta {num}", f"ruta {largo} {num}", f"{red.lower()} {num}", f"{red.lower()}{num}"))
            if num == "2" and red == "RN":
                out.update(("autovia 2", "autovia ruta 2"))
        elif pais == "PY" and red in ("PY", "RN", "R", "D"):
            if red != "D":
                out.update((f"ruta {num}", f"ruta nacional {num}", f"ruta py{int(num):02d}", f"py{int(num):02d}"))
        elif pais == "BR" and len(red) == 2 or pais == "BR" and red in ("SPA", "PRC", "BRS"):
            out.update((f"{red.lower()} {num}", f"{red.lower()}{num}"))
            if len(num) < 3:
                out.update((f"{red.lower()} {int(num):03d}", f"{red.lower()}{int(num):03d}"))
        elif pais == "MX" and red == "MEX":
            out.update((f"carretera federal {num}", f"carretera {num}", f"carr federal {num}", f"mex {num}"))
    return {x for x in out if len(x) >= 5}


def maxima(t):
    m = re.match(r"\s*(\d+)", t or "")
    return int(m.group(1)) if m else 0


def nombres_de(pais, tags):
    hw = tags.get("highway")
    if hw not in ("motorway", "trunk"):
        return set()
    out = set()
    rapida = hw == "motorway" or maxima(tags.get("maxspeed")) >= 80
    if pais != "MX":
        for k in ("name", "alt_name", "official_name", "short_name"):
            for x in re.split(r"[;/]", tags.get(k) or ""):
                if x.strip() and (rapida or rapida_por_nombre(norm(x))):
                    out |= formas(x)
        for busca, otras in ALIAS.get(pais, []):
            if any(busca in v for v in out):
                out.update(otras)
    # El numero vale si el tramo es ruta de verdad: una avenida con numero de ruta encima no.
    n = norm(tags.get("name") or "")
    if rapida or not n or rapida_por_nombre(n):
        out |= por_numero(pais, tags.get("ref"))
    return out


def km(la1, lo1, la2, lo2):
    x = math.radians(lo2 - lo1) * math.cos(math.radians((la1 + la2) / 2))
    return 6371.0 * math.hypot(x, math.radians(la2 - la1))


def ciudades(pais):
    with open(f"datos/osm/{pais}/_indice.json", encoding="utf-8") as fh:
        cs = json.load(fh)["lista"]
    # Los partidos de la primera lista (Lanus, La Matanza, Almirante Brown...) no estan en el indice del pais.
    estan = {c["s"] for c in cs}
    try:
        import osm_ciudades
        for nombre, p, la, lo in osm_ciudades.CIUDADES:
            s = osm_ciudades.slug(nombre)
            if p == pais and s not in estan and os.path.exists(f"datos/osm/{pais}/{s}.json"):
                cs.append({"n": nombre, "s": s, "la": la, "lo": lo})
    except Exception as e:
        print("sin osm_ciudades:", e, flush=True)
    return cs


def aplicar(pais):
    ruta = f"fuentes/vias/{pais}.json"
    if not os.path.exists(ruta):
        return 0
    with open(ruta, encoding="utf-8") as fh:
        guardado = json.load(fh)["ciudades"]
    cambios = 0
    for f in sorted(os.listdir(f"datos/osm/{pais}")):
        if not f.endswith(".json") or f.startswith(("_", "esc_", "cal_")):
            continue
        r = f"datos/osm/{pais}/{f}"
        with open(r, encoding="utf-8") as fh:
            j = json.load(fh)
        if "vias" not in j:
            continue
        s = f[:-5]
        nuevas = set(guardado.get(s, []))
        viejas = j["vias"]
        if pais == "MX":
            nuevas |= set(viejas)
        elif s not in guardado:
            # Ciudad que no esta en el indice del pais: se deja solo lo que por su nombre es rapido.
            nuevas = {v for v in viejas if rapida_por_nombre(v)}
        nuevas = sorted(nuevas)[:MAX]
        if nuevas != viejas:
            j["vias"] = nuevas
            with open(r, "w", encoding="utf-8") as fh:
                json.dump(j, fh, ensure_ascii=False, separators=(",", ":"))
            cambios += 1
    print(pais, "archivos cambiados:", cambios, flush=True)
    return cambios


def armar(pais, pbf):
    import osmium

    chico = pbf + ".vias.pbf"
    subprocess.run(["osmium", "tags-filter", "--overwrite", "-o", chico, pbf, "w/highway=motorway,trunk"], check=True)
    cs = ciudades(pais)
    celdas = {}
    for i, c in enumerate(cs):
        for y in range(int(math.floor(c["la"] * 2)) - 1, int(math.floor(c["la"] * 2)) + 2):
            for x in range(int(math.floor(c["lo"] * 2)) - 1, int(math.floor(c["lo"] * 2)) + 2):
                celdas.setdefault((y, x), []).append(i)
    res = [set() for _ in cs]

    class H(osmium.SimpleHandler):
        def way(self, w):
            tags = {t.k: t.v for t in w.tags}
            ns = nombres_de(pais, tags)
            if not ns:
                return
            # Una via rapida cruza varias ciudades: va a todas las que tienen el tramo adentro de su radio.
            vistos = set()
            n = len(w.nodes)
            for k in {0, n // 4, n // 2, 3 * n // 4, n - 1}:
                lc = w.nodes[k].location
                if not lc.valid():
                    continue
                for i in celdas.get((int(math.floor(lc.lat * 2)), int(math.floor(lc.lon * 2))), []):
                    if i in vistos:
                        continue
                    c = cs[i]
                    if km(lc.lat, lc.lon, c["la"], c["lo"]) <= max(c.get("radio_km", 0.0), CERCA_KM):
                        vistos.add(i)
                        res[i] |= ns

    H().apply_file(chico, locations=True, idx="flex_mem")
    con = sum(1 for r in res if r)
    print(pais, "ciudades:", len(cs), "con vias rapidas:", con, flush=True)
    if con < len(cs) * FRENO:
        print("quedaron muy pocas: no se guarda nada")
        sys.exit(1)
    os.makedirs("fuentes/vias", exist_ok=True)
    with open(f"fuentes/vias/{pais}.json", "w", encoding="utf-8") as fh:
        json.dump({"pais": pais, "fuente": "OpenStreetMap (ODbL)",
                   "ciudades": {c["s"]: sorted(r) for c, r in zip(cs, res)}}, fh, ensure_ascii=False,
                  separators=(",", ":"))
    aplicar(pais)


if __name__ == "__main__":
    if sys.argv[1] == "armar":
        armar(sys.argv[2], sys.argv[3])
    else:
        for p in ("AR", "PY", "BR", "MX"):
            aplicar(p)
