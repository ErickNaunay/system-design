"""Pruebas del Ejercicio 3: las escriben ustedes, en pareja, una a la vez."""

import pytest
from recurrentes_ejercicio3 import AgendaDeCancha
from reservas import CalendarioDeCancha


def test_crear_calendario():
    agenda = AgendaDeCancha("futbol")

    assert isinstance(
        agenda.calendario("2026-11-16"),
        CalendarioDeCancha
    )


def test_misma_fecha_mismo_calendario():
    agenda = AgendaDeCancha("futbol")

    assert agenda.calendario("2026-11-16") is agenda.calendario("2026-11-16")


def test_fechas_distintas_calendarios_distintos():
    agenda = AgendaDeCancha("futbol")

    assert agenda.calendario("2026-11-16") is not agenda.calendario("2026-11-23")


def test_reservar_una_semana():
    agenda = AgendaDeCancha("futbol")

    resultado = agenda.reservar_cada_semana(
        "entreno", "ana", "2026-11-16", 8, 9, 1
    )

    assert resultado == [
        ("2026-11-16", "reservada")
    ]


def test_reservar_varias_semanas():
    agenda = AgendaDeCancha("futbol")

    resultado = agenda.reservar_cada_semana(
        "entreno", "ana", "2026-11-16", 8, 9, 3
    )

    assert resultado == [
        ("2026-11-16", "reservada"),
        ("2026-11-23", "reservada"),
        ("2026-11-30", "reservada")
    ]


def test_semana_ocupada_no_detiene_las_demas():
    agenda = AgendaDeCancha("futbol")

    agenda.reservar_cada_semana(
        "previa", "juan", "2026-11-23", 8, 9, 1
    )

    resultado = agenda.reservar_cada_semana(
        "entreno", "ana", "2026-11-16", 8, 9, 3
    )

    assert resultado == [
        ("2026-11-16", "reservada"),
        ("2026-11-23", "ocupada"),
        ("2026-11-30", "reservada")
    ]


def test_cero_semanas_lanza_error():
    agenda = AgendaDeCancha("futbol")

    with pytest.raises(ValueError):
        agenda.reservar_cada_semana(
            "entreno", "ana", "2026-11-16", 8, 9, 0
        )


def test_trece_semanas_lanza_error():
    agenda = AgendaDeCancha("futbol")

    with pytest.raises(ValueError):
        agenda.reservar_cada_semana(
            "entreno", "ana", "2026-11-16", 8, 9, 13
        )


def test_cantidad_invalida_no_registra_reservas():
    agenda = AgendaDeCancha("futbol")

    with pytest.raises(ValueError):
        agenda.reservar_cada_semana(
            "entreno", "ana", "2026-11-16", 8, 9, 13
        )

    resultado = agenda.reservar_cada_semana(
        "nuevo", "juan", "2026-11-16", 8, 9, 1
    )

    assert resultado == [
        ("2026-11-16", "reservada")
    ]


def test_reservar_doce_semanas():
    agenda = AgendaDeCancha("futbol")

    resultado = agenda.reservar_cada_semana(
        "entreno", "ana", "2026-11-16", 8, 9, 12
    )

    assert len(resultado) == 12

    for fecha, estado in resultado:
        assert estado == "reservada"