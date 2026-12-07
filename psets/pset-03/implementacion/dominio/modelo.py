"""Dominio puro de ReservaU. No depende de API, IO, base de datos ni adaptadores.
PSet 3: conserva las reglas de PSet 1/2 y añade agregados/VOs de PSet 3.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from copy import deepcopy
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from typing import Callable
import re


class ErrorDominio(ValueError):
    pass


class Reglas:
    """Singleton heredado del PSet 2, única fuente de umbrales."""
    _instancia = None

    def __new__(cls):
        if cls._instancia is None:
            obj = super().__new__(cls)
            obj.prioridad_hora = time(18)
            obj.cancelacion_estudiante_h = 2
            obj.cancelacion_capitan_h = 24
            obj.no_shows_mes = 3
            obj.suspension_dias = 7
            obj.max_reservas_recurso_dia = 2
            obj.oferta_minutos = 15
            obj.garantia_cancha_usd = Decimal('5.00')
            obj.cache_ttl_seg = 30
            obj.max_envios = 3
            cls._instancia = obj
        return cls._instancia


@dataclass(frozen=True)
class Franja:
    fecha: date
    inicio: time
    duracion_min: int

    def __post_init__(self):
        if not isinstance(self.fecha, date) or not isinstance(self.inicio, time):
            raise ErrorDominio('Fecha e inicio inválidos')
        if not isinstance(self.duracion_min, int) or self.duracion_min <= 0:
            raise ErrorDominio('Duración debe ser positiva y entera')
        if self.fin_dt().date() != self.fecha:
            raise ErrorDominio('La franja no puede cruzar medianoche')

    def inicio_dt(self):
        return datetime.combine(self.fecha, self.inicio)

    def fin_dt(self):
        return self.inicio_dt() + timedelta(minutes=self.duracion_min)

    def solapa(self, otra: 'Franja'):
        return self.inicio_dt() < otra.fin_dt() and otra.inicio_dt() < self.fin_dt()

    def siguiente_semana(self, i: int):
        return Franja(self.fecha + timedelta(days=7*i), self.inicio, self.duracion_min)

    def clave(self):
        return f'{self.fecha.isoformat()}:{self.inicio.strftime("%H:%M")}:{self.duracion_min}'

    def serializar(self):
        return {'fecha': self.fecha.isoformat(), 'inicio': self.inicio.strftime('%H:%M'), 'duracion_min': self.duracion_min}

    @classmethod
    def desde(cls, valor):
        return cls(date.fromisoformat(valor['fecha']), time.fromisoformat(valor['inicio']), int(valor['duracion_min']))


@dataclass(frozen=True)
class Dinero:
    monto: Decimal
    moneda: str = 'USD'

    def __post_init__(self):
        v = Decimal(str(self.monto))
        if v < 0 or v.as_tuple().exponent < -2 or self.moneda != 'USD':
            raise ErrorDominio('Monto inválido: USD y máximo dos decimales')
        object.__setattr__(self, 'monto', v)


class EstadoReserva(str, Enum):
    CONFIRMADA = 'CONFIRMADA'
    CANCELADA = 'CANCELADA'
    NO_SHOW = 'NO_SHOW'
    REASIGNADA = 'REASIGNADA'
    ANULADA = 'ANULADA'


class EstadoOferta(str, Enum):
    ABIERTA = 'ABIERTA'
    VENCIDA = 'VENCIDA'
    CERRADA = 'CERRADA'
    ACEPTADA = 'ACEPTADA'


@dataclass
class Reserva:
    id: str
    usuario: str
    tipo_usuario: str
    recurso: str
    recursos_calendario: tuple[str, ...]
    franja: Franja
    sede: str
    estado: EstadoReserva = EstadoReserva.CONFIRMADA
    historial: list = field(default_factory=list)
    politica: object = field(default=None, repr=False, compare=False)

    def asignar_politica(self, politica):
        self.politica = politica

    def decidir_cancelacion(self, ahora: datetime):
        if self.politica is None:
            raise ErrorDominio('RESERVA_SIN_POLITICA')
        return self.politica.decidir(self.franja, ahora)

    def transicionar(self, estado: EstadoReserva, momento: datetime):
        if self.estado != EstadoReserva.CONFIRMADA:
            raise ErrorDominio('Estado terminal: reserva ya no puede modificarse')
        if estado not in {EstadoReserva.CANCELADA, EstadoReserva.NO_SHOW,
                          EstadoReserva.ANULADA, EstadoReserva.REASIGNADA}:
            raise ErrorDominio('Transición de estado inválida')
        self.estado = estado
        self.historial.append((estado.value, momento.isoformat()))

    def serializar(self):
        return dict(id=self.id, usuario=self.usuario, tipo_usuario=self.tipo_usuario,
                    recurso=self.recurso, recursos_calendario=list(self.recursos_calendario),
                    franja=self.franja.serializar(), sede=self.sede, estado=self.estado.value,
                    historial=[list(x) for x in self.historial])

    @classmethod
    def desde(cls, d):
        # Restaurar la Strategy sin condicionales dentro de Reserva.cancelar.
        clases = {'ESTUDIANTE': ReservaRegular, 'CAPITAN': ReservaEquipoOficial}
        politicas = {'ESTUDIANTE': PoliticaEstudiante, 'CAPITAN': PoliticaCapitan}
        reserva = clases[d['tipo_usuario']](d['id'], d['usuario'], d['tipo_usuario'],
                   d['recurso'], tuple(d['recursos_calendario']),
                   Franja.desde(d['franja']), d['sede'], EstadoReserva(d['estado']),
                   [tuple(x) for x in d.get('historial', [])])
        reserva.asignar_politica(politicas[d['tipo_usuario']]())
        return reserva


@dataclass(frozen=True)
class ReservaVista:
    """Proyección inmutable: nadie puede mutar el agregado desde afuera."""
    id: str
    usuario: str
    franja: Franja
    estado: EstadoReserva


@dataclass(frozen=True)
class EventoCalendario:
    tipo: str              # 'ocupada' / 'liberada'
    recurso_id: str
    franja: Franja
    reserva_id: str
    usuario: str
    origen: str = 'directa'


class CalendarioRecurso:
    """Raíz de agregado: evita solapes y tercera reserva de un usuario en un día.
    Eventos se publican DESPUÉS de que el repositorio confirma el agregado.
    """
    def __init__(self, recurso_id: str, reservas=None):
        self.recurso_id = recurso_id
        self._reservas = dict(reservas or {})
        self._pendientes: list[EventoCalendario] = []
        self._suscriptores: list[Callable] = []

    def suscribir(self, callback: Callable):
        self._suscriptores.append(callback)

    def vistas(self):
        return tuple(ReservaVista(r.id, r.usuario, r.franja, r.estado)
                     for r in self._reservas.values())

    def hay_conflicto(self, franja: Franja):
        return any(r.estado == EstadoReserva.CONFIRMADA and r.franja.solapa(franja)
                   for r in self._reservas.values())

    def verificar(self, usuario: str, franja: Franja, tipo_usuario="ESTUDIANTE"):
        if self.hay_conflicto(franja):
            raise ErrorDominio('CANCHA_OCUPADA / FRANJA_OCUPADA')
        cantidad = sum(r.usuario == usuario and r.franja.fecha == franja.fecha and
                       r.estado == EstadoReserva.CONFIRMADA for r in self._reservas.values())
        if tipo_usuario == "ESTUDIANTE" and cantidad >= Reglas().max_reservas_recurso_dia:
            raise ErrorDominio('LIMITE_2_RESERVAS_RECURSO_DIA')

    def insertar(self, reserva: Reserva, origen='directa'):
        self.verificar(reserva.usuario, reserva.franja, reserva.tipo_usuario)
        self._reservas[reserva.id] = Reserva.desde(reserva.serializar())
        self._pendientes.append(EventoCalendario('ocupada', self.recurso_id,
                                                 reserva.franja, reserva.id, reserva.usuario, origen))

    def liberar(self, reserva_id: str, estado: EstadoReserva, ahora: datetime):
        r = self._reservas.get(reserva_id)
        if r is None:
            raise ErrorDominio('RESERVA_NO_EN_CALENDARIO')
        r.transicionar(estado, ahora)
        self._pendientes.append(EventoCalendario('liberada', self.recurso_id,
                                                 r.franja, r.id, r.usuario))

    def publicar(self):
        """La aplicación llama después de persistir; rechazos no producen eventos."""
        eventos = list(self._pendientes)
        self._pendientes.clear()
        for e in eventos:
            for callback in self._suscriptores:
                callback(e)
        return eventos

    def serializar(self):
        return {'recurso_id': self.recurso_id,
                'reservas': {k: v.serializar() for k, v in self._reservas.items()}}

    @classmethod
    def desde(cls, payload):
        return cls(payload['recurso_id'],
                   {k: Reserva.desde(v) for k,v in payload['reservas'].items()})


class Espacio(ABC):
    """Interfaz Component del Composite: la búsqueda no comprueba el tipo del nodo."""
    def __init__(self, id: str, nombre: str):
        self.id, self.nombre = id, nombre

    @abstractmethod
    def buscar(self, franja: Franja, libre: Callable):
        ...


class GrupoEspacios(Espacio):
    def __init__(self, id: str, nombre: str):
        super().__init__(id, nombre)
        self._hijos: list[Espacio] = []

    def agregar(self, hijo: Espacio):
        self._hijos.append(hijo)
        return hijo

    def buscar(self, franja: Franja, libre: Callable):
        return [r for hijo in self._hijos for r in hijo.buscar(franja, libre)]


class RecursoEspacio(Espacio):
    def __init__(self, id: str, nombre: str, sede: str, clase: str,
                 calendario_ids: tuple[str,...]):
        super().__init__(id, nombre)
        self.sede, self.clase, self.calendario_ids = sede, clase, calendario_ids

    def validar_franja(self, f: Franja):
        if self.clase == 'SALA':
            if f.duracion_min not in (30,60,90) or f.inicio.minute not in (0,30):
                raise ErrorDominio('SALA_DEBE_SER_30_60_90_MIN_Y_EMPEZAR_00_30')
        else:
            if f.duracion_min % 60 or f.inicio.minute != 0:
                raise ErrorDominio('CANCHAS_Y_EQUIPOS_POR_HORAS_COMPLETAS')
        comienzo, fin = (6,22) if self.sede == 'NORTE' else (7,23)
        if f.inicio_dt().hour < comienzo or f.fin_dt() > datetime.combine(f.fecha, time(fin)):
            raise ErrorDominio('HORARIO_FUERA_DE_SEDE')

    def buscar(self, franja: Franja, libre: Callable):
        try:
            self.validar_franja(franja)
            return [self.id] if all(libre(cid, franja) for cid in self.calendario_ids) else []
        except ErrorDominio:
            return []


@dataclass
class Oferta:
    id: str
    usuario: str
    recurso: str
    franja: Franja
    creada: datetime
    estado: EstadoOferta = EstadoOferta.ABIERTA

    def vencer_si_corresponde(self, ahora: datetime):
        if self.estado == EstadoOferta.ABIERTA and ahora >= self.creada + timedelta(minutes=Reglas().oferta_minutos):
            self.estado = EstadoOferta.VENCIDA
        return self.estado

    def aceptar(self, ahora: datetime):
        self.vencer_si_corresponde(ahora)
        if self.estado != EstadoOferta.ABIERTA:
            raise ErrorDominio('OFERTA_NO_VIGENTE')
        self.estado = EstadoOferta.ACEPTADA

    def cerrar(self):
        if self.estado == EstadoOferta.ABIERTA:
            self.estado = EstadoOferta.CERRADA


class ListaEspera:
    """Raíz del agregado de espera por (recurso, franja).
    Encapsula orden FIFO y la única oferta activa; no expone su cola mutable.
    """
    def __init__(self, recurso: str, franja: Franja):
        self.recurso = recurso
        self.franja = franja
        self._usuarios = deque()
        self._oferta_activa: Oferta | None = None

    def unirse(self, usuario: str) -> int:
        if usuario in self._usuarios or (self._oferta_activa and
                                         self._oferta_activa.usuario == usuario):
            raise ErrorDominio('YA_ESTA_EN_ESPERA')
        self._usuarios.append(usuario)
        return len(self._usuarios)

    def hay_pendientes(self) -> bool:
        return bool(self._usuarios)

    @property
    def oferta_activa(self):
        return self._oferta_activa

    def siguiente(self) -> str:
        if self._oferta_activa or not self._usuarios:
            raise ErrorDominio('NO_HAY_TURNO_LIBRE')
        return self._usuarios.popleft()

    def activar(self, oferta: Oferta):
        if self._oferta_activa or oferta.recurso != self.recurso or oferta.franja != self.franja:
            raise ErrorDominio('OFERTA_INCOMPATIBLE_O_DUPLICADA')
        self._oferta_activa = oferta

    def finalizar(self, oferta: Oferta):
        if self._oferta_activa is not oferta:
            raise ErrorDominio('OFERTA_NO_ES_ACTIVA')
        if oferta.estado not in (EstadoOferta.ACEPTADA, EstadoOferta.CERRADA, EstadoOferta.VENCIDA):
            raise ErrorDominio('OFERTA_AUN_ABIERTA')
        self._oferta_activa = None


@dataclass
class Garantia:
    """Raíz del agregado Pagos: sólo conoce el identificador externo de Reserva."""
    id: str
    reserva_id: str
    monto: Dinero
    cargo_id: str
    estado: str = 'COBRADA'

    def resultado(self, estado_reserva: str):
        if self.estado != 'COBRADA':
            return self.estado
        if estado_reserva in ('CANCELADA','ANULADA','REASIGNADA'):
            self.estado = 'REEMBOLSADA'
        elif estado_reserva == 'NO_SHOW':
            self.estado = 'RETENIDA'
        else:
            raise ErrorDominio('Resultado de cancelación desconocido')
        return self.estado


class ReglaPrioridad(ABC):
    @abstractmethod
    def aplica(self, f: Franja) -> bool: ...


class ReglaSinPrioridad(ReglaPrioridad):
    def aplica(self, f): return False


class ReglaPrioridadEquipo(ReglaPrioridad):
    def aplica(self, f): return f.inicio < Reglas().prioridad_hora


class PoliticaCancelacion(ABC):
    @abstractmethod
    def decidir(self, f: Franja, ahora: datetime) -> EstadoReserva: ...


class PoliticaEstudiante(PoliticaCancelacion):
    def decidir(self, f, ahora):
        return (EstadoReserva.NO_SHOW if f.inicio_dt() - ahora < timedelta(hours=Reglas().cancelacion_estudiante_h)
                else EstadoReserva.CANCELADA)


class PoliticaCapitan(PoliticaCancelacion):
    def decidir(self, f, ahora):
        return (EstadoReserva.NO_SHOW if f.inicio_dt() - ahora < timedelta(hours=Reglas().cancelacion_capitan_h)
                else EstadoReserva.CANCELADA)


class PoliticaAdministrativa(PoliticaCancelacion):
    def decidir(self, f, ahora):
        return EstadoReserva.ANULADA


class ReservaRegular(Reserva):
    pass


class ReservaEquipoOficial(Reserva):
    pass


class CreadorReserva(ABC):
    @abstractmethod
    def crear(self, *args, **kwargs): ...


class CreadorEstudiante(CreadorReserva):
    def crear(self, id, usuario, recurso, calendarios, franja, sede):
        r = ReservaRegular(id, usuario, 'ESTUDIANTE', recurso, tuple(calendarios), franja, sede)
        r.asignar_politica(PoliticaEstudiante())
        return r


class CreadorEquipo(CreadorReserva):
    def crear(self, id, usuario, recurso, calendarios, franja, sede):
        r = ReservaEquipoOficial(id, usuario, 'CAPITAN', recurso, tuple(calendarios), franja, sede)
        r.asignar_politica(PoliticaCapitan())
        return r


@dataclass
class Solicitante:
    codigo_banner: str
    no_shows: list[datetime] = field(default_factory=list)
    suspension_hasta: datetime | None = None

    def __post_init__(self):
        if re.fullmatch(r'00\d{6}', self.codigo_banner) is None:
            raise ErrorDominio('BANNER_INVALIDO')

    def suspendido(self, ahora: datetime):
        return self.suspension_hasta is not None and ahora < self.suspension_hasta

    def registrar_no_show(self, ahora: datetime):
        self.no_shows.append(ahora)
        cantidad = sum(t.year == ahora.year and t.month == ahora.month for t in self.no_shows)
        if cantidad % Reglas().no_shows_mes == 0:
            self.suspension_hasta = ahora + timedelta(days=Reglas().suspension_dias)
        return cantidad


@dataclass(frozen=True)
class EquipoOficial:
    id: str
    capitan_banner: str


class Estudiante(Solicitante):
    def __init__(self, codigo_banner):
        super().__init__(codigo_banner)
        self.regla_prioridad = ReglaSinPrioridad()


class Capitan(Estudiante):
    """Un Capitán es estudiante, con Strategy de prioridad compuesta."""
    def __init__(self, codigo_banner, equipo_id=None):
        super().__init__(codigo_banner)
        self.equipo = EquipoOficial(equipo_id or f'EQ-{codigo_banner}', codigo_banner)
        self.regla_prioridad = ReglaPrioridadEquipo()


@dataclass
class BloqueoPlantilla:
    motivo: str
    inicio: time
    duracion_min: int
    equipo_montaje: list[str]

    def clonar(self, recurso: str, fecha: date):
        resultado = deepcopy(self)
        return {'motivo': resultado.motivo, 'recurso': recurso, 'fecha': fecha.isoformat(),
                'franja': Franja(fecha, resultado.inicio, resultado.duracion_min),
                'equipo_montaje': resultado.equipo_montaje}


class ConstructorRecurrente:
    def __init__(self, recurso, franja, usuario):
        self.recurso, self.franja, self.usuario = recurso, franja, usuario
        self.semanas = 2
        self.equipo_prestado = []
        self.notas = ''

    def con_semanas(self, n):
        self.semanas = n
        return self

    def con_equipo_prestado(self, equipo):
        self.equipo_prestado = list(equipo)
        return self

    def con_notas(self, notas):
        self.notas = notas
        return self

    def construir(self):
        if not isinstance(self.semanas,int) or not 2 <= self.semanas <= 8:
            raise ErrorDominio('RECURRENCIA_2_A_8_SEMANAS')
        return [self.franja.siguiente_semana(i) for i in range(self.semanas)]
