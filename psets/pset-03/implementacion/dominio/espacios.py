import threading
from abc import ABC, abstractmethod

from dataclasses import replace

from dominio.recurso import ReservaRecurso, CANCELADA, NO_SHOW

class ComponenteEspacio(ABC):

    TIPO = "espacio"
    RESERVABLE = False

    def __init__(self, nombre):
        self._nombre = nombre

    def nombre(self):
        return self._nombre

    def tipo(self):
        return self.TIPO

    @abstractmethod
    def disponible(self, fecha, franja):
        pass

    def reservar(self, titular, fecha, franja):
        raise ValueError(f"'{self._nombre}' ({self.TIPO}) no se puede reservar directamente.")

    def agregar(self, hijo):
        raise ValueError(f"'{self._nombre}' ({self.TIPO}) no admite hijos.")

    def hijos(self):
        return ()

    def libre_completo(self, fecha, franja):
        return self.disponible(fecha, franja)

    def buscar_libres(self, fecha, franja, camino=()):
        camino = camino + (self._nombre,)
        libres = []
        if self.RESERVABLE and self.libre_completo(fecha, franja):
            libres.append((" / ".join(camino), self))
        for hijo in self.hijos():
            libres.extend(hijo.buscar_libres(fecha, franja, camino))
        return tuple(libres)


class EspacioCompuesto(ComponenteEspacio):

    ACEPTA = ()

    def __init__(self, nombre):
        super().__init__(nombre)
        self._hijos = []

    def agregar(self, hijo):
        if hijo.tipo() not in self.ACEPTA:
            raise ValueError(f"Un {self.TIPO} no puede contener un {hijo.tipo()} ('{hijo.nombre()}').")
        self._hijos.append(hijo)
        return hijo

    def hijos(self):
        return tuple(self._hijos)

    def disponible(self, fecha, franja):
        return any(hijo.disponible(fecha, franja) for hijo in self._hijos)


class Campus(EspacioCompuesto):
    TIPO = "campus"
    ACEPTA = ("edificio", "cancha")


class Edificio(EspacioCompuesto):
    TIPO = "edificio"
    ACEPTA = ("piso",)


class Piso(EspacioCompuesto):
    TIPO = "piso"
    ACEPTA = ("sala",)


class Sala(EspacioCompuesto):
    TIPO = "sala"
    ACEPTA = ("equipo",)
    RESERVABLE = True

    def __init__(self, nombre, notificador=None):
        super().__init__(nombre)
        self._reservas = []
        self._siguiente_id = 1
        self.notificador = notificador
        self._titulares = {}
        self._candado = threading.Lock()

    def reservas(self):
        return tuple(self._reservas)

    def titular_de(self, id_reserva):
        return self._titulares.get(id_reserva)

    def reserva(self, id_reserva):
        return next((r for r in self._reservas if r.id == id_reserva), None)

    def cancelar(self, id_reserva, politica_noshow, momento):
        with self._candado:
            for i, reserva in enumerate(self._reservas):
                if reserva.id == id_reserva:
                    if not reserva.activa():
                        raise ValueError(f"La reserva no se puede cancelar: ya está en estado {reserva.estado}.")
                    estado = NO_SHOW if politica_noshow.noshow(reserva, momento) else CANCELADA
                    cancelada = replace(reserva, estado=estado)
                    self._reservas[i] = cancelada
                    return cancelada
            raise ValueError(f"No existe la reserva {id_reserva} en la sala '{self._nombre}'.")

    def disponible(self, fecha, franja):
        return not any(r.activa() and r.se_solapa_con(fecha, franja) for r in self._reservas)

    DURACIONES_MIN = (30, 60, 90)

    def reservar(self, titular, fecha, franja):

        inicio, fin = franja.hora_inicio, franja.hora_fin
        if inicio.minute not in (0, 30) or inicio.second != 0:
            raise ValueError("Las salas se reservan empezando en punto o a la media hora.")
        duracion = (fin.hour * 60 + fin.minute) - (inicio.hour * 60 + inicio.minute)
        if duracion not in self.DURACIONES_MIN or fin.second != 0:
            raise ValueError(f"Las salas se reservan en bloques de {self.DURACIONES_MIN} minutos.")

        with self._candado:
            if not self.disponible(fecha, franja):
                raise ValueError(f"La sala '{self._nombre}' ya está reservada el {fecha} en esa franja.")
            reserva = ReservaRecurso(self._siguiente_id, titular.ID, fecha, franja)
            self._siguiente_id += 1
            self._reservas.append(reserva)
            self._titulares[reserva.id] = titular
            return reserva

class Equipo(ComponenteEspacio):
    TIPO = "equipo"
    RESERVABLE = True

    def __init__(self, recurso):
        super().__init__(recurso.nombre())
        self._recurso = recurso

    def recurso(self):
        return self._recurso

    def disponible(self, fecha, franja):
        return not any(r.activa() and r.se_solapa_con(fecha, franja) for r in self._recurso.reservas())

    def reservar(self, titular, fecha, franja):

        return self._recurso.reservar(titular.ID, titular.politica_recurso, fecha, franja)
