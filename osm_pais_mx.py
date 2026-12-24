#!/usr/bin/env python3
"""radiAr: mapa de Mexico. Archivo aparte: usa osm_pais.py sin cambiarlo.

Entran las city, town y village de OpenStreetMap, con o sin poblacion cargada,
primero las de mas habitantes, hasta MAXIMO nombres distintos.

Uso: python osm_pais_mx.py <archivo.osm.pbf>
"""
import sys

import osm_pais

MAXIMO = 12000
osm_pais.MIN_POB_PUEBLO = 0  # solo para esta corrida (Mexico)


class CiudadesMX(osm_pais.Ciudades):
    def apply_file(self, *args, **kwargs):
        super().apply_file(*args, **kwargs)
        vistos, elegidas = set(), []
        for c in sorted(self.c, key=lambda x: -x["p"]):
            s = osm_pais.slug(c["n"])
            if s and s not in vistos:
                vistos.add(s)
                elegidas.append(c)
        print("MX lugares con nombre distinto:", len(elegidas), flush=True)
        self.c = elegidas[:MAXIMO]


osm_pais.Ciudades = CiudadesMX

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "MX", sys.argv[1]]
    osm_pais.main()
