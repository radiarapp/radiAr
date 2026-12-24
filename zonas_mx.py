# Zonas de riesgo de Ciudad de Mexico: manchas chicas a partir de denuncias oficiales (FGJ).
# Sin librerias. Solo coordenadas y colonia: ningun dato de personas.
import csv, io, json, math, sys, urllib.request, datetime as dt, unicodedata, collections, zipfile, tempfile, shutil

API = "https://datos.cdmx.gob.mx/api/3/action/package_show?id=carpetas-de-investigacion-fgj-de-la-ciudad-de-mexico"
SALIDA = "datos/zonas/zona_alerta_MX.json"
# Copia publica del mismo archivo oficial (la usa hoyodecrimen.com): el portal de la ciudad corta las bajadas.
ESPEJO = "https://d.diegovalle.net/hoyodecrimen/carpetasFGJ_acumulado_2025_01.csv.zip"
RADIO = 40.0      # mancha de 100 m como maximo
BORDE = 10.0
MINIMO = 4        # denuncias en la misma mancha, ultimos 24 meses


def norm(s):
    return unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode().upper()


def sirve(delito):
    d = norm(delito)
    if "ROBO" not in d:
        return False
    if "CASA HABITACION" in d or "SIN VIOLENCIA" in d or "NEGOCIO" in d:
        return False
    if any(k in d for k in ("REPARTIDOR", "TRANSPORTISTA", "CONDUCTOR", "CHOFER")):
        return True
    if "CON VIOLENCIA" not in d and "C/V" not in d:
        return False
    return any(k in d for k in ("VEHICULO", "MOTOCICLETA", "TRANSEUNTE", "PASAJERO", "TAXI", "OBJETOS"))


def abrir(url):
    req = urllib.request.Request(url, headers={"User-Agent": "radiAr (datos abiertos)"})
    return urllib.request.urlopen(req, timeout=600)


def recursos():
    with abrir(API) as r:
        res = json.load(r)["result"]["resources"]
    csvs = [x for x in res if x.get("format", "").upper() == "CSV" and "diccionario" not in x.get("name", "").lower()]
    for x in csvs:
        print("recurso:", x.get("name"), x.get("url"), flush=True)
    return csvs


def lineas(url):
    with abrir(url) as r:
        if not url.endswith(".zip"):
            yield r
            return
        tmp = tempfile.TemporaryFile()
        shutil.copyfileobj(r, tmp)
    with zipfile.ZipFile(tmp) as z:
        nombre = max(z.infolist(), key=lambda i: i.file_size)
        with z.open(nombre) as f:
            yield f


def filas(url):
    for r in lineas(url):
        txt = io.TextIOWrapper(r, encoding="utf-8", errors="replace", newline="")
        for f in csv.DictReader(txt):
            yield {norm(k).lower().strip(): v for k, v in f.items() if k}


def puntos(fuentes):
    vistos, sal = set(), []
    for url in fuentes:
        try:
            for f in filas(url):
                if not sirve(f.get("delito")):
                    continue
                fecha = (f.get("fecha_hecho") or f.get("fecha_hechos") or "")[:10]
                try:
                    dia = dt.date.fromisoformat(fecha)
                    la, lo = float(f.get("latitud")), float(f.get("longitud"))
                except (TypeError, ValueError):
                    continue
                if not (19.0 < la < 19.7 and -99.4 < lo < -98.9):
                    continue
                clave = (f.get("delito"), fecha, f.get("hora_hecho"), la, lo)
                if clave in vistos:
                    continue
                vistos.add(clave)
                col = f.get("colonia_catalogo") or f.get("colonia_datos") or f.get("colonia_hecho") or f.get("colonia") or ""
                sal.append((dia, la, lo, col.strip()))
        except Exception as e:
            print("no se pudo leer", url, e, flush=True)
    return sal


def contorno(pts):
    pts = sorted(set(pts))
    def cruz(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    borde = []
    for x, y in pts:
        for k in range(12):
            a = math.pi * k / 6
            borde.append((x + BORDE * math.cos(a), y + BORDE * math.sin(a)))
    borde.sort()
    bajo, alto = [], []
    for p in borde:
        while len(bajo) >= 2 and cruz(bajo[-2], bajo[-1], p) <= 0:
            bajo.pop()
        bajo.append(p)
    for p in reversed(borde):
        while len(alto) >= 2 and cruz(alto[-2], alto[-1], p) <= 0:
            alto.pop()
        alto.append(p)
    return bajo[:-1] + alto[:-1]


def manchas(datos):
    if not datos:
        return []
    fin = max(d[0] for d in datos)
    desde = fin - dt.timedelta(days=730)
    datos = [d for d in datos if d[0] >= desde]
    ky = 111320.0
    kx = ky * math.cos(math.radians(19.4))
    xy = [(d[2] * kx, d[1] * ky, d[3]) for d in datos]
    grilla = collections.defaultdict(list)
    for i, p in enumerate(xy):
        grilla[(int(p[0] // RADIO), int(p[1] // RADIO))].append(i)

    def cerca(i, libres):
        x, y = xy[i][0], xy[i][1]
        cx, cy = int(x // RADIO), int(y // RADIO)
        return [j for a in (-1, 0, 1) for b in (-1, 0, 1) for j in grilla.get((cx + a, cy + b), ())
                if j in libres and math.hypot(xy[j][0] - x, xy[j][1] - y) <= RADIO]

    libres = set(range(len(xy)))
    orden = sorted(libres, key=lambda i: (-len(cerca(i, libres)), i))
    sal, centros = [], []
    for i in orden:
        if i not in libres:
            continue
        g = cerca(i, libres)
        if len(g) < MINIMO:
            continue
        libres.difference_update(g)
        x, y = xy[i][0], xy[i][1]
        if any(math.hypot(x - a, y - b) < RADIO for a, b in centros):
            continue
        centros.append((x, y))
        anillo = contorno([(xy[j][0], xy[j][1]) for j in g])
        poly = []
        for px, py in anillo:
            poly += [round(py / ky, 5), round(px / kx, 5)]
        col = collections.Counter(xy[j][2] for j in g if xy[j][2]).most_common(1)
        col = col[0][0].title() if col else "sin colonia"
        r = max(math.hypot(a - x, b - y) for a, b in anillo)
        sal.append({"zona": "cdmx: %s %d" % (col, len(sal) + 1), "ciudad": "ciudad de mexico", "claves": [],
                    "fuente": "FGJ CDMX, carpetas de investigacion (robo con violencia), %s a %s" % (desde, fin),
                    "fuente_tipo": "oficial", "estimado": True, "hechos": len(g),
                    "centro": [round(y / ky, 5), round(x / kx, 5)], "r": int(r) + 1, "poly": [poly]})
    return sal


def main():
    datos = puntos([ESPEJO])
    if not datos:
        res = recursos()
        anio = dt.date.today().year
        urls = [x["url"] for x in res if any(str(a) in x.get("name", "") + x["url"] for a in (anio, anio - 1, anio - 2))]
        datos = puntos(urls or [x["url"] for x in res])
    print("denuncias utiles:", len(datos), "hasta", max((d[0] for d in datos), default=None))
    items = manchas(datos)
    print("manchas:", len(items))
    if not items:
        sys.exit("sin manchas: no se guarda nada")
    try:
        items += [i for i in json.load(open(SALIDA, encoding="utf-8"))["items"] if not str(i.get("fuente", "")).startswith("FGJ")]
    except (OSError, ValueError, KeyError):
        pass
    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump({"schema_version": 1, "pais": "MX", "etiqueta": "ZONA ALERTA",
                   "nota": "Manchas de hasta 100 m donde se repiten denuncias de robo con violencia. Ubicacion aproximada (estimado). Dato de lugar, no de personas.",
                   "generado": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                   "items": items}, f, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
