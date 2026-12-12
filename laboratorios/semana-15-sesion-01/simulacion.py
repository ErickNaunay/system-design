from repositorio import RepositorioSQLite
from servicio import ServicioDeReservas


def main():
    repo = RepositorioSQLite(":memory:")
    servicio = ServicioDeReservas(repo)
    try:
        servicio.reservar("R1", "ana", "2026-05-04")
        servicio.reservar("R2", "ana", "2026-05-05")
        servicio.reservar("R3", "ana", "2026-05-06")

        assert servicio.motivo_de_rechazo("ana", "2026-05-07") == "cupo semanal agotado"

        servicio.cancelar("R1", 1500)
        assert repo.buscar("R1") is None
        assert repo.puntos_de("ana") == 0

        servicio.reservar("R4", "ana", "2026-05-07")
        assert repo.buscar("R4") == ("ana", "2026-05-07")
        print("Simulacion de ReservaU completada correctamente.")
    finally:
        repo.cerrar()


if __name__ == "__main__":
    main()
