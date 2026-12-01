from abc import ABC, abstractmethod


class PoliticaGarantia(ABC):

    @abstractmethod
    def monto_garantia(self):
        pass


class RequiereGarantia(PoliticaGarantia):

    def __init__(self, monto):
        self.monto = monto

    def monto_garantia(self):
        return self.monto


class SinGarantia(PoliticaGarantia):

    def monto_garantia(self):
        return None
