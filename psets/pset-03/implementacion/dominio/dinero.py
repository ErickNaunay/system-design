from dataclasses import dataclass

@dataclass(frozen=True)
class Dinero:
    cantidad: float

    def __post_init__(self):
        if self.cantidad < 0:
            raise ValueError("La cantidad de dinero no puede ser negativa.")
