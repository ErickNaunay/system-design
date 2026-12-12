from abc import ABC
import copy
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from threading import RLock

from dominio.politicas import (
    AnulacionSinPenalidad,
    CancelacionCapitan,
    CancelacionEstudiante,
    ConfiguracionReglas,
    PoliticaCancelacion,
    PrioridadCapitan,
    PrioridadRegular,
    politica_desde_nombre,
)
from dominio.valores import FranjaHoraria


class ObservadorCalendario(ABC):
    def al_ocuparse(self, recurso_id: str, franja: FranjaHoraria) -> None:
        pass

    def al_liberarse(self, recurso_id: str, franja: FranjaHoraria) -> None:
        pass


@dataclass(frozen=True)
class ResumenReserva:
    id: str
    solicitante_id: str
    recurso_id: str
    sede_codigo: str
    franja: FranjaHoraria
    estado: str
    tipo_politica: str
    motivo: str = ""
    id_garantia: str = ""
    serie_id: str = ""
    notas: str = ""


@dataclass(frozen=True)
class Suspension:
    inicio: datetime
    fin: datetime
    anio_mes_origen: tuple

    def esta_vigente(self, ahora: datetime) -> bool:
        return self.inicio <= ahora < self.fin


@dataclass(frozen=True)
class EquipoOficial:
    nombre: str
    deporte: str


class Administrador:
    def __init__(self, codigo: str):
        if not isinstance(codigo, str) or not codigo.strip():
            raise ValueError("Codigo de administrador obligatorio.")
        self.codigo = codigo


class Estudiante:
    def __init__(self, codigo: str, sede_base: str = "Norte"):
        if not isinstance(codigo, str) or not codigo.strip():
            raise ValueError("Codigo de solicitante obligatorio.")
        self.codigo = codigo
        self.sede_base = sede_base
        self.politica_prioridad = PrioridadRegular()
        self._no_shows = {}
        self._suspensiones = []
        self._lock = RLock()

    def requiere_garantia_en(self, requiere_garantia_recurso: bool) -> bool:
        return bool(requiere_garantia_recurso)

    def puede_reservar_recurrente(self) -> bool:
        return False

    def crear_politica_cancelacion(self) -> PoliticaCancelacion:
        return CancelacionEstudiante()

    def crear_reserva(
        self,
        id_reserva: str,
        recurso_id: str,
        sede_codigo: str,
        franja: FranjaHoraria,
        id_garantia: str = "",
        serie_id: str = "",
        notas: str = "",
    ) -> "Reserva":
        return ReservaRegular(
            id_reserva=id_reserva,
            solicitante_id=self.codigo,
            recurso_id=recurso_id,
            sede_codigo=sede_codigo,
            franja=franja,
            politica_cancelacion=self.crear_politica_cancelacion(),
            id_garantia=id_garantia,
            serie_id=serie_id,
            notas=notas,
        )

    def contar_no_shows(self, anio: int, mes: int) -> int:
        return sum(1 for dt in self._no_shows.values() if dt.year == anio and dt.month == mes)

    def registrar_no_show(self, id_reserva: str, ahora: datetime) -> bool:
        with self._lock:
            if id_reserva in self._no_shows:
                return False
            self._no_shows[id_reserva] = ahora
            reglas = ConfiguracionReglas.obtener_instancia()
            periodo = (ahora.year, ahora.month)
            ya_aplicada = any(s.anio_mes_origen == periodo for s in self._suspensiones)
            if self.contar_no_shows(ahora.year, ahora.month) >= reglas.limite_no_shows and not ya_aplicada:
                fin = ahora + timedelta(days=reglas.dias_suspension)
                self._suspensiones.append(Suspension(ahora, fin, periodo))
            return True

    def esta_suspendido(self, ahora: datetime) -> bool:
        return any(s.esta_vigente(ahora) for s in self._suspensiones)

    def suspensiones_inmutables(self) -> tuple:
        return tuple(self._suspensiones)


class Capitan(Estudiante):
    def __init__(self, codigo: str, equipo_oficial: EquipoOficial, sede_base: str = "Norte"):
        super().__init__(codigo, sede_base=sede_base)
        self.equipo_oficial = equipo_oficial
        self.politica_prioridad = PrioridadCapitan()

    def requiere_garantia_en(self, requiere_garantia_recurso: bool) -> bool:
        return False

    def puede_reservar_recurrente(self) -> bool:
        return True

    def crear_politica_cancelacion(self) -> PoliticaCancelacion:
        return CancelacionCapitan()

    def crear_reserva(
        self,
        id_reserva: str,
        recurso_id: str,
        sede_codigo: str,
        franja: FranjaHoraria,
        id_garantia: str = "",
        serie_id: str = "",
        notas: str = "",
    ) -> "Reserva":
        return ReservaEquipo(
            id_reserva=id_reserva,
            solicitante_id=self.codigo,
            recurso_id=recurso_id,
            sede_codigo=sede_codigo,
            franja=franja,
            politica_cancelacion=self.crear_politica_cancelacion(),
            id_garantia=id_garantia,
            serie_id=serie_id,
            notas=notas,
        )


class Reserva:
    ESTADOS_DEFINITIVOS = ("Rechazada", "Cancelada", "NoShow", "Anulada")

    def __init__(
        self,
        id_reserva: str,
        solicitante_id: str,
        recurso_id: str,
        sede_codigo: str,
        franja: FranjaHoraria,
        politica_cancelacion: PoliticaCancelacion,
        estado: str = "Pendiente",
        motivo: str = "",
        id_garantia: str = "",
        serie_id: str = "",
        notas: str = "",
    ):
        self.id = id_reserva
        self.solicitante_id = solicitante_id
        self.recurso_id = recurso_id
        self.sede_codigo = sede_codigo
        self.franja = franja
        self.politica_cancelacion = politica_cancelacion
        self.estado = estado
        self.motivo = motivo
        self.id_garantia = id_garantia
        self.serie_id = serie_id
        self.notas = notas

    def es_desplazable_por_prioridad(self, ahora: datetime) -> bool:
        return False

    def validar_transicion(self, esperado: str) -> None:
        if self.estado != esperado:
            raise ValueError(f"Reserva {self.id} en estado {self.estado}: operacion no permitida.")

    def confirmar(self) -> None:
        self.validar_transicion("Pendiente")
        self.estado = "Confirmada"

    def cancelar(self, ahora: datetime) -> str:
        self.validar_transicion("Confirmada")
        self.estado = self.politica_cancelacion.evaluar(self.franja, ahora)
        return self.estado

    def anular(self, motivo: str) -> str:
        self.validar_transicion("Confirmada")
        if not isinstance(motivo, str) or not motivo.strip():
            raise ValueError("La anulacion requiere un motivo.")
        self.estado = AnulacionSinPenalidad().evaluar(self.franja, ahora=None)
        self.motivo = motivo
        return self.estado

    def ocupa_calendario(self) -> bool:
        return self.estado in ("Confirmada", "NoShow")

    def cuenta_para_tope_diario(self) -> bool:
        return self.estado in ("Confirmada", "NoShow")

    def resumen(self) -> ResumenReserva:
        return ResumenReserva(
            id=self.id,
            solicitante_id=self.solicitante_id,
            recurso_id=self.recurso_id,
            sede_codigo=self.sede_codigo,
            franja=self.franja,
            estado=self.estado,
            tipo_politica=self.politica_cancelacion.nombre_tipo(),
            motivo=self.motivo,
            id_garantia=self.id_garantia,
            serie_id=self.serie_id,
            notas=self.notas,
        )

    @classmethod
    def desde_resumen(cls, r: ResumenReserva) -> "Reserva":
        pol = politica_desde_nombre(r.tipo_politica)
        subclase = ReservaEquipo if r.tipo_politica == "equipo" else ReservaRegular
        return subclase(
            id_reserva=r.id,
            solicitante_id=r.solicitante_id,
            recurso_id=r.recurso_id,
            sede_codigo=r.sede_codigo,
            franja=r.franja,
            politica_cancelacion=pol,
            estado=r.estado,
            motivo=r.motivo,
            id_garantia=r.id_garantia,
            serie_id=r.serie_id,
            notas=r.notas,
        )


class ReservaRegular(Reserva):
    def es_desplazable_por_prioridad(self, ahora: datetime) -> bool:
        return self.estado == "Confirmada" and self.franja.inicio_dt() > ahora


class ReservaEquipo(Reserva):
    def es_desplazable_por_prioridad(self, ahora: datetime) -> bool:
        return False


class Bloqueo:
    def __init__(self, motivo: str, franja: FranjaHoraria, equipo_montaje=None, recurso_id: str = ""):
        if not isinstance(motivo, str) or not motivo.strip():
            raise ValueError("Motivo de bloqueo obligatorio.")
        self.motivo = motivo
        self.franja = franja
        self.equipo_montaje = list(equipo_montaje) if equipo_montaje is not None else []
        self.recurso_id = recurso_id

    def clonar(self, recurso_id: str, fecha_destino: date) -> "Bloqueo":
        clon = copy.copy(self)
        clon.equipo_montaje = copy.deepcopy(self.equipo_montaje)
        clon.recurso_id = recurso_id
        clon.franja = FranjaHoraria(fecha_destino, self.franja.inicio, self.franja.fin)
        return clon


class ReservaRecurrente:
    def __init__(self, id_serie: str, solicitante: Estudiante, recurso_id: str, franja_inicial: FranjaHoraria, semanas: int = 2, notas: str = ""):
        self.id = id_serie
        self.solicitante = solicitante
        self.recurso_id = recurso_id
        self.franja_inicial = franja_inicial
        self.semanas = semanas
        self.notas = notas

    def generar_franjas(self) -> list:
        return [self.franja_inicial.desplazar_dias(7 * i) for i in range(self.semanas)]


class ReservaRecurrenteBuilder:
    def __init__(self, id_serie: str, solicitante: Estudiante, recurso_id: str, franja_inicial: FranjaHoraria):
        self._id_serie = id_serie
        self._solicitante = solicitante
        self._recurso_id = recurso_id
        self._franja_inicial = franja_inicial
        self._semanas = 2
        self._notas = ""

    def semanas(self, cantidad: int) -> "ReservaRecurrenteBuilder":
        self._semanas = cantidad
        return self

    def notas(self, texto: str) -> "ReservaRecurrenteBuilder":
        self._notas = texto
        return self

    def build(self) -> ReservaRecurrente:
        if not self._solicitante.puede_reservar_recurrente():
            raise ValueError("Solo un capitan puede reservar de forma recurrente.")
        if type(self._semanas) is not int or not (2 <= self._semanas <= 8):
            raise ValueError("La recurrencia requiere entre 2 y 8 semanas enteras.")
        return ReservaRecurrente(
            self._id_serie,
            self._solicitante,
            self._recurso_id,
            self._franja_inicial,
            self._semanas,
            self._notas,
        )


class CalendarioRecurso:
    EVENTOS_VALIDOS = ("ocupada", "liberada")

    def __init__(self, recurso_id: str, sede_codigo: str):
        self.recurso_id = recurso_id
        self.sede_codigo = sede_codigo
        self._reservas = []
        self._bloqueos = []
        self._suscriptores = {"ocupada": [], "liberada": []}

    def suscribir(self, evento: str, observador: ObservadorCalendario) -> None:
        if evento not in self.EVENTOS_VALIDOS:
            raise ValueError(f"Evento desconocido: {evento}")
        if observador not in self._suscriptores[evento]:
            self._suscriptores[evento].append(observador)

    def _emitir(self, evento: str, franja: FranjaHoraria) -> None:
        for obs in list(self._suscriptores[evento]):
            if evento == "ocupada":
                obs.al_ocuparse(self.recurso_id, franja)
            elif evento == "liberada":
                obs.al_liberarse(self.recurso_id, franja)

    def hidratar(self, resumenes_reservas, bloqueos=()) -> None:
        self._reservas = [Reserva.desde_resumen(r) for r in resumenes_reservas]
        self._bloqueos = list(bloqueos)

    def esta_libre(self, franja: FranjaHoraria) -> bool:
        for r in self._reservas:
            if r.ocupa_calendario() and r.franja.solapa(franja):
                return False
        for b in self._bloqueos:
            if b.franja.solapa(franja):
                return False
        return True

    def contar_reservas_dia(self, solicitante_id: str, fecha_consulta: date) -> int:
        return sum(
            1
            for r in self._reservas
            if r.solicitante_id == solicitante_id
            and r.franja.fecha == fecha_consulta
            and r.cuenta_para_tope_diario()
        )

    def validar_disponibilidad_y_tope(self, solicitante: Estudiante, franja: FranjaHoraria, ahora: datetime, permitir_prioridad: bool = True) -> list:
        if solicitante.esta_suspendido(ahora):
            raise ValueError("Solicitante suspendido.")
        if franja.inicio_dt() <= ahora:
            raise ValueError("La franja solicitada debe ser futura.")

        reglas = ConfiguracionReglas.obtener_instancia()
        if self.contar_reservas_dia(solicitante.codigo, franja.fecha) >= reglas.max_reservas_dia:
            raise ValueError(
                f"Limite diario alcanzado: {solicitante.codigo} ya tiene {reglas.max_reservas_dia} reservas en {self.recurso_id} el {franja.fecha.isoformat()}."
            )

        bloqueos_conflicto = [b for b in self._bloqueos if b.franja.solapa(franja)]
        reservas_conflicto = [r for r in self._reservas if r.ocupa_calendario() and r.franja.solapa(franja)]

        if not bloqueos_conflicto and not reservas_conflicto:
            return []

        if not permitir_prioridad or bloqueos_conflicto or not solicitante.politica_prioridad.tiene_prioridad(franja):
            raise ValueError(f"Recurso {self.recurso_id} ocupado en {franja.texto_rango()}.")

        for r in reservas_conflicto:
            if not r.es_desplazable_por_prioridad(ahora):
                raise ValueError(f"Recurso {self.recurso_id} ocupado por reserva no desplazable.")
        return reservas_conflicto

    def reservar(
        self,
        id_reserva: str,
        solicitante: Estudiante,
        franja: FranjaHoraria,
        ahora: datetime,
        id_garantia: str = "",
        notas: str = "",
        permitir_prioridad: bool = True,
    ) -> tuple:
        desplazadas = self.validar_disponibilidad_y_tope(
            solicitante, franja, ahora, permitir_prioridad=permitir_prioridad
        )
        nueva = solicitante.crear_reserva(
            id_reserva=id_reserva,
            recurso_id=self.recurso_id,
            sede_codigo=self.sede_codigo,
            franja=franja,
            id_garantia=id_garantia,
            notas=notas,
        )
        resumenes_desplazadas = []
        for anterior in desplazadas:
            anterior.anular("prioridad de equipo oficial")
            resumenes_desplazadas.append(anterior.resumen())
        nueva.confirmar()
        self._reservas.append(nueva)

        self._emitir("ocupada", franja)
        return nueva.resumen(), tuple(resumenes_desplazadas)

    def registrar_serie(self, ids_reservas: list, serie: ReservaRecurrente, ahora: datetime) -> tuple:
        franjas = serie.generar_franjas()
        if len(ids_reservas) != len(franjas):
            raise ValueError("Cantidad de IDs incompatible con la serie.")
        if serie.solicitante.esta_suspendido(ahora):
            raise ValueError("Solicitante suspendido; cero reservas nuevas.")

        for idx, franja in enumerate(franjas, 1):
            try:
                self.validar_disponibilidad_y_tope(
                    serie.solicitante, franja, ahora, permitir_prioridad=False
                )
            except ValueError as err:
                raise ValueError(f"Semana {idx} ({franja.fecha.isoformat()}): {err}; cero reservas nuevas.")

        creadas = []
        for id_res, franja in zip(ids_reservas, franjas):
            nueva = serie.solicitante.crear_reserva(
                id_reserva=id_res,
                recurso_id=self.recurso_id,
                sede_codigo=self.sede_codigo,
                franja=franja,
                serie_id=serie.id,
                notas=serie.notas,
            )
            nueva.confirmar()
            self._reservas.append(nueva)
            creadas.append(nueva)

        for nueva in creadas:
            self._emitir("ocupada", nueva.franja)
        return tuple(r.resumen() for r in creadas)

    def cancelar_reserva(self, id_reserva: str, actor_id: str, es_admin: bool, ahora: datetime, motivo: str = "") -> tuple:
        objetivo = None
        for r in self._reservas:
            if r.id == id_reserva:
                objetivo = r
                break
        if objetivo is None:
            raise KeyError(f"Reserva {id_reserva} desconocida en {self.recurso_id}.")
        if not es_admin and objetivo.solicitante_id != actor_id:
            raise PermissionError("No puede cancelar una reserva ajena.")
        objetivo.validar_transicion("Confirmada")

        if es_admin:
            objetivo.anular(motivo)
        else:
            objetivo.cancelar(ahora)

        libero = objetivo.estado in ("Cancelada", "Anulada") and self.esta_libre(objetivo.franja)
        resumen = objetivo.resumen()
        if libero:
            self._emitir("liberada", objetivo.franja)
        return resumen, libero

    def aplicar_bloqueo(self, bloqueo: Bloqueo) -> tuple:
        afectadas = []
        for r in self._reservas:
            if r.estado == "Confirmada" and r.franja.solapa(bloqueo.franja):
                r.anular(bloqueo.motivo)
                afectadas.append(r.resumen())
        self._bloqueos.append(bloqueo)
        self._emitir("ocupada", bloqueo.franja)
        return tuple(afectadas)

    def reservas_activas(self) -> tuple:
        return tuple(r.resumen() for r in self._reservas if r.ocupa_calendario())

    def todas_las_reservas(self) -> tuple:
        return tuple(r.resumen() for r in self._reservas)

    def bloqueos_inmutables(self) -> tuple:
        return tuple(
            (b.recurso_id, b.motivo, b.franja, tuple(b.equipo_montaje))
            for b in self._bloqueos
        )
