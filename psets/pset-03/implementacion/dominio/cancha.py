from dominio.espacios import ComponenteEspacio
from dominio.reserva import ReservasFactory


# Cancha
class Cancha(ComponenteEspacio):

    TIPO = "cancha"
    RESERVABLE = True

    def __init__(self, estado, deporte, lugar, sede):
        super().__init__(lugar)  #El nombre del nodo es el lugar.
        self.deporte = deporte
        self.estado = estado
        self.lugar = lugar
        self.validador = sede.crear_validador()
        self.notificador = sede.crear_notificador()
        self.lista_reservas = []
        self.lista_bloqueos = []

    def hay_bloqueo(self, reserva):

        return self._bloqueada(reserva.fecha, reserva.hora_inicio, reserva.hora_fin)

    def _bloqueada(self, fecha, inicio, fin):
        for bloqueo in self.lista_bloqueos:
            if (bloqueo.fecha == fecha and inicio < bloqueo.hora_fin and fin > bloqueo.hora_inicio):
                return True
        return False

    def _libre_propia(self, fecha, inicio, fin):
        if self._bloqueada(fecha, inicio, fin):
            return False
        for reserva_existente in self.lista_reservas:
            if (reserva_existente.estado == "Activa" and fecha == reserva_existente.fecha and inicio < reserva_existente.hora_fin and fin > reserva_existente.hora_inicio):
                return False
        return True

    def _libre(self, fecha, inicio, fin):
        return self._libre_propia(fecha, inicio, fin)

    def disponible(self, fecha, franja):
        return self._libre(fecha, franja.hora_inicio, franja.hora_fin)

    def reservar(self, titular, fecha, franja):
        reserva = ReservasFactory().crear_reserva(titular, franja.hora_inicio, self, fecha)
        if reserva.hora_fin != franja.hora_fin:
            raise ValueError("Las reservas de cancha duran exactamente 1 hora.")
        if not self.agregar_reserva(reserva):
            raise ValueError(f"La cancha '{self.lugar}' no está disponible el {fecha} en esa franja.")
        return reserva

    def reservas_relacionadas(self):
        return list(self.lista_reservas)

    @staticmethod
    def _en_punto(reserva):
        return reserva.hora_inicio.minute == 0 and reserva.hora_inicio.second == 0

    def verificar_disponibilidad(self, reserva):

        if not self._en_punto(reserva):
            print("El horario no es válido: las canchas se reservan por horas completas, en punto.")
            return False

        if self.hay_bloqueo(reserva):
            print("El horario no es disponible: la cancha está bloqueada")
            return False

        if not self._libre(reserva.fecha, reserva.hora_inicio, reserva.hora_fin):
            print("El horario no es disponible")
            return False

        print("El horario es disponible")
        return True

    def guardar_reserva(self, reserva):
        self.lista_reservas.append(reserva)
        print("Reserva agregada exitosamente.")
 
    def agregar_reserva(self, reserva):

        if not self._en_punto(reserva):
            print("No se pudo agregar la reserva: las canchas se reservan por horas completas, en punto.")
            return False

        if self.hay_bloqueo(reserva):
            print("No se pudo agregar la reserva: la franja está bloqueada por un evento.")
            return False
 
        if self.verificar_disponibilidad(reserva):
            self.guardar_reserva(reserva)
            return True
 
        if reserva.prioridad.prioridad(reserva.hora_inicio):
            print("El usuario tiene prioridad para reservar.")
 
            for reserva_existente in self.lista_reservas:
 
                if (reserva_existente.estado == "Activa" and reserva_existente.fecha == reserva.fecha and reserva_existente.hora_inicio == reserva.hora_inicio and not reserva_existente.prioridad.prioridad(reserva_existente.hora_inicio)):
 
                    reserva_existente.estado = "Cancelada"
                    reserva_existente.anulada = True
                    print(f"La reserva de {reserva_existente.titular.nombre} fue desplazada por prioridad. No se aplica penalidad.")
                    self.notificador.enviar(reserva_existente.titular,"Tu reserva fue cancelada porque un equipo oficial tiene prioridad en esa franja.")  
 
                    self.guardar_reserva(reserva)
                    return True
 
            print("No se encontró una reserva que se pueda desplazar.")
            return False
 
        print("No se pudo agregar la reserva debido a un conflicto de horario.")
        return False
 
    def agregar_bloqueo(self, bloqueo):
        self.lista_bloqueos.append(bloqueo)
 
    def mostrar_reservas(self):
 
        if len(self.lista_reservas) == 0:
            print("No hay reservas para esta cancha.")
            return
 
        print("-----------------Reservas de la cancha------------------")
        for i, reserva in enumerate(self.lista_reservas, start=1):
            print(f"{i}. Titular: {reserva.titular.nombre}, Fecha: {reserva.fecha}, "
                  f"Hora de inicio: {reserva.hora_inicio}, Hora de fin: {reserva.hora_fin}, "
                  f"Estado: {reserva.estado}")

class MitadCancha(Cancha):

    TIPO = "mitad"  

    def __init__(self, padre, lado, sede):
        super().__init__(padre.estado, padre.deporte, f"{padre.lugar} - mitad {lado}", sede)
        self._padre = padre

    def _libre(self, fecha, inicio, fin):
        return self._libre_propia(fecha, inicio, fin) and self._padre._libre_propia(fecha, inicio, fin)

    def reservas_relacionadas(self):
        return list(self.lista_reservas) + list(self._padre.lista_reservas)

class CanchaDivisible(Cancha):

    def __init__(self, estado, deporte, lugar, sede):
        super().__init__(estado, deporte, lugar, sede)
        self.norte = MitadCancha(self, "norte", sede)
        self.sur = MitadCancha(self, "sur", sede)

    def hijos(self):
        return (self.norte, self.sur)

    def agregar(self, hijo):
        raise ValueError("Las mitades de una cancha divisible se crean automáticamente.")

    def _libre(self, fecha, inicio, fin):
        return (self._libre_propia(fecha, inicio, fin)
                and self.norte._libre_propia(fecha, inicio, fin)
                and self.sur._libre_propia(fecha, inicio, fin))

    def disponible(self, fecha, franja):
        return (self._libre(fecha, franja.hora_inicio, franja.hora_fin)
                or self.norte.disponible(fecha, franja)
                or self.sur.disponible(fecha, franja))

    def libre_completo(self, fecha, franja):
        return self._libre(fecha, franja.hora_inicio, franja.hora_fin)

    def reservas_relacionadas(self):
        return list(self.lista_reservas) + list(self.norte.lista_reservas) + list(self.sur.lista_reservas)
