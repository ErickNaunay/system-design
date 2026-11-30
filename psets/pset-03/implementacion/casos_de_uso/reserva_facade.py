import threading

from casos_de_uso.cola_notificaciones import ColaNotificaciones, ColaRevision
from casos_de_uso.trabajador_notificaciones import TrabajadorNotificaciones
from dominio.calendario import Calendario, LIBERADA, OCUPADA
from dominio.garantia import A_TIEMPO, ANULACION, NO_SHOW
from dominio.reserva import ReservasFactory

RESULTADO_POR_ESTADO = {"Cancelada a tiempo": A_TIEMPO, "Anulada": ANULACION, "No Show": NO_SHOW}


# Facade
class ReservaFacade:

    def __init__(self, calendario=None, cache=None, pasarela=None, cola_cobros=None, trabajador_cobros=None,
                 repositorio=None, cola_avisos=None, trabajador_avisos=None, revision_avisos=None,
                 revision_cobros=None):
        self.fabrica_reservas = ReservasFactory()
        self.candado = threading.Lock()
        self.calendario = calendario if calendario is not None else Calendario()
        self.cache = cache
        self.pasarela = pasarela
        self.cola_cobros = cola_cobros
        self.trabajador_cobros = trabajador_cobros
        self.revision_cobros = revision_cobros
        if repositorio is None:
            raise ValueError("ReservaFacade necesita un repositorio; ármala desde configuracion.py.")
        self.repositorio = repositorio
        self.cola_avisos = cola_avisos if cola_avisos is not None else ColaNotificaciones()
        self.revision_avisos = revision_avisos if revision_avisos is not None else ColaRevision()
        self.trabajador_avisos = (trabajador_avisos if trabajador_avisos is not None
                                  else TrabajadorNotificaciones(self.cola_avisos, self.revision_avisos))

    def procesar_avisos(self):
        return self.trabajador_avisos.procesar_pendientes()

    def reservas_para_finanzas(self):
        return tuple((reserva.id, reserva.estado_finanzas()) for reserva in self.repositorio.listar())

    def reserva_para_finanzas(self, id_reserva):
        reserva = self.repositorio.obtener(id_reserva)
        if reserva is None:
            return None
        return reserva.id, reserva.estado_finanzas()

    def _cobra_garantias(self):
        return self.pasarela is not None and self.cola_cobros is not None

    def _requiere_garantia(self, reserva):
        return self._cobra_garantias() and reserva.titular.politica_garantia.monto_garantia() is not None

    def _cobrar_garantia(self, reserva):
        if not self._requiere_garantia(reserva):
            return
        self.cola_cobros.encolar_cobro(reserva.id, reserva.titular.politica_garantia.monto_garantia(),
                                       self.pasarela, reserva.titular, reserva.cancha.notificador)
        self.procesar_pagos()

    def _informar_resultado(self, reserva):
        if not self._requiere_garantia(reserva):
            return
        resultado = RESULTADO_POR_ESTADO[reserva.estado_finanzas()]
        self.cola_cobros.encolar_resultado(reserva.id, resultado, self.pasarela, reserva.titular,
                                           reserva.cancha.notificador)
        self.procesar_pagos()

    def procesar_pagos(self):
        if self.trabajador_cobros is None:
            return None
        return self.trabajador_cobros.procesar_pendientes()

    def consultar_disponibilidad(self, nodo, fecha, franja):
        if self.cache is None:
            return nodo.disponible(fecha, franja)
        return self.cache.disponible(nodo, fecha, franja)

    def _publicar(self, tipo_evento, reserva):
        self.calendario.publicar(tipo_evento, reserva.cancha, reserva.fecha, reserva.hora_inicio, reserva.hora_fin, reserva.titular)
 
    def reservar_cancha(self, usuario, cancha, hora_inicio, fecha, momento):
 
        if usuario.esta_suspendido(momento):
            print(f"Reserva rechazada: {usuario.nombre} está suspendido hasta {usuario.suspension}.")
            return None
 
        reserva = self.fabrica_reservas.crear_reserva(usuario, hora_inicio, cancha, fecha)
 
        if not cancha.validador.horario_valido(reserva):
            print(f"Reserva rechazada: {hora_inicio} está fuera del horario permitido de la sede de {cancha.lugar}.")
            return None
 
        with self.candado:
            previas = [r for r in cancha.reservas_relacionadas()
                       if r.estado == "Activa" and r.fecha == fecha and r.hora_inicio == reserva.hora_inicio]
            confirmada = cancha.agregar_reserva(reserva)
            desplazadas = [r for r in previas if r.estado != "Activa"] if confirmada else []

        if not confirmada:
            print(f"Reserva rechazada: la cancha {cancha.lugar} no está disponible.")
            return None

        cancha.notificador.enviar(usuario, "Tu reserva fue confirmada.")

        self._publicar(OCUPADA, reserva)
        self.repositorio.guardar(reserva)
        self._cobrar_garantia(reserva)
        for desplazada in desplazadas:
            self._informar_resultado(desplazada)
        self.procesar_avisos()
        return reserva
 
    def reservar_recurrente(self, recurrente, momento):
 
        solicitante = recurrente.solicitante
        cancha = recurrente.cancha
 
        if solicitante.esta_suspendido(momento):
            print(f"Reserva recurrente rechazada: {solicitante.nombre} está suspendido hasta {solicitante.suspension}.")
            return None
 
        for reserva in recurrente.reservas:
            if not cancha.validador.horario_valido(reserva):
                print(f"Reserva recurrente rechazada: {reserva.hora_inicio} está fuera del horario permitido de la sede de {cancha.lugar}.")
                return None
 
        with self.candado:
 
            for numero, reserva in enumerate(recurrente.reservas, start=1):
                print(f"Verificando semana {numero} ({reserva.fecha}):")
                if not cancha.verificar_disponibilidad(reserva):
                    print(f"Reserva recurrente rechazada: conflicto en la semana {numero} ({reserva.fecha}). No se registró ninguna semana.")
                    return None
 
            for reserva in recurrente.reservas:
                cancha.guardar_reserva(reserva)
 
        cancha.notificador.enviar(  
            solicitante,
            f"Tu reserva recurrente de {recurrente.semanas} semanas fue confirmada.")
        for reserva in recurrente.reservas:
            self.repositorio.guardar(reserva)
            self._publicar(OCUPADA, reserva)
        self.procesar_avisos()
        return recurrente
 
    def cancelar_reserva(self, solicitante, reserva, momento):
 
        with self.candado:
            estado = solicitante.cancelar_reserva(reserva, momento)
 
        if estado is not None:
            reserva.cancha.notificador.enviar(  
                reserva.titular,
                f"Tu reserva del {reserva.fecha} a las {reserva.hora_inicio} fue cancelada por {solicitante.nombre}. Estado: {estado}.")
            self._publicar(LIBERADA, reserva)
            self._informar_resultado(reserva)
        self.procesar_avisos()
        return estado

    def cancelar_reserva_sala(self, solicitante, sala, id_reserva, momento):

        with self.candado:
            estado = solicitante.cancelar_reserva_sala(sala, id_reserva, momento)

        if estado is not None:
            reserva = sala.reserva(id_reserva)
            titular = sala.titular_de(id_reserva)
            if sala.notificador is not None and titular is not None:
                self.cola_avisos.encolar(
                    sala.notificador,
                    titular,
                    f"Tu reserva de la sala {sala.nombre()} del {reserva.fecha} a las {reserva.hora_inicio} fue cancelada por {solicitante.nombre}. Estado: {estado}.")
            self.calendario.publicar(LIBERADA, sala, reserva.fecha, reserva.franja.hora_inicio, reserva.franja.hora_fin, titular)
        self.procesar_avisos()
        return estado

    def bloquear_cancha(self, administrador, plantilla, canchas, fechas, momento):
 
        todas_anuladas = []
        with self.candado:
            for cancha in canchas:
                for fecha in fechas:
                    _, anuladas = administrador.aplicar_bloqueo(plantilla, cancha, fecha, momento)
                    todas_anuladas.extend(anuladas)

                    for reserva in anuladas:
                        cancha.notificador.enviar(
                            reserva.titular,
                            f"Tu reserva del {reserva.fecha} a las {reserva.hora_inicio} fue anulada por el bloqueo '{plantilla.motivo}'.")

        for reserva in todas_anuladas:
            self._informar_resultado(reserva)

        if self.cache is not None:
            for fecha in fechas:
                self.cache.invalidar_fecha(fecha)

        self.procesar_avisos()
