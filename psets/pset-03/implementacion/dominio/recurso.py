import threading
from dataclasses import dataclass, replace
from datetime import date

from dominio.franja_horaria import FranjaHoraria

ACTIVA = "Activa"
CANCELADA = "Cancelada"
NO_SHOW = "No Show"  

@dataclass(frozen=True)
class ReservaRecurso:
    id: int
    titular_id: int
    fecha: date
    franja: FranjaHoraria
    estado: str = ACTIVA

    def activa(self):
        return self.estado == ACTIVA


    @property
    def hora_inicio(self):
        return self.franja.hora_inicio

    def se_solapa_con(self, fecha, franja):
        return (self.fecha == fecha and self.franja.hora_inicio < franja.hora_fin and self.franja.hora_fin > franja.hora_inicio)


class Recurso:

    def __init__(self, id_recurso, nombre, deporte):
        self._id = id_recurso
        self._nombre = nombre
        self._deporte = deporte
        self._reservas = []
        self._siguiente_id = 1
        self._candado = threading.Lock()

    def id(self):
        return self._id

    def nombre(self):
        return self._nombre

    def deporte(self):
        return self._deporte


    def reservas(self):
        return tuple(self._reservas)

    def reservas_activas_de(self, titular_id, fecha):

        reservas_activas = []

        for reserva in self._reservas:
            if reserva.activa() and reserva.titular_id == titular_id and reserva.fecha == fecha:
                reservas_activas.append(reserva)
        return tuple(reservas_activas)


    def reservar(self, titular_id, politica_limite, fecha, franja):

        with self._candado:
            for existente in self._reservas:
                if existente.activa() and existente.se_solapa_con(fecha, franja):
                    raise ValueError(

                        f"El recurso '{self._nombre}' ya está reservado el {fecha} "
                        f"de {existente.franja.hora_inicio} a {existente.franja.hora_fin}."
                    )

            if not politica_limite.permite(len(self.reservas_activas_de(titular_id, fecha))):
                raise ValueError(
                    f"El titular alcanzó su límite diario de reservas de '{self._nombre}' el {fecha}."
                )

            reserva = ReservaRecurso(self._siguiente_id, titular_id, fecha, franja)
            self._siguiente_id += 1
            self._reservas.append(reserva)
            return reserva

    def cancelar(self, id_reserva):

        with self._candado:
            for i, reserva in enumerate(self._reservas):

                if reserva.id == id_reserva:
                    if not reserva.activa():
                        raise ValueError(f"La reserva {id_reserva} ya está en estado {reserva.estado}.")

                    cancelada = replace(reserva, estado=CANCELADA)
                    self._reservas[i] = cancelada
                    return cancelada
            raise ValueError(f"No existe la reserva {id_reserva} en el recurso '{self._nombre}'.")
