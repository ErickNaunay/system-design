from  dataclasses import dataclass
from datetime import time

@dataclass(frozen=True)
class FranjaHoraria:
    hora_inicio: time
    hora_fin: time

    def __post_init__(self):
        if self.hora_inicio >= self.hora_fin:
            raise ValueError("La hora de inicio debe ser anterior a la hora de fin.")