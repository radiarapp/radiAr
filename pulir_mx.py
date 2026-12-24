#!/usr/bin/env python3
"""radiAr Mexico: repaso final de los datos ya armados (se puede correr muchas veces). Solo toca archivos de MX."""
import json, math, os, re, unicodedata

FALSAS = {"ninguno", "sin nombre", "conocido", "domicilio conocido", "s n", "sn"}
CDMX = ["alvaro_obregon_ciudad_de_mexico", "azcapotzalco", "benito_juarez_ciudad_de_mexico", "coyoacan",
        "cuajimalpa_de_morelos", "cuauhtemoc_ciudad_de_mexico", "gustavo_a_madero", "iztacalco", "iztapalapa",
        "la_magdalena_contreras", "miguel_hidalgo", "milpa_alta", "tlahuac", "tlalpan",
        "venustiano_carranza_ciudad_de_mexico", "xochimilco"]
ESC = "datos/escuelas/MX/"


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def leer(r):
    with open(r, encoding="utf-8") as f:
        return json.load(f)


def guardar(r, d):
    with open(r, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))


def km(a, b, c, d):
    return math.hypot((a - c) * 111.0, (b - d) * 111.0 * math.cos(math.radians(a)))


def calle_limpia(s):
    """Saca de una calle lo que la oferta nunca escribe: numero de puerta, 'tianguis ...', 'entre ...'."""
    s = re.split(r"\b(?:tianguis|entre|frente|a un costado|colonia|col|bazar)\b", s)[0]
    s = re.sub(r"\b(?:no|num|numero)\s+\d+.*$", "", s)
    return " ".join(s.split())


def pares(todas):
    r = []
    for par in todas:
        if len(par) != 2:
            continue
        a, b = par
        m = re.search(r"\bentre\s+(.+)$", a)
        cruces = [b] + ([m.group(1)] if m else [])
        base = calle_limpia(a)
        for c in cruces:
            for x in re.split(r"\s+e\s+(?=[a-z]{4})", c):
                x = calle_limpia(x)
                if len(base) < 4 or len(x) < 4 or x == base or x in base or base in x:
                    continue
                if "periferico" in base and "periferico" in x:
                    continue
                if [base, x] not in r:
                    r.append([base, x])
    return r


def cruces(ruta):
    if not os.path.exists(ruta):
        return
    d = leer(ruta)
    items = []
    for i in d["items"]:
        if i.get("claves"):
            i["claves"] = [k for k in i["claves"] if not re.fullmatch(
                r"tianguis (lunes|martes|miercoles|jueves|viernes|sabados?|domingos?)", norm(k))]
        if i.get("todas"):
            i["todas"] = pares(i["todas"])
        if str(i.get("fuente", "")).startswith("ZapopanLab") and not i.get("la"):
            i["la"], i["lo"] = 20.72, -103.39
        if i.get("todas") or i.get("claves"):
            items.append(i)
    d["items"] = items
    if "total" in d:
        d["total"] = len(items)
    guardar(ruta, d)
    print("PULIDO", ruta, len(items), flush=True)


def boliches():
    ruta = "datos/boliches/boliches_MX.json"
    d = leer(ruta)
    for b in d["boliches"]:
        if norm(b.get("c")) in FALSAS:
            del b["c"]
        # "CENTROS NOCTURNOS ... SIN NOMBRE" no es un nombre: la alerta sale sin nombre.
        if "sin nombre" in norm(b.get("n")):
            b["n"] = ""
    guardar(ruta, d)


LUGAR = {
    "terminales": r"\b(terminal|central|autobuses|camionera)\b",
    "estaciones": r"\b(estacion|metro|tren)\b",
    "aeropuertos": r"\b(aeropuerto|aerodromo|aeropista|base aerea)\b",
    "peajes": r"\b(peaje|caseta|cuota|puente internacional)\b",
}


def transporte():
    """Un nombre suelto ('1 de mayo') tambien es una calle: solo quedan las frases que dicen que lugar es."""
    for n, patron in LUGAR.items():
        ruta = "datos/transporte/%s_MX.json" % n
        if not os.path.exists(ruta):
            continue
        d = leer(ruta)
        items = []
        for i in d["items"]:
            i["claves"] = [k for k in i.get("claves", [])
                           if re.search(patron, norm(k)) and not re.match(r"(rodoviaria|estacao|aeroporto)\b", norm(k))]
            if i["claves"] or (i.get("la") and i.get("lo")):
                items.append(i)
        if n == "peajes":
            items = list({tuple(i["claves"]): i for i in items}.values())
        d["items"] = items
        if "total" in d:
            d["total"] = len(items)
        guardar(ruta, d)
        print("PULIDO", ruta, len(items), sum(len(i["claves"]) for i in items), flush=True)


def repetidas(ruta):
    """Saca renglones identicos."""
    d = leer(ruta)
    d["items"] = list({json.dumps(i, sort_keys=True): i for i in d["items"]}.values())
    if "total" in d:
        d["total"] = len(d["items"])
    guardar(ruta, d)
    print("SIN REPETIDAS", ruta, len(d["items"]), flush=True)


def copia(slug, archivos, nombre):
    """Archivo de escuelas con el nombre que usa la oferta (el celular busca ese nombre en la direccion)."""
    esc, base = [], None
    for a in archivos:
        if os.path.exists(ESC + a + ".json"):
            base = leer(ESC + a + ".json")
            esc += base["escuelas"]  # todas: las que no tienen numero avisan por cercania
    if not esc:
        return 0
    base.update({"zona": nombre, "total": len(esc), "con_direccion": sum(1 for e in esc if e.get("h")), "escuelas": esc, "copia": True})
    guardar(ESC + slug + ".json", base)
    return len(esc)


def escuelas():
    ciudades = leer("datos/osm/MX/_indice.json")["lista"]
    print("COPIA ciudad_de_mexico", copia("ciudad_de_mexico", CDMX, "Ciudad de México"), flush=True)
    propios = {z["archivo"][:-5]: z for z in leer(ESC + "_indice.json")["zonas"]}
    centro = {}
    for slug in propios:
        g = [e for e in leer(ESC + propios[slug]["archivo"])["escuelas"] if e.get("la")]
        if g:
            la = sorted(e["la"] for e in g)[len(g) // 2]
            lo = sorted(e["lo"] for e in g)[len(g) // 2]
            centro[slug] = (la, lo, len(g))
    fijas = [("Tlaquepaque", 20.64, -103.31), ("Guadalupe", 25.68, -100.26), ("Tonala", 20.62, -103.24),
             ("Tlalnepantla", 19.54, -99.19), ("Ecatepec", 19.6, -99.05), ("San Nicolas", 25.74, -100.3)]
    lista = fijas + [(c["n"], c["la"], c["lo"]) for c in ciudades]
    hechas = {}
    for nombre, la, lo in lista:
        slug = norm(nombre).replace(" ", "_")
        if slug in propios or slug in hechas or slug == "ciudad_de_mexico":
            continue
        patron = re.compile(r"(san_pedro_)?%s(_.+)?$" % re.escape(slug))
        cerca = [(n, a) for a, (x, y, n) in centro.items() if patron.match(a) and km(la, lo, x, y) <= 15]
        if cerca:
            hechas[slug] = copia(slug, [max(cerca)[1]], nombre)
    print("COPIAS por ciudad", len(hechas), sum(hechas.values()), flush=True)


def main():
    cruces("datos/inundables/inundables_MX.json")
    cruces("datos/ferias/ferias_MX.json")
    repetidas("datos/ferias/ferias_MX.json")
    transporte()
    boliches()
    escuelas()


if __name__ == "__main__":
    main()
