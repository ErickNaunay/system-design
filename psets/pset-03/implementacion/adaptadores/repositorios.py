"""Adaptadores de salida: mismo contrato, memoria o SQLite (stdlib)."""
import json
import sqlite3
import threading
from dominio.modelo import CalendarioRecurso, Reserva


class RepositorioMemoria:
    def __init__(self):
        self._calendarios = {}
        self._reservas = {}
        self._lock = threading.RLock()
        self.lecturas = 0

    def leer_calendario(self, recurso_id):
        with self._lock:
            self.lecturas += 1
            payload = self._calendarios.get(recurso_id,
                {'recurso_id':recurso_id,'reservas':{}})
            return CalendarioRecurso.desde(json.loads(json.dumps(payload)))

    def guardar(self, calendarios, reservas):
        # Se preparan las copias completas antes de sustituir el estado compartido.
        nuevos_cal = {c.recurso_id:c.serializar() for c in calendarios}
        nuevos_res = {r.id:r.serializar() for r in reservas}
        with self._lock:
            self._calendarios.update(json.loads(json.dumps(nuevos_cal)))
            self._reservas.update(json.loads(json.dumps(nuevos_res)))

    def obtener_reserva(self, reserva_id):
        with self._lock:
            d = self._reservas.get(reserva_id)
            return Reserva.desde(json.loads(json.dumps(d))) if d else None

    def listar_usuario(self, usuario):
        with self._lock:
            return [Reserva.desde(json.loads(json.dumps(r))) for r in self._reservas.values()
                    if r['usuario']==usuario]


class RepositorioSQLite:
    def __init__(self, ruta=':memory:'):
        self.con = sqlite3.connect(ruta, check_same_thread=False, isolation_level=None)
        self._lock = threading.RLock()
        self.lecturas = 0
        self.con.execute('PRAGMA foreign_keys=ON')
        self.con.execute('CREATE TABLE IF NOT EXISTS calendario (id TEXT PRIMARY KEY, json TEXT NOT NULL)')
        self.con.execute('CREATE TABLE IF NOT EXISTS reserva (id TEXT PRIMARY KEY, usuario TEXT NOT NULL, json TEXT NOT NULL)')
        self.con.execute('CREATE INDEX IF NOT EXISTS idx_reserva_usuario ON reserva(usuario)')

    def leer_calendario(self, recurso_id):
        with self._lock:
            self.lecturas += 1
            fila = self.con.execute('SELECT json FROM calendario WHERE id=?',(recurso_id,)).fetchone()
            return CalendarioRecurso.desde(json.loads(fila[0]) if fila else
                {'recurso_id':recurso_id, 'reservas':{}})

    def guardar(self, calendarios, reservas):
        with self._lock:
            self.con.execute('BEGIN IMMEDIATE')
            try:
                for c in calendarios:
                    self.con.execute('INSERT INTO calendario(id,json) VALUES(?,?) '
                        'ON CONFLICT(id) DO UPDATE SET json=excluded.json',
                        (c.recurso_id, json.dumps(c.serializar())))
                for r in reservas:
                    self.con.execute('INSERT INTO reserva(id,usuario,json) VALUES(?,?,?) '
                        'ON CONFLICT(id) DO UPDATE SET usuario=excluded.usuario, json=excluded.json',
                        (r.id,r.usuario,json.dumps(r.serializar())))
                self.con.execute('COMMIT')
            except Exception:
                self.con.execute('ROLLBACK')
                raise

    def obtener_reserva(self, reserva_id):
        with self._lock:
            fila = self.con.execute('SELECT json FROM reserva WHERE id=?',(reserva_id,)).fetchone()
            return Reserva.desde(json.loads(fila[0])) if fila else None

    def listar_usuario(self, usuario):
        with self._lock:
            filas=self.con.execute('SELECT json FROM reserva WHERE usuario=? ORDER BY id',
                                   (usuario,)).fetchall()
            return [Reserva.desde(json.loads(r[0])) for r in filas]
