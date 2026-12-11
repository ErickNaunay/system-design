from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum


class EstadoReserva(str, Enum):
    CONFIRMADA = "CONFIRMADA"
    CANCELADA = "CANCELADA"
    NO_SHOW = "NO-SHOW"
    ANULADA = "ANULADA"


class EstadoOferta(str, Enum):
    PENDIENTE = "PENDIENTE"
    ACEPTADA = "ACEPTADA"
    EXPIRADA = "EXPIRADA"
    CERRADA = "CERRADA"


class EstadoGarantia(str, Enum):
    COBRADA = "COBRADA"
    REEMBOLSADA = "REEMBOLSADA"
    RETENIDA = "RETENIDA"


@dataclass(frozen=True)
class Dinero:
    """Value Object inmutable que representa un monto monetario válido."""
    monto: Decimal
    moneda: str = "USD"

    def __post_init__(self):
        valor = Decimal(str(self.monto))
        if valor < Decimal("0.00"):
            raise ValueError("El monto de dinero no puede ser negativo.")
        if not self.moneda or len(self.moneda.strip()) != 3:
            raise ValueError("La moneda debe ser un código ISO de 3 letras (ej. USD).")
        object.__setattr__(self, "monto", valor.quantize(Decimal("0.01")))
        object.__setattr__(self, "moneda", self.moneda.upper())


@dataclass(frozen=True)
class FranjaHoraria:
    """Value Object inmutable de intervalo horario con validación de granularidad."""
    fecha: date
    inicio: time
    duracion_min: int

    def __post_init__(self):
        if self.duracion_min <= 0 or self.duracion_min % 30 != 0:
            raise ValueError("La duración debe ser múltiplo positivo de 30 minutos.")
        if self.inicio.minute not in (0, 30) or self.inicio.second != 0:
            raise ValueError("La franja debe iniciar en punto (:00) o a la media hora (:30).")

    @property
    def inicio_dt(self) -> datetime:
        return datetime.combine(self.fecha, self.inicio)

    @property
    def fin_dt(self) -> datetime:
        return self.inicio_dt + timedelta(minutes=self.duracion_min)

    def validar_para_tipo_recurso(self, tipo_recurso: str) -> None:
        if tipo_recurso in ("cancha", "media_cancha", "equipo"):
            if self.inicio.minute != 0 or self.duracion_min != 60:
                raise ValueError(
                    f"Los recursos de tipo '{tipo_recurso}' solo admiten bloques de 60 minutos en punto."
                )
        elif tipo_recurso == "sala":
            if self.duracion_min not in (30, 60, 90):
                raise ValueError("Las salas de estudio solo admiten bloques de 30, 60 o 90 minutos.")

    def se_solapa_con(self, otra: "FranjaHoraria") -> bool:
        if self.fecha != otra.fecha:
            return False
        return self.inicio_dt < otra.fin_dt and otra.inicio_dt < self.fin_dt

    def to_dict_v2(self) -> dict:
        return {
            "fecha": self.fecha.isoformat(),
            "inicio": self.inicio.strftime("%H:%M"),
            "duracion_min": self.duracion_min,
        }

    def to_dict_v1(self) -> dict:
        return {
            "fecha": self.fecha.isoformat(),
            "hora": self.inicio.hour,
        }