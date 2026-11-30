from datetime import time, timedelta

from dominio.politicas_reserva import ConPrioridad, NoShowCapitan, NoShowRegular, SinPrioridad


# Reservas
class Reserva:
 
    def __init__(self, titular, hora_inicio, cancha, fecha, prioridad, politica_cancelacion):
        self.titular = titular
        self.hora_inicio = hora_inicio
        minutos = self.hora_inicio.hour * 60 + self.hora_inicio.minute + 60
        self.hora_fin = time((minutos // 60) % 24, minutos % 60)
        self.fecha = fecha
        self.cancha = cancha
        self.prioridad = prioridad
        self.politica_cancelacion = politica_cancelacion
        self.estado = "Activa"
        self.anulada = False

    def estado_finanzas(self):
        if self.estado == "Activa":
            return "Activa"
        if self.estado == "No Show":
            return "No Show"
        if self.anulada:
            return "Anulada"
        return "Cancelada a tiempo"
 
    def cancelar_reserva(self, momento, politica=None):
 
        politica = politica or self.politica_cancelacion
 
        if self.estado != "Activa":
            print(f"La reserva no se puede cancelar: ya está en estado {self.estado}.")
            return self.estado
 
        if politica.noshow(self, momento):
            self.estado = "No Show"
            print(f"Reserva de {self.titular.nombre} cancelada tarde: se registra como No Show.")
            self.titular.registrar_veto(momento)
        else:
            self.estado = "Cancelada"
            print(f"Reserva de {self.titular.nombre} cancelada sin penalidad.")
 
        return self.estado
 
 
class ReservaRegular(Reserva):
 
    def __init__(self, titular, hora_inicio, cancha, fecha):
        super().__init__(titular, hora_inicio, cancha, fecha, SinPrioridad(), NoShowRegular())
 
 
class ReservaEquipo(Reserva):
 
    def __init__(self, titular, hora_inicio, cancha, fecha):
        super().__init__(titular, hora_inicio, cancha, fecha, ConPrioridad(), NoShowCapitan())
 
 
# Factory Method
class ReservasFactory:
 
    def crear_reserva(self, usuario, hora_inicio, cancha, fecha):
 
        if usuario.tipo_reserva is None:
            raise ValueError("Tipo de usuario no válido para crear una reserva")

        return usuario.tipo_reserva(usuario, hora_inicio, cancha, fecha)
 
 
# Builder: reserva recurrente
class ReservaRecurrente:
 
    def __init__(self, solicitante, cancha, fecha_inicio, hora_inicio, semanas, equipo_prestado, notas, reservas):
        self.solicitante = solicitante
        self.cancha = cancha
        self.fecha_inicio = fecha_inicio
        self.hora_inicio = hora_inicio
        self.semanas = semanas
        self.equipo_prestado = equipo_prestado
        self.notas = notas
        self.reservas = reservas
 
 
class ReservaRecurrenteBuilder:
 
    MIN_SEMANAS = 2
    MAX_SEMANAS = 8
 
    def __init__(self, solicitante, cancha, fecha_inicio, hora_inicio):
        self.solicitante = solicitante
        self.cancha = cancha
        self.fecha_inicio = fecha_inicio
        self.hora_inicio = hora_inicio
        self.semanas = self.MIN_SEMANAS
        self.equipo_prestado = None
        self.notas = None
 
    def add_semanas(self, semanas):
        if not (self.MIN_SEMANAS <= semanas <= self.MAX_SEMANAS):
            raise ValueError(f"Las semanas deben estar entre {self.MIN_SEMANAS} y {self.MAX_SEMANAS}.")
        self.semanas = semanas
        return self
 
    def add_equipo_prestado(self, equipo):
        self.equipo_prestado = list(equipo)
        return self
 
    def add_notas(self, notas):
        self.notas = notas
        return self
 
    def construir(self):
        if not self.solicitante.puede_reservar_recurrente:
            raise ValueError("Solo un capitán puede hacer una reserva recurrente.")
 
        fabrica = ReservasFactory()
        reservas = []
        for n in range(self.semanas):
            fecha = self.fecha_inicio + timedelta(weeks=n)
            reservas.append(fabrica.crear_reserva(self.solicitante, self.hora_inicio, self.cancha, fecha))
 
        return ReservaRecurrente(self.solicitante, self.cancha, self.fecha_inicio, self.hora_inicio, self.semanas, self.equipo_prestado, self.notas, reservas)
