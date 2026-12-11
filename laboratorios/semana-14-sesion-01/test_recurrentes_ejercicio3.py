"""Pruebas del Ejercicio 3: las escriben ustedes, en pareja, una a la vez."""

from datetime import date, timedelta

import pytest

from recurrentes_ejercicio3 import AgendaDeCancha


def test_calendario_de_la_misma_fecha_se_conserva():
    agenda = AgendaDeCancha("cancha 1")
    assert agenda.calendario("2026-11-16") is agenda.calendario("2026-11-16")
    assert agenda.calendario("2026-11-16") is not agenda.calendario("2026-11-17")


def test_reserva_una_semana_con_el_id_indicado():
    agenda = AgendaDeCancha("cancha 1")
    resultado = agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 8, 10, 1)
    assert resultado == [("2026-11-16", "reservada")]
    assert agenda.calendario("2026-11-16").franja_de("entreno-1").inicio == 8


def test_reserva_las_fechas_separadas_por_siete_dias():
    agenda = AgendaDeCancha("cancha 1")
    resultado = agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 8, 10, 3)
    assert resultado == [
        ("2026-11-16", "reservada"),
        ("2026-11-23", "reservada"),
        ("2026-11-30", "reservada"),
    ]
    for numero, (fecha, _) in enumerate(resultado, 1):
        assert agenda.calendario(fecha).franja_de(f"entreno-{numero}").fecha == fecha


def test_salta_semana_ocupada_y_continua_con_la_siguiente():
    agenda = AgendaDeCancha("cancha 1")
    agenda.calendario("2026-11-23").reservar("otra", "beto", 9, 11)
    resultado = agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 8, 10, 3)
    assert resultado == [
        ("2026-11-16", "reservada"),
        ("2026-11-23", "ocupada"),
        ("2026-11-30", "reservada"),
    ]
    assert agenda.calendario("2026-11-23").reservas()[0][0] == "otra"


def test_salta_semana_que_supera_limite_de_horas():
    agenda = AgendaDeCancha("cancha 1")
    agenda.calendario("2026-11-16").reservar("previa", "ana", 7, 9)
    resultado = agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 10, 11, 2)
    assert resultado == [("2026-11-16", "limite"), ("2026-11-23", "reservada")]
    assert len(agenda.calendario("2026-11-16").reservas()) == 1


@pytest.mark.parametrize("semanas", [0, 13, -1])
def test_numero_de_semanas_invalido_no_reserva(semanas):
    agenda = AgendaDeCancha("cancha 1")
    with pytest.raises(ValueError):
        agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 8, 10, semanas)
    assert agenda._calendarios == {}