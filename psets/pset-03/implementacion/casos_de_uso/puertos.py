from abc import ABC, abstractmethod
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from dominio.entidades import CalendarioRecurso, Reserva, Solicitante
from dominio.espacios import ContenedorEspacio
from dominio.pagos import Garantia
from dominio.value_objects import Dinero, FranjaHoraria


class IReloj(ABC):
    @abstractmethod
    def ahora(self) -> datetime:
        pass


class ValidadorHorario(ABC):
    @abstractmethod
    def es_valido(self, franja: FranjaHoraria) -> bool:
        pass


class INotificador(ABC):
    @abstractmethod
    def enviar(self, destinatario: str, mensaje: str) -> None:
        pass


class SedeFactory(ABC):
    """Abstract Factory limpia con interfaz común (corregida respecto al PSet 2)."""
    @abstractmethod
    def crear_validador(self) -> ValidadorHorario:
        pass

    @abstractmethod
    def crear_notificador(self) -> INotificador:
        pass


class IRepositorioReservas(ABC):
    @abstractmethod
    def obtener_calendario(self, recurso_id: str) -> CalendarioRecurso:
        pass

    @abstractmethod
    def obtener_todos_calendarios(self) -> Dict[str, CalendarioRecurso]:
        pass

    @abstractmethod
    def guardar_calendario(self, calendario: CalendarioRecurso) -> None:
        pass

    @abstractmethod
    def obtener_solicitante(self, solicitante_id: str) -> Optional[Solicitante]:
        pass

    @abstractmethod
    def guardar_solicitante(self, solicitante: Solicitante) -> None:
        pass

    @abstractmethod
    def buscar_reserva(self, reserva_id: str) -> Optional[Reserva]:
        pass


class IRepositorioGarantias(ABC):
    @abstractmethod
    def guardar_garantia(self, garantia: Garantia) -> None:
        pass

    @abstractmethod
    def buscar_por_reserva(self, reserva_id: str) -> Optional[Garantia]:
        pass


class IPasarelaPagos(ABC):
    @abstractmethod
    def cobrar(self, pagador_id: str, monto: Dinero, idempotency_key: str) -> str:
        pass

    @abstractmethod
    def reembolsar(self, transaccion_id: str, monto: Dinero) -> str:
        pass


class IColaMensajes(ABC):
    @abstractmethod
    def publicar(self, topico: str, payload: dict) -> None:
        pass


class ICacheDisponibilidad(ABC):
    @abstractmethod
    def obtener(self, clave: str) -> Optional[List[dict]]:
        pass

    @abstractmethod
    def guardar(self, clave: str, valor: List[dict], ttl_segundos: int = 60) -> None:
        pass

    @abstractmethod
    def invalidar_recurso(self, recurso_id: str) -> None:
        pass


class IAlmacenIdempotencia(ABC):
    @abstractmethod
    def consultar(self, clave: str, hash_cuerpo: str) -> Tuple[str, Optional[dict]]:
        """Retorna ('NUEVA', None), ('REPETIDA', respuesta) o ('CONFLICTO_422', None)."""
        pass

    @abstractmethod
    def registrar(self, clave: str, hash_cuerpo: str, respuesta: dict) -> None:
        pass