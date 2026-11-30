from datetime import time

from dominio.dinero import Dinero


# Singleton
class ValoresImportantes:
    _valores = None
 
    def __init__(self):
        ValoresImportantes._valores = self
        self.limite_prioridad = time(18, 0)
        self.noshow_estudiantes = 120      # minutos
        self.noshow_capitanes = 1440       # minutos
        self.vetos_maximos = 3
        self.dias_penalizacion = 7
        self.monto_garantia = Dinero(5)
 
    @staticmethod
    def get_valores():
        if ValoresImportantes._valores is None:
            ValoresImportantes()
        return ValoresImportantes._valores
