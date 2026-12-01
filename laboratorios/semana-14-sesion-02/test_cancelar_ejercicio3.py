"""Ejercicio 3: las pruebas de cancelar. Sin pruebas de partida: las
escribes tu, decidiendo de que tipo es cada una.

    pytest test_cancelar_ejercicio3.py --durations=0
"""

import pytest

from api import ApiDeReservas
from entorno_e2e import NavegadorSimulado
from repositorio import RepositorioEnMemoria, RepositorioSQLite
from servicio import ServicioDeReservas


@pytest.fixture
def servicio_memoria():
    repo = RepositorioEnMemoria()
    yield ServicioDeReservas(repo)
    repo.cerrar()


@pytest.fixture
def servicio_sqlite(tmp_path):
    repo = RepositorioSQLite(str(tmp_path / "reservau.db"))
    yield ServicioDeReservas(repo)
    repo.cerrar()


# Pruebas unitarias: el servicio y el doble en memoria.

def test_cancelar_reserva_desconocida_lanza_error(servicio_memoria):
    with pytest.raises(ValueError, match="reserva desconocida"):
        servicio_memoria.cancelar("no-existe", 3000)


def test_cancelar_borra_la_reserva(servicio_memoria):
    servicio_memoria.reservar("r1", "ana", "2026-11-17")

    servicio_memoria.cancelar("r1", 3000)

    assert servicio_memoria.repositorio.buscar("r1") is None


@pytest.mark.parametrize(
    ("minutos", "puntos"),
    [(1440, 0), (1439, 1), (120, 1), (119, 2), (0, 2)],
)
def test_cancelar_aplica_el_tramo_correcto(servicio_memoria, minutos, puntos):
    servicio_memoria.reservar("r1", "ana", "2026-11-17")

    servicio_memoria.cancelar("r1", minutos)

    assert servicio_memoria.repositorio.puntos_de("ana") == puntos


def test_cancelar_acumula_los_puntos_del_estudiante(servicio_memoria):
    servicio_memoria.reservar("r1", "ana", "2026-11-16")
    servicio_memoria.reservar("r2", "ana", "2026-11-17")

    servicio_memoria.cancelar("r1", 30)
    servicio_memoria.cancelar("r2", 600)

    assert servicio_memoria.repositorio.puntos_de("ana") == 3


def test_cancelar_no_suma_puntos_a_otro_estudiante(servicio_memoria):
    servicio_memoria.reservar("r1", "ana", "2026-11-16")
    servicio_memoria.reservar("r2", "beto", "2026-11-16")

    servicio_memoria.cancelar("r1", 30)

    assert servicio_memoria.repositorio.puntos_de("ana") == 2
    assert servicio_memoria.repositorio.puntos_de("beto") == 0
    assert servicio_memoria.repositorio.buscar("r2") == ("beto", "2026-11-16")


def test_cancelar_libera_el_cupo_semanal(servicio_memoria):
    for id_reserva, fecha in [
        ("r1", "2026-11-16"),
        ("r2", "2026-11-17"),
        ("r3", "2026-11-18"),
    ]:
        servicio_memoria.reservar(id_reserva, "ana", fecha)

    servicio_memoria.cancelar("r3", 3000)

    servicio_memoria.reservar("r4", "ana", "2026-11-19")
    assert servicio_memoria.repositorio.buscar("r4") == ("ana", "2026-11-19")


# Pruebas de integracion: ejercitan servicio y RepositorioSQLite.

def test_cancelar_sqlite_desconocida_lanza_error(servicio_sqlite):
    with pytest.raises(ValueError, match="reserva desconocida"):
        servicio_sqlite.cancelar("no-existe", 30)

    assert servicio_sqlite.repositorio.puntos_de("ana") == 0


def test_api_cancelar_sqlite_retorna_404_y_no_suma_puntos():
    repo = RepositorioSQLite(":memory:")
    api = ApiDeReservas(ServicioDeReservas(repo))
    try:
        respuesta = api.manejar({
            "metodo": "DELETE",
            "ruta": "/reservas/no-existe",
            "cuerpo": {"minutos_de_anticipacion": 30},
        })

        assert respuesta["estado"] == 404
        assert respuesta["cuerpo"]["error"] == "reserva desconocida"
        assert repo.puntos_de("ana") == 0
    finally:
        repo.cerrar()


def test_api_cancelar_sqlite_retorna_200(monkeypatch):
    monkeypatch.setattr("entorno_e2e.random.random", lambda: 1.0)
    repo = RepositorioSQLite(":memory:")
    servicio = ServicioDeReservas(repo)
    api = ApiDeReservas(servicio)
    try:
        servicio.reservar("r1", "ana", "2026-11-17")

        respuesta = api.manejar({
            "metodo": "DELETE",
            "ruta": "/reservas/r1",
            "cuerpo": {"minutos_de_anticipacion": 30},
        })

        assert respuesta["estado"] == 200
        assert repo.buscar("r1") is None
        assert repo.puntos_de("ana") == 2
    finally:
        repo.cerrar()


# Una prueba de punta a punta completa del camino cancelacion.

def test_e2e_cancelar_y_consultar_puntos(monkeypatch):
    monkeypatch.setattr("entorno_e2e.random.random", lambda: 1.0)
    navegador = NavegadorSimulado()
    try:
        navegador.iniciar_sesion("ana")
        assert navegador.reservar("r1", "2026-11-17")["estado"] == 201
        assert navegador.cancelar("r1", 30)["estado"] == 200
        assert navegador.ver_puntos() == 2
    finally:
        navegador.repositorio.cerrar()
