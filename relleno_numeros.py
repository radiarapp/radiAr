#!/usr/bin/env python3
"""radiAr Mexico: a las escuelas y boliches sin numero les pone el del negocio vecino de la MISMA calle
(a 80 m o menos), con todos los negocios del DENUE. Numero estimado (marca "he": 1). Prueba: acierta 9 de 10.
Va despues de mexico_datos.py y antes de pulir_mx.py."""
import collections, csv, io, json, math, re, sys, time, unicodedata, urllib.request, zipfile

DENUE = "https://www.inegi.org.mx/contenidos/masiva/denue/denue_%s_csv.zip"
ESC = "datos/escuelas/MX/"
BOL = "datos/boliches/boliches_MX.json"
TOPE_M = 80


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def calle(v):
    p = norm(v).split()
    while len(p) > 1 and p[0] in ("av", "avenida", "calle", "calzada", "blvd", "boulevard", "bulevar", "privada", "cerrada", "andador", "prolongacion"):
        p.pop(0)
    return " ".join(p) or None


def altura(v):
    m = re.match(r"\s*(\d{1,5})", str(v or ""))
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def leer(r):
    with open(r, encoding="utf-8") as f:
        return json.load(f)


def guardar(r, d):
    with open(r, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))


def bajar(url, intentos=3):
    for _ in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (radiAr datos abiertos)"})
            with urllib.request.urlopen(req, timeout=900) as r:
                d = r.read()
            if d[:2] == b"PK":
                return d
            return None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
        except Exception as e:
            print("fallo", url, str(e)[:100], flush=True)
        time.sleep(30)
    return None


def filas(datos):
    z = zipfile.ZipFile(io.BytesIO(datos))
    n = next(x for x in z.namelist() if "conjunto_de_datos" in x and x.lower().endswith(".csv"))
    with z.open(n) as fh:
        for f in csv.DictReader(io.TextIOWrapper(fh, encoding="latin-1", newline="")):
            yield {norm(k).replace(" ", "_"): x for k, x in f.items() if k}


def celda(la, lo):
    return (int(math.floor(la * 500)), int(math.floor(lo * 500)))  # cuadros de unos 220 m


def main():
    archivos = {z["archivo"]: leer(ESC + z["archivo"]) for z in leer(ESC + "_indice.json")["zonas"]}
    bol = leer(BOL)
    faltan = collections.defaultdict(list)  # (calle, cuadro) -> pendientes
    pend = []

    def anotar(obj, c, escuela):
        if not c or obj.get("h") or not obj.get("la"):
            return
        p = {"o": obj, "c": c, "la": obj["la"], "lo": obj["lo"], "m": TOPE_M + 1, "h": None, "esc": escuela}
        pend.append(p)
        a, b = celda(p["la"], p["lo"])
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                faltan[(c, a + i, b + j)].append(p)

    for d in archivos.values():
        for e in d["escuelas"]:
            anotar(e, calle(e.get("c")), True)
    for b in bol["boliches"]:
        anotar(b, calle(b.get("c")), False)
    print("SIN NUMERO", len(pend), flush=True)

    estados = 0
    for ent in range(1, 33):
        clave = "%02d" % ent
        datos = bajar(DENUE % clave)
        partes = [datos] if datos else [bajar(DENUE % (clave + "_1")), bajar(DENUE % (clave + "_2"))]
        if not all(partes):
            print("sin estado", clave, flush=True)
            continue
        estados += 1
        for p_ in partes:
            for f in filas(p_):
                num = altura(f.get("numero_ext"))
                c = calle(f.get("nom_vial"))
                if not num or not c:
                    continue
                try:
                    la, lo = float(f["latitud"]), float(f["longitud"])
                except (KeyError, ValueError, TypeError):
                    continue
                for p in faltan.get((c,) + celda(la, lo), ()):
                    m = math.hypot((la - p["la"]) * 111000, (lo - p["lo"]) * 111000 * math.cos(math.radians(la)))
                    if m < p["m"]:
                        p["m"], p["h"] = m, num
        print("ESTADO", clave, "resueltos", sum(1 for p in pend if p["h"]), flush=True)
        del partes, datos
    if estados < 25:
        raise SystemExit("solo %d estados: no se guarda nada" % estados)

    for p in pend:
        if p["h"]:
            o = p["o"]
            o["h"], o["he"] = p["h"], 1
            if p["esc"]:
                via = re.sub(r"\s+\d+$", "", o.get("d") or o["c"])
                o["d"] = "%s %d" % (via, p["h"])
    total = 0
    indice = leer(ESC + "_indice.json")
    for z in indice["zonas"]:
        d = archivos[z["archivo"]]
        con = sum(1 for e in d["escuelas"] if e.get("h"))
        d["con_direccion"] = z["con_direccion"] = con
        total += con
        guardar(ESC + z["archivo"], d)
    guardar(ESC + "_indice.json", indice)
    guardar(BOL, bol)
    print("ESCUELAS CON NUMERO", total, "BOLICHES CON NUMERO", sum(1 for b in bol["boliches"] if b.get("h")), flush=True)


if __name__ == "__main__":
    main()
