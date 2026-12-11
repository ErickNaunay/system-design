"""Ejercicio 2: el cupo semanal de reservas, con TDD.

ReservaU limita cuantas reservas puede tener cada estudiante por semana,
para que nadie acapare las canchas. La regla:

- Cada estudiante puede tener como maximo 3 reservas activas por semana.
  La semana va de lunes a domingo (semana_de, abajo, ya lo resuelve).
- Las reservas de semanas distintas no se suman.
- Cancelar una reserva libera su lugar en el cupo.
- Los equipos oficiales registrados tienen un cupo de 6.
- Registrar una reserva cuando el cupo esta agotado lanza
  ValueError("cupo semanal agotado"), y no la registra.

La clase se llama CupoSemanal y tiene, al final, estos metodos:

- puede_reservar(estudiante, fecha): True si le queda cupo esa semana.
- registrar(id_reserva, estudiante, fecha)
- cancelar(id_reserva)
- registrar_equipo_oficial(estudiante)

La lista de pruebas esta en test_cupos_ejercicio2.py. La primera ya esta
escrita. Corre las pruebas con:

    pytest test_cupos_ejercicio2.py

Cuando termines la lista, y no antes, corre las pruebas de aceptacion:

    pytest test_aceptacion_cupos.py
"""

from datetime import date


def semana_de(fecha):
    """La semana de una fecha "AAAA-MM-DD", como (anio, numero de semana).
    Dos fechas de la misma semana (de lunes a domingo) dan lo mismo."""
    anio, semana, _ = date.fromisoformat(fecha).isocalendar()
    return (anio, semana)

class CupoSemanal:
    def __init__(self):
        self.reservas = {}
        self.equipos_oficiales = set()

    def puede_reservar(self, estudiante, fecha):
        semana = semana_de(fecha)
        total = sum(
            1 for estudiante_reserva, semana_reserva in self.reservas.values()
            if estudiante_reserva == estudiante and semana_reserva == semana
        )
        limite = 6 if estudiante in self.equipos_oficiales else 3
        return total < limite

    def registrar(self, id_reserva, estudiante, fecha):
        if not self.puede_reservar(estudiante, fecha):
            raise ValueError("cupo semanal agotado")
        if id_reserva in self.reservas:
            raise ValueError("reserva ya registrada")
        self.reservas[id_reserva] = (estudiante, semana_de(fecha))

    def cancelar(self, id_reserva):
        if id_reserva not in self.reservas:
            raise ValueError("reserva no existe")
        del self.reservas[id_reserva]

    def registrar_equipo_oficial(self, estudiante):
        self.equipos_oficiales.add(estudiante)