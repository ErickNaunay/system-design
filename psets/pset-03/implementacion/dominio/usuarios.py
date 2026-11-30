from datetime import timedelta

from dominio.politica_garantia import RequiereGarantia, SinGarantia
from dominio.politica_limite_recurso import LimiteDiario, SinLimite
from dominio.politicas_reserva import AnulacionAdministrador, NoShowCapitan, NoShowRegular
from dominio.reserva import ReservaEquipo, ReservaRegular
from dominio.valores import ValoresImportantes


# Usuarios
class Usuario:
 
    def __init__(self, nombre, contrasena, ID):
        self.nombre = nombre
        self.contrasena = contrasena
        self.ID = ID
        self.fechas_no_show = []
        self.suspension = None
        self.tipo_reserva = None
        self.politica_recurso = SinLimite()
        self.puede_reservar_recurrente = False
        self.politica_garantia = SinGarantia()
        self.politica_noshow = NoShowRegular()

    def contar_vetos_mensuales(self, fecha):
        contador = 0
        for fecha_no_show in self.fechas_no_show:
            if fecha_no_show.month == fecha.month and fecha_no_show.year == fecha.year:
                contador += 1
        return contador
 
    def penalizacion(self):
        if self.suspension is not None:
            print(f"El usuario {self.nombre} está suspendido hasta {self.suspension}.")
        else:
            print(f"El usuario {self.nombre} no tiene penalización activa.")
 
    def registrar_veto(self, momento_cancelacion):
        valores = ValoresImportantes.get_valores()
        self.fechas_no_show.append(momento_cancelacion)
 
        if self.contar_vetos_mensuales(momento_cancelacion) >= valores.vetos_maximos:
            self.suspension = momento_cancelacion + timedelta(days=valores.dias_penalizacion)
            self.penalizacion()
 
    def esta_suspendido(self, momento):
        if self.suspension is None:
            return False
        return momento < self.suspension
 
    def cancelar_reserva(self, reserva, momento):
        """Devuelve el estado final, o None si no se pudo cancelar."""
 
        if reserva.titular is not self:
            print(f"{self.nombre} no puede cancelar una reserva que no es suya.")
            return None
 
        if reserva.estado != "Activa":
            print(f"La reserva no se puede cancelar: ya está en estado {reserva.estado}.")
            return None
 
        return reserva.cancelar_reserva(momento)

    def cancelar_reserva_sala(self, sala, id_reserva, momento):
        reserva = sala.reserva(id_reserva)
        if reserva is None:
            print(f"No existe la reserva {id_reserva} en la sala {sala.nombre()}.")
            return None

        if reserva.titular_id != self.ID:
            print(f"{self.nombre} no puede cancelar una reserva que no es suya.")
            return None

        if not reserva.activa():
            print(f"La reserva no se puede cancelar: ya está en estado {reserva.estado}.")
            return None

        cancelada = sala.cancelar(id_reserva, self.politica_noshow, momento)
        if cancelada.estado == "No Show":
            print(f"Reserva de sala de {self.nombre} cancelada tarde: se registra como No Show.")
            self.registrar_veto(momento)
        else:
            print(f"Reserva de sala de {self.nombre} cancelada sin penalidad.")
        return cancelada.estado


class Estudiante(Usuario):
 
    def __init__(self, nombre, contrasena, ID, codigo_estudiante, mail):
        super().__init__(nombre, contrasena, ID)
        self.codigo_estudiante = codigo_estudiante
        self.mail = mail
        self.tipo_reserva = ReservaRegular
        self.politica_recurso = LimiteDiario(2)
        self.politica_garantia = RequiereGarantia(ValoresImportantes.get_valores().monto_garantia)

 
class Capitan(Usuario):
 
    def __init__(self, nombre, contrasena, ID, deporte, fecha_inicial, fecha_final):
        super().__init__(nombre, contrasena, ID)
        self.deporte = deporte
        self.fecha_inicial = fecha_inicial
        self.fecha_final = fecha_final
        self.tipo_reserva = ReservaEquipo
        self.puede_reservar_recurrente = True
        self.politica_noshow = NoShowCapitan() 

 
class Administrador(Usuario):
 
    def __init__(self, nombre, contrasena, ID, mail):
        super().__init__(nombre, contrasena, ID)
        self.mail = mail
        self.cancelacion = AnulacionAdministrador()
        self.politica_noshow = self.cancelacion  

    def anular_reserva(self, reserva, momento):
        """Devuelve el estado final, o None si la reserva ya no estaba activa."""
 
        if reserva.estado != "Activa":
            print(f"La reserva no se puede anular: ya está en estado {reserva.estado}.")
            return None
 
        estado = reserva.cancelar_reserva(momento, self.cancelacion)
        reserva.anulada = True
        print(f"El administrador {self.nombre} anuló la reserva de {reserva.titular.nombre}. No se aplica penalidad.")
        return estado
 
    def cancelar_reserva(self, reserva, momento):
        return self.anular_reserva(reserva, momento)

    def cancelar_reserva_sala(self, sala, id_reserva, momento):
        reserva = sala.reserva(id_reserva)
        if reserva is None:
            print(f"No existe la reserva {id_reserva} en la sala {sala.nombre()}.")
            return None

        if not reserva.activa():
            print(f"La reserva no se puede anular: ya está en estado {reserva.estado}.")
            return None

        cancelada = sala.cancelar(id_reserva, self.politica_noshow, momento)
        print(f"El administrador {self.nombre} anuló la reserva {id_reserva} de la sala {sala.nombre()}. No se aplica penalidad.")
        return cancelada.estado

    def aplicar_bloqueo(self, plantilla, cancha, fecha, momento):
        """Clona la plantilla en una cancha y fecha. Devuelve (bloqueo, reservas_anuladas)."""
 
        bloqueo = plantilla.clonar(cancha, fecha)
        anuladas = []
 
        for reserva in cancha.reservas_relacionadas():
            if (reserva.estado == "Activa" and reserva.fecha == fecha and reserva.hora_inicio < bloqueo.hora_fin and reserva.hora_fin > bloqueo.hora_inicio):
 
                if self.anular_reserva(reserva, momento) is not None:
                    anuladas.append(reserva)
 
        cancha.agregar_bloqueo(bloqueo)
        print(f"Bloqueo '{bloqueo.motivo}' aplicado en {cancha.lugar} el {fecha}.")
        return bloqueo, anuladas
