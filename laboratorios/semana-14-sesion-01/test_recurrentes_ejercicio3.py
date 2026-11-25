"""Pruebas del Ejercicio 3: las escriben ustedes, en pareja, una a la vez."""

import pytest
from recurrentes_ejercicio3 import AgendaDeCancha


def test_calendario_de_una_fecha_nueva():
    agenda = AgendaDeCancha("cancha-1")
    calendario = agenda.calendario("2026-11-16")
    assert calendario.cancha == "cancha-1"
    assert calendario.fecha == "2026-11-16"


def test_la_misma_fecha_da_el_mismo_calendario():
    agenda = AgendaDeCancha("cancha-1")
    assert agenda.calendario("2026-11-16") is agenda.calendario("2026-11-16")


def test_fechas_distintas_dan_calendarios_distintos():
    agenda = AgendaDeCancha("cancha-1")
    assert agenda.calendario("2026-11-16") is not agenda.calendario("2026-11-23")


def test_reservar_una_semana():
    agenda = AgendaDeCancha("cancha-1")
    resultados = agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 9, 10, 1)
    assert resultados == [("2026-11-16", "reservada")]
    franja = agenda.calendario("2026-11-16").franja_de("entreno-1")
    assert franja.inicio == 9
    assert franja.fin == 10


def test_reservar_tres_semanas():
    agenda = AgendaDeCancha("cancha-1")
    resultados = agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 9, 10, 3)
    assert resultados == [
        ("2026-11-16", "reservada"),
        ("2026-11-23", "reservada"),
        ("2026-11-30", "reservada"),
    ]
    agenda.calendario("2026-11-16").franja_de("entreno-1")
    agenda.calendario("2026-11-23").franja_de("entreno-2")
    agenda.calendario("2026-11-30").franja_de("entreno-3")


def test_una_semana_ocupada_se_salta_y_las_demas_siguen():
    agenda = AgendaDeCancha("cancha-1")
    agenda.calendario("2026-11-23").reservar("otro", "luis", 9, 10)
    resultados = agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 9, 10, 3)
    assert resultados == [
        ("2026-11-16", "reservada"),
        ("2026-11-23", "ocupada"),
        ("2026-11-30", "reservada"),
    ]


def test_despues_de_una_ocupada_el_id_sigue_contando_semanas():
    agenda = AgendaDeCancha("cancha-1")
    agenda.calendario("2026-11-23").reservar("otro", "luis", 9, 10)
    agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 9, 10, 3)
    agenda.calendario("2026-11-30").franja_de("entreno-3")
    with pytest.raises(ValueError):
        agenda.calendario("2026-11-30").franja_de("entreno-2")


def test_una_franja_de_tres_horas_da_limite_todas_las_semanas():
    agenda = AgendaDeCancha("cancha-1")
    resultados = agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 8, 11, 2)
    assert resultados == [
        ("2026-11-16", "limite"),
        ("2026-11-23", "limite"),
    ]


def test_limite_cuando_ya_tenia_horas_ese_dia():
    agenda = AgendaDeCancha("cancha-1")
    agenda.calendario("2026-11-23").reservar("previa", "ana", 8, 10)
    resultados = agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 10, 11, 2)
    assert resultados == [
        ("2026-11-16", "reservada"),
        ("2026-11-23", "limite"),
    ]


def test_semanas_fuera_de_rango_lanza_error_y_no_reserva_nada():
    agenda = AgendaDeCancha("cancha-1")
    with pytest.raises(ValueError):
        agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 9, 10, 0)
    with pytest.raises(ValueError):
        agenda.reservar_cada_semana("entreno", "ana", "2026-11-16", 9, 10, 13)
    assert agenda.calendario("2026-11-16").esta_libre(9, 10)


def test_los_bordes_de_semanas_funcionan():
    agenda = AgendaDeCancha("cancha-1")
    una = agenda.reservar_cada_semana("a", "ana", "2026-11-16", 9, 10, 1)
    assert len(una) == 1
    doce = agenda.reservar_cada_semana("b", "luis", "2026-11-16", 11, 12, 12)
    assert len(doce) == 12
    assert doce[11] == ("2027-02-01", "reservada")