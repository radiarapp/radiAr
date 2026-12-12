#!/usr/bin/env python3
"""12 dic (el dueno): el pulso de la calle.

Cada celular manda, de vez en cuando y sin decir quien es, una sola linea: en que zona estaba,
a que hora, que dia, y a cuanto el kilometro venian las ofertas que vio. Este trabajo junta todo
eso y arma un promedio por zona y por hora, que despues cada chofer baja y usa para decidir
donde pararse.

Nada de esto identifica a nadie: no viaja el nombre, ni la calle, ni el telefono, ni el recorrido.
Solo barrio y localidad, la hora, y un numero.

Para que una zona salga publicada tienen que haberla visto AL MENOS DOS choferes distintos. Con
uno solo no se publica: ni sirve como promedio ni es sano para la privacidad de ese chofer.
"""

import json
import os
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

SALIDA = os.path.join("datos", "pulso")
CONFIG = os.path.join("datos", "avisos", "config.json")

# Cuanta historia se mira y que hace falta para publicar una zona.
DIAS = 7
MIN_CHOFERES = 2
MIN_MUESTRAS = 3
TOPE_FILAS = 60000
TOPE_SALIDA = 600


def leer_config():
    with open(CONFIG, "r", encoding="utf-8") as f:
        return json.load(f)


def pedir(url, clave):
    pedido = urllib.request.Request(url)
    pedido.add_header("apikey", clave)
    pedido.add_header("Authorization", "Bearer " + clave)
    with urllib.request.urlopen(pedido, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def mediana(xs):
    ys = sorted(xs)
    n = len(ys)
    if n == 0:
        return 0.0
    if n % 2:
        return float(ys[n // 2])
    return (float(ys[n // 2 - 1]) + float(ys[n // 2])) / 2.0


def main():
    cfg = leer_config()
    base = (cfg.get("url") or "").strip().rstrip("/")
    clave = (cfg.get("clave") or "").strip()
    if not base or not clave:
        print("Falta la direccion o la clave en", CONFIG, "- no hay nada que hacer todavia.")
        return
    paises = list(cfg.get("palabras", {}).keys()) or ["AR"]

    desde = (datetime.now(timezone.utc) - timedelta(days=DIAS)).isoformat()
    url = (
        base
        + "/rest/v1/pulso?select=creado,chofer,pais,zona,hora,dia,porkm,ofertas"
        + "&creado=gte."
        + urllib.parse.quote(desde)
        + "&order=creado.desc&limit="
        + str(TOPE_FILAS)
    )
    try:
        filas = pedir(url, clave)
    except Exception as e:
        print("no se pudo leer el pulso:", e)
        filas = []
    print("filas leidas:", len(filas))

    por_pais = defaultdict(list)
    for f in filas:
        por_pais[(f.get("pais") or "AR").upper()].append(f)

    os.makedirs(SALIDA, exist_ok=True)
    for pais in {**{p: [] for p in paises}, **por_pais}:
        lista = por_pais.get(pais, [])
        grupos = defaultdict(lambda: {"choferes": set(), "valores": [], "ofertas": 0})
        por_zona = defaultdict(lambda: {"choferes": set(), "valores": [], "ofertas": 0})
        for f in lista:
            zona = (f.get("zona") or "").strip()
            if not zona:
                continue
            try:
                hora = int(f.get("hora"))
                porkm = float(f.get("porkm"))
                ofertas = int(f.get("ofertas") or 1)
            except Exception:
                continue
            if porkm <= 0 or hora < 0 or hora > 23:
                continue
            chofer = f.get("chofer") or "?"
            g = grupos[(zona, hora)]
            g["choferes"].add(chofer)
            g["valores"].append(porkm)
            g["ofertas"] += ofertas
            z = por_zona[zona]
            z["choferes"].add(chofer)
            z["valores"].append(porkm)
            z["ofertas"] += ofertas

        salen = []
        for (zona, hora), g in grupos.items():
            if len(g["choferes"]) < MIN_CHOFERES or len(g["valores"]) < MIN_MUESTRAS:
                continue
            salen.append({"zona": zona, "hora": hora, "porkm": round(mediana(g["valores"])), "muestras": len(g["valores"])})
        salen.sort(key=lambda x: (-x["muestras"], x["zona"], x["hora"]))
        salen = salen[:TOPE_SALIDA]

        zonas = []
        for zona, z in por_zona.items():
            if len(z["choferes"]) < MIN_CHOFERES or len(z["valores"]) < MIN_MUESTRAS:
                continue
            zonas.append({"zona": zona, "porkm": round(mediana(z["valores"])), "muestras": len(z["valores"])})
        zonas.sort(key=lambda x: -x["porkm"])
        zonas = zonas[:TOPE_SALIDA]

        salida = {
            "version": 1,
            "pais": pais,
            "generado": datetime.now(timezone.utc).isoformat(),
            "dias": DIAS,
            "zonas": zonas,
            "zona_hora": salen,
        }
        camino = os.path.join(SALIDA, "pulso_%s.json" % pais)
        with open(camino, "w", encoding="utf-8") as f:
            json.dump(salida, f, ensure_ascii=False, separators=(",", ":"))
        print(pais, "zonas:", len(zonas), "zona+hora:", len(salen))


if __name__ == "__main__":
    main()
