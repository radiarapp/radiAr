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
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone

SALIDA = os.path.join("datos", "pulso")
CONFIG = os.path.join("datos", "avisos", "config.json")

# Cuanta historia se mira y que hace falta para publicar una zona.
DIAS = 7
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


def redondo(v, pais):
    """Con centavos en reales y pesos mexicanos (1.83 no es 2); entero en los demas."""
    return round(v, 2) if pais in ("BR", "MX") else round(v)


def main():
    cfg = leer_config()
    base = (cfg.get("url") or "").strip().rstrip("/")
    clave = (cfg.get("clave") or "").strip()
    if not base or not clave:
        print("Falta la direccion o la clave en", CONFIG, "- no hay nada que hacer todavia.")
        return
    paises = list(cfg.get("palabras", {}).keys()) or ["AR"]

    # 26 dic: la tabla no se puede leer desde afuera (bien: tiene el numero de cada chofer). Se lee una vista de
    # Supabase que ya entrega solo promedios de zonas con dos choferes o mas de los ultimos 7 dias.
    url = base + "/rest/v1/pulso_promedios?select=pais,zona,hora,porkm,muestras&limit=" + str(TOPE_FILAS)
    # Si no se puede leer, que falle y se vea: antes quedaba vacio sin avisar y nadie se enteraba.
    filas = pedir(url, clave)
    print("promedios leidos:", len(filas))

    por_pais = defaultdict(list)
    for f in filas:
        por_pais[(f.get("pais") or "AR").upper()].append(f)

    os.makedirs(SALIDA, exist_ok=True)
    for pais in {**{p: [] for p in paises}, **por_pais}:
        zonas, salen = [], []
        for f in por_pais.get(pais, []):
            zona = (f.get("zona") or "").strip()
            if not zona:
                continue
            fila = {"zona": zona, "porkm": redondo(float(f["porkm"]), pais), "muestras": int(f["muestras"])}
            if f.get("hora") is None:
                zonas.append(fila)
            else:
                salen.append({**fila, "hora": int(f["hora"])})
        salen.sort(key=lambda x: (-x["muestras"], x["zona"], x["hora"]))
        salen = salen[:TOPE_SALIDA]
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
