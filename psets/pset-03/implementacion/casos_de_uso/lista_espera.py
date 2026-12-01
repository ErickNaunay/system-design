from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from dominio.calendario import LIBERADA, OCUPADA
from dominio.franja_horaria import FranjaHoraria

@dataclass(frozen=True)
class Oferta:
    usuario: object
    cancha: object
    fecha: date
    hora_inicio: time
    hora_fin: time
    vence: datetime


class ListaEsperaConPlazo:

    def __init__(self, calendario, reloj, reservar, plazo_minutos=15):
        self._reloj = reloj
        self._reservar = reservar
        self._plazo = timedelta(minutes=plazo_minutos)
        self._filas = {}
        self._ofertas = {}
        calendario.suscribir(LIBERADA, self._al_liberarse)
        calendario.suscribir(OCUPADA, self._al_ocuparse)

    @staticmethod
    def _clave(cancha, fecha, hora_inicio):
        return (cancha, fecha, hora_inicio)

    def anotar(self, usuario, cancha, fecha, hora_inicio):
        fila = self._filas.setdefault(self._clave(cancha, fecha, hora_inicio), [])
        if usuario in fila:
            raise ValueError(f"{usuario.nombre} ya está en la lista de espera de esa franja.")
        fila.append(usuario)

    def fila(self, cancha, fecha, hora_inicio):
        return tuple(self._filas.get(self._clave(cancha, fecha, hora_inicio), []))

    def oferta(self, cancha, fecha, hora_inicio):
        return self._ofertas.get(self._clave(cancha, fecha, hora_inicio))

    def aceptar(self, usuario, cancha, fecha, hora_inicio):
        clave = self._clave(cancha, fecha, hora_inicio)
        oferta = self._ofertas.get(clave)
        if oferta is None or oferta.usuario is not usuario:
            raise ValueError(f"{usuario.nombre} no tiene una oferta vigente para esa franja.")

        if self._vencida(oferta):
            self._cerrar_por_vencimiento(clave, oferta)
            raise ValueError(f"La oferta de {usuario.nombre} venció.")

        reserva = self._reservar(usuario, cancha, hora_inicio, fecha, self._reloj.ahora())

        if reserva is None:

            if self._ofertas.get(clave) is oferta:
                del self._ofertas[clave]
                self._ofrecer_siguiente(clave, oferta.cancha, oferta.fecha, oferta.hora_inicio, oferta.hora_fin)
            raise ValueError(f"No se pudo confirmar la reserva de {usuario.nombre}.")
        return reserva

    def revisar_vencimientos(self):
        for clave, oferta in list(self._ofertas.items()):
            if self._vencida(oferta):
                self._cerrar_por_vencimiento(clave, oferta)

    def _al_liberarse(self, evento):
        self.revisar_vencimientos()
        clave = self._clave(evento.cancha, evento.fecha, evento.hora_inicio)
        if clave not in self._ofertas:
            self._ofrecer_siguiente(clave, evento.cancha, evento.fecha, evento.hora_inicio, evento.hora_fin)

    def _al_ocuparse(self, evento):
        self.revisar_vencimientos()
        for clave, oferta in list(self._ofertas.items()):
            if oferta.fecha != evento.fecha:
                continue
            if oferta.cancha.libre_completo(oferta.fecha, FranjaHoraria(oferta.hora_inicio, oferta.hora_fin)):
                continue
            del self._ofertas[clave]
            if evento.titular is not oferta.usuario:
                self._avisar(oferta, f"La franja del {oferta.fecha} a las {oferta.hora_inicio} ya no está disponible.")
            self._ofrecer_siguiente(clave, oferta.cancha, oferta.fecha, oferta.hora_inicio, oferta.hora_fin)

    def _vencida(self, oferta):
        return self._reloj.ahora() > oferta.vence

    def _cerrar_por_vencimiento(self, clave, oferta):
        del self._ofertas[clave]
        self._avisar(oferta, "Tu oferta de la lista de espera venció.")
        self._ofrecer_siguiente(clave, oferta.cancha, oferta.fecha, oferta.hora_inicio, oferta.hora_fin)

    def _ofrecer_siguiente(self, clave, cancha, fecha, hora_inicio, hora_fin):
        fila = self._filas.get(clave)

        if not fila or not cancha.libre_completo(fecha, FranjaHoraria(hora_inicio, hora_fin)):
            return
        usuario = fila.pop(0)
        oferta = Oferta(usuario, cancha, fecha, hora_inicio, hora_fin, self._reloj.ahora() + self._plazo)
        self._ofertas[clave] = oferta
        minutos = int(self._plazo.total_seconds() // 60)
        self._avisar(oferta, f"Se liberó la franja del {fecha} a las {hora_inicio} en {cancha.lugar}. "
                             f"Tienes {minutos} minutos (hasta las {oferta.vence:%H:%M}) para aceptarla.")

    @staticmethod
    def _avisar(oferta, mensaje):
        oferta.cancha.notificador.enviar(oferta.usuario, mensaje)
