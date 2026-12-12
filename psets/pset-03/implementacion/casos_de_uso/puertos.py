from abc import ABC, abstractmethod
from contextlib import AbstractContextManager
from datetime import datetime

from dominio.espacios import NodoEspacio
from dominio.pagos import Garantia
from dominio.reservas import CalendarioRecurso, Estudiante, ResumenReserva
from dominio.valores import Dinero


class Reloj(ABC):
    @abstractmethod
    def ahora(self) -> datetime:
        pass


class Notificador(ABC):
    @abstractmethod
    def enviar(self, destinatario_id: str, mensaje: str) -> None:
        pass


class ColaPublicacion(ABC):
    @abstractmethod
    def publicar(self, cuerpo: dict) -> int:
        pass


class PasarelaPagos(ABC):
    @abstractmethod
    def cobrar(self, titular_id: str, monto: Dinero, referencia: str) -> str:
        pass

    @abstractmethod
    def reembolsar(self, titular_id: str, monto: Dinero, referencia: str) -> str:
        pass


class CacheDisponibilidadPuerto(ABC):
    @abstractmethod
    def obtener(self, clave: tuple, ahora: datetime):
        pass

    @abstractmethod
    def guardar(self, clave: tuple, disponibles: tuple, ahora: datetime) -> None:
        pass


class RepositorioReservas(ABC):
    @abstractmethod
    def seccion_critica(self) -> AbstractContextManager:
        pass

    @abstractmethod
    def siguiente_id_reserva(self) -> str:
        pass

    @abstractmethod
    def obtener_nodo(self, codigo: str) -> NodoEspacio:
        pass

    @abstractmethod
    def obtener_solicitante(self, codigo: str) -> Estudiante:
        pass

    @abstractmethod
    def es_administrador(self, codigo: str) -> bool:
        pass

    @abstractmethod
    def sincronizar_calendario(self, calendario: CalendarioRecurso) -> None:
        pass

    @abstractmethod
    def sincronizar_subarbol_para_consulta(self, nodo: NodoEspacio) -> None:
        pass

    @abstractmethod
    def guardar_reserva(self, resumen: ResumenReserva) -> None:
        pass

    @abstractmethod
    def actualizar_reserva(self, resumen: ResumenReserva) -> None:
        pass

    @abstractmethod
    def buscar_por_id(self, id_reserva: str):
        pass


class RepositorioGarantias(ABC):
    @abstractmethod
    def seccion_critica(self) -> AbstractContextManager:
        pass

    @abstractmethod
    def siguiente_id_garantia(self) -> str:
        pass

    @abstractmethod
    def guardar(self, garantia: Garantia) -> None:
        pass

    @abstractmethod
    def actualizar(self, garantia: Garantia) -> None:
        pass

    @abstractmethod
    def buscar_por_id(self, id_garantia: str):
        pass

    @abstractmethod
    def buscar_por_reserva(self, id_reserva: str):
        pass
