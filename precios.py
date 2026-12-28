#!/usr/bin/env python3
"""radiAr: precios de los combustibles, una vez por semana (datos/precios/combustibles.json).

27 dic 2026 (el dueno): "siempre es mejor que saques de varios lugares".
Regla: un precio entra solo si dos fuentes coinciden (hasta 8 % de diferencia). Con una sola fuente, entra solo si
casi no cambio (hasta 5 %), o si repite el mismo precio dos semanas seguidas (hasta 25 %). Si no, queda el anterior.
Nunca se inventa un numero.
Todo lo que se vio y lo que se decidio queda escrito en datos/precios/revision.json.
"""
import csv
import html
import io
import json
import os
import re
import statistics as st
import sys
import time
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

SALIDA = os.path.join("datos", "precios", "combustibles.json")
REVISION = os.path.join("datos", "precios", "revision.json")
HOY = datetime.now(timezone(timedelta(hours=-3))).date()
COINCIDE = 1.08
SOLA = 0.05
REPETIDA = 0.25
MINIMO, MAXIMO = 0.6, 1.7

# Lo que trae la app 1.0: contra esto se compara la primera vez.
BASE = {
    "AR": {"nafta_super": 2120, "nafta_premium": 2310, "gnc": 664},
    "BR": {"gasolina_comum": 6.45, "etanol": 4.38, "gnv": 5.23},
    "MX": {"nafta_super": 23.73, "nafta_premium": 28.65},
    "PY": {"nafta_comun": 7190, "nafta_premium": 8690, "diesel": 8685},
}
DECIMALES = {"AR": 0, "PY": 0, "BR": 2, "MX": 2}
avisos = []


def bajar(url, intentos=2, espera=40):
    error = None
    for i in range(intentos):
        try:
            p = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (compatible; radiAr/1.0; +https://radiarapp.github.io/radiAr/)",
                "Accept": "*/*", "Accept-Language": "es,pt;q=0.8,en;q=0.5"})
            with urllib.request.urlopen(p, timeout=espera) as r:
                return r.read()
        except Exception as e:
            error = e
            time.sleep(4 * (i + 1))
    raise error


def texto(b):
    t = b.decode("utf-8", "replace")
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))


def llano(s):
    s = unicodedata.normalize("NFD", str(s or ""))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower().strip()


def miles(s):
    return float(s.replace(".", "").replace(",", "."))


# ---------------- Argentina ----------------

def ar_surtidores():
    """Surtidores.com.ar: YPF en la Ciudad de Buenos Aires, ultimo mes cargado de este ano."""
    t = bajar("https://surtidores.com.ar/precios/").decode("utf-8", "replace")
    for tabla in re.findall(r"(?is)<table.*?</table>", t):
        filas = [[texto(c.encode()).strip() for c in re.findall(r"(?is)<t[dh][^>]*>(.*?)</t[dh]>", f)]
                 for f in re.findall(r"(?is)<tr.*?</tr>", tabla)]
        filas = [f for f in filas if f]
        if not filas or str(HOY.year) not in filas[0][0]:
            continue
        r = {}
        for f in filas[1:]:
            k = {"super": "nafta_super", "premium": "nafta_premium"}.get(llano(f[0]))
            vals = [miles(x) for x in f[1:13] if re.fullmatch(r"[\d.,]+", x)]
            # Si el ultimo mes cargado es viejo, no sirve.
            if k and vals and len(vals) >= HOY.month - 1:
                r[k] = vals[-1]
        return r
    raise ValueError("sin la tabla de este ano")


def ar_energia():
    """Secretaria de Energia, precios vigentes: mediana de lo informado en los ultimos 60 dias (CABA y Buenos Aires)."""
    url = ("http://datos.energia.gob.ar/dataset/1c181390-5045-475e-94dc-410429be4b17/resource/"
           "80ac25de-a44a-4445-9215-090cf55cfda5/download/precios-en-surtidor-resolucin-3142016.csv")
    filas = csv.DictReader(io.StringIO(bajar(url, 1, 20).decode("utf-8", "replace")))
    vistos = {}
    for f in filas:
        prov = llano(f.get("provincia"))
        if prov not in ("buenos aires", "capital federal", "caba", "ciudad autonoma de buenos aires"):
            continue
        prod = llano(f.get("producto"))
        k = ("nafta_super" if "nafta" in prod and "super" in prod else
             "nafta_premium" if "nafta" in prod and "premium" in prod else "gnc" if "gnc" in prod else None)
        if not k:
            continue
        m = re.match(r"(\d{4})-(\d\d)-(\d\d)", f.get("fecha_vigencia") or "")
        if m:
            d = date(*map(int, m.groups()))
        else:
            m = re.match(r"(\d\d?)/(\d\d?)/(\d{4})", f.get("fecha_vigencia") or "")
            if not m:
                continue
            d = date(int(m[3]), int(m[2]), int(m[1]))
        if not (HOY - timedelta(days=60) <= d <= HOY):
            continue
        try:
            v = float(f["precio"])
        except Exception:
            continue
        if v > 0:
            vistos.setdefault(k, {}).setdefault((f.get("idempresa"), f.get("direccion")), []).append(v)
    r = {}
    for k, est in vistos.items():
        avisos.append("AR energia %s: %d estaciones" % (k, len(est)))
        if len(est) >= 15:
            r[k] = round(st.median(st.mean(v) for v in est.values()))
    return r


# ---------------- Brasil ----------------

def anp_libros():
    base = ("https://www.gov.br/anp/pt-br/assuntos/precos-e-defesa-da-concorrencia/precos/"
            "levantamento-de-precos-de-combustiveis-ultimas-semanas-pesquisadas")
    t = bajar(base).decode("utf-8", "replace")
    r = {}
    for tipo in ("resumo_semanal_lpc", "revendas_lpc"):
        links = re.findall(r'href="([^"]*' + tipo + r'[^"]*\.xlsx)"', t)
        fechados = []
        for u in links:
            f = re.findall(r"(\d{4})[_-](\d\d)[_-](\d\d)", u.rsplit("/", 1)[-1])
            if len(f) >= 2:
                fechados.append((date(*map(int, f[1])), html.unescape(u)))
        if fechados:
            r[tipo] = max(fechados)
    return r


def filas_xlsx(datos, hoja=None):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    if hoja:
        ws = next(w for w in wb.worksheets if hoja in llano(w.title))
    cab = None
    for fila in ws.iter_rows(values_only=True):
        if cab is None:
            c = [llano(x) for x in fila]
            if any(x.startswith("produto") for x in c) and any("revenda" in x and "preco" in x for x in c):
                cab = c
            continue
        yield cab, fila


def producto_br(s):
    p = llano(s)
    return ("gasolina_comum" if p in ("gasolina comum", "gasolina c comum", "gasolina") else
            "etanol" if p.startswith("etanol") else "gnv" if p.startswith("gnv") else None)


def precio_col(cab):
    for i, c in enumerate(cab):
        if c.startswith("preco medio revenda") or c.startswith("preco de revenda") or c == "preco revenda":
            return i
    raise ValueError("sin columna de precio")


def br_resumo(libros):
    """ANP: promedio nacional de la semana. GNV: promedio por ciudad (decision del dueno, 23/12)."""
    d = bajar(libros["resumo_semanal_lpc"][1])
    r = {}
    for cab, f in filas_xlsx(d, "brasil"):
        k = producto_br(f[next(i for i, c in enumerate(cab) if c.startswith("produto"))])
        if k in ("gasolina_comum", "etanol") and k not in r:
            r[k] = float(f[precio_col(cab)])
    v = []
    for cab, f in filas_xlsx(d, "municipio"):
        if producto_br(f[next(i for i, c in enumerate(cab) if c.startswith("produto"))]) == "gnv":
            v.append(float(f[precio_col(cab)]))
    avisos.append("BR gnv: %d ciudades" % len(v))
    if len(v) >= 20:
        r["gnv"] = st.mean(v)
    return r


def br_revendas(libros):
    """ANP, puesto por puesto: la cuenta hecha por nosotros, para controlar la planilla de promedios."""
    por, ciud = {}, {}
    for cab, f in filas_xlsx(bajar(libros["revendas_lpc"][1])):
        k = producto_br(f[next(i for i, c in enumerate(cab) if c.startswith("produto"))])
        try:
            v = float(str(f[precio_col(cab)]).replace(",", "."))
        except Exception:
            continue
        if not k:
            continue
        por.setdefault(k, []).append(v)
        if k == "gnv":
            m = next((i for i, c in enumerate(cab) if c.startswith("municipio")), None)
            if m is not None:
                ciud.setdefault((f[m], ), []).append(v)
    r = {k: st.mean(v) for k, v in por.items() if k != "gnv" and len(v) >= 200}
    if len(ciud) >= 20:
        r["gnv"] = st.mean(st.mean(v) for v in ciud.values())
    return r


# ---------------- Mexico ----------------

def mx_cne():
    """CNE: precio que informa cada estacion del pais."""
    raiz = ET.fromstring(bajar("https://publicacionexterna.azurewebsites.net/publicaciones/prices"))
    v = {"regular": [], "premium": []}
    for g in raiz.iter("gas_price"):
        t = llano(g.get("type"))
        try:
            p = float(g.text)
        except Exception:
            continue
        if t in v and 15 <= p <= 45:
            v[t].append(p)
    avisos.append("MX cne: %d regular, %d premium" % (len(v["regular"]), len(v["premium"])))
    r = {}
    if len(v["regular"]) >= 5000:
        r["nafta_super"] = st.mean(v["regular"])
    if len(v["premium"]) >= 5000:
        r["nafta_premium"] = st.mean(v["premium"])
    return r


def mx_litro():
    """litro.mx: promedio nacional que publica con datos de la CNE."""
    t = texto(bajar("https://litro.mx/"))
    r = {}
    a = re.search(r"regular[^$]{0,60}\$\s?(\d\d\.\d+)", t, re.I)
    b = re.search(r"premium[^$]{0,60}\$\s?(\d\d\.\d+)", t, re.I)
    if a:
        r["nafta_super"] = float(a[1])
    if b:
        r["nafta_premium"] = float(b[1])
    return r


# ---------------- Paraguay ----------------

def py_petropar():
    """Petropar: su propia lista de precios vigentes."""
    t = texto(bajar("https://www.petropar.gov.py/", 1, 20))
    r = {}
    for k, n in (("nafta_comun", r"Oikoite\s*93"), ("nafta_premium", r"Aratir[ií]\s*97"), ("diesel", r"Di[eé]sel\s*Por[aã]")):
        m = re.search(n + r"[^\d]{0,12}(\d{1,2}\.\d{3})", t, re.I)
        if m:
            r[k] = miles(m[1])
    return r


def py_fulltanque():
    """FullTanque: precio de lista por emblema, renglon de Petropar."""
    t = texto(bajar("https://fulltanque.net/precios"))
    m = re.search(r"Petropar((?:[^\d]{1,14}\d{1,2}\.\d{3}){5})", t)
    if not m:
        raise ValueError("sin el renglon de Petropar")
    v = [miles(x) for x in re.findall(r"\d{1,2}\.\d{3}", m[1])]
    return {"nafta_comun": v[1], "nafta_premium": v[2], "diesel": v[3]}


# ---------------- decision ----------------

def decidir(viejo, vistos, antes=None):
    """vistos: lista (fuente, precio) por orden de confianza. antes: lo visto la semana pasada."""
    buenos = [(n, v) for n, v in vistos if v and viejo * MINIMO <= v <= viejo * MAXIMO]
    for i, (n, v) in enumerate(buenos):
        for n2, v2 in buenos[i + 1:]:
            if max(v, v2) / min(v, v2) <= COINCIDE:
                return v, "coinciden %s y %s" % (n, n2)
    if len(buenos) == 1 and abs(buenos[0][1] / viejo - 1) <= SOLA:
        return buenos[0][1], "una sola fuente (%s), casi sin cambio" % buenos[0][0]
    if len(buenos) == 1 and abs(buenos[0][1] / viejo - 1) <= REPETIDA:
        n, v = buenos[0]
        previo = (antes or {}).get(n)
        if previo and abs(v / previo - 1) <= 0.01:
            return v, "una sola fuente (%s), repetido dos semanas" % n
    if not buenos:
        return None, "sin fuentes validas"
    return None, "las fuentes no coinciden" if len(buenos) > 1 else "una sola fuente y cambio mucho"


def main():
    anterior = {}
    try:
        with open(SALIDA, encoding="utf-8") as f:
            anterior = json.load(f)["paises"]
    except Exception:
        pass
    antes = {}
    try:
        with open(REVISION, encoding="utf-8") as f:
            r = json.load(f)
        # Solo vale lo visto hace cinco dias o mas: correrlo dos veces el mismo dia no cuenta como dos semanas.
        if (HOY - date(*map(int, r["generado"][:10].split("-")))).days >= 5:
            antes = r["revision"]
    except Exception:
        pass
    libros = {}
    try:
        libros = anp_libros()
    except Exception as e:
        avisos.append("BR anp pagina: %r" % e)
    fuentes = {
        "AR": [("Surtidores.com.ar, YPF CABA", ar_surtidores), ("Secretaria de Energia", ar_energia)],
        "BR": [("ANP, resumen semanal", lambda: br_resumo(libros)), ("ANP, por puesto", lambda: br_revendas(libros))],
        "MX": [("CNE", mx_cne), ("litro.mx", mx_litro)],
        "PY": [("Petropar", py_petropar), ("FullTanque", py_fulltanque)],
    }
    paises, revision = {}, {}
    for p, lista in fuentes.items():
        datos = []
        for nombre, fn in lista:
            try:
                datos.append((nombre, fn()))
            except Exception as e:
                avisos.append("%s %s: %s" % (p, nombre, repr(e)[:160]))
        paises[p], revision[p] = {}, {}
        dia = str(HOY)
        if p == "BR" and "resumo_semanal_lpc" in libros:
            dia = str(min(HOY, libros["resumo_semanal_lpc"][0]))
        for k, base in BASE[p].items():
            ant = anterior.get(p, {}).get(k)
            vistos = [(n, d[k]) for n, d in datos if d.get(k)]
            v, motivo = decidir(ant["precio"] if ant else base, vistos,
                                antes.get(p, {}).get(k, {}).get("vistos"))
            revision[p][k] = {"vistos": {n: round(x, 3) for n, x in vistos}, "decision": motivo}
            if v is not None:
                v = round(v, DECIMALES[p])
                paises[p][k] = {"precio": int(v) if DECIMALES[p] == 0 else v, "fecha": dia, "fuente": motivo, "estimacion": True}
                revision[p][k]["precio"] = paises[p][k]["precio"]
            elif ant:
                paises[p][k] = ant
                revision[p][k]["precio"] = "queda el anterior: %s" % ant["precio"]
    os.makedirs(os.path.dirname(SALIDA), exist_ok=True)
    gen = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump({"schema_version": 1, "generado": gen, "paises": paises}, f, ensure_ascii=False, indent=1)
    with open(REVISION, "w", encoding="utf-8") as f:
        json.dump({"generado": gen, "revision": revision, "avisos": avisos}, f, ensure_ascii=False, indent=1)
    print(json.dumps({"revision": revision, "avisos": avisos}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
