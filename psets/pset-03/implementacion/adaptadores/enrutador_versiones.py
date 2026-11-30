PREFIJO_V1 = "/v1"
PREFIJO_V2 = "/v2"


class EnrutadorVersiones:

    def __init__(self, destino_v1, destino_v2):
        self._v1 = destino_v1
        self._v2 = destino_v2

    def manejar(self, metodo, ruta, cuerpo=None, cabeceras=None):
        if metodo.upper() == "GET" and ruta.partition("?")[0] == "/balanceador/estado":
            return 200, {"v1": self._estado(self._v1), "v2": self._estado(self._v2)}
        if self._tiene_prefijo(ruta, PREFIJO_V2):
            return self._v2.manejar(metodo, ruta, cuerpo, cabeceras)
        if self._tiene_prefijo(ruta, PREFIJO_V1):
            ruta = ruta[len(PREFIJO_V1):] or "/"
        return self._v1.manejar(metodo, ruta, cuerpo, cabeceras)

    @staticmethod
    def _estado(destino):
        estado = getattr(destino, "estado", None)
        return estado() if estado is not None else {}

    @staticmethod
    def _tiene_prefijo(ruta, prefijo):
        camino = ruta.partition("?")[0]
        return camino == prefijo or camino.startswith(prefijo + "/")
