from casos_de_uso.notificador import Notificador


class NotificadorEncolado(Notificador):

    def __init__(self, notificador_real, cola):
        self._real = notificador_real
        self._cola = cola

    def enviar(self, destinatario, mensaje):
        self._cola.encolar(self._real, destinatario, mensaje)
