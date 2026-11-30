import threading

from casos_de_uso.pasarela_pagos import PasarelaPagos


class PasarelaSimulada(PasarelaPagos):

    def __init__(self):
        self.disponible = True
        self.perder_respuestas = 0
        self._transacciones = {}
        self._por_clave = {}
        self._reembolsadas = set()
        self._siguiente = 1
        self._candado = threading.Lock()

    def cobrar(self, usuario, monto, clave_idempotencia=None):
        self._exigir_disponible()
        with self._candado:
            if clave_idempotencia is not None and clave_idempotencia in self._por_clave:
                id_transaccion = self._por_clave[clave_idempotencia]
            else:
                id_transaccion = f"tx-{self._siguiente}"
                self._siguiente += 1
                self._transacciones[id_transaccion] = (usuario, monto)
                if clave_idempotencia is not None:
                    self._por_clave[clave_idempotencia] = id_transaccion
            if self.perder_respuestas > 0:
                self.perder_respuestas -= 1
                raise TimeoutError("La respuesta de la pasarela se perdió en la red.")
            return id_transaccion

    def reembolsar(self, id_transaccion):
        self._exigir_disponible()
        with self._candado:
            if id_transaccion not in self._transacciones:
                return False
            self._reembolsadas.add(id_transaccion)
            return True

    def cobros(self):
        with self._candado:
            return dict(self._transacciones)

    def reembolsadas(self):
        with self._candado:
            return frozenset(self._reembolsadas)

    def _exigir_disponible(self):
        if not self.disponible:
            raise ConnectionError("La pasarela de pagos no responde.")
