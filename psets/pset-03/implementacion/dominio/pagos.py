from .excepciones import ReglaNegocioError
from .value_objects import Dinero, EstadoGarantia


class Garantia:
    """
    Raíz de Agregado en el Bounded Context de Pagos.
    Solo conoce reserva_id, pagador_id y monto; nunca modifica ni referencia objetos de Reservas.
    """
    def __init__(
        self,
        garantia_id: str,
        reserva_id: str,
        pagador_id: str,
        monto: Dinero,
        transaccion_pasarela_id: str,
        estado: EstadoGarantia = EstadoGarantia.COBRADA,
    ):
        self.garantia_id = garantia_id
        self.reserva_id = reserva_id
        self.pagador_id = pagador_id
        self.monto = monto
        self.transaccion_pasarela_id = transaccion_pasarela_id
        self.estado = estado

    def reembolsar(self) -> None:
        if self.estado != EstadoGarantia.COBRADA:
            raise ReglaNegocioError(f"No se puede reembolsar una garantía en estado {self.estado.value}.")
        self.estado = EstadoGarantia.REEMBOLSADA

    def retener(self) -> None:
        if self.estado != EstadoGarantia.COBRADA:
            raise ReglaNegocioError(f"No se puede retener una garantía en estado {self.estado.value}.")
        self.estado = EstadoGarantia.RETENIDA