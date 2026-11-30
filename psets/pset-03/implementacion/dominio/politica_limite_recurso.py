from abc import ABC, abstractmethod


class PoliticaLimiteRecurso(ABC):

    @abstractmethod
    def permite(self, reservas_del_dia):
        pass


class LimiteDiario(PoliticaLimiteRecurso):

    def __init__(self, maximo):
        self.maximo = maximo

    def permite(self, reservas_del_dia):
        return reservas_del_dia < self.maximo


class SinLimite(PoliticaLimiteRecurso):

    def permite(self, reservas_del_dia):
        return True
