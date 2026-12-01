from casos_de_uso.notificador_encolado import NotificadorEncolado
from dominio.validadores_horario import ValidadorHorarioNorte, ValidadorHorarioSur


class SedeFactory:

    def __init__(self, cola=None, notificador=None):
        if notificador is None or cola is None:
            raise ValueError("La sede necesita una cola de avisos y un notificador; ármala desde configuracion.py.")
        self.cola = cola
        self.notificador = notificador

    def crear_validador(self):
        raise NotImplementedError("Este método debe ser implementado por las subclases.")

    def crear_notificador(self):
        return NotificadorEncolado(self.notificador, self.cola)


class SedeNorteFactory(SedeFactory):

    def crear_validador(self):
        return ValidadorHorarioNorte()


class SedeSurFactory(SedeFactory):

    def crear_validador(self):
        return ValidadorHorarioSur()
