# radiAr Mexico: zonas (CONAPO), escuelas y boliches (INEGI DENUE), inundables. Solo datos de lugares.
import csv, gzip, io, json, os, re, sys, math, time, unicodedata, zipfile, tempfile, datetime as dt, urllib.request

AHORA = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
IMC = "https://repodatos.atdt.gob.mx/CONAPO/indices_marginacion/colonias_imc2020_shp.zip"
DENUE = "https://www.inegi.org.mx/contenidos/masiva/denue/denue_00_%s_csv.zip"
CDMX = "https://raw.githubusercontent.com/mikemagg22-hash/Proyecto-final-inundacion-cdmx/main/data/encharcamientos.geojson"


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def bajar(url, intentos=3):
    for i in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (radiAr datos abiertos)"})
            with urllib.request.urlopen(req, timeout=900) as r:
                return r.read()
        except Exception as e:
            print("fallo", url, str(e)[:100], flush=True)
            time.sleep(30)
    return None


def guardar(ruta, obj):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def leer(ruta, clave):
    try:
        return json.load(open(ruta, encoding="utf-8")).get(clave, [])
    except Exception:
        return []


def publicar_zonas(items):
    ruta = "datos/zonas/zona_alerta_MX.json"
    items += [i for i in leer(ruta, "items") if str(i.get("fuente", "")).startswith("FGJ")]
    guardar(ruta, {"schema_version": 1, "pais": "MX", "etiqueta": "ZONA ALERTA", "generado": AHORA,
                   "nota": "Colonias chicas (hasta 30 ha) con marginacion alta o muy alta (CONAPO 2020). El riesgo es estimado. Dato de ubicacion, no un juicio sobre las personas.",
                   "items": items})
    print("ZONAS", len(items), flush=True)


def zonas():
    # Copia ya recortada del archivo de CONAPO (el servidor oficial no deja bajarlo desde GitHub).
    local = "fuentes/marginacion_MX.json.gz"
    if os.path.exists(local):
        with gzip.open(local, "rt", encoding="utf-8") as f:
            return publicar_zonas(json.load(f))
    import shapefile, pyproj, shapely.geometry as G
    from shapely.ops import transform
    z = zipfile.ZipFile(io.BytesIO(bajar(IMC)))
    d = tempfile.mkdtemp()
    base = None
    for n in z.namelist():
        ext = n.rsplit(".", 1)[-1].lower()
        if ext in ("shp", "shx", "dbf", "prj"):
            open(os.path.join(d, "c." + ext), "wb").write(z.read(n))
            base = os.path.join(d, "c")
    r = shapefile.Reader(base, encoding="utf-8", encodingErrors="replace")
    tr = pyproj.Transformer.from_crs(open(base + ".prj").read(), 4326, always_xy=True).transform
    items = []
    for sr in r.iterShapeRecords():
        a = sr.record.as_dict()
        if a["GM_2020"] not in ("Muy alto", "Alto"):
            continue
        s = G.shape(sr.shape.__geo_interface__)
        if s.area > 30e4:  # 30 hectareas: nunca barrios enteros
            continue
        s = s.simplify(12)
        partes = [p for p in getattr(s, "geoms", [s]) if len(p.exterior.coords) >= 4]
        if not partes:
            continue
        polys = []
        for p in partes:
            g = transform(tr, p.exterior)
            polys.append([v for lo, la in g.coords for v in (round(la, 5), round(lo, 5))])
        c = transform(tr, s.representative_point())
        ciudad = "ciudad de mexico" if a["NOM_ENT"] == "Ciudad de México" else norm(a["NOM_MUN"])
        items.append({"zona": "%s: %s %d" % (ciudad, str(a["COLONIA"]).title(), len(items) + 1), "ciudad": ciudad,
                      "claves": [], "fuente": "CONAPO, marginacion urbana por colonia 2020 (grado %s)" % a["GM_2020"].lower(),
                      "fuente_tipo": "oficial", "estimado": True,
                      "centro": [round(c.y, 5), round(c.x, 5)], "poly": polys})
    if len(items) < 1000:
        raise RuntimeError("pocas zonas: %d" % len(items))
    publicar_zonas(items)


def denue(sector):
    partes = [sector] if bajar_ok(DENUE % sector) else [sector + "_1", sector + "_2"]
    for p in partes:
        datos = bajar(DENUE % p)
        if not datos or datos[:2] != b"PK":
            raise RuntimeError("DENUE no disponible " + p)
        z = zipfile.ZipFile(io.BytesIO(datos))
        n = next(x for x in z.namelist() if "conjunto_de_datos" in x and x.lower().endswith(".csv"))
        with z.open(n) as fh:
            filas = csv.DictReader(io.TextIOWrapper(fh, encoding="latin-1", newline=""))
            print("columnas", n, filas.fieldnames, flush=True)
            for f in filas:
                yield {norm(k).replace(" ", "_"): x for k, x in f.items() if k}


def bajar_ok(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-1"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read(2) == b"PK"
    except Exception as e:
        print("sin archivo unico", url, str(e)[:80], flush=True)
        return False


def punto(f):
    try:
        return round(float(f["latitud"]), 6), round(float(f["longitud"]), 6)
    except (KeyError, ValueError, TypeError):
        return None


def altura(v):
    m = re.match(r"\s*(\d{1,5})", str(v or ""))
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def calle(v):
    p = norm(v).split()
    while len(p) > 1 and p[0] in ("av", "avenida", "calle", "calzada", "blvd", "boulevard", "bulevar", "privada", "cerrada", "andador", "prolongacion"):
        p.pop(0)
    return " ".join(p) or None


def escuelas():
    lista = []
    for f in denue("61"):
        p = punto(f)
        if not p or not str(f.get("codigo_act", "")).startswith("6111"):
            continue
        num = altura(f.get("numero_ext"))
        via = (f.get("nom_vial") or "").strip()
        lista.append({"n": f.get("nom_estab"), "d": (via + (" %d" % num if num else "")) or None, "c": calle(via),
                      "h": num, "l": f.get("localidad") or None, "m": f.get("municipio"), "v": None,
                      "la": p[0], "lo": p[1], "_e": f.get("entidad")})
    if len(lista) < 10000:
        raise RuntimeError("pocas escuelas: %d" % len(lista))
    estados = {}
    for e in lista:
        estados.setdefault(norm(e["m"]), set()).add(e["_e"])
    grupos = {}
    for e in lista:
        ent = e.pop("_e")
        zona = e["m"] + (" " + ent if len(estados[norm(e["m"])]) > 1 else "")
        e["m"] = zona
        grupos.setdefault(zona, []).append(e)
    fuente = "INEGI, Directorio Estadistico Nacional de Unidades Economicas (DENUE)"
    indice = []
    for zona in sorted(grupos):
        g = grupos[zona]
        archivo = norm(zona).replace(" ", "_") + ".json"
        con = sum(1 for e in g if e["d"])
        guardar("datos/escuelas/MX/" + archivo, {"schema_version": 1, "pais": "MX", "zona": zona, "generado": AHORA,
                "fuente": fuente, "fuente_tipo": "oficial", "total": len(g), "con_direccion": con,
                "claves": {"n": "nombre", "d": "direccion", "c": "calle normalizada", "h": "altura", "l": "localidad",
                           "m": "municipio o zona", "v": "nivel", "la": "latitud", "lo": "longitud"},
                "escuelas": g})
        indice.append({"zona": zona, "archivo": archivo, "total": len(g), "con_direccion": con})
    guardar("datos/escuelas/MX/_indice.json", {"schema_version": 1, "pais": "MX", "generado": AHORA, "fuente": fuente, "zonas": indice})
    print("ESCUELAS", len(lista), "municipios", len(indice), flush=True)


def boliches():
    ruta = "datos/boliches/boliches_MX.json"
    lista = leer(ruta, "boliches")
    vistos = {(round(b["la"], 3), round(b["lo"], 3)) for b in lista}
    for f in denue("72"):
        p = punto(f)
        codigo = str(f.get("codigo_act"))
        antro = codigo == "722412" and re.search(r"\b(antro|disco|discoteca|discotheque|night ?club|club nocturno)\b", norm(f.get("nom_estab")))
        if not p or (codigo != "722411" and not antro):
            continue
        k = (round(p[0], 3), round(p[1], 3))
        if k in vistos:
            continue
        vistos.add(k)
        b = {"n": f.get("nom_estab"), "c": (f.get("nom_vial") or "").strip() or None, "h": altura(f.get("numero_ext")),
             "ciudad": f.get("municipio"), "la": p[0], "lo": p[1]}
        lista.append({x: y for x, y in b.items() if y is not None})
    for b in lista:  # "Avenida Coronado" -> "coronado": la oferta escribe "Av." y asi coincide
        if b.get("c"):
            b["c"] = calle(b["c"]) or b["c"]
    guardar(ruta, {"pais": "MX", "t": int(time.time() * 1000), "fuente": "OpenStreetMap (ODbL) e INEGI DENUE", "boliches": lista})
    print("BOLICHES", len(lista), flush=True)


PRENSA = {
    ("guadalajara", "El Informador, 15/5/2026"): "lazaro cardenas|8 de julio;patria|beethoven;mariano otero|felipe zetter;washington|8 de julio;ninos heroes|inglaterra;montevideo|americas",
    ("monterrey", "ABC Noticias, MVS e Infobae, 2026"): "fidel velazquez|copan;ruiz cortines|conchello;conchello|san nicolas;fidel velazquez|barragan;fidel velazquez|bernardo reyes;fidel velazquez|lincoln;constitucion|revolucion;revolucion|chapultepec;eloy cavazos|monterrey;juan ignacio ramon|doctor coss;juan ignacio ramon|zuazua",
    ("puebla", "e-consulta y MAGMA"): "camino real a cholula|zavaleta;esteban de antunano|nino poblano;nino poblano|atlixco",
    ("tijuana", "TV Azteca BC y Jornada BC, 2026"): "internacional|revolucion;via rapida poniente|manuel marquez de leon;once|sanchez taboada;internacional|carranza;tercera|padre kino;agua caliente|sonora;2da|ocampo;insurgentes|rampa alamos;rosas magallon|ensenada;segunda|via rapida poniente;paseo de los heroes|sanchez taboada;ocampo|internacional",
}


def inundables():
    items, vistos = [], set()

    def agregar(ciudad, a, b, fuente):
        a, b = calle(a), calle(b)
        if not a or not b or a == b or min(len(a), len(b)) < 4 or (ciudad, a, b) in vistos:
            return
        vistos.add((ciudad, a, b))
        items.append({"zona": "%s: %s y %s" % (ciudad, a, b), "ciudad": ciudad, "claves": [], "todas": [[a, b]], "fuente": fuente})

    datos = bajar(CDMX)
    for f in json.loads(datos)["features"] if datos else []:
        t = str(f["properties"].get("calle") or "")
        p = re.split(r"\s+(?:ESQ\.?|ESQUINA|Y|CASI|CRUCE CON)\s+", t.upper(), maxsplit=2)
        if len(p) >= 2:
            agregar("ciudad de mexico", p[0], re.sub(r"^(CON|DE)\s+", "", p[1]), "Atlas de Riesgos CDMX, encharcamientos 2016-2018")
    for (ciudad, fuente), texto in PRENSA.items():
        for par in texto.split(";"):
            a, b = par.split("|")
            agregar(ciudad, a, b, fuente)
    guardar("datos/inundables/inundables_MX.json", {"schema_version": 1, "pais": "MX", "etiqueta": "INUNDABLE", "generado": AHORA,
            "nota": "Solo con lluvia muy fuerte en la ultima hora (15 mm o mas). Esquinas que se inundan segun atlas oficial y prensa.",
            "items": items})
    print("INUNDABLES", len(items), flush=True)


mal = 0
for paso in (inundables, zonas, escuelas, boliches):
    try:
        paso()
    except Exception as e:
        mal += 1
        print("ERROR", paso.__name__, str(e)[:300], flush=True)
sys.exit(1 if mal == 4 else 0)
