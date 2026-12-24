#!/usr/bin/env python3
"""radiAr: ferias (tianguis) y estadios de Mexico. Archivo aparte: usa los programas de AR sin cambiarlos.
Salida: datos/ferias/ferias_MX.json y datos/estadios_MX.json (OpenStreetMap y Wikidata)."""
import ferias_osm
import estadios_datos

ferias_osm.PAISES = {"MX": {"area": 'area["ISO3166-1"="MX"][admin_level=2]->.a;', "bboxes": [None]}}
estadios_datos.PAISES = {"MX": "Q96"}

if __name__ == "__main__":
    fallas = 0
    for programa in (ferias_osm, estadios_datos):
        try:
            programa.main()
        except SystemExit as e:
            fallas += 1 if e.code else 0
        except Exception as e:
            print("fallo", programa.__name__, e, flush=True)
            fallas += 1
    raise SystemExit(1 if fallas == 2 else 0)
