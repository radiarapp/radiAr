#!/usr/bin/env python3
"""radiAr: lluvia en vivo por ciudad, cada hora.
Fuente: MET Norway, Locationforecast 2.0 (api.met.no), licencia CC BY 4.0: "Datos del tiempo: MET Norway".
Para cada ciudad se mira la lluvia prevista para la proxima hora en su centro (coordenadas aproximadas).
Si en la ULTIMA hora llovio 15 mm o mas (lluvia fuerte segun el SMN), la app prende la alerta INUNDABLE en las calles marcadas
como inundables de esa ciudad. La app decide con "mm"; "lluvia" queda por compatibilidad.
Salida: datos/lluvia.json (unos pocos kilobytes: la app lo baja cada media hora)."""
import json
import os
import sys
import time
import unicodedata
import re
import urllib.request
from datetime import datetime, timezone

# MET Norway pide identificarse con el nombre de la app y un contacto (el repositorio).
UA = {"User-Agent": "radiAr-datos/1.0 github.com/radiarapp/radiAr"}
URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat}&lon={lon}"
UMBRAL_MM = 15.0

# nombre, pais, latitud, longitud (centro aproximado)
CIUDADES = [
    ("Buenos Aires", "AR", -34.61, -58.44),
    ("Quilmes", "AR", -34.73, -58.27), ("Bernal", "AR", -34.71, -58.28),
    ("Berazategui", "AR", -34.77, -58.21), ("Florencio Varela", "AR", -34.81, -58.28),
    ("Avellaneda", "AR", -34.66, -58.37), ("Lanus", "AR", -34.71, -58.39),
    ("Lomas de Zamora", "AR", -34.76, -58.41), ("Almirante Brown", "AR", -34.83, -58.39),
    ("Esteban Echeverria", "AR", -34.82, -58.47), ("Ezeiza", "AR", -34.85, -58.52),
    ("La Matanza", "AR", -34.77, -58.62), ("Moron", "AR", -34.65, -58.62),
    ("Merlo", "AR", -34.67, -58.73), ("Moreno", "AR", -34.65, -58.79),
    ("Hurlingham", "AR", -34.59, -58.64), ("Ituzaingo", "AR", -34.66, -58.67),
    ("Tres de Febrero", "AR", -34.60, -58.56), ("San Martin", "AR", -34.57, -58.54),
    ("Vicente Lopez", "AR", -34.53, -58.48), ("San Isidro", "AR", -34.47, -58.53),
    ("San Fernando", "AR", -34.44, -58.56), ("Tigre", "AR", -34.43, -58.58),
    ("San Miguel", "AR", -34.54, -58.71), ("Jose C Paz", "AR", -34.52, -58.77),
    ("Malvinas Argentinas", "AR", -34.49, -58.70), ("Pilar", "AR", -34.46, -58.91),
    ("Escobar", "AR", -34.35, -58.80), ("La Plata", "AR", -34.92, -57.95),
    ("Rosario", "AR", -32.95, -60.66), ("Cordoba", "AR", -31.42, -64.18),
    ("Mendoza", "AR", -32.89, -68.84), ("Mar del Plata", "AR", -38.00, -57.56),
    ("Tucuman", "AR", -26.82, -65.22), ("Santa Fe", "AR", -31.63, -60.70),
    ("Asuncion", "PY", -25.28, -57.63), ("Lambare", "PY", -25.34, -57.62),
    ("Fernando de la Mora", "PY", -25.32, -57.55), ("San Lorenzo", "PY", -25.34, -57.51),
    ("Luque", "PY", -25.27, -57.49), ("Capiata", "PY", -25.36, -57.45),
    ("Nemby", "PY", -25.39, -57.54), ("Villa Elisa", "PY", -25.37, -57.59),
    ("Mariano Roque Alonso", "PY", -25.20, -57.53), ("Limpio", "PY", -25.17, -57.49),
    ("Ciudad del Este", "PY", -25.51, -54.61), ("Encarnacion", "PY", -27.33, -55.87),
    ("Sao Paulo", "BR", -23.55, -46.63), ("Rio de Janeiro", "BR", -22.91, -43.20),
    ("Belo Horizonte", "BR", -19.92, -43.94), ("Porto Alegre", "BR", -30.03, -51.23),
    ("Curitiba", "BR", -25.43, -49.27), ("Salvador", "BR", -12.97, -38.50),
    ("Fortaleza", "BR", -3.73, -38.53), ("Recife", "BR", -8.05, -34.90),
    ("Brasilia", "BR", -15.79, -47.88),
]


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def lluvia_mm(lat, lon):
    req = urllib.request.Request(URL.format(lat=lat, lon=lon), headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        js = json.loads(r.read().decode("utf-8"))
    serie = js["properties"]["timeseries"]
    if not serie:
        return None
    d = serie[0].get("data", {})
    for clave in ("next_1_hours", "next_6_hours"):
        b = d.get(clave)
        if b and "details" in b and "precipitation_amount" in b["details"]:
            mm = float(b["details"]["precipitation_amount"])
            return mm if clave == "next_1_hours" else mm / 6.0
    return None


# 29 nov (el dueño): INUNDABLE solo si YA llovio muy fuerte en la ultima hora, no por llovizna ni por pronostico.
# Lluvia de la ultima hora: Open-Meteo (open-meteo.com, CC BY 4.0), modelo con radar/estaciones; si no responde,
# no se prende nada (el pronostico de MET Norway queda solo como dato).
OPEN_METEO = ("https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
              "&hourly=precipitation&past_hours=3&forecast_hours=1&timezone=UTC")


def ultima_hora_mm(lat, lon):
    req = urllib.request.Request(OPEN_METEO.format(lat=lat, lon=lon), headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        js = json.loads(r.read().decode("utf-8"))
    horas = js.get("hourly", {}).get("time", [])
    mm = js.get("hourly", {}).get("precipitation", [])
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:00")
    # el valor de la hora H es lo que llovio entre H-1 y H: la ultima hora completa es la de "ahora".
    mejor = None
    for h, v in zip(horas, mm):
        if h <= ahora and v is not None:
            mejor = float(v)
    return mejor


# 24 dic: Mexico. Una sola consulta cada 50 lugares (Open-Meteo acepta varias coordenadas juntas): no alarga la corrida.
# nombre, latitud, longitud, como lo nombra la oferta (sin nombres sueltos que tambien son colonias o estados).
CIUDADES_MX = [
    ("Ciudad de Mexico", 19.43, -99.13, ["ciudad de mexico", "cdmx"]),
    ("Iztapalapa", 19.36, -99.09, ["iztapalapa"]),
    ("Gustavo A Madero", 19.48, -99.11, ["gustavo a madero"]),
    ("Alvaro Obregon", 19.36, -99.2, ["alvaro obregon"]),
    ("Tlalpan", 19.29, -99.17, ["tlalpan"]),
    ("Coyoacan", 19.35, -99.16, ["coyoacan"]),
    ("Xochimilco", 19.26, -99.1, ["xochimilco"]),
    ("Tlahuac", 19.29, -99.0, ["tlahuac"]),
    ("Azcapotzalco", 19.49, -99.19, ["azcapotzalco"]),
    ("Iztacalco", 19.4, -99.1, ["iztacalco"]),
    ("Venustiano Carranza", 19.43, -99.1, ["venustiano carranza"]),
    ("Cuauhtemoc", 19.43, -99.15, ["cuauhtemoc cdmx", "cuauhtemoc ciudad de mexico"]),
    ("Benito Juarez", 19.38, -99.16, ["benito juarez cdmx", "benito juarez ciudad de mexico"]),
    ("Miguel Hidalgo", 19.43, -99.2, ["miguel hidalgo cdmx", "miguel hidalgo ciudad de mexico"]),
    ("Magdalena Contreras", 19.32, -99.23, ["magdalena contreras"]),
    ("Cuajimalpa", 19.36, -99.29, ["cuajimalpa"]),
    ("Milpa Alta", 19.19, -99.02, ["milpa alta"]),
    ("Tijuana", 32.54, -117.04, ["tijuana"]),
    ("Ecatepec", 19.6, -99.05, ["ecatepec"]),
    ("Leon", 21.12, -101.68, ["leon guanajuato", "leon gto", "leon de los aldama"]),
    ("Puebla", 19.04, -98.2, ["puebla"]),
    ("Ciudad Juarez", 31.74, -106.48, ["ciudad juarez", "cd juarez"]),
    ("Guadalajara", 20.67, -103.34, ["guadalajara"]),
    ("Zapopan", 20.72, -103.39, ["zapopan"]),
    ("Nezahualcoyotl", 19.41, -99.02, ["nezahualcoyotl"]),
    ("Chihuahua", 28.64, -106.08, ["chihuahua"]),
    ("Merida", 20.97, -89.62, ["merida"]),
    ("Cancun", 21.15, -86.84, ["cancun"]),
    ("Saltillo", 25.42, -100.99, ["saltillo"]),
    ("Aguascalientes", 21.88, -102.3, ["aguascalientes"]),
    ("Hermosillo", 29.09, -110.97, ["hermosillo"]),
    ("Mexicali", 32.64, -115.47, ["mexicali"]),
    ("San Luis Potosi", 22.15, -100.98, ["san luis potosi"]),
    ("Culiacan", 24.8, -107.39, ["culiacan"]),
    ("Queretaro", 20.59, -100.39, ["queretaro"]),
    ("Naucalpan de Juarez", 19.48, -99.23, ["naucalpan"]),
    ("Morelia", 19.7, -101.19, ["morelia"]),
    ("Reynosa", 26.09, -98.28, ["reynosa"]),
    ("Torreon", 25.54, -103.41, ["torreon"]),
    ("Acapulco", 16.87, -99.89, ["acapulco"]),
    ("Tlalnepantla", 19.54, -99.2, ["tlalnepantla"]),
    ("Tlaquepaque", 20.64, -103.31, ["tlaquepaque"]),
    ("Guadalupe", 25.68, -100.22, ["guadalupe nuevo leon", "guadalupe n l"]),
    ("Monterrey", 25.68, -100.32, ["monterrey"]),
    ("Durango", 24.02, -104.65, ["durango"]),
    ("Chimalhuacan", 19.43, -98.96, ["chimalhuacan"]),
    ("Tuxtla Gutierrez", 16.75, -93.12, ["tuxtla gutierrez"]),
    ("Apodaca", 25.78, -100.19, ["apodaca"]),
    ("Atizapan de Zaragoza", 19.54, -99.24, ["atizapan"]),
    ("Matamoros", 25.88, -97.51, ["matamoros"]),
    ("Ciudad Lopez Mateos", 19.57, -99.24, ["ciudad lopez mateos"]),
    ("Cuautitlan Izcalli", 19.65, -99.21, ["cuautitlan izcalli"]),
    ("General Escobedo", 25.81, -100.32, ["general escobedo"]),
    ("Irapuato", 20.68, -101.35, ["irapuato"]),
    ("Xalapa", 19.54, -96.91, ["xalapa"]),
    ("Tonala", 20.62, -103.24, ["tonala"]),
    ("Mazatlan", 23.2, -106.42, ["mazatlan"]),
    ("Nuevo Laredo", 27.49, -99.51, ["nuevo laredo"]),
    ("San Nicolas de los Garza", 25.76, -100.29, ["san nicolas de los garza"]),
    ("Veracruz", 19.2, -96.14, ["veracruz"]),
    ("Celaya", 20.52, -100.81, ["celaya"]),
    ("Tepic", 21.51, -104.89, ["tepic"]),
    ("Uruapan", 19.41, -102.05, ["uruapan"]),
    ("Cuernavaca", 18.92, -99.23, ["cuernavaca"]),
    ("Villahermosa", 17.99, -92.94, ["villahermosa"]),
    ("Ciudad Victoria", 23.74, -99.14, ["ciudad victoria"]),
    ("Ensenada", 31.87, -116.6, ["ensenada"]),
    ("Ciudad Obregon", 27.48, -109.93, ["ciudad obregon"]),
    ("Ixtapaluca", 19.31, -98.88, ["ixtapaluca"]),
    ("Soledad de Graciano Sanchez", 22.19, -100.94, ["soledad de graciano sanchez"]),
    ("Playa del Carmen", 20.65, -87.08, ["playa del carmen"]),
    ("Santa Catarina", 25.67, -100.46, ["santa catarina nuevo leon", "santa catarina n l"]),
    ("Gomez Palacio", 25.57, -103.49, ["gomez palacio"]),
    ("Los Mochis", 25.79, -108.99, ["los mochis"]),
    ("Pachuca", 20.12, -98.74, ["pachuca"]),
    ("Tampico", 22.22, -97.86, ["tampico"]),
    ("Tehuacan", 18.46, -97.39, ["tehuacan"]),
    ("Ciudad Nicolas Romero", 19.62, -99.3, ["nicolas romero"]),
    ("Coacalco", 19.64, -99.09, ["coacalco"]),
    ("Heroica Nogales", 31.33, -110.94, ["nogales"]),
    ("Oaxaca", 17.06, -96.73, ["oaxaca de juarez", "oaxaca"]),
    ("La Paz", 24.16, -110.32, ["la paz baja california sur", "la paz b c s", "la paz bcs"]),
    ("Campeche", 19.84, -90.54, ["campeche"]),
    ("Monclova", 26.9, -101.42, ["monclova"]),
    ("Chilpancingo", 17.55, -99.5, ["chilpancingo"]),
    ("Puerto Vallarta", 20.64, -105.22, ["puerto vallarta"]),
    ("Toluca", 19.29, -99.66, ["toluca"]),
    ("Silao", 20.94, -101.43, ["silao"]),
    ("Tapachula", 14.9, -92.26, ["tapachula"]),
    ("Coatzacoalcos", 18.14, -94.43, ["coatzacoalcos"]),
    ("Ciudad Madero", 22.25, -97.84, ["ciudad madero"]),
    ("Cabo San Lucas", 22.89, -109.92, ["cabo san lucas"]),
    ("Ciudad del Carmen", 18.65, -91.81, ["ciudad del carmen"]),
    ("San Cristobal de las Casas", 16.74, -92.64, ["san cristobal de las casas"]),
    ("Poza Rica", 20.53, -97.45, ["poza rica"]),
    ("San Juan del Rio", 20.4, -99.99, ["san juan del rio"]),
    ("San Luis Rio Colorado", 32.44, -114.77, ["san luis rio colorado"]),
    ("Chalco de Diaz Covarrubias", 19.26, -98.9, ["chalco"]),
    ("Jiutepec", 18.88, -99.18, ["jiutepec"]),
    ("Piedras Negras", 28.69, -100.54, ["piedras negras"]),
    ("Chicoloapan", 19.42, -98.9, ["chicoloapan"]),
    ("Chetumal", 18.5, -88.3, ["chetumal"]),
    ("Salamanca", 20.57, -101.19, ["salamanca"]),
    ("Ciudad Acuna", 29.32, -100.96, ["ciudad acuna"]),
    ("Manzanillo", 19.05, -104.32, ["manzanillo"]),
    ("Cuautla", 18.83, -98.94, ["cuautla"]),
    ("Zamora", 19.98, -102.28, ["zamora michoacan"]),
]


def ultima_hora_mm_varias(lugares):
    url = OPEN_METEO.format(lat=",".join(str(x[1]) for x in lugares), lon=",".join(str(x[2]) for x in lugares))
    js = None
    for intento in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
                js = json.loads(r.read().decode("utf-8"))
            break
        except Exception as e:
            print("fallo open-meteo MX", intento + 1, str(e)[:100], flush=True)
            time.sleep(3)
    if js is None:
        return [None] * len(lugares)
    if isinstance(js, dict):
        js = [js]
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:00")
    sal = []
    for j in js:
        mejor = None
        for h, v in zip(j.get("hourly", {}).get("time", []), j.get("hourly", {}).get("precipitation", [])):
            if h <= ahora and v is not None:
                mejor = float(v)
        sal.append(mejor)
    return sal if len(sal) == len(lugares) else [None] * len(lugares)


def lluvia_mexico():
    sal = []
    for i in range(0, len(CIUDADES_MX), 50):
        grupo = CIUDADES_MX[i:i + 50]
        for (nombre, _, _, claves), mm in zip(grupo, ultima_hora_mm_varias(grupo)):
            if mm is not None:
                sal.append({"ciudad": nombre, "pais": "MX", "claves": claves, "mm": round(mm, 1), "lluvia": mm >= UMBRAL_MM})
    print("ciudades MX:", len(sal), "de", len(CIUDADES_MX), flush=True)
    return sal


def main():
    sal, errores = [], 0
    # 24 dic: la ultima hora de todas las ciudades en pocas consultas (de a una, varias se colgaban y la corrida se cortaba
    # a los 10 minutos). Si alguna falta, se pide sola como antes.
    previas = {}
    for i in range(0, len(CIUDADES), 50):
        grupo = [(n, la, lo) for n, _, la, lo in CIUDADES[i:i + 50]]
        previas.update(zip([g[0] for g in grupo], ultima_hora_mm_varias(grupo)))
    for nombre, pais, lat, lon in CIUDADES:
        try:
            prox = lluvia_mm(lat, lon)
        except Exception as e:
            print("fallo met", nombre, str(e)[:100], flush=True)
            prox = None
        try:
            pasada = previas.get(nombre)
            if pasada is None:
                pasada = ultima_hora_mm(lat, lon)
        except Exception as e:
            print("fallo open-meteo", nombre, str(e)[:100], flush=True)
            pasada = None
        # solo lo que YA llovio en la ultima hora; sin ese dato no se prende nada (mejor sin alerta que de mas)
        mm = pasada
        if mm is None:
            errores += 1
        else:
            sal.append({"ciudad": nombre, "pais": pais, "claves": [norm(nombre)], "mm": round(mm, 1),
                        "mm_ultima_hora": None if pasada is None else round(pasada, 1),
                        "mm_proxima_hora": None if prox is None else round(prox, 1),
                        "lluvia": mm >= UMBRAL_MM})
        time.sleep(0.3)
    # Mexico aparte: si algo falla, los demas paises salen igual.
    try:
        sal += lluvia_mexico()
    except Exception as e:
        print("fallo MX", str(e)[:100], flush=True)
    if not sal:
        sys.exit(1)
    os.makedirs("datos", exist_ok=True)
    obj = {"schema_version": 1, "generado": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
           "fuente": "Open-Meteo (ultima hora) y MET Norway (proxima hora), CC BY 4.0", "umbral_mm": UMBRAL_MM, "estimado": True,
           "ciudades": sal}
    with open("datos/lluvia.json", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print("ciudades:", len(sal), "con lluvia:", sum(1 for c in sal if c["lluvia"]), "errores:", errores, flush=True)


if __name__ == "__main__":
    main()
