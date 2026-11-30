from casos_de_uso.notificador import Notificador

class NotificadorNorte(Notificador):

    def enviar(self, destinatario, mensaje):
        print(f"[Correo institucional] Para {destinatario.nombre}: {mensaje}")

class NotificadorSur(Notificador):

    def __init__(self):
        self.disponible = True

    def enviar(self, destinatario, mensaje):
        if not self.disponible:
            raise ConnectionError("El proveedor de mensajes de texto de Campus Sur no responde.")
        print(f"[Mensaje de texto] Para {destinatario.nombre}: {mensaje}")
