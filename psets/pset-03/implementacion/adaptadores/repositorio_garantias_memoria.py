import threading

from casos_de_uso.repositorio_garantias import RepositorioGarantias


class RepositorioGarantiasMemoria(RepositorioGarantias):

    def __init__(self):
        self._garantias = {}
        self._candado = threading.Lock()

    def guardar(self, garantia):
        with self._candado:
            self._garantias[garantia.id_reserva()] = garantia

    def obtener(self, id_reserva):
        with self._candado:
            return self._garantias.get(id_reserva)
