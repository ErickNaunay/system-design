from dominio.valores import Dinero


class Garantia:
    def __init__(self, id_garantia: str, id_reserva: str, titular_id: str, monto: Dinero, estado: str = "Cobrada"):
        if not isinstance(id_garantia, str) or not id_garantia.strip():
            raise ValueError("id_garantia obligatorio.")
        if not isinstance(id_reserva, str) or not id_reserva.strip():
            raise ValueError("Garantia solo admite id_reserva textual, nunca un objeto Reserva.")
        if not isinstance(titular_id, str) or not titular_id.strip():
            raise ValueError("titular_id obligatorio.")
        if not isinstance(monto, Dinero) or monto.centavos == 0:
            raise ValueError("La garantia requiere un Dinero positivo.")
        if estado not in ("Cobrada", "Reembolsada", "Retenida"):
            raise ValueError(f"Estado de garantia invalido: {estado}")

        self.id_garantia = id_garantia
        self.id_reserva = id_reserva
        self.titular_id = titular_id
        self.monto = monto
        self.estado = estado

    def reembolsar(self) -> Dinero:
        if self.estado != "Cobrada":
            raise ValueError(f"La garantia {self.id_garantia} ya fue resuelta ({self.estado}).")
        self.estado = "Reembolsada"
        return self.monto

    def retener(self) -> Dinero:
        if self.estado != "Cobrada":
            raise ValueError(f"La garantia {self.id_garantia} ya fue resuelta ({self.estado}).")
        self.estado = "Retenida"
        return Dinero(0, self.monto.moneda)

    def resumen_inmutable(self) -> tuple:
        return (self.id_garantia, self.id_reserva, self.titular_id, self.monto, self.estado)

    def __eq__(self, otro: object) -> bool:
        if not isinstance(otro, Garantia):
            return False
        return self.id_garantia == otro.id_garantia

    def __hash__(self) -> int:
        return hash(self.id_garantia)
