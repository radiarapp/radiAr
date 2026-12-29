#!/usr/bin/env python3
"""radiAr: arma la lista de avisos de los choferes.

Lee lo que los choferes grabaron por voz (Supabase) y publica una lista limpia en GitHub.
Los celulares bajan de GitHub, nunca de Supabase: asi la cuenta gratis aguanta cualquier
cantidad de choferes, porque GitHub reparte y no cobra por eso.

Dos clases de aviso:
  TEMPORAL  (corte, inundado, operativo): sale solo y vence a las pocas horas.
  FIJO      (zona roja, calle cerrada): espera a que varios choferes distintos coincidan
            en el mismo lugar, y se olvida si nadie lo repite en un buen tiempo.

Todo lo que se puede cambiar (el interruptor, las palabras, los numeros) vive en
datos/avisos/config.json, para no tener que sacar una app nueva.
"""
import json
import os
import re
import unicodedata
import urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

CONFIG = "datos/avisos/config.json"
# Palabritas que no dicen nada del lugar y cambian de chofer a chofer.
RELLENO = {"al", "a", "de", "del", "la", "el", "los", "las", "y", "e", "entre",
           "esquina", "altura", "nro", "numero", "n", "con", "en"}
# 29 dic: aca termina el nombre del lugar ("mitre y calchaqui", "estacion ezpeleta sentido capital").
CORTA = {"y", "e", "entre", "esquina", "con", "sentido", "hacia", "cerca", "frente", "antes", "despues", "pasando", "por"}
SALIDA = "datos/avisos"
VERSION = 1


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower()).strip()


def http(url, clave):
    req = urllib.request.Request(url, headers={
        "apikey": clave,
        "Authorization": "Bearer " + clave,
        "Accept": "application/json",
        "User-Agent": "radiAr-bot",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def lugar_clave(texto, lugares):
    """Una llave para decir si dos avisos hablan del mismo lugar.

    Se arma igual que las escuelas: la palabra de lugar, el nombre de la calle y la altura
    redondeada a la cuadra. Se tiran las palabritas de relleno ("al", "de", "altura") para que
    "Mitre al 300" y "Mitre 300" den lo mismo, y se aceptan calles con numero ("ruta 2",
    "calle 25 de mayo"). Devuelve None si no se le entiende el lugar: sin lugar no se publica.
    """
    t = " " + norm(texto) + " "
    # Se toma la palabra de lugar que aparece PRIMERO en la frase, no la primera de la lista.
    mejor = None
    for p in lugares:
        i = t.find(" " + p + " ")
        if i >= 0 and (mejor is None or i < mejor[0]):
            mejor = (i, p)
    if mejor is None:
        return None
    i, p = mejor
    resto = []
    for x in t[i + len(p) + 2:].split():
        if x in CORTA and resto:
            break
        if x not in RELLENO:
            resto.append(x)
    nombre = []
    altura = None
    for tok in resto[:6]:
        if tok.isdigit():
            n = int(tok)
            # Un numero grande es la altura y corta ahi. Uno chico es parte del nombre
            # de la calle ("ruta 2", "calle 25 de mayo").
            if n >= 100:
                altura = n
                break
            nombre.append(tok)
        else:
            nombre.append(tok)
        if len(nombre) >= 3:
            break
    if not nombre:
        return None
    clave = " ".join(nombre)
    # 29 dic (el dueno): "estacion ezpeleta" es la estacion de tren, no toda la localidad. La app la busca
    # en el mapa y avisa a 100 metros a la redonda.
    if p in ("estacion", "estacao"):
        return p + " " + clave
    if altura is not None:
        clave += " " + str(altura // 100)
    return clave


def cargar_config():
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


def main():
    cfg = cargar_config()
    url = (cfg.get("url") or "").strip().rstrip("/")
    clave = (cfg.get("clave") or "").strip()
    if not url or not clave:
        print("Falta la direccion o la clave en", CONFIG, "- no hay nada que hacer todavia.")
        return
    horas = int(cfg.get("horas_temporal", 2))
    minimo = int(cfg.get("choferes_para_fijar", 2))
    dias = int(cfg.get("dias_para_olvidar", 30))
    minutos = int(cfg.get("minutos_entre_avisos", 10))
    palabras = cfg.get("palabras", {})

    ahora = datetime.now(timezone.utc)
    desde = (ahora - timedelta(days=dias)).isoformat()
    # 27 dic: la tabla ya no se puede leer desde afuera. Se lee una vista sin el numero de cada chofer:
    # "chofer" ahi es solo un orden (1, 2, 3) para saber si dos avisos iguales son de personas distintas.
    filas = http(f"{url}/rest/v1/avisos_publicos?select=*&creado=gte.{urllib.parse.quote(desde)}&order=creado.desc&limit=20000", clave)
    print("avisos leidos:", len(filas))

    por_pais = {}
    for f in filas:
        p = (f.get("pais") or "AR").upper()
        por_pais.setdefault(p, []).append(f)

    os.makedirs(SALIDA, exist_ok=True)
    for pais, lista in {**{p: [] for p in palabras}, **por_pais}.items():
        pal = palabras.get(pais) or palabras.get("AR") or {}
        lugares = pal.get("lugares", [])
        temporales = set(pal.get("temporales", []))
        fijos = set(pal.get("fijos", []))

        salen = []
        pendientes = {}
        for f in lista:
            hecho = norm(f.get("hecho"))
            texto = f.get("texto") or ""
            clave_lugar = lugar_clave(texto, lugares)
            # 12 dic (el dueno): el celular ya reconoce calles de su mapa aunque el chofer no diga
            # "avenida" ni "calle" ("piquete en republica de cuba"). Ese nombre ya viene resuelto
            # en la columna "lugar": si el texto solo no alcanza, la llave se arma con eso.
            if not clave_lugar and lugares:
                lug = norm(f.get("lugar") or "")
                if lug:
                    clave_lugar = lugar_clave(lugares[0] + " " + lug, lugares)
            if not clave_lugar or not hecho:
                continue
            try:
                creado = datetime.fromisoformat(str(f.get("creado")).replace("Z", "+00:00"))
            except Exception:
                continue
            if hecho in temporales:
                # Vence solo. Si ya vencio, no se publica.
                if ahora - creado <= timedelta(hours=horas):
                    salen.append({
                        "tipo": "temporal",
                        "hecho": hecho,
                        "lugar": clave_lugar,
                        "texto": texto[:160],
                        "desde": creado.isoformat(),
                        "hasta": (creado + timedelta(hours=horas)).isoformat(),
                    })
            elif hecho in fijos:
                # Espera a varios choferes distintos, separados en el tiempo.
                k = (hecho, clave_lugar)
                pendientes.setdefault(k, []).append((creado, f.get("chofer") or ""))

        for (hecho, clave_lugar), avisos in pendientes.items():
            avisos.sort()
            buenos = []
            for creado, chofer in avisos:
                # Un mismo chofer cuenta una sola vez, y dos avisos muy pegados cuentan como uno.
                if any(c == chofer for _, c in buenos):
                    continue
                if buenos and creado - buenos[-1][0] < timedelta(minutes=minutos):
                    continue
                buenos.append((creado, chofer))
            if len(buenos) >= minimo:
                salen.append({
                    "tipo": "fijo",
                    "hecho": hecho,
                    "lugar": clave_lugar,
                    "choferes": len(buenos),
                    "desde": buenos[0][0].isoformat(),
                    "hasta": (buenos[-1][0] + timedelta(days=dias)).isoformat(),
                })

        salen.sort(key=lambda x: x["desde"], reverse=True)
        destino = os.path.join(SALIDA, f"avisos_{pais}.json")
        with open(destino, "w", encoding="utf-8") as f:
            json.dump({
                "version": VERSION,
                "pais": pais,
                "generado": ahora.isoformat(),
                "avisos": salen[:400],
            }, f, ensure_ascii=False, separators=(",", ":"))
        print(pais, "publicados:", len(salen))


if __name__ == "__main__":
    main()
