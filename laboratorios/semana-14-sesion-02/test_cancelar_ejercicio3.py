"""Ejercicio 3: las pruebas de cancelar. Sin pruebas de partida: las
escribes tu, decidiendo de que tipo es cada una.

    pytest test_cancelar_ejercicio3.py --durations=0
"""

import pytest

from dominio import CUPO_SEMANAL, PUNTOS_PARA_BLOQUEAR, puntos_por_cancelar
from repositorio import RepositorioEnMemoria, RepositorioSQLite
from servicio import ServicioDeReservas
from api import ApiDeReservas

@pytest.fixture
def servicio():
    return ServicioDeReservas(repositorio=RepositorioEnMemoria())


@pytest.fixture
def servicio_sql():
    repositorio = RepositorioSQLite(":memory:")
    yield ServicioDeReservas(repositorio=repositorio)
    repositorio.cerrar()


def test_cancelar_borra_la_reserva(servicio):
    servicio.reservar("r1", "ana", "2026-11-17")

    servicio.cancelar("r1", 30)

    assert servicio.repositorio.buscar("r1") is None


def test_cancelar_suma_los_puntos_segun_la_anticipacion(servicio):
    servicio.reservar("r1", "ana", "2026-11-17")

    servicio.cancelar("r1", 30)

    esperado = puntos_por_cancelar(30)
    assert servicio.repositorio.puntos_de("ana") == esperado


def test_cancelar_reserva_desconocida_lanza_error(servicio):
    with pytest.raises(ValueError, match="reserva desconocida"):
        servicio.cancelar("no-existe", 30)


def test_cancelar_libera_el_cupo_semanal(servicio):
    for i in range(CUPO_SEMANAL):
        fecha = "2026-11-" + str(16 + i)
        servicio.reservar("r" + str(i), "ana", fecha)
    assert servicio.motivo_de_rechazo("ana", "2026-11-16") == "cupo semanal agotado"

    servicio.cancelar("r0", 30)

    assert servicio.motivo_de_rechazo("ana", "2026-11-16") is None


def test_cancelar_muchas_veces_bloquea_al_estudiante(servicio):
    numero = 0
    while servicio.repositorio.puntos_de("ana") < PUNTOS_PARA_BLOQUEAR:
        id_reserva = "r" + str(numero)
        servicio.reservar(id_reserva, "ana", "2026-11-17")
        servicio.cancelar(id_reserva, 30)
        numero = numero + 1

    assert servicio.motivo_de_rechazo("ana", "2026-11-17") == "estudiante bloqueado"

def test_api_cancelar_reserva_existente_200(servicio_sql):
    servicio_sql.reservar("r1", "ana", "2026-11-17")
    api = ApiDeReservas(servicio=servicio_sql)

    respuesta = api.manejar({
        "metodo": "DELETE",
        "ruta": "/reservas/r1",
        "cuerpo": {
            "minutos_de_anticipacion": 30
        }
    })

    assert respuesta["estado"] == 200
    assert servicio_sql.repositorio.buscar("r1") is None