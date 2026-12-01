import sqlite3

from casos_de_uso.repositorio_reservas import RepositorioReservas


class RepositorioReservasSQLite(RepositorioReservas):

    def __init__(self, ruta=":memory:"):

        self._conexion = sqlite3.connect(ruta, check_same_thread=False)
        self._conexion.execute(
            """
            CREATE TABLE IF NOT EXISTS reservas (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                titular     TEXT NOT NULL,
                cancha      TEXT NOT NULL,
                fecha       TEXT NOT NULL,
                hora_inicio TEXT NOT NULL,
                hora_fin    TEXT NOT NULL,
                estado      TEXT NOT NULL
            )
            """
        )
        self._conexion.commit()
        self._objetos = {}

    def _fila(self, reserva):
        return (
            reserva.titular.nombre,
            reserva.cancha.lugar,
            reserva.fecha.isoformat(),
            reserva.hora_inicio.isoformat(),
            reserva.hora_fin.isoformat(),
            reserva.estado,
        )

    def guardar(self, reserva):
        if getattr(reserva, "id", None) is None:

            cursor = self._conexion.execute(
                "INSERT INTO reservas (titular, cancha, fecha, hora_inicio, hora_fin, estado) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                self._fila(reserva),
            )
            reserva.id = cursor.lastrowid
        else:

            self._conexion.execute(
                "UPDATE reservas SET titular = ?, cancha = ?, fecha = ?, hora_inicio = ?, "
                "hora_fin = ?, estado = ? WHERE id = ?",
                (*self._fila(reserva), reserva.id),
            )
        self._conexion.commit()
        self._objetos[reserva.id] = reserva

    def obtener(self, id_reserva):

        fila = self._conexion.execute(
            "SELECT id FROM reservas WHERE id = ?", (id_reserva,)
        ).fetchone()
        if fila is None:
            return None
        return self._objetos.get(fila[0])

    def listar_por_cancha_y_fecha(self, cancha, fecha):

        filas = self._conexion.execute(
            "SELECT id FROM reservas WHERE cancha = ? AND fecha = ? ORDER BY hora_inicio",
            (cancha.lugar, fecha.isoformat()),
        ).fetchall()
        return [self._objetos[id_] for (id_,) in filas if id_ in self._objetos]

    def listar(self):
        filas = self._conexion.execute("SELECT id FROM reservas ORDER BY id").fetchall()
        return tuple(self._objetos[id_] for (id_,) in filas if id_ in self._objetos)
