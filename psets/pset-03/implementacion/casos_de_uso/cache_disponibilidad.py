from dataclasses import dataclass
from datetime import datetime, timedelta

from dominio.calendario import LIBERADA, OCUPADA


@dataclass(frozen=True)
class _Entrada:
    disponible: bool
    vence: datetime


class CacheDisponibilidad:

    def __init__(self, calendario, reloj, ttl_segundos=20):
        self._reloj = reloj
        self._ttl = timedelta(seconds=ttl_segundos)
        self._entradas = {}
        self._consultas = 0
        self._aciertos = 0
        self._fallos = 0
        calendario.suscribir(OCUPADA, self._al_cambiar)
        calendario.suscribir(LIBERADA, self._al_cambiar)

    def disponible(self, nodo, fecha, franja):
        clave = (nodo, fecha, franja)
        ahora = self._reloj.ahora()
        entrada = self._entradas.get(clave)
        self._consultas += 1

        if entrada is not None:
            if ahora < entrada.vence:
                self._aciertos += 1
                return entrada.disponible          # Acierto: entrada vigente.
            del self._entradas[clave]              # Vencida: se descarta.

        self._fallos += 1
        valor = nodo.disponible(fecha, franja)
        self._entradas[clave] = _Entrada(valor, ahora + self._ttl)
        return valor

    def invalidar_fecha(self, fecha):
        for clave in [c for c in self._entradas if c[1] == fecha]:
            del self._entradas[clave]

    def tamano(self):
        return len(self._entradas)

    def estadisticas(self):
        return {"consultas": self._consultas, "aciertos": self._aciertos,
                "fallos": self._fallos, "entradas": len(self._entradas)}

    def _al_cambiar(self, evento):
        self.invalidar_fecha(evento.fecha)
