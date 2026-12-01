from abc import ABC, abstractmethod
from datetime import date


class RepositorioReservas(ABC):

    @abstractmethod
    def guardar(self, reserva):
        pass

    @abstractmethod
    def obtener(self, id_reserva):
        pass

    @abstractmethod
    def listar_por_cancha_y_fecha(self, cancha, fecha: date):
        pass

    @abstractmethod
    def listar(self):
        pass
