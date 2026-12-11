"""Ejercicio 3: las pruebas de cancelar. Sin pruebas de partida: las
escribes tu, decidiendo de que tipo es cada una.

    pytest test_cancelar_ejercicio3.py --durations=0
"""
import pytest

from repositorio import RepositorioEnMemoria, RepositorioSQLite
from servicio import ServicioDeReservas


def test_cancelar_tarde_borra_reserva_y_suma_puntos():
    repositorio = RepositorioEnMemoria()
    servicio = ServicioDeReservas(repositorio)
    servicio.reservar("r1", "ana", "2026-11-17")
    servicio.cancelar("r1", 30)
    assert repositorio.buscar("r1") is None
    assert repositorio.puntos_de("ana") == 2


def test_cancelar_con_tiempo_no_penaliza():
    repositorio = RepositorioEnMemoria()
    servicio = ServicioDeReservas(repositorio)
    servicio.reservar("r1", "ana", "2026-11-17")
    servicio.cancelar("r1", 1440)
    assert repositorio.puntos_de("ana") == 0


def test_cancelar_reserva_inexistente_lanza_error():
    servicio = ServicioDeReservas(RepositorioEnMemoria())
    with pytest.raises(ValueError, match="reserva desconocida"):
        servicio.cancelar("no-existe", 30)


def test_cancelar_en_sqlite_conserva_otras_reservas_del_estudiante():
    repositorio = RepositorioSQLite(":memory:")
    try:
        servicio = ServicioDeReservas(repositorio)
        servicio.reservar("r1", "ana", "2026-11-16")
        servicio.reservar("r2", "ana", "2026-11-17")
        servicio.cancelar("r1", 600)
        assert repositorio.buscar("r1") is None
        assert repositorio.buscar("r2") == ("ana", "2026-11-17")
        assert repositorio.puntos_de("ana") == 1
    finally:
        repositorio.cerrar()