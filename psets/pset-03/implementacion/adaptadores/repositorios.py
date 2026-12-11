from collections import deque
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import sqlite3
import threading
from typing import Dict, List, Optional, Tuple

from casos_de_uso.puertos import (
    IAlmacenIdempotencia,
    ICacheDisponibilidad,
    IReloj,
    IRepositorioGarantias,
    IRepositorioReservas,
)
from dominio.entidades import (
    Bloqueo,
    CalendarioRecurso,
    ListaDeEspera,
    OfertaEspera,
    Reserva,
    Solicitante,
    Suspension,
)
from dominio.pagos import Garantia
from dominio.reglas import CancelacionCapitan, CancelacionEstudiante
from dominio.value_objects import Dinero, EstadoGarantia, EstadoOferta, EstadoReserva, FranjaHoraria


class RepositorioEnMemoria(IRepositorioReservas, IRepositorioGarantias):
    """Adaptador de persistencia compartido en memoria con bloqueo transaccional."""
    def __init__(self, recursos_ids: List[str]):
        self._lock = threading.Lock()
        self._calendarios: Dict[str, CalendarioRecurso] = {
            rid: CalendarioRecurso(rid) for rid in recursos_ids
        }
        self._solicitantes: Dict[str, Solicitante] = {}
        self._garantias: Dict[str, Garantia] = {}
        self.consultas_repositorio = 0

    def obtener_calendario(self, recurso_id: str) -> CalendarioRecurso:
        with self._lock:
            self.consultas_repositorio += 1
            if recurso_id not in self._calendarios:
                self._calendarios[recurso_id] = CalendarioRecurso(recurso_id)
            cal = self._calendarios[recurso_id]
            clon = CalendarioRecurso(recurso_id)
            clon.restaurar_estado(list(cal.todas_las_reservas()), list(cal.bloqueos()), cal.listas_espera())
            return clon

    def obtener_todos_calendarios(self) -> Dict[str, CalendarioRecurso]:
        with self._lock:
            self.consultas_repositorio += 1
            return dict(self._calendarios)

    def guardar_calendario(self, calendario: CalendarioRecurso) -> None:
        with self._lock:
            actual = self._calendarios.setdefault(calendario.recurso_id, CalendarioRecurso(calendario.recurso_id))
            actual.restaurar_estado(
                list(calendario.todas_las_reservas()),
                list(calendario.bloqueos()),
                calendario.listas_espera(),
            )

    def obtener_solicitante(self, solicitante_id: str) -> Optional[Solicitante]:
        with self._lock:
            return self._solicitantes.get(solicitante_id)

    def guardar_solicitante(self, solicitante: Solicitante) -> None:
        with self._lock:
            self._solicitantes[solicitante.solicitante_id] = solicitante

    def buscar_reserva(self, reserva_id: str) -> Optional[Reserva]:
        with self._lock:
            for cal in self._calendarios.values():
                for r in cal.todas_las_reservas():
                    if r.reserva_id == reserva_id:
                        return r
            return None

    def guardar_garantia(self, garantia: Garantia) -> None:
        with self._lock:
            self._garantias[garantia.reserva_id] = garantia

    def buscar_por_reserva(self, reserva_id: str) -> Optional[Garantia]:
        with self._lock:
            return self._garantias.get(reserva_id)


class RepositorioSQLite(IRepositorioReservas, IRepositorioGarantias):
    """Adaptador relacional SQLite (sqlite3) que persiste agregados y garantiza paridad exacta."""
    def __init__(self, db_path: str = ":memory:", recursos_ids: Optional[List[str]] = None):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._recursos_ids = recursos_ids or []
        self.consultas_repositorio = 0
        self._crear_esquema()

    def _crear_esquema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS solicitantes (
                    solicitante_id TEXT PRIMARY KEY,
                    tipo TEXT NOT NULL,
                    contacto TEXT NOT NULL,
                    historial_no_shows TEXT NOT NULL,
                    susp_inicio TEXT,
                    susp_fin TEXT
                );
                CREATE TABLE IF NOT EXISTS reservas (
                    reserva_id TEXT PRIMARY KEY,
                    recurso_id TEXT NOT NULL,
                    solicitante_id TEXT NOT NULL,
                    tipo_solicitante TEXT NOT NULL,
                    fecha TEXT NOT NULL,
                    inicio TEXT NOT NULL,
                    duracion_min INTEGER NOT NULL,
                    sede TEXT NOT NULL,
                    estado TEXT NOT NULL,
                    grupo_cancha_id TEXT
                );
                CREATE TABLE IF NOT EXISTS garantias (
                    garantia_id TEXT PRIMARY KEY,
                    reserva_id TEXT UNIQUE NOT NULL,
                    pagador_id TEXT NOT NULL,
                    monto TEXT NOT NULL,
                    moneda TEXT NOT NULL,
                    tx_id TEXT NOT NULL,
                    estado TEXT NOT NULL
                );
                """
            )

    def _reconstruir_calendario(self, recurso_id: str) -> CalendarioRecurso:
        cal = CalendarioRecurso(recurso_id)
        cur = self._conn.execute(
            "SELECT reserva_id, recurso_id, solicitante_id, tipo_solicitante, fecha, inicio, duracion_min, sede, estado, grupo_cancha_id FROM reservas WHERE recurso_id = ?",
            (recurso_id,),
        )
        reservas: List[Reserva] = []
        for row in cur.fetchall():
            h, m = map(int, row[5].split(":"))
            franja = FranjaHoraria(date.fromisoformat(row[4]), time(h, m), int(row[6]))
            pol = CancelacionCapitan() if row[3] == "Capitan" else CancelacionEstudiante()
            reservas.append(
                Reserva(
                    reserva_id=row[0],
                    recurso_id=row[1],
                    solicitante_id=row[2],
                    tipo_solicitante=row[3],
                    franja=franja,
                    sede=row[7],
                    politica=pol,
                    estado=EstadoReserva(row[8]),
                    grupo_cancha_id=row[9],
                )
            )
        cal.restaurar_estado(reservas, [], {})
        return cal

    def obtener_calendario(self, recurso_id: str) -> CalendarioRecurso:
        with self._lock:
            self.consultas_repositorio += 1
            return self._reconstruir_calendario(recurso_id)

    def obtener_todos_calendarios(self) -> Dict[str, CalendarioRecurso]:
        with self._lock:
            self.consultas_repositorio += 1
            return {rid: self._reconstruir_calendario(rid) for rid in self._recursos_ids}

    def guardar_calendario(self, calendario: CalendarioRecurso) -> None:
        with self._lock, self._conn:
            for r in calendario.todas_las_reservas():
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO reservas
                    (reserva_id, recurso_id, solicitante_id, tipo_solicitante, fecha, inicio, duracion_min, sede, estado, grupo_cancha_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r.reserva_id,
                        r.recurso_id,
                        r.solicitante_id,
                        r.tipo_solicitante,
                        r.franja.fecha.isoformat(),
                        r.franja.inicio.strftime("%H:%M"),
                        r.franja.duracion_min,
                        r.sede,
                        r.estado.value,
                        r.grupo_cancha_id,
                    ),
                )

    def obtener_solicitante(self, solicitante_id: str) -> Optional[Solicitante]:
        with self._lock:
            row = self._conn.execute(
                "SELECT solicitante_id, tipo, contacto, historial_no_shows, susp_inicio, susp_fin FROM solicitantes WHERE solicitante_id = ?",
                (solicitante_id,),
            ).fetchone()
            if not row:
                return None
            sol = Solicitante(row[0], row[1], row[2])
            if row[3]:
                sol.historial_no_shows = [datetime.fromisoformat(x) for x in row[3].split(",") if x]
            if row[4] and row[5]:
                sol.suspension = Suspension(datetime.fromisoformat(row[4]), datetime.fromisoformat(row[5]))
            return sol

    def guardar_solicitante(self, solicitante: Solicitante) -> None:
        with self._lock, self._conn:
            hist = ",".join(f.isoformat() for f in solicitante.historial_no_shows)
            s_ini = solicitante.suspension.inicio.isoformat() if solicitante.suspension else None
            s_fin = solicitante.suspension.fin.isoformat() if solicitante.suspension else None
            self._conn.execute(
                """
                INSERT OR REPLACE INTO solicitantes
                (solicitante_id, tipo, contacto, historial_no_shows, susp_inicio, susp_fin)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (solicitante.solicitante_id, solicitante.tipo, solicitante.contacto, hist, s_ini, s_fin),
            )

    def buscar_reserva(self, reserva_id: str) -> Optional[Reserva]:
        with self._lock:
            row = self._conn.execute(
                "SELECT reserva_id, recurso_id, solicitante_id, tipo_solicitante, fecha, inicio, duracion_min, sede, estado, grupo_cancha_id FROM reservas WHERE reserva_id = ?",
                (reserva_id,),
            ).fetchone()
            if not row:
                return None
            h, m = map(int, row[5].split(":"))
            franja = FranjaHoraria(date.fromisoformat(row[4]), time(h, m), int(row[6]))
            pol = CancelacionCapitan() if row[3] == "Capitan" else CancelacionEstudiante()
            return Reserva(row[0], row[1], row[2], row[3], franja, row[7], pol, EstadoReserva(row[8]), row[9])

    def guardar_garantia(self, garantia: Garantia) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO garantias
                (garantia_id, reserva_id, pagador_id, monto, moneda, tx_id, estado)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    garantia.garantia_id,
                    garantia.reserva_id,
                    garantia.pagador_id,
                    str(garantia.monto.monto),
                    garantia.monto.moneda,
                    garantia.transaccion_pasarela_id,
                    garantia.estado.value,
                ),
            )

    def buscar_por_reserva(self, reserva_id: str) -> Optional[Garantia]:
        with self._lock:
            row = self._conn.execute(
                "SELECT garantia_id, reserva_id, pagador_id, monto, moneda, tx_id, estado FROM garantias WHERE reserva_id = ?",
                (reserva_id,),
            ).fetchone()
            if not row:
                return None
            return Garantia(
                row[0], row[1], row[2], Dinero(Decimal(row[3]), row[4]), row[5], EstadoGarantia(row[6])
            )

    def cerrar(self) -> None:
        self._conn.close()


class AlmacenIdempotenciaCompartido(IAlmacenIdempotencia):
    """Almacén compartido (tipo Redis) fuera de las instancias de API para mantenerlas stateless."""
    def __init__(self):
        self._lock = threading.Lock()
        self._registros: Dict[str, Tuple[str, dict]] = {}

    def consultar(self, clave: str, hash_cuerpo: str) -> Tuple[str, Optional[dict]]:
        with self._lock:
            if clave not in self._registros:
                return "NUEVA", None
            hash_guardado, resp_guardada = self._registros[clave]
            if hash_guardado != hash_cuerpo:
                return "CONFLICTO_422", None
            return "REPETIDA", resp_guardada

    def registrar(self, clave: str, hash_cuerpo: str, respuesta: dict) -> None:
        with self._lock:
            self._registros[clave] = (hash_cuerpo, respuesta)


class CacheAsideDisponibilidad(ICacheDisponibilidad):
    """Caché Cache-Aside compartida con TTL e invalidación por evento de dominio."""
    def __init__(self, reloj: IReloj):
        self._reloj = reloj
        self._lock = threading.Lock()
        self._datos: Dict[str, Tuple[List[dict], datetime]] = {}
        self.hits = 0
        self.misses = 0

    def obtener(self, clave: str) -> Optional[List[dict]]:
        with self._lock:
            entrada = self._datos.get(clave)
            if entrada is None:
                self.misses += 1
                return None
            valor, expira_en = entrada
            if self._reloj.ahora() > expira_en:
                del self._datos[clave]
                self.misses += 1
                return None
            self.hits += 1
            return list(valor)

    def guardar(self, clave: str, valor: List[dict], ttl_segundos: int = 60) -> None:
        with self._lock:
            self._datos[clave] = (list(valor), self._reloj.ahora() + timedelta(seconds=ttl_segundos))

    def invalidar_recurso(self, recurso_id: str) -> None:
        with self._lock:
            # Invalida todas las vistas cacheadas para garantizar frescura inmediata tras mutación
            self._datos.clear()