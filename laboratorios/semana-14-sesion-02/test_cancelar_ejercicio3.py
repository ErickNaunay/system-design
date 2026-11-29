"""Ejercicio 3: las pruebas de cancelar. Sin pruebas de partida: las
escribes tu, decidiendo de que tipo es cada una.

    pytest test_cancelar_ejercicio3.py --durations=0
"""

import pytest
from repositorio import RepositorioEnMemoria, RepositorioSQLite
from servicio import ServicioDeReservas
from api import ApiDeReservas
from entorno_e2e import NavegadorSimulado


# unitarias

@pytest.fixture
def servicio():
    return ServicioDeReservas(repositorio=RepositorioEnMemoria())


def test_cancelar_reserva_libera_cupo(servicio):
    servicio.reservar("r1", "ana", "2026-11-26")
    servicio.reservar("r2", "ana", "2026-11-27")
    servicio.reservar("r3", "ana", "2026-11-28")

    servicio.cancelar("r1", 90)

    assert servicio.motivo_de_rechazo("ana", "2026-11-29") is None


def test_cancelar_reserva_desconocida(servicio):
    with pytest.raises(ValueError):
        servicio.cancelar("r99", 90)


# integración

def test_cancelar_elimina_reserva_del_repositorio():
    repositorio = RepositorioSQLite(":memory:")
    servicio = ServicioDeReservas(repositorio=repositorio)

    servicio.reservar("r1", "ana", "2026-11-26")
    servicio.cancelar("r1", 90)

    assert repositorio.buscar("r1") is None

    repositorio.cerrar()


def test_api_cancelar_desconocida_404():
    servicio = ServicioDeReservas(
        repositorio=RepositorioEnMemoria()
    )
    api = ApiDeReservas(servicio=servicio)

    respuesta = api.manejar({
        "metodo": "DELETE",
        "ruta": "/reservas/reserva-inexistente",
        "cuerpo": {
            "minutos_anticipacion": 90
        }
    })

    assert respuesta["estado"] == 404


# E2E

def test_reservar_cancelar_ver_puntos():
    navegador = NavegadorSimulado()

    navegador.iniciar_sesion("ana")

    assert navegador.reservar("r1", "2026-11-26")["estado"] == 201
    assert navegador.cancelar("r1", 30)["estado"] == 200
    assert navegador.ver_puntos() == 2