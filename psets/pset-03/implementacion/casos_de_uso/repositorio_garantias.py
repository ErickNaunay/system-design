from abc import ABC, abstractmethod


class RepositorioGarantias(ABC):

    @abstractmethod
    def guardar(self, garantia):
        pass

    @abstractmethod
    def obtener(self, id_reserva):
        pass
