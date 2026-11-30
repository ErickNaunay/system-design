import threading  

from casos_de_uso.repositorio_reservas import RepositorioReservas


class RepositorioReservasMemoria(RepositorioReservas):

    def __init__(self):

        self._reservas = {}
        self._siguiente_id = 1
        self._candado = threading.Lock()

    def guardar(self, reserva):

        with self._candado:
            if getattr(reserva, "id", None) is None:

                reserva.id = self._siguiente_id
                self._siguiente_id += 1

            self._reservas[reserva.id] = reserva

    def obtener(self, id_reserva):

        return self._reservas.get(id_reserva)

    def listar(self):
        with self._candado:
            return tuple(self._reservas[id_] for id_ in sorted(self._reservas))

    def listar_por_cancha_y_fecha(self, cancha, fecha):

        listado = []

        for reserva in self._reservas.values():

            if reserva.cancha is cancha and reserva.fecha == fecha:
                listado.append(reserva)

        return tuple(listado)
