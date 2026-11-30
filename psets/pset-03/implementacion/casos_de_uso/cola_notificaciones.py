import threading
from collections import deque
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Aviso:
    id: int
    notificador: object     
    destinatario: object
    mensaje: str
    intentos: int = 0
    ultimo_error: str = ""


class ColaNotificaciones:

    def __init__(self):
        self._avisos = deque()
        self._siguiente_id = 1
        self._candado = threading.Lock()

    def encolar(self, notificador, destinatario, mensaje):
        with self._candado:
            aviso = Aviso(self._siguiente_id, notificador, destinatario, mensaje)
            self._siguiente_id += 1
            self._avisos.append(aviso)
            return aviso

    def frente(self):
        with self._candado:
            return self._avisos[0] if self._avisos else None

    def confirmar(self, id_aviso):
        with self._candado:
            self._exigir_frente(id_aviso)
            return self._avisos.popleft()

    def registrar_fallo(self, id_aviso, error):
        with self._candado:
            self._exigir_frente(id_aviso)
            fallido = replace(self._avisos[0], intentos=self._avisos[0].intentos + 1, ultimo_error=error)
            self._avisos[0] = fallido
            return fallido

    def retirar(self, id_aviso):
        with self._candado:
            self._exigir_frente(id_aviso)
            return self._avisos.popleft()

    def pendientes(self):
        with self._candado:
            return tuple(self._avisos)

    def __len__(self):
        with self._candado:
            return len(self._avisos)

    def _exigir_frente(self, id_aviso):
        if not self._avisos or self._avisos[0].id != id_aviso:
            raise ValueError(f"El aviso {id_aviso} no está al frente de la cola.")


class ColaRevision:

    def __init__(self):
        self._avisos = deque()
        self._candado = threading.Lock()

    def agregar(self, aviso):
        with self._candado:
            self._avisos.append(aviso)

    def pendientes(self):
        with self._candado:
            return tuple(self._avisos)

    def sacar(self, id_aviso):
        with self._candado:
            for aviso in self._avisos:
                if aviso.id == id_aviso:
                    self._avisos.remove(aviso)
                    return aviso
        raise ValueError(f"No existe el aviso {id_aviso} en la cola de revisión.")

    def __len__(self):
        with self._candado:
            return len(self._avisos)
