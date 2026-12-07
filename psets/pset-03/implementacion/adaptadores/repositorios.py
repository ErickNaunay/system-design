import sqlite3
from threading import RLock

from casos_de_uso.puertos import RepositorioGarantias, RepositorioReservas
from dominio.espacios import NodoEspacio
from dominio.pagos import Garantia
from dominio.reservas import Administrador, CalendarioRecurso, Estudiante, ResumenReserva
from dominio.valores import FranjaHoraria


class CatalogoCompartido:
    def __init__(self, raices_espacios: list, solicitantes: list, administradores: list):
        self.raices = list(raices_espacios)
        self.solicitantes = {s.codigo: s for s in solicitantes}
        self.administradores = {a.codigo: a for a in administradores}

    def buscar_nodo(self, codigo: str):
        for raiz in self.raices:
            hallado = raiz.encontrar(codigo)
            if hallado is not None:
                return hallado
        return None


class RepositorioReservasEnMemoria(RepositorioReservas):
    def __init__(self, catalogo: CatalogoCompartido):
        self._catalogo = catalogo
        self._reservas = {}
        self._por_recurso = {}
        self._secuencia = 0
        self._lock = RLock()
        self.consultas_disponibilidad = 0

    def seccion_critica(self):
        return self._lock

    def siguiente_id_reserva(self) -> str:
        with self._lock:
            self._secuencia += 1
            return f"RES-{self._secuencia}"

    def obtener_nodo(self, codigo: str) -> NodoEspacio:
        return self._catalogo.buscar_nodo(codigo)

    def obtener_solicitante(self, codigo: str) -> Estudiante:
        return self._catalogo.solicitantes.get(codigo)

    def es_administrador(self, codigo: str) -> bool:
        return codigo in self._catalogo.administradores

    def sincronizar_calendario(self, calendario: CalendarioRecurso) -> None:
        with self._lock:
            ids = self._por_recurso.get(calendario.recurso_id, [])
            resumenes = [self._reservas[i] for i in ids]
            calendario.hidratar(resumenes)

    def sincronizar_subarbol_para_consulta(self, nodo: NodoEspacio) -> None:
        with self._lock:
            self.consultas_disponibilidad += 1
            for hoja in nodo.obtener_recursos_hoja():
                self.sincronizar_calendario(hoja.calendario)

    def guardar_reserva(self, resumen: ResumenReserva) -> None:
        with self._lock:
            self._reservas[resumen.id] = resumen
            lista = self._por_recurso.setdefault(resumen.recurso_id, [])
            if resumen.id not in lista:
                lista.append(resumen.id)

    def actualizar_reserva(self, resumen: ResumenReserva) -> None:
        with self._lock:
            self._reservas[resumen.id] = resumen

    def buscar_por_id(self, id_reserva: str):
        with self._lock:
            return self._reservas.get(id_reserva)


class RepositorioReservasSQLite(RepositorioReservas):
    def __init__(self, catalogo: CatalogoCompartido, ruta_db: str = ":memory:"):
        self._catalogo = catalogo
        self._lock = RLock()
        self.consultas_disponibilidad = 0
        self._conn = sqlite3.connect(ruta_db, check_same_thread=False)
        self._inicializar_esquema()

    def _inicializar_esquema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS secuencias (
                    nombre TEXT PRIMARY KEY,
                    valor INTEGER NOT NULL
                )
                """
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO secuencias (nombre, valor) VALUES ('reserva', 0)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reservas (
                    id TEXT PRIMARY KEY,
                    solicitante_id TEXT NOT NULL,
                    recurso_id TEXT NOT NULL,
                    sede_codigo TEXT NOT NULL,
                    fecha_iso TEXT NOT NULL,
                    inicio_hm TEXT NOT NULL,
                    duracion_min INTEGER NOT NULL,
                    estado TEXT NOT NULL,
                    tipo_politica TEXT NOT NULL,
                    motivo TEXT NOT NULL,
                    id_garantia TEXT NOT NULL,
                    serie_id TEXT NOT NULL,
                    notas TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_reservas_recurso_fecha ON reservas (recurso_id, fecha_iso)"
            )
            self._conn.commit()

    def seccion_critica(self):
        return self._lock

    def siguiente_id_reserva(self) -> str:
        with self._lock:
            self._conn.execute("UPDATE secuencias SET valor = valor + 1 WHERE nombre = 'reserva'")
            fila = self._conn.execute("SELECT valor FROM secuencias WHERE nombre = 'reserva'").fetchone()
            self._conn.commit()
            return f"RES-{fila[0]}"

    def obtener_nodo(self, codigo: str) -> NodoEspacio:
        return self._catalogo.buscar_nodo(codigo)

    def obtener_solicitante(self, codigo: str) -> Estudiante:
        return self._catalogo.solicitantes.get(codigo)

    def es_administrador(self, codigo: str) -> bool:
        return codigo in self._catalogo.administradores

    @staticmethod
    def _fila_a_resumen(fila: tuple) -> ResumenReserva:
        franja = FranjaHoraria.desde_texto(fila[4], fila[5], fila[6])
        return ResumenReserva(
            id=fila[0],
            solicitante_id=fila[1],
            recurso_id=fila[2],
            sede_codigo=fila[3],
            franja=franja,
            estado=fila[7],
            tipo_politica=fila[8],
            motivo=fila[9],
            id_garantia=fila[10],
            serie_id=fila[11],
            notas=fila[12],
        )

    def sincronizar_calendario(self, calendario: CalendarioRecurso) -> None:
        with self._lock:
            filas = self._conn.execute(
                """
                SELECT id, solicitante_id, recurso_id, sede_codigo, fecha_iso, inicio_hm,
                       duracion_min, estado, tipo_politica, motivo, id_garantia, serie_id, notas
                FROM reservas
                WHERE recurso_id = ?
                ORDER BY rowid ASC
                """,
                (calendario.recurso_id,),
            ).fetchall()
            calendario.hidratar([self._fila_a_resumen(f) for f in filas])

    def sincronizar_subarbol_para_consulta(self, nodo: NodoEspacio) -> None:
        with self._lock:
            self.consultas_disponibilidad += 1
            for hoja in nodo.obtener_recursos_hoja():
                self.sincronizar_calendario(hoja.calendario)

    def guardar_reserva(self, resumen: ResumenReserva) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO reservas (
                    id, solicitante_id, recurso_id, sede_codigo, fecha_iso, inicio_hm,
                    duracion_min, estado, tipo_politica, motivo, id_garantia, serie_id, notas
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resumen.id,
                    resumen.solicitante_id,
                    resumen.recurso_id,
                    resumen.sede_codigo,
                    resumen.franja.fecha.isoformat(),
                    resumen.franja.inicio_texto(),
                    resumen.franja.duracion_min(),
                    resumen.estado,
                    resumen.tipo_politica,
                    resumen.motivo,
                    resumen.id_garantia,
                    resumen.serie_id,
                    resumen.notas,
                ),
            )
            self._conn.commit()

    def actualizar_reserva(self, resumen: ResumenReserva) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE reservas
                SET estado = ?, motivo = ?, id_garantia = ?
                WHERE id = ?
                """,
                (resumen.estado, resumen.motivo, resumen.id_garantia, resumen.id),
            )
            self._conn.commit()

    def buscar_por_id(self, id_reserva: str):
        with self._lock:
            fila = self._conn.execute(
                """
                SELECT id, solicitante_id, recurso_id, sede_codigo, fecha_iso, inicio_hm,
                       duracion_min, estado, tipo_politica, motivo, id_garantia, serie_id, notas
                FROM reservas
                WHERE id = ?
                """,
                (id_reserva,),
            ).fetchone()
            return self._fila_a_resumen(fila) if fila is not None else None

    def cerrar(self) -> None:
        self._conn.close()


class RepositorioGarantiasCompartido(RepositorioGarantias):
    def __init__(self):
        self._por_id = {}
        self._por_reserva = {}
        self._secuencia = 0
        self._lock = RLock()

    def seccion_critica(self):
        return self._lock

    def siguiente_id_garantia(self) -> str:
        with self._lock:
            self._secuencia += 1
            return f"GAR-{self._secuencia}"

    def guardar(self, garantia: Garantia) -> None:
        with self._lock:
            copia = Garantia(
                garantia.id_garantia,
                garantia.id_reserva,
                garantia.titular_id,
                garantia.monto,
                garantia.estado,
            )
            self._por_id[copia.id_garantia] = copia
            self._por_reserva[copia.id_reserva] = copia

    def actualizar(self, garantia: Garantia) -> None:
        self.guardar(garantia)

    def buscar_por_id(self, id_garantia: str):
        with self._lock:
            g = self._por_id.get(id_garantia)
            if g is None:
                return None
            return Garantia(g.id_garantia, g.id_reserva, g.titular_id, g.monto, g.estado)

    def buscar_por_reserva(self, id_reserva: str):
        with self._lock:
            g = self._por_reserva.get(id_reserva)
            if g is None:
                return None
            return Garantia(g.id_garantia, g.id_reserva, g.titular_id, g.monto, g.estado)
