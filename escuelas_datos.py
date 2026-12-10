#!/usr/bin/env python3
"""radiAr: escuelas con direccion, un archivo por municipio o ciudad.
AR: toda la Provincia de Buenos Aires (datos abiertos oficiales, CKAN). PY y BR: OpenStreetMap (ODbL)."""
import csv
import io
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone

UA = {"User-Agent": "radiAr-datos/1.0 (github actions)"}
CKAN = "https://catalogo.datos.gba.gob.ar/api/3/action/package_show?id=establecimientos-educativos"
OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
PAUSA = 8
SOLO_PARTIDOS = None
OSM = {
    "PY": {
        "niveles": "4|8",
        "zonas": {z: "-25.6,-57.8,-25.1,-57.3" for z in [
            "Asunción", "Lambaré", "Fernando de la Mora", "San Lorenzo", "Luque",
            "Capiatá", "Ñemby", "Villa Elisa", "Mariano Roque Alonso", "Limpio"]},
    },
    "BR": {
        "niveles": "8",
        "zonas": {
            "São Paulo": "-24.1,-46.9,-23.3,-46.3",
            "Rio de Janeiro": "-23.1,-43.8,-22.7,-43.0",
            "Belo Horizonte": "-20.1,-44.1,-19.75,-43.85",
            "Porto Alegre": "-30.3,-51.3,-29.9,-51.0",
            "Curitiba": "-25.65,-49.45,-25.3,-49.15",
            "Salvador": "-13.1,-38.6,-12.75,-38.3",
            "Fortaleza": "-3.9,-38.7,-3.65,-38.4",
            "Recife": "-8.2,-35.0,-7.95,-34.85",
        },
    },
}
PREFIJOS = {"av", "avenida", "calle", "pasaje", "pje", "diagonal", "diag", "bv",
            "boulevard", "rua", "alameda", "praca"}


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def calle_num(direccion):
    n = norm(direccion)
    if not n:
        return None, None
    m = re.match(r"^(?:calle|diagonal|diag)\s+(\d+(?: bis)?)(?:\s+(\d{1,5}))?", n)
    if m:
        return "calle " + m.group(1), int(m.group(2)) if m.group(2) else None
    m = re.search(r"\b(\d{1,5})\b", n)
    if m:
        calle, num = n[:m.start()].strip(), int(m.group(1))
    else:
        calle, num = n, None
    partes = calle.split()
    while len(partes) > 1 and partes[0] in PREFIJOS:
        partes.pop(0)
    return (" ".join(partes) or None), num


def http(url, datos=None, timeout=300):
    req = urllib.request.Request(url, data=datos, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def columna(headers, patrones, evitar=None):
    for h in headers:
        n = norm(h)
        if evitar and re.search(evitar, n):
            continue
        for p in patrones:
            if re.search(p, n):
                return h
    return None


def numero(v):
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return None


def escuela(nombre, direccion, localidad, muni, nivel, lat, lon):
    calle, num = calle_num(direccion)
    return {"n": nombre, "d": direccion or None, "c": calle, "h": num,
            "l": localidad or None, "m": muni or None, "v": nivel or None,
            "la": lat, "lo": lon}


def argentina():
    meta = json.loads(http(CKAN, timeout=60).decode("utf-8"))
    recursos = [r for r in meta["result"]["resources"]
                if str(r.get("format", "")).lower() == "csv"]
    if not recursos:
        raise RuntimeError("sin recurso csv")
    texto = http(recursos[0]["url"]).decode("utf-8-sig", errors="replace")
    primera = texto.split("\n", 1)[0]
    sep = ";" if primera.count(";") > primera.count(",") else ","
    filas = list(csv.DictReader(io.StringIO(texto), delimiter=sep))
    if not filas:
        raise RuntimeError("csv vacio")
    h = list(filas[0].keys())
    print("columnas:", h, flush=True)
    cols = {
        "muni": columna(h, [r"munipio nombre", r"municipio nombre", r"^municipio$", r"partido", r"distrito"]),
        "nombre": columna(h, [r"establecimiento nombre", r"^nombre", r"nombre escuela", r"^escuela", r"establecimiento"], r"munic|munip"),
        "nro": columna(h, [r"nro escuela", r"numero escuela"]),
        "dir": columna(h, [r"domicilio", r"direccion", r"^calle"]),
        "loc": columna(h, [r"localidad"]),
        "nivel": columna(h, [r"^nivel"]),
        "lat": columna(h, [r"^lat"]),
        "lon": columna(h, [r"^lon"]),
    }
    if "establecimiento_nombre" in h:
        cols["nombre"] = "establecimiento_nombre"
    print("detectadas:", cols, flush=True)
    quiero = {norm(p) for p in SOLO_PARTIDOS} if SOLO_PARTIDOS else None
    salida = []
    for f in filas:
        muni = f.get(cols["muni"]) if cols["muni"] else None
        if quiero and norm(muni) not in quiero:
            continue
        nombre = f.get(cols["nombre"]) if cols["nombre"] else None
        if not nombre and cols["nro"]:
            nombre = "Escuela " + str(f.get(cols["nro"]))
        salida.append(escuela(
            nombre, f.get(cols["dir"]) if cols["dir"] else None,
            f.get(cols["loc"]) if cols["loc"] else None, muni,
            f.get(cols["nivel"]) if cols["nivel"] else None,
            numero(f.get(cols["lat"])) if cols["lat"] else None,
            numero(f.get(cols["lon"])) if cols["lon"] else None))
    return salida, cols


PADRON_PAGINA = "https://www.argentina.gob.ar/educacion/evaluacion-e-informacion-educativa/padron-oficial-de-establecimientos-educativos"
PADRON_RESPALDO = [
    "https://www.argentina.gob.ar/files/20260907padronoficialestablecimientoseducativosdiexlsx",
    "https://www.argentina.gob.ar/sites/default/files/padron_oficial_de_establecimientos_educativos_2025.xlsx",
]
# Ciudad de la app cuando el departamento es "Capital".
CAPITALES = {"san miguel de tucuman": "Tucuman", "ciudad de mendoza": "Mendoza", "mendoza": "Mendoza",
             "cordoba": "Cordoba", "santa fe": "Santa Fe"}


def nacional_ar():
    """Padron Oficial de Establecimientos Educativos (Ministerio de Educacion de la Nacion): todas las
    provincias menos la de Buenos Aires (esa ya viene con coordenadas del portal bonaerense).
    Solo escuelas con primaria o secundaria. Sin coordenadas: calle y altura."""
    import openpyxl
    urls = []
    try:
        html = http(PADRON_PAGINA, timeout=60).decode("utf-8", errors="replace")
        urls += re.findall(r'href="([^"]*padron[^"]*(?:xlsx|xls)[^"]*)"', html, re.I)
    except Exception as e:
        print("pagina padron no responde", str(e)[:100], flush=True)
    urls = PADRON_RESPALDO[:1] + [u if u.startswith("http") else "https://www.argentina.gob.ar" + u for u in urls] + PADRON_RESPALDO[1:]
    datos = None
    for u in urls:
        try:
            datos = http(u, timeout=600)
            if datos[:2] == b"PK":
                print("padron:", u, len(datos), flush=True)
                break
            datos = None
        except Exception as e:
            print("padron fallo", u, str(e)[:100], flush=True)
    if not datos:
        raise RuntimeError("padron no disponible")
    libro = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
    hoja = max(libro.worksheets, key=lambda s: s.max_row or 0)
    filas = hoja.iter_rows(values_only=True)
    h = None
    for f in filas:
        celdas = [norm(c) for c in f]
        if any(c.startswith("jurisdic") for c in celdas) and any(c.startswith("nombre") for c in celdas):
            h = [str(c or "") for c in f]
            break
    if not h:
        raise RuntimeError("padron sin encabezado")
    print("padron columnas:", h, flush=True)
    i = {k: h.index(c) if c else None for k, c in {
        "jur": columna(h, [r"^jurisdic"]), "dep": columna(h, [r"^departamento$", r"^departamento"], r"codigo|cod"),
        "loc": columna(h, [r"^localidad$", r"^localidad"], r"codigo|cod"), "nombre": columna(h, [r"^nombre"]),
        "dir": columna(h, [r"^domicilio", r"direccion"])}.items()}
    pri = [k for k, c in enumerate(h) if re.search(r"primari", norm(c)) and not re.search(r"adult", norm(c))]
    sec = [k for k, c in enumerate(h) if re.search(r"secundari", norm(c)) and not re.search(r"adult", norm(c))]
    print("padron detectadas:", i, "| primaria:", len(pri), "| secundaria:", len(sec), flush=True)
    val = lambda f, k: (str(f[k]).strip() if k is not None and k < len(f) and f[k] is not None else "")
    filas_ok, pba, jurs = [], set(), {}
    for f in filas:
        jur = norm(val(f, i["jur"]))
        if not jur:
            continue
        dep, loc = val(f, i["dep"]), val(f, i["loc"])
        if jur in ("buenos aires", "provincia de buenos aires"):
            pba.add(norm(dep))
            continue
        p = any(val(f, k) for k in pri)
        s = any(val(f, k) for k in sec)
        if pri and sec and not (p or s):
            continue
        if "ciudad" in jur and "buenos aires" in jur:
            muni = "Buenos Aires"
        elif norm(dep) in ("capital", "la capital"):
            muni = CAPITALES.get(norm(loc), loc or dep)
        else:
            muni = dep
        jurs.setdefault(norm(muni), set()).add(val(f, i["jur"]))
        filas_ok.append((f, jur, muni, loc, p, s))
    # 29 nov: el mismo nombre de departamento en dos provincias (o igual a un partido bonaerense, ej.
    # Avellaneda, Almirante Brown, San Martin, San Fernando) quedaba en un solo archivo y el celu daba
    # "escuela cerca" por calles de otra provincia. Ahora esos llevan la provincia en el nombre.
    salida = []
    for f, jur, muni, loc, p, s in filas_ok:
        if muni != "Buenos Aires" and (norm(muni) in pba or len(jurs.get(norm(muni), ())) > 1):
            muni = muni + " " + val(f, i["jur"])
        nivel = "primaria y secundaria" if (p and s) else ("primaria" if p else ("secundaria" if s else None))
        salida.append(escuela(val(f, i["nombre"]) or None, val(f, i["dir"]) or None, loc or None, muni,
                              nivel, None, None))
    print("padron escuelas:", len(salida), flush=True)
    return salida


MEC_PY = ["https://datos.mec.gov.py/data/establecimientos", "http://datos.mec.gov.py/data/establecimientos"]
INEP_BR = "https://download.inep.gov.br/dados_abertos/microdados_censo_escolar_{}.zip"
# 10 dic (el dueno): Brasil completo. Las 27 capitales mas las ciudades grandes de cada estado.
# El censo del INEP se baja igual de entero, asi que sumar ciudades no cuesta una bajada mas: solo guarda mas.
CIUDADES_BR = ["Sao Paulo", "Rio de Janeiro", "Brasilia", "Salvador", "Fortaleza", "Belo Horizonte", "Manaus",
               "Curitiba", "Recife", "Goiania", "Belem", "Porto Alegre", "Sao Luis", "Maceio", "Campo Grande",
               "Natal", "Teresina", "Joao Pessoa", "Aracaju", "Cuiaba", "Florianopolis", "Porto Velho", "Macapa",
               "Rio Branco", "Vitoria", "Boa Vista", "Palmas", "Guarulhos", "Sao Bernardo do Campo", "Santo Andre",
               "Osasco", "Sao Jose dos Campos", "Santos", "Diadema", "Maua", "Mogi das Cruzes", "Carapicuiba",
               "Itaquaquecetuba", "Barueri", "Cotia", "Taboao da Serra", "Embu das Artes", "Suzano", "Guaruja",
               "Sao Vicente", "Praia Grande", "Campinas", "Ribeirao Preto", "Sorocaba", "Sao Jose do Rio Preto",
               "Piracicaba", "Bauru", "Jundiai", "Limeira", "Franca", "Taubate", "Americana", "Indaiatuba",
               "Marilia", "Presidente Prudente", "Sao Caetano do Sul", "Itapevi", "Hortolandia", "Sao Goncalo",
               "Duque de Caxias", "Nova Iguacu", "Niteroi", "Belford Roxo", "Sao Joao de Meriti",
               "Campos dos Goytacazes", "Petropolis", "Volta Redonda", "Mage", "Itaborai", "Nilopolis",
               "Queimados", "Macae", "Cabo Frio", "Angra dos Reis", "Nova Friburgo", "Barra Mansa", "Teresopolis",
               "Uberlandia", "Contagem", "Juiz de Fora", "Betim", "Montes Claros", "Ribeirao das Neves", "Uberaba",
               "Governador Valadares", "Ipatinga", "Sete Lagoas", "Divinopolis", "Santa Luzia", "Pocos de Caldas",
               "Caxias do Sul", "Pelotas", "Canoas", "Santa Maria", "Gravatai", "Viamao", "Novo Hamburgo",
               "Sao Leopoldo", "Rio Grande", "Alvorada", "Passo Fundo", "Sapucaia do Sul", "Londrina", "Maringa",
               "Ponta Grossa", "Cascavel", "Sao Jose dos Pinhais", "Foz do Iguacu", "Colombo", "Guarapuava",
               "Paranagua", "Araucaria", "Pinhais", "Joinville", "Blumenau", "Sao Jose", "Chapeco", "Itajai",
               "Criciuma", "Jaragua do Sul", "Palhoca", "Lages", "Balneario Camboriu", "Feira de Santana",
               "Vitoria da Conquista", "Camacari", "Juazeiro", "Itabuna", "Lauro de Freitas", "Ilheus", "Jequie",
               "Teixeira de Freitas", "Barreiras", "Alagoinhas", "Simoes Filho", "Jaboatao dos Guararapes",
               "Olinda", "Caruaru", "Petrolina", "Paulista", "Cabo de Santo Agostinho", "Camaragibe", "Garanhuns",
               "Vitoria de Santo Antao", "Sao Lourenco da Mata", "Caucaia", "Juazeiro do Norte", "Maracanau",
               "Sobral", "Crato", "Itapipoca", "Maranguape", "Campina Grande", "Santa Rita", "Patos", "Bayeux",
               "Mossoro", "Parnamirim", "Sao Goncalo do Amarante", "Arapiraca", "Nossa Senhora do Socorro",
               "Lagarto", "Parnaiba", "Imperatriz", "Sao Jose de Ribamar", "Timon", "Caxias", "Codo",
               "Paco do Lumiar", "Ananindeua", "Santarem", "Maraba", "Castanhal", "Parauapebas", "Abaetetuba",
               "Aparecida de Goiania", "Anapolis", "Rio Verde", "Luziania", "Aguas Lindas de Goias",
               "Valparaiso de Goias", "Trindade", "Formosa", "Senador Canedo", "Varzea Grande", "Rondonopolis",
               "Sinop", "Tangara da Serra", "Dourados", "Tres Lagoas", "Corumba", "Parintins", "Itacoatiara",
               "Manacapuru", "Ji-Parana", "Ariquemes", "Vilhena", "Cruzeiro do Sul", "Santana", "Araguaina",
               "Gurupi", "Serra", "Vila Velha", "Cariacica", "Cachoeiro de Itapemirim", "Linhares", "Colatina",
               "Guarapari"]


def mec_py():
    """Paraguay: Establecimientos escolares del Ministerio de Educacion y Ciencias (datos.mec.gov.py, CC BY 4.0).
    Se busca en la pagina del dataset el CSV mas nuevo."""
    links = []
    for u in MEC_PY:
        try:
            html = http(u, timeout=90).decode("utf-8", errors="replace")
            links = re.findall(r'href="([^"]+\.csv[^"]*)"', html, re.I)
            if links:
                base = u
                break
        except Exception as e:
            print("mec py no responde", u, str(e)[:100], flush=True)
    if not links:
        raise RuntimeError("mec py sin csv")
    links = [urllib.parse.urljoin(base, l) for l in links]
    links.sort(key=lambda l: max([int(x) for x in re.findall(r"(20\d\d)", l)] or [0]), reverse=True)
    print("mec py csv:", links[:3], flush=True)
    texto = http(links[0], timeout=600).decode("utf-8-sig", errors="replace")
    primera = texto.split("\n", 1)[0]
    sep = ";" if primera.count(";") > primera.count(",") else ","
    filas = list(csv.DictReader(io.StringIO(texto), delimiter=sep))
    h = list(filas[0].keys()) if filas else []
    print("mec py columnas:", h, flush=True)
    c = {"muni": columna(h, [r"nombre distrito", r"distrito"], r"codigo|cod"),
         "nombre": columna(h, [r"nombre establecimiento", r"nombre institucion", r"^nombre$"]),
         "cod": columna(h, [r"codigo establecimiento"]),
         "dir": columna(h, [r"direccion", r"domicilio"]),
         "loc": columna(h, [r"nombre barrio", r"barrio", r"localidad"], r"codigo|cod"),
         "lat": columna(h, [r"^latitud", r"^lat"]), "lon": columna(h, [r"^longitud", r"^lon"])}
    print("mec py detectadas:", c, flush=True)
    g = lambda f, k: (f.get(c[k]) or "").strip() if c[k] else ""
    salida = []
    for f in filas:
        muni = g(f, "muni").title()
        if not muni:
            continue
        nombre = g(f, "nombre") or ("Establecimiento " + g(f, "cod") if g(f, "cod") else None)
        salida.append(escuela(nombre, g(f, "dir") or None, g(f, "loc").title() or None, muni, None,
                              numero(g(f, "lat")) if g(f, "lat") else None,
                              numero(g(f, "lon")) if g(f, "lon") else None))
    print("mec py escuelas:", len(salida), flush=True)
    return salida


def inep_br():
    """Brasil: Censo Escolar (INEP, microdados abertos). Escolas em funcionamento com ensino fundamental ou
    medio, so nas cidades da app."""
    import zipfile
    quero = {norm(x) for x in CIUDADES_BR}
    ano = datetime.now(timezone.utc).year
    datos = None
    for a in range(ano, ano - 4, -1):
        try:
            try:
                datos = http(INEP_BR.format(a), timeout=900)
            except Exception as e1:
                # el servidor del INEP manda la cadena de certificados incompleta: se prueba por http.
                print("inep", a, "https fallo, pruebo http:", str(e1)[:80], flush=True)
                datos = http(INEP_BR.format(a).replace("https://", "http://"), timeout=900)
            if datos[:2] == b"PK":
                print("inep:", a, len(datos), flush=True)
                break
            datos = None
        except Exception as e:
            print("inep", a, "fallo", str(e)[:100], flush=True)
    if not datos:
        raise RuntimeError("inep no disponible")
    z = zipfile.ZipFile(io.BytesIO(datos))
    nombre = next(n for n in z.namelist() if re.search(r"microdados_ed_basica_\d{4}\.csv$", n, re.I))
    salida = []
    with z.open(nombre) as fh:
        for f in csv.DictReader(io.TextIOWrapper(fh, encoding="latin-1"), delimiter=";"):
            muni = f.get("NO_MUNICIPIO") or ""
            if norm(muni) not in quero or str(f.get("TP_SITUACAO_FUNCIONAMENTO", "1")) != "1":
                continue
            fu = f.get("IN_FUND") == "1"
            me = f.get("IN_MED") == "1"
            if not (fu or me):
                continue
            dir_ = " ".join(x for x in [(f.get("DS_ENDERECO") or "").strip(), (f.get("NU_ENDERECO") or "").strip()] if x)
            nivel = "fundamental e medio" if (fu and me) else ("fundamental" if fu else "medio")
            salida.append(escuela(f.get("NO_ENTIDADE"), dir_ or None, (f.get("NO_BAIRRO") or "").title() or None,
                                  muni, nivel, None, None))
    print("inep escuelas:", len(salida), flush=True)
    return salida


def overpass(zona, niveles, bbox):
    q = ('[out:json][timeout:300];\n'
         f'rel["boundary"="administrative"]["admin_level"~"^({niveles})$"]'
         f'["name"~"^{zona}$"]({bbox});\nmap_to_area->.a;\n'
         'nwr(area.a)["amenity"="school"];\nout tags center;')
    datos = urllib.parse.urlencode({"data": q}).encode("utf-8")
    for intento in range(3):
        for url in OVERPASS:
            try:
                return json.loads(http(url, datos, 330).decode("utf-8"))
            except Exception as e:
                print("fallo", url, intento, str(e)[:120], flush=True)
                time.sleep(20)
    return None


def osm(pais, cfg):
    salida = []
    for zona, bbox in cfg["zonas"].items():
        print("zona", pais, zona, flush=True)
        js = overpass(zona, cfg["niveles"], bbox)
        time.sleep(PAUSA)
        if not js:
            continue
        for e in js.get("elements", []):
            t = e.get("tags", {})
            lat = e.get("lat") or e.get("center", {}).get("lat")
            lon = e.get("lon") or e.get("center", {}).get("lon")
            calle = t.get("addr:street")
            dir_ = (calle + " " + t.get("addr:housenumber", "")).strip() if calle else None
            salida.append(escuela(t.get("name"), dir_, t.get("addr:suburb") or t.get("addr:city"),
                                  zona, t.get("isced:level") or t.get("school:level"), lat, lon))
    return salida


def guardar(pais, escuelas, fuente, tipo):
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    carpeta = f"datos/escuelas/{pais}"
    os.makedirs(carpeta, exist_ok=True)
    # se borran los archivos viejos del pais: si una zona cambio de nombre no queda una copia vieja
    for viejo in os.listdir(carpeta):
        if viejo.endswith(".json"):
            os.remove(os.path.join(carpeta, viejo))
    grupos = {}
    for e in escuelas:
        grupos.setdefault(e["m"] or "sin zona", []).append(e)
    indice = []
    for zona in sorted(grupos):
        lista = grupos[zona]
        archivo = (norm(zona).replace(" ", "_") or "sin_zona") + ".json"
        con_dir = sum(1 for e in lista if e["d"])
        obj = {"schema_version": 1, "pais": pais, "zona": zona, "generado": ahora,
               "fuente": fuente, "fuente_tipo": tipo, "total": len(lista),
               "con_direccion": con_dir,
               "claves": {"n": "nombre", "d": "direccion", "c": "calle normalizada", "h": "altura",
                          "l": "localidad", "m": "municipio o zona", "v": "nivel",
                          "la": "latitud", "lo": "longitud"},
               "escuelas": lista}
        with open(f"{carpeta}/{archivo}", "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        indice.append({"zona": zona, "archivo": archivo, "total": len(lista), "con_direccion": con_dir})
    with open(f"{carpeta}/_indice.json", "w", encoding="utf-8") as f:
        json.dump({"schema_version": 1, "pais": pais, "generado": ahora,
                   "fuente": fuente, "zonas": indice}, f, ensure_ascii=False, separators=(",", ":"))
    print(pais, "zonas:", len(indice), "escuelas:", len(escuelas), flush=True)


def main():
    ok = 0
    try:
        esc, cols = argentina()
    except Exception as e:
        esc = []
        print("AR provincia fallo:", str(e)[:200], flush=True)
    try:
        esc += nacional_ar()
    except Exception as e:
        print("AR nacional fallo:", str(e)[:200], flush=True)
    if esc:
        guardar("AR", esc, "Provincia de Buenos Aires: Datos Abiertos PBA (CC BY 4.0). Resto del pais: Padron Oficial de "
                "Establecimientos Educativos, Ministerio de Educacion de la Nacion", "oficial")
        ok += 1
    oficiales = {}
    for pais, f, fuente in (("PY", mec_py, "Ministerio de Educacion y Ciencias del Paraguay, datos.mec.gov.py (CC BY 4.0)"),
                            ("BR", inep_br, "INEP, Censo Escolar (microdados abertos)")):
        try:
            esc = f()
            if esc:
                guardar(pais, esc, fuente, "oficial")
                oficiales[pais] = True
                ok += 1
        except Exception as e:
            print(pais, "oficial fallo:", str(e)[:200], flush=True)
    for pais, cfg in OSM.items():
        if oficiales.get(pais):
            continue
        esc = osm(pais, cfg)
        if esc:
            guardar(pais, esc, "OpenStreetMap contributors (ODbL)", "medio")
            ok += 1
    if ok == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
#!/usr/bin/env python3
"""radiAr: escuelas con direccion, un archivo por municipio o ciudad.
AR: toda la Provincia de Buenos Aires (datos abiertos oficiales, CKAN). PY y BR: OpenStreetMap (ODbL)."""
import csv
import io
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone

UA = {"User-Agent": "radiAr-datos/1.0 (github actions)"}
CKAN = "https://catalogo.datos.gba.gob.ar/api/3/action/package_show?id=establecimientos-educativos"
OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
PAUSA = 8
SOLO_PARTIDOS = None
OSM = {
    "PY": {
        "niveles": "4|8",
        "zonas": {z: "-25.6,-57.8,-25.1,-57.3" for z in [
            "Asunción", "Lambaré", "Fernando de la Mora", "San Lorenzo", "Luque",
            "Capiatá", "Ñemby", "Villa Elisa", "Mariano Roque Alonso", "Limpio"]},
    },
    "BR": {
        "niveles": "8",
        "zonas": {
            "São Paulo": "-24.1,-46.9,-23.3,-46.3",
            "Rio de Janeiro": "-23.1,-43.8,-22.7,-43.0",
            "Belo Horizonte": "-20.1,-44.1,-19.75,-43.85",
            "Porto Alegre": "-30.3,-51.3,-29.9,-51.0",
            "Curitiba": "-25.65,-49.45,-25.3,-49.15",
            "Salvador": "-13.1,-38.6,-12.75,-38.3",
            "Fortaleza": "-3.9,-38.7,-3.65,-38.4",
            "Recife": "-8.2,-35.0,-7.95,-34.85",
        },
    },
}
PREFIJOS = {"av", "avenida", "calle", "pasaje", "pje", "diagonal", "diag", "bv",
            "boulevard", "rua", "alameda", "praca"}


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def calle_num(direccion):
    n = norm(direccion)
    if not n:
        return None, None
    m = re.match(r"^(?:calle|diagonal|diag)\s+(\d+(?: bis)?)(?:\s+(\d{1,5}))?", n)
    if m:
        return "calle " + m.group(1), int(m.group(2)) if m.group(2) else None
    m = re.search(r"\b(\d{1,5})\b", n)
    if m:
        calle, num = n[:m.start()].strip(), int(m.group(1))
    else:
        calle, num = n, None
    partes = calle.split()
    while len(partes) > 1 and partes[0] in PREFIJOS:
        partes.pop(0)
    return (" ".join(partes) or None), num


def http(url, datos=None, timeout=300):
    req = urllib.request.Request(url, data=datos, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def columna(headers, patrones, evitar=None):
    for h in headers:
        n = norm(h)
        if evitar and re.search(evitar, n):
            continue
        for p in patrones:
            if re.search(p, n):
                return h
    return None


def numero(v):
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return None


def escuela(nombre, direccion, localidad, muni, nivel, lat, lon):
    calle, num = calle_num(direccion)
    return {"n": nombre, "d": direccion or None, "c": calle, "h": num,
            "l": localidad or None, "m": muni or None, "v": nivel or None,
            "la": lat, "lo": lon}


def argentina():
    meta = json.loads(http(CKAN, timeout=60).decode("utf-8"))
    recursos = [r for r in meta["result"]["resources"]
                if str(r.get("format", "")).lower() == "csv"]
    if not recursos:
        raise RuntimeError("sin recurso csv")
    texto = http(recursos[0]["url"]).decode("utf-8-sig", errors="replace")
    primera = texto.split("\n", 1)[0]
    sep = ";" if primera.count(";") > primera.count(",") else ","
    filas = list(csv.DictReader(io.StringIO(texto), delimiter=sep))
    if not filas:
        raise RuntimeError("csv vacio")
    h = list(filas[0].keys())
    print("columnas:", h, flush=True)
    cols = {
        "muni": columna(h, [r"munipio nombre", r"municipio nombre", r"^municipio$", r"partido", r"distrito"]),
        "nombre": columna(h, [r"establecimiento nombre", r"^nombre", r"nombre escuela", r"^escuela", r"establecimiento"], r"munic|munip"),
        "nro": columna(h, [r"nro escuela", r"numero escuela"]),
        "dir": columna(h, [r"domicilio", r"direccion", r"^calle"]),
        "loc": columna(h, [r"localidad"]),
        "nivel": columna(h, [r"^nivel"]),
        "lat": columna(h, [r"^lat"]),
        "lon": columna(h, [r"^lon"]),
    }
    if "establecimiento_nombre" in h:
        cols["nombre"] = "establecimiento_nombre"
    print("detectadas:", cols, flush=True)
    quiero = {norm(p) for p in SOLO_PARTIDOS} if SOLO_PARTIDOS else None
    salida = []
    for f in filas:
        muni = f.get(cols["muni"]) if cols["muni"] else None
        if quiero and norm(muni) not in quiero:
            continue
        nombre = f.get(cols["nombre"]) if cols["nombre"] else None
        if not nombre and cols["nro"]:
            nombre = "Escuela " + str(f.get(cols["nro"]))
        salida.append(escuela(
            nombre, f.get(cols["dir"]) if cols["dir"] else None,
            f.get(cols["loc"]) if cols["loc"] else None, muni,
            f.get(cols["nivel"]) if cols["nivel"] else None,
            numero(f.get(cols["lat"])) if cols["lat"] else None,
            numero(f.get(cols["lon"])) if cols["lon"] else None))
    return salida, cols


PADRON_PAGINA = "https://www.argentina.gob.ar/educacion/evaluacion-e-informacion-educativa/padron-oficial-de-establecimientos-educativos"
PADRON_RESPALDO = [
    "https://www.argentina.gob.ar/files/20260907padronoficialestablecimientoseducativosdiexlsx",
    "https://www.argentina.gob.ar/sites/default/files/padron_oficial_de_establecimientos_educativos_2025.xlsx",
]
# Ciudad de la app cuando el departamento es "Capital".
CAPITALES = {"san miguel de tucuman": "Tucuman", "ciudad de mendoza": "Mendoza", "mendoza": "Mendoza",
             "cordoba": "Cordoba", "santa fe": "Santa Fe"}


def nacional_ar():
    """Padron Oficial de Establecimientos Educativos (Ministerio de Educacion de la Nacion): todas las
    provincias menos la de Buenos Aires (esa ya viene con coordenadas del portal bonaerense).
    Solo escuelas con primaria o secundaria. Sin coordenadas: calle y altura."""
    import openpyxl
    urls = []
    try:
        html = http(PADRON_PAGINA, timeout=60).decode("utf-8", errors="replace")
        urls += re.findall(r'href="([^"]*padron[^"]*(?:xlsx|xls)[^"]*)"', html, re.I)
    except Exception as e:
        print("pagina padron no responde", str(e)[:100], flush=True)
    urls = PADRON_RESPALDO[:1] + [u if u.startswith("http") else "https://www.argentina.gob.ar" + u for u in urls] + PADRON_RESPALDO[1:]
    datos = None
    for u in urls:
        try:
            datos = http(u, timeout=600)
            if datos[:2] == b"PK":
                print("padron:", u, len(datos), flush=True)
                break
            datos = None
        except Exception as e:
            print("padron fallo", u, str(e)[:100], flush=True)
    if not datos:
        raise RuntimeError("padron no disponible")
    libro = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
    hoja = max(libro.worksheets, key=lambda s: s.max_row or 0)
    filas = hoja.iter_rows(values_only=True)
    h = None
    for f in filas:
        celdas = [norm(c) for c in f]
        if any(c.startswith("jurisdic") for c in celdas) and any(c.startswith("nombre") for c in celdas):
            h = [str(c or "") for c in f]
            break
    if not h:
        raise RuntimeError("padron sin encabezado")
    print("padron columnas:", h, flush=True)
    i = {k: h.index(c) if c else None for k, c in {
        "jur": columna(h, [r"^jurisdic"]), "dep": columna(h, [r"^departamento$", r"^departamento"], r"codigo|cod"),
        "loc": columna(h, [r"^localidad$", r"^localidad"], r"codigo|cod"), "nombre": columna(h, [r"^nombre"]),
        "dir": columna(h, [r"^domicilio", r"direccion"])}.items()}
    pri = [k for k, c in enumerate(h) if re.search(r"primari", norm(c)) and not re.search(r"adult", norm(c))]
    sec = [k for k, c in enumerate(h) if re.search(r"secundari", norm(c)) and not re.search(r"adult", norm(c))]
    print("padron detectadas:", i, "| primaria:", len(pri), "| secundaria:", len(sec), flush=True)
    val = lambda f, k: (str(f[k]).strip() if k is not None and k < len(f) and f[k] is not None else "")
    filas_ok, pba, jurs = [], set(), {}
    for f in filas:
        jur = norm(val(f, i["jur"]))
        if not jur:
            continue
        dep, loc = val(f, i["dep"]), val(f, i["loc"])
        if jur in ("buenos aires", "provincia de buenos aires"):
            pba.add(norm(dep))
            continue
        p = any(val(f, k) for k in pri)
        s = any(val(f, k) for k in sec)
        if pri and sec and not (p or s):
            continue
        if "ciudad" in jur and "buenos aires" in jur:
            muni = "Buenos Aires"
        elif norm(dep) in ("capital", "la capital"):
            muni = CAPITALES.get(norm(loc), loc or dep)
        else:
            muni = dep
        jurs.setdefault(norm(muni), set()).add(val(f, i["jur"]))
        filas_ok.append((f, jur, muni, loc, p, s))
    # 29 nov: el mismo nombre de departamento en dos provincias (o igual a un partido bonaerense, ej.
    # Avellaneda, Almirante Brown, San Martin, San Fernando) quedaba en un solo archivo y el celu daba
    # "escuela cerca" por calles de otra provincia. Ahora esos llevan la provincia en el nombre.
    salida = []
    for f, jur, muni, loc, p, s in filas_ok:
        if muni != "Buenos Aires" and (norm(muni) in pba or len(jurs.get(norm(muni), ())) > 1):
            muni = muni + " " + val(f, i["jur"])
        nivel = "primaria y secundaria" if (p and s) else ("primaria" if p else ("secundaria" if s else None))
        salida.append(escuela(val(f, i["nombre"]) or None, val(f, i["dir"]) or None, loc or None, muni,
                              nivel, None, None))
    print("padron escuelas:", len(salida), flush=True)
    return salida


MEC_PY = ["https://datos.mec.gov.py/data/establecimientos", "http://datos.mec.gov.py/data/establecimientos"]
INEP_BR = "https://download.inep.gov.br/dados_abertos/microdados_censo_escolar_{}.zip"
CIUDADES_BR = ["Sao Paulo", "Rio de Janeiro", "Belo Horizonte", "Porto Alegre", "Curitiba", "Salvador", "Fortaleza",
               "Recife", "Brasilia", "Manaus", "Belem", "Goiania", "Florianopolis", "Campinas", "Foz do Iguacu",
               "Sao Goncalo", "Duque de Caxias", "Santo Andre", "Osasco", "Nova Iguacu", "Niteroi",
               "Sao Bernardo do Campo", "Guarulhos"]


def mec_py():
    """Paraguay: Establecimientos escolares del Ministerio de Educacion y Ciencias (datos.mec.gov.py, CC BY 4.0).
    Se busca en la pagina del dataset el CSV mas nuevo."""
    links = []
    for u in MEC_PY:
        try:
            html = http(u, timeout=90).decode("utf-8", errors="replace")
            links = re.findall(r'href="([^"]+\.csv[^"]*)"', html, re.I)
            if links:
                base = u
                break
        except Exception as e:
            print("mec py no responde", u, str(e)[:100], flush=True)
    if not links:
        raise RuntimeError("mec py sin csv")
    links = [urllib.parse.urljoin(base, l) for l in links]
    links.sort(key=lambda l: max([int(x) for x in re.findall(r"(20\d\d)", l)] or [0]), reverse=True)
    print("mec py csv:", links[:3], flush=True)
    texto = http(links[0], timeout=600).decode("utf-8-sig", errors="replace")
    primera = texto.split("\n", 1)[0]
    sep = ";" if primera.count(";") > primera.count(",") else ","
    filas = list(csv.DictReader(io.StringIO(texto), delimiter=sep))
    h = list(filas[0].keys()) if filas else []
    print("mec py columnas:", h, flush=True)
    c = {"muni": columna(h, [r"nombre distrito", r"distrito"], r"codigo|cod"),
         "nombre": columna(h, [r"nombre establecimiento", r"nombre institucion", r"^nombre$"]),
         "cod": columna(h, [r"codigo establecimiento"]),
         "dir": columna(h, [r"direccion", r"domicilio"]),
         "loc": columna(h, [r"nombre barrio", r"barrio", r"localidad"], r"codigo|cod"),
         "lat": columna(h, [r"^latitud", r"^lat"]), "lon": columna(h, [r"^longitud", r"^lon"])}
    print("mec py detectadas:", c, flush=True)
    g = lambda f, k: (f.get(c[k]) or "").strip() if c[k] else ""
    salida = []
    for f in filas:
        muni = g(f, "muni").title()
        if not muni:
            continue
        nombre = g(f, "nombre") or ("Establecimiento " + g(f, "cod") if g(f, "cod") else None)
        salida.append(escuela(nombre, g(f, "dir") or None, g(f, "loc").title() or None, muni, None,
                              numero(g(f, "lat")) if g(f, "lat") else None,
                              numero(g(f, "lon")) if g(f, "lon") else None))
    print("mec py escuelas:", len(salida), flush=True)
    return salida


def inep_br():
    """Brasil: Censo Escolar (INEP, microdados abertos). Escolas em funcionamento com ensino fundamental ou
    medio, so nas cidades da app."""
    import zipfile
    quero = {norm(x) for x in CIUDADES_BR}
    ano = datetime.now(timezone.utc).year
    datos = None
    for a in range(ano, ano - 4, -1):
        try:
            try:
                datos = http(INEP_BR.format(a), timeout=900)
            except Exception as e1:
                # el servidor del INEP manda la cadena de certificados incompleta: se prueba por http.
                print("inep", a, "https fallo, pruebo http:", str(e1)[:80], flush=True)
                datos = http(INEP_BR.format(a).replace("https://", "http://"), timeout=900)
            if datos[:2] == b"PK":
                print("inep:", a, len(datos), flush=True)
                break
            datos = None
        except Exception as e:
            print("inep", a, "fallo", str(e)[:100], flush=True)
    if not datos:
        raise RuntimeError("inep no disponible")
    z = zipfile.ZipFile(io.BytesIO(datos))
    nombre = next(n for n in z.namelist() if re.search(r"microdados_ed_basica_\d{4}\.csv$", n, re.I))
    salida = []
    with z.open(nombre) as fh:
        for f in csv.DictReader(io.TextIOWrapper(fh, encoding="latin-1"), delimiter=";"):
            muni = f.get("NO_MUNICIPIO") or ""
            if norm(muni) not in quero or str(f.get("TP_SITUACAO_FUNCIONAMENTO", "1")) != "1":
                continue
            fu = f.get("IN_FUND") == "1"
            me = f.get("IN_MED") == "1"
            if not (fu or me):
                continue
            dir_ = " ".join(x for x in [(f.get("DS_ENDERECO") or "").strip(), (f.get("NU_ENDERECO") or "").strip()] if x)
            nivel = "fundamental e medio" if (fu and me) else ("fundamental" if fu else "medio")
            salida.append(escuela(f.get("NO_ENTIDADE"), dir_ or None, (f.get("NO_BAIRRO") or "").title() or None,
                                  muni, nivel, None, None))
    print("inep escuelas:", len(salida), flush=True)
    return salida


def overpass(zona, niveles, bbox):
    q = ('[out:json][timeout:300];\n'
         f'rel["boundary"="administrative"]["admin_level"~"^({niveles})$"]'
         f'["name"~"^{zona}$"]({bbox});\nmap_to_area->.a;\n'
         'nwr(area.a)["amenity"="school"];\nout tags center;')
    datos = urllib.parse.urlencode({"data": q}).encode("utf-8")
    for intento in range(3):
        for url in OVERPASS:
            try:
                return json.loads(http(url, datos, 330).decode("utf-8"))
            except Exception as e:
                print("fallo", url, intento, str(e)[:120], flush=True)
                time.sleep(20)
    return None


def osm(pais, cfg):
    salida = []
    for zona, bbox in cfg["zonas"].items():
        print("zona", pais, zona, flush=True)
        js = overpass(zona, cfg["niveles"], bbox)
        time.sleep(PAUSA)
        if not js:
            continue
        for e in js.get("elements", []):
            t = e.get("tags", {})
            lat = e.get("lat") or e.get("center", {}).get("lat")
            lon = e.get("lon") or e.get("center", {}).get("lon")
            calle = t.get("addr:street")
            dir_ = (calle + " " + t.get("addr:housenumber", "")).strip() if calle else None
            salida.append(escuela(t.get("name"), dir_, t.get("addr:suburb") or t.get("addr:city"),
                                  zona, t.get("isced:level") or t.get("school:level"), lat, lon))
    return salida


def guardar(pais, escuelas, fuente, tipo):
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    carpeta = f"datos/escuelas/{pais}"
    os.makedirs(carpeta, exist_ok=True)
    # se borran los archivos viejos del pais: si una zona cambio de nombre no queda una copia vieja
    for viejo in os.listdir(carpeta):
        if viejo.endswith(".json"):
            os.remove(os.path.join(carpeta, viejo))
    grupos = {}
    for e in escuelas:
        grupos.setdefault(e["m"] or "sin zona", []).append(e)
    indice = []
    for zona in sorted(grupos):
        lista = grupos[zona]
        archivo = (norm(zona).replace(" ", "_") or "sin_zona") + ".json"
        con_dir = sum(1 for e in lista if e["d"])
        obj = {"schema_version": 1, "pais": pais, "zona": zona, "generado": ahora,
               "fuente": fuente, "fuente_tipo": tipo, "total": len(lista),
               "con_direccion": con_dir,
               "claves": {"n": "nombre", "d": "direccion", "c": "calle normalizada", "h": "altura",
                          "l": "localidad", "m": "municipio o zona", "v": "nivel",
                          "la": "latitud", "lo": "longitud"},
               "escuelas": lista}
        with open(f"{carpeta}/{archivo}", "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        indice.append({"zona": zona, "archivo": archivo, "total": len(lista), "con_direccion": con_dir})
    with open(f"{carpeta}/_indice.json", "w", encoding="utf-8") as f:
        json.dump({"schema_version": 1, "pais": pais, "generado": ahora,
                   "fuente": fuente, "zonas": indice}, f, ensure_ascii=False, separators=(",", ":"))
    print(pais, "zonas:", len(indice), "escuelas:", len(escuelas), flush=True)


def main():
    ok = 0
    try:
        esc, cols = argentina()
    except Exception as e:
        esc = []
        print("AR provincia fallo:", str(e)[:200], flush=True)
    try:
        esc += nacional_ar()
    except Exception as e:
        print("AR nacional fallo:", str(e)[:200], flush=True)
    if esc:
        guardar("AR", esc, "Provincia de Buenos Aires: Datos Abiertos PBA (CC BY 4.0). Resto del pais: Padron Oficial de "
                "Establecimientos Educativos, Ministerio de Educacion de la Nacion", "oficial")
        ok += 1
    oficiales = {}
    for pais, f, fuente in (("PY", mec_py, "Ministerio de Educacion y Ciencias del Paraguay, datos.mec.gov.py (CC BY 4.0)"),
                            ("BR", inep_br, "INEP, Censo Escolar (microdados abertos)")):
        try:
            esc = f()
            if esc:
                guardar(pais, esc, fuente, "oficial")
                oficiales[pais] = True
                ok += 1
        except Exception as e:
            print(pais, "oficial fallo:", str(e)[:200], flush=True)
    for pais, cfg in OSM.items():
        if oficiales.get(pais):
            continue
        esc = osm(pais, cfg)
        if esc:
            guardar(pais, esc, "OpenStreetMap contributors (ODbL)", "medio")
            ok += 1
    if ok == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
