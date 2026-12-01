ENVIADO = "enviado"
FALLIDO = "fallido"          
EN_REVISION = "en_revision"  
VACIA = "vacia"


class TrabajadorNotificaciones:

    def __init__(self, cola, revision, max_intentos=3):
        self._cola = cola
        self._revision = revision
        self._max_intentos = max_intentos

    def procesar_uno(self):
        aviso = self._cola.frente()
        if aviso is None:
            return VACIA

        try:
            aviso.notificador.enviar(aviso.destinatario, aviso.mensaje)
        except Exception as error:
           
            fallido = self._cola.registrar_fallo(aviso.id, str(error))
            if fallido.intentos >= self._max_intentos:
                self._revision.agregar(self._cola.retirar(aviso.id))
                return EN_REVISION
            return FALLIDO

        self._cola.confirmar(aviso.id)
        return ENVIADO

    def procesar_pendientes(self):
        resumen = {ENVIADO: 0, FALLIDO: 0, EN_REVISION: 0}
        while True:
            resultado = self.procesar_uno()
            if resultado == VACIA:
                return resumen
            resumen[resultado] += 1
            if resultado == FALLIDO:
                return resumen
