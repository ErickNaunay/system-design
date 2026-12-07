from abc import ABC, abstractmethod
from datetime import datetime, time, timedelta
from threading import Lock

from dominio.valores import Dinero, FranjaHoraria


class ConfiguracionReglas:
    _instancia = None
    _lock = Lock()
    _clave_interna = object()

    def __init__(self, clave=None):
        if clave is not ConfiguracionReglas._clave_interna:
            raise RuntimeError("Use ConfiguracionReglas.obtener_instancia() en lugar de instanciar directamente.")
        self.limite_prioridad = time(18, 0)
        self.horas_estudiante = 2
        self.horas_capitan = 24
        self.limite_no_shows = 3
        self.dias_suspension = 7
        self.max_reservas_dia = 2
        self.minutos_oferta = 15
        self.garantia_cancha = Dinero(500, "USD")

    @staticmethod
    def obtener_instancia() -> "ConfiguracionReglas":
        with ConfiguracionReglas._lock:
            if ConfiguracionReglas._instancia is None:
                ConfiguracionReglas._instancia = ConfiguracionReglas(ConfiguracionReglas._clave_interna)
            return ConfiguracionReglas._instancia


class PoliticaPrioridad(ABC):
    @abstractmethod
    def tiene_prioridad(self, franja: FranjaHoraria) -> bool:
        pass


class PrioridadRegular(PoliticaPrioridad):
    def tiene_prioridad(self, franja: FranjaHoraria) -> bool:
        return False


class PrioridadCapitan(PoliticaPrioridad):
    def tiene_prioridad(self, franja: FranjaHoraria) -> bool:
        reglas = ConfiguracionReglas.obtener_instancia()
        return franja.inicio < reglas.limite_prioridad


class PoliticaCancelacion(ABC):
    @abstractmethod
    def nombre_tipo(self) -> str:
        pass

    @abstractmethod
    def evaluar(self, franja: FranjaHoraria, ahora: datetime) -> str:
        pass


class CancelacionEstudiante(PoliticaCancelacion):
    def nombre_tipo(self) -> str:
        return "regular"

    def evaluar(self, franja: FranjaHoraria, ahora: datetime) -> str:
        reglas = ConfiguracionReglas.obtener_instancia()
        ventana = timedelta(hours=reglas.horas_estudiante)
        if franja.inicio_dt() - ahora < ventana:
            return "NoShow"
        return "Cancelada"


class CancelacionCapitan(PoliticaCancelacion):
    def nombre_tipo(self) -> str:
        return "equipo"

    def evaluar(self, franja: FranjaHoraria, ahora: datetime) -> str:
        reglas = ConfiguracionReglas.obtener_instancia()
        ventana = timedelta(hours=reglas.horas_capitan)
        if franja.inicio_dt() - ahora < ventana:
            return "NoShow"
        return "Cancelada"


class AnulacionSinPenalidad(PoliticaCancelacion):
    def nombre_tipo(self) -> str:
        return "administrativa"

    def evaluar(self, franja: FranjaHoraria, ahora: datetime) -> str:
        return "Anulada"


def politica_desde_nombre(nombre: str) -> PoliticaCancelacion:
    mapa = {
        "regular": CancelacionEstudiante,
        "equipo": CancelacionCapitan,
        "administrativa": AnulacionSinPenalidad,
    }
    if nombre not in mapa:
        raise ValueError(f"Politica de cancelacion desconocida: {nombre}")
    return mapa[nombre]()
