from abc import ABC, abstractmethod

from dominio.dinero import Dinero


class PasarelaPagos(ABC):

    @abstractmethod
    def cobrar(self, usuario, monto: Dinero, clave_idempotencia=None):
        pass

    @abstractmethod
    def reembolsar(self, id_transaccion: str):
        pass