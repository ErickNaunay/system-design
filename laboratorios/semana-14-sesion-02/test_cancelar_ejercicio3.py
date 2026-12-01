"""Ejercicio 3: las pruebas de cancelar. Sin pruebas de partida: las
escribes tu, decidiendo de que tipo es cada una.

    pytest test_cancelar_ejercicio3.py --durations=0
"""

import pytest

from repositorio import RepositorioEnMemoria, RepositorioSQLite
from servicio import ServicioDeReservas


@pytest.mark.parametrize("minutos, puntos", [(1440, 0), (120, 1), (30, 2)])
def test_cancelar_borra_la_reserva_y_suma_los_puntos(minutos, puntos):
    repositorio = RepositorioEnMemoria()
    servicio = ServicioDeReservas(repositorio)
    servicio.reservar("r1", "ana", "2026-11-17")
    repositorio.sumar_puntos("ana", 1)

    servicio.cancelar("r1", minutos)

    assert repositorio.buscar("r1") is None
    assert repositorio.puntos_de("ana") == 1 + puntos


def test_cancelar_una_reserva_desconocida_lanza_error():
    repositorio = RepositorioEnMemoria()
    servicio = ServicioDeReservas(repositorio)
    servicio.reservar("r1", "ana", "2026-11-17")

    with pytest.raises(ValueError, match="reserva desconocida"):
        servicio.cancelar("no-existe", 30)

    assert repositorio.buscar("r1") == ("ana", "2026-11-17")
    assert repositorio.puntos_de("ana") == 0


def test_cancelar_en_sqlite_borra_solo_la_reserva_elegida():
    repositorio = RepositorioSQLite(":memory:")
    try:
        servicio = ServicioDeReservas(repositorio)
        servicio.reservar("r1", "ana", "2026-11-17")
        servicio.reservar("r2", "ana", "2026-11-18")
        servicio.reservar("r3", "ana", "2026-11-24")
        servicio.reservar("r4", "beto", "2026-11-17")

        servicio.cancelar("r1", 30)

        assert repositorio.buscar("r1") is None
        assert repositorio.buscar("r2") == ("ana", "2026-11-18")
        assert repositorio.buscar("r3") == ("ana", "2026-11-24")
        assert repositorio.buscar("r4") == ("beto", "2026-11-17")
        assert repositorio.puntos_de("ana") == 2
        assert repositorio.puntos_de("beto") == 0
    finally:
        repositorio.cerrar()
