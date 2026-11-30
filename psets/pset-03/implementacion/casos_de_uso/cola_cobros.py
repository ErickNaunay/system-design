import threading
from collections import deque
from dataclasses import dataclass, replace

COBRO = "cobro"
RESULTADO = "resultado"


@dataclass(frozen=True)
class SolicitudCobro:
    id: int
    tipo: str
    id_reserva: int
    pasarela: object
    usuario: object
    notificador: object
    monto: object = None
    resultado: str = None
    intentos: int = 0
    ultimo_error: str = ""

    def clave_idempotencia(self):
        return f"{self.tipo}-reserva-{self.id_reserva}"


class ColaCobros:

    def __init__(self):
        self._solicitudes = deque()
        self._siguiente_id = 1
        self._candado = threading.Lock()

    def encolar_cobro(self, id_reserva, monto, pasarela, usuario, notificador):
        return self._agregar(COBRO, id_reserva, pasarela, usuario, notificador, monto=monto)

    def encolar_resultado(self, id_reserva, resultado, pasarela, usuario, notificador):
        return self._agregar(RESULTADO, id_reserva, pasarela, usuario, notificador, resultado=resultado)

    def _agregar(self, tipo, id_reserva, pasarela, usuario, notificador, monto=None, resultado=None):
        with self._candado:
            solicitud = SolicitudCobro(self._siguiente_id, tipo, id_reserva, pasarela, usuario, notificador,
                                       monto, resultado)
            self._siguiente_id += 1
            self._solicitudes.append(solicitud)
            return solicitud

    def frente(self):
        with self._candado:
            return self._solicitudes[0] if self._solicitudes else None

    def confirmar(self, id_solicitud):
        with self._candado:
            self._exigir_frente(id_solicitud)
            return self._solicitudes.popleft()

    def registrar_fallo(self, id_solicitud, error):
        with self._candado:
            self._exigir_frente(id_solicitud)
            fallida = replace(self._solicitudes[0], intentos=self._solicitudes[0].intentos + 1, ultimo_error=error)
            self._solicitudes[0] = fallida
            return fallida

    def retirar(self, id_solicitud):
        with self._candado:
            self._exigir_frente(id_solicitud)
            return self._solicitudes.popleft()

    def pendientes(self):
        with self._candado:
            return tuple(self._solicitudes)

    def __len__(self):
        with self._candado:
            return len(self._solicitudes)

    def _exigir_frente(self, id_solicitud):
        if not self._solicitudes or self._solicitudes[0].id != id_solicitud:
            raise ValueError(f"La solicitud de cobro {id_solicitud} no está al frente de la cola.")
