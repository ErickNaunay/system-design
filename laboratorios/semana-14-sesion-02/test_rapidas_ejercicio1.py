"""Ejercicio 1: la misma cobertura, en la base de la piramide. Empieza
vacio: se escribe en vivo.

Por cada prueba de punta a punta de test_suite_heredada.py que se pueda
bajar de nivel, una prueba unitaria del servicio (con RepositorioEnMemoria)
o una de integracion (con RepositorioSQLite o con la API), y una sola
prueba de punta a punta que recorra el camino completo.

    pytest test_rapidas_ejercicio1.py --durations=0
"""
import pytest

from api import ApiDeReservas
from dominio import puntos_por_cancelar, semana_de
from entorno_e2e import NavegadorSimulado
from repositorio import RepositorioEnMemoria, RepositorioSQLite
from servicio import ServicioDeReservas


@pytest.fixture
def servicio():
    return ServicioDeReservas(RepositorioEnMemoria())


def test_la_semana_va_de_lunes_a_domingo():
    assert semana_de("2026-11-16") == semana_de("2026-11-22")
    assert semana_de("2026-11-22") != semana_de("2026-11-23")


def test_los_tramos_de_puntos():
    assert puntos_por_cancelar(1440) == 0
    assert puntos_por_cancelar(120) == 1
    assert puntos_por_cancelar(119) == 2


def test_la_cuarta_reserva_de_la_semana_se_rechaza(servicio):
    for numero in range(3):
        servicio.reservar(f"r{numero}", "ana", "2026-11-17")

    with pytest.raises(ValueError, match="cupo semanal agotado"):
        servicio.reservar("r3", "ana", "2026-11-18")


def test_el_cupo_es_de_cada_estudiante(servicio):
    for numero in range(3):
        servicio.reservar(f"r{numero}", "ana", "2026-11-17")

    servicio.reservar("r3", "beto", "2026-11-17")
    assert servicio.repositorio.buscar("r3") == ("beto", "2026-11-17")


@pytest.mark.parametrize("minutos, puntos", [(30, 2), (3000, 0)])
def test_cancelar_suma_los_puntos_que_corresponden(servicio, minutos, puntos):
    servicio.reservar("r1", "ana", "2026-11-17")
    servicio.cancelar("r1", minutos)
    assert servicio.repositorio.puntos_de("ana") == puntos


def test_tres_puntos_bloquean(servicio):
    servicio.reservar("r1", "ana", "2026-11-17")
    servicio.cancelar("r1", 30)
    servicio.reservar("r2", "ana", "2026-11-18")
    servicio.cancelar("r2", 600)

    with pytest.raises(ValueError, match="estudiante bloqueado"):
        servicio.reservar("r3", "ana", "2026-11-19")


def test_cancelar_libera_el_cupo(servicio):
    for numero in range(3):
        servicio.reservar(f"r{numero}", "ana", "2026-11-17")

    servicio.cancelar("r2", 3000)
    servicio.reservar("r3", "ana", "2026-11-19")
    assert servicio.repositorio.buscar("r3") == ("ana", "2026-11-19")
    assert servicio.motivo_de_rechazo("ana", "2026-11-19") == "cupo semanal agotado"


def test_otra_semana_tiene_cupo_nuevo_en_sqlite():
    repositorio = RepositorioSQLite(":memory:")
    try:
        servicio = ServicioDeReservas(repositorio)
        for numero, fecha in enumerate(["2026-11-20", "2026-11-21", "2026-11-22"]):
            servicio.reservar(f"r{numero}", "ana", fecha)

        servicio.reservar("r3", "ana", "2026-11-23")
        assert repositorio.buscar("r3") == ("ana", "2026-11-23")
    finally:
        repositorio.cerrar()


def test_api_responde_409_cuando_se_agota_el_cupo(servicio):
    api = ApiDeReservas(servicio)
    for numero in range(3):
        servicio.reservar(f"r{numero}", "ana", "2026-11-17")

    respuesta = api.manejar({
        "metodo": "POST",
        "ruta": "/reservas",
        "cuerpo": {"id": "r3", "estudiante": "ana", "fecha": "2026-11-18"},
    })

    assert respuesta == {"estado": 409, "cuerpo": {"error": "cupo semanal agotado"}}


def test_api_responde_404_al_cancelar_una_reserva_desconocida(servicio):
    api = ApiDeReservas(servicio)
    respuesta = api.manejar({
        "metodo": "DELETE",
        "ruta": "/reservas/no-existe",
        "cuerpo": {"minutos_de_anticipacion": 3000},
    })

    assert respuesta == {"estado": 404, "cuerpo": {"error": "reserva desconocida"}}


def test_e2e_reservar_cancelar_y_ver_puntos():
    navegador = NavegadorSimulado()
    try:
        navegador.iniciar_sesion("ana")
        assert navegador.reservar("r1", "2026-11-17")["estado"] == 201
        assert navegador.cancelar("r1", 30)["estado"] == 200
        assert navegador.ver_puntos() == 2
    finally:
        navegador.repositorio.cerrar()
