from abc import ABC, abstractmethod
from datetime import datetime


class Reloj(ABC):

    @abstractmethod
    def ahora(self):
        pass
