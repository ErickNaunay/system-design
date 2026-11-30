from dataclasses import dataclass
from datetime import date, time

OCUPADA = "ocupada"
LIBERADA = "liberada"

@dataclass(frozen=True)
class EventoCalendario:
    tipo: str
    cancha: object
    fecha: date
    hora_inicio: time
    hora_fin: time
    titular: object


class Calendario:

    EVENTOS = (OCUPADA, LIBERADA)

    def __init__(self):

        self._suscriptores = {OCUPADA: [], LIBERADA: []}

    def suscribir(self, tipo_evento, callback):
        if tipo_evento not in self._suscriptores:
            raise ValueError(f"Evento desconocido: {tipo_evento}. Use uno de {self.EVENTOS}.")
        if callback not in self._suscriptores[tipo_evento]:
            self._suscriptores[tipo_evento].append(callback)

    def desuscribir(self, tipo_evento, callback):
        if tipo_evento in self._suscriptores and callback in self._suscriptores[tipo_evento]:
            self._suscriptores[tipo_evento].remove(callback)

    def publicar(self, tipo_evento, cancha, fecha, hora_inicio, hora_fin, titular):
        if tipo_evento not in self._suscriptores:
            raise ValueError(f"Evento desconocido: {tipo_evento}.")
        evento = EventoCalendario(tipo_evento, cancha, fecha, hora_inicio, hora_fin, titular)

        for callback in list(self._suscriptores[tipo_evento]):
            callback(evento)
        return evento
