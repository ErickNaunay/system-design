from datetime import datetime, timedelta
from casos_de_uso.puertos import IReloj


class RelojSimulado(IReloj):
    def __init__(self, inicio: datetime):
        self._actual = inicio

    def ahora(self) -> datetime:
        return self._actual

    def avanzar(self, **kwargs) -> datetime:
        self._actual += timedelta(**kwargs)
        return self._actual