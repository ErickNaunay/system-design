from dominio.dinero import Dinero

PENDIENTE = "Pendiente"
PAGADA = "Pagada"
REEMBOLSO_EN_CURSO = "Reembolso en curso"
REEMBOLSADA = "Reembolsada"
RETENIDA = "Retenida"
ANULADA = "Anulada"

A_TIEMPO = "a_tiempo"
ANULACION = "anulacion"
NO_SHOW = "no_show"
RESULTADOS = (A_TIEMPO, ANULACION, NO_SHOW)

NINGUNA = "ninguna"
REEMBOLSAR = "reembolsar"


class Garantia:

    def __init__(self, id_reserva, monto):
        if monto.cantidad <= 0:
            raise ValueError("El monto de la garantía debe ser un Dinero mayor que cero.")
        self._id_reserva = id_reserva
        self._monto = monto
        self._estado = PENDIENTE
        self._id_transaccion = None
        self._reembolsado = Dinero(0)

    def id_reserva(self):
        return self._id_reserva

    def monto(self):
        return self._monto

    def estado(self):
        return self._estado

    def id_transaccion(self):
        return self._id_transaccion

    def reembolsado(self):
        return self._reembolsado

    def registrar_pago(self, id_transaccion):
        if self._estado not in (PENDIENTE, RETENIDA) or self._id_transaccion is not None:
            raise ValueError(f"La garantía no puede registrar un pago: está en estado {self._estado}.")
        self._id_transaccion = id_transaccion
        if self._estado == PENDIENTE:
            self._estado = PAGADA

    def resolver(self, resultado):
        if resultado not in RESULTADOS:
            raise ValueError(f"Resultado de reserva desconocido para la garantía: {resultado}.")
        if self._estado == REEMBOLSO_EN_CURSO and resultado in (A_TIEMPO, ANULACION):
            return REEMBOLSAR
        if resultado == NO_SHOW and self._estado in (PENDIENTE, PAGADA):
            self._estado = RETENIDA
            return NINGUNA
        if resultado in (A_TIEMPO, ANULACION) and self._estado == PENDIENTE:
            self._estado = ANULADA
            return NINGUNA
        if resultado in (A_TIEMPO, ANULACION) and self._estado == PAGADA:
            self._estado = REEMBOLSO_EN_CURSO
            return REEMBOLSAR
        raise ValueError(f"La garantía no se puede resolver: está en estado {self._estado}.")

    def registrar_reembolso(self):
        if self._estado != REEMBOLSO_EN_CURSO:
            raise ValueError(f"La garantía no puede registrar un reembolso: está en estado {self._estado}.")
        self._reembolsado = self._monto
        self._estado = REEMBOLSADA
