from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from decimal import Decimal
from .value_objects import Dinero, EstadoReserva


class ConfiguracionReglas:
    """Singleton con los parámetros centralizados del negocio (RNF-02)."""
    _instancia = None

    def __new__(cls):
        if cls._instancia is None:
            cls._instancia = super().__new__(cls)
            cls._instancia.hora_limite_prioridad = 18
            cls._instancia.ventana_anticipada_capitan = timedelta(days=7)
            cls._instancia.ventana_anticipada_estudiante = timedelta(hours=48)
            cls._instancia.ventana_canc_estudiante = timedelta(hours=2)
            cls._instancia.ventana_canc_capitan = timedelta(hours=24)
            cls._instancia.limite_no_shows = 3
            cls._instancia.dias_suspension = timedelta(days=7)
            cls._instancia.max_reservas_dia_recurso = 2
            cls._instancia.ttl_oferta_espera = timedelta(minutes=15)
            cls._instancia.monto_garantia_cancha = Dinero(Decimal("5.00"), "USD")
        return cls._instancia


class ReglaPrioridad(ABC):
    """Strategy de prioridad sin exclusividad absoluta (RF-01 corregido)."""
    @abstractmethod
    def puede_reservar(self, tipo_solicitante: str, inicio_reserva: datetime, ahora: datetime) -> bool:
        pass


class PrioridadEquiposOficiales(ReglaPrioridad):
    """Antes de las 18:00: capitanes tienen 7 días de antelación; estudiantes 48h."""
    def puede_reservar(self, tipo_solicitante: str, inicio_reserva: datetime, ahora: datetime) -> bool:
        antelacion = inicio_reserva - ahora
        if tipo_solicitante == "Capitan":
            return antelacion <= ConfiguracionReglas().ventana_anticipada_capitan
        return antelacion <= ConfiguracionReglas().ventana_anticipada_estudiante


class PrioridadGeneral(ReglaPrioridad):
    """Desde las 18:00 en adelante, igualdad de acceso dentro de 7 días."""
    def puede_reservar(self, tipo_solicitante: str, inicio_reserva: datetime, ahora: datetime) -> bool:
        return (inicio_reserva - ahora) <= ConfiguracionReglas().ventana_anticipada_capitan


class PoliticaCancelacion(ABC):
    """Strategy para determinar el estado final de una reserva cancelada."""
    @abstractmethod
    def calcular_estado(self, inicio_reserva: datetime, fecha_cancelacion: datetime) -> EstadoReserva:
        pass


class CancelacionEstudiante(PoliticaCancelacion):
    def calcular_estado(self, inicio_reserva: datetime, fecha_cancelacion: datetime) -> EstadoReserva:
        if inicio_reserva - fecha_cancelacion < ConfiguracionReglas().ventana_canc_estudiante:
            return EstadoReserva.NO_SHOW
        return EstadoReserva.CANCELADA


class CancelacionCapitan(PoliticaCancelacion):
    def calcular_estado(self, inicio_reserva: datetime, fecha_cancelacion: datetime) -> EstadoReserva:
        if inicio_reserva - fecha_cancelacion < ConfiguracionReglas().ventana_canc_capitan:
            return EstadoReserva.NO_SHOW
        return EstadoReserva.CANCELADA


class CancelacionAdmin(PoliticaCancelacion):
    def calcular_estado(self, inicio_reserva: datetime, fecha_cancelacion: datetime) -> EstadoReserva:
        return EstadoReserva.ANULADA