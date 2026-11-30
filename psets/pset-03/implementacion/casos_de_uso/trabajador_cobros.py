from casos_de_uso.cola_cobros import COBRO
from dominio.garantia import ANULADA, REEMBOLSAR, RETENIDA, Garantia

COBRADO = "cobrado"
FALLIDO = "fallido"
EN_REVISION = "en_revision"
VACIA = "vacia"


class TrabajadorCobros:

    def __init__(self, cola_cobros, revision, cola_notificaciones, repositorio_garantias, max_intentos=3):
        self._cola = cola_cobros
        self._revision = revision
        self._avisos = cola_notificaciones
        self._garantias = repositorio_garantias
        self._max_intentos = max_intentos

    def procesar_uno(self):
        solicitud = self._cola.frente()
        if solicitud is None:
            return VACIA

        try:
            if solicitud.tipo == COBRO:
                mensaje = self._cobrar(solicitud)
            else:
                mensaje = self._resolver(solicitud)
        except Exception as error:
            fallida = self._cola.registrar_fallo(solicitud.id, str(error))
            if fallida.intentos >= self._max_intentos:
                self._revision.agregar(self._cola.retirar(solicitud.id))
                return EN_REVISION
            return FALLIDO

        self._cola.confirmar(solicitud.id)
        if mensaje is not None:
            self._avisos.encolar(solicitud.notificador, solicitud.usuario, mensaje)
        return COBRADO

    def _cobrar(self, solicitud):
        garantia = self._garantias.obtener(solicitud.id_reserva)
        if garantia is None:
            garantia = Garantia(solicitud.id_reserva, solicitud.monto)
            self._garantias.guardar(garantia)
        if garantia.id_transaccion() is not None:
            return None
        id_transaccion = solicitud.pasarela.cobrar(solicitud.usuario, garantia.monto(), solicitud.clave_idempotencia())
        if id_transaccion is None:
            raise RuntimeError("La pasarela rechazó el cobro.")
        garantia.registrar_pago(id_transaccion)
        self._garantias.guardar(garantia)
        return f"Se cobraron ${garantia.monto().cantidad} (transacción {id_transaccion})."

    def _resolver(self, solicitud):
        garantia = self._garantias.obtener(solicitud.id_reserva)
        if garantia is None:
            return None
        accion = garantia.resolver(solicitud.resultado)
        self._garantias.guardar(garantia)
        monto = garantia.monto().cantidad
        if accion == REEMBOLSAR:
            if not solicitud.pasarela.reembolsar(garantia.id_transaccion()):
                raise RuntimeError("La pasarela rechazó el reembolso.")
            garantia.registrar_reembolso()
            self._garantias.guardar(garantia)
            return f"Se reembolsaron ${monto} (transacción {garantia.id_transaccion()})."
        if garantia.estado() == RETENIDA:
            return f"Se retuvo tu garantía de ${monto} por no presentarte (no-show)."
        if garantia.estado() == ANULADA:
            return f"Tu garantía de ${monto} se anuló antes de cobrarse; no se te cobrará."
        return None

    def procesar_pendientes(self):
        resumen = {COBRADO: 0, FALLIDO: 0, EN_REVISION: 0}
        while True:
            resultado = self.procesar_uno()
            if resultado == VACIA:
                return resumen
            resumen[resultado] += 1
            if resultado == FALLIDO:
                return resumen
