from datetime import timedelta

from casos_de_uso.reloj import Reloj


class RelojSimulado(Reloj):

    def __init__(self, momento_inicial):
        self._momento = momento_inicial

    def ahora(self):
        return self._momento

    def avanzar(self, segundos=0, minutos=0, horas=0, dias=0):
        delta = timedelta(seconds=segundos, minutes=minutos, hours=horas, days=dias)
        if delta < timedelta(0):
            raise ValueError("El reloj simulado no puede retroceder.")
        self._momento += delta
        return self._momento

    def fijar(self, momento):
        if momento < self._momento:
            raise ValueError("El reloj simulado no puede retroceder.")
        self._momento = momento
        return self._momento
