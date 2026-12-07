"""Ejercicio 1: la misma cobertura, en la base de la piramide. Empieza
vacio: se escribe en vivo.

Por cada prueba de punta a punta de test_suite_heredada.py que se pueda
bajar de nivel, una prueba unitaria del servicio (con RepositorioEnMemoria)
o una de integracion (con RepositorioSQLite o con la API), y una sola
prueba de punta a punta que recorra el camino completo.

    pytest test_rapidas_ejercicio1.py --durations=0
"""

import pytest
from repositorio import RepositorioEnMemoria, RepositorioSQLite
from servicio import ServicioDeReservas
from api import ApiDeReservas
from entorno_e2e import NavegadorSimulado


#fixture: todos los componenetes para que el ambiente de testing funcione

# Unitarias

@pytest.fixture

def servicio():
    return ServicioDeReservas(repositorio=RepositorioEnMemoria())

def test_la_cuarta_reserva_se_rechaza(servicio):
    servicio.reservar("r1", "pedro", "2026-11-26")
    servicio.reservar("r2", "pedro", "2026-11-27")
    servicio.reservar("r3", "pedro", "2026-11-28")

    assert servicio.motivo_de_rechazo("pedro", "2026-11-27") == "cupo semanal agotado"

#Integracion

def test_api_cancelar_desconocida_404():
    repositorio_sql = RepositorioSQLite(':memory:')
    servicio_sql = ServicioDeReservas(repositorio=repositorio_sql)
    api = ApiDeReservas(servicio=servicio_sql)

    respuesta = api.manejar({
        'metodo' : "DELETE",
        'ruta': '/reservas/reserva-inexistente',
        'cuerpo':{
            'minutos_de_anticipacion': 90
        }
    })

    assert respuesta['estado'] == 404

#E2E

def test_reservar_cancelar_ver_puntos():
    navegador = NavegadorSimulado()

    navegador.iniciar_sesion("pedro")

    assert navegador.reservar('r1', "2026-11-26")['estado'] == 201
    assert navegador.cancelar('r1',30)['estado'] == 200
    assert navegador.ver_puntos() == 2



def test_otra_semana_y_otro_estudiante_tienen_cupo(servicio):
    for numero in range(3):
        servicio.reservar(f"r{numero}", "ana", "2026-11-17")
    assert servicio.motivo_de_rechazo("ana", "2026-11-23") is None
    assert servicio.motivo_de_rechazo("beto", "2026-11-17") is None


def test_cancelar_libera_cupo(servicio):
    for numero in range(3):
        servicio.reservar(f"r{numero}", "ana", "2026-11-17")
    servicio.cancelar("r0", 3000)
    assert servicio.motivo_de_rechazo("ana", "2026-11-19") is None


def test_penalizaciones_bloquean_al_llegar_a_tres(servicio):
    servicio.reservar("r1", "ana", "2026-11-17")
    servicio.cancelar("r1", 30)
    servicio.reservar("r2", "ana", "2026-11-18")
    servicio.cancelar("r2", 600)
    assert servicio.motivo_de_rechazo("ana", "2026-11-19") == "estudiante bloqueado"


def test_api_rechaza_cuarta_reserva_con_motivo():
    repositorio = RepositorioSQLite(":memory:")
    try:
        api = ApiDeReservas(ServicioDeReservas(repositorio))
        for numero in range(4):
            respuesta = api.manejar({
                "metodo": "POST", "ruta": "/reservas",
                "cuerpo": {"id": f"r{numero}", "estudiante": "ana", "fecha": "2026-11-17"},
            })
        assert respuesta == {"estado": 409, "cuerpo": {"error": "cupo semanal agotado"}}
    finally:
        repositorio.cerrar()


def test_cancelar_con_tiempo_no_suma_puntos(servicio):
    servicio.reservar("r1", "ana", "2026-11-17")
    servicio.cancelar("r1", 3000)
    assert servicio.repositorio.puntos_de("ana") == 0


def test_semana_va_de_lunes_a_domingo():
    from dominio import semana_de
    assert semana_de("2026-11-16") == semana_de("2026-11-22")
    assert semana_de("2026-11-22") != semana_de("2026-11-23")


def test_tramos_de_puntos():
    from dominio import puntos_por_cancelar
    assert puntos_por_cancelar(1440) == 0
    assert puntos_por_cancelar(120) == 1
    assert puntos_por_cancelar(119) == 2