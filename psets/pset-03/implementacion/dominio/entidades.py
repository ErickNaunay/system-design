from collections import deque
import copy
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Deque, Dict, List, Optional, Tuple
import uuid

from .excepciones import ConflictoReservaError, OfertaExpiradaError, RecursoNoEncontradoError, ReglaNegocioError
from .reglas import (
    CancelacionAdmin,
    CancelacionCapitan,
    CancelacionEstudiante,
    ConfiguracionReglas,
    PoliticaCancelacion,
)
from .value_objects import EstadoOferta, EstadoReserva, FranjaHoraria


@dataclass(frozen=True)
class Suspension:
    inicio: datetime
    fin: datetime

    def esta_vigente(self, ahora: datetime) -> bool:
        return self.inicio <= ahora < self.fin


class Solicitante:
    """Agregado que controla el historial de no-shows y suspensiones de un usuario (RF-07)."""
    def __init__(self, solicitante_id: str, tipo: str, contacto: str = ""):
        self.solicitante_id = solicitante_id
        self.tipo = tipo  # "Estudiante" | "Capitan" | "Admin"
        self.contacto = contacto or f"{solicitante_id}@usfq.edu.ec"
        self.historial_no_shows: List[datetime] = []
        self.suspension: Optional[Suspension] = None

    def registrar_no_show(self, fecha_actual: datetime) -> bool:
        self.historial_no_shows.append(fecha_actual)
        conteo_mes = sum(
            1 for f in self.historial_no_shows
            if f.year == fecha_actual.year and f.month == fecha_actual.month
        )
        if conteo_mes >= ConfiguracionReglas().limite_no_shows:
            self.suspension = Suspension(
                inicio=fecha_actual,
                fin=fecha_actual + ConfiguracionReglas().dias_suspension,
            )
            return True
        return False

    def esta_suspendido(self, fecha_actual: datetime) -> bool:
        return self.suspension is not None and self.suspension.esta_vigente(fecha_actual)


class Reserva:
    """Entidad de reserva administrada por CalendarioRecurso."""
    def __init__(
        self,
        reserva_id: str,
        recurso_id: str,
        solicitante_id: str,
        tipo_solicitante: str,
        franja: FranjaHoraria,
        sede: str,
        politica: PoliticaCancelacion,
        estado: EstadoReserva = EstadoReserva.CONFIRMADA,
        grupo_cancha_id: Optional[str] = None,
    ):
        self.reserva_id = reserva_id
        self.recurso_id = recurso_id
        self.solicitante_id = solicitante_id
        self.tipo_solicitante = tipo_solicitante
        self.franja = franja
        self.sede = sede
        self.politica = politica
        self.estado = estado
        self.grupo_cancha_id = grupo_cancha_id

    def cancelar(self, fecha_cancelacion: datetime, es_admin: bool = False) -> EstadoReserva:
        if self.estado != EstadoReserva.CONFIRMADA:
            raise ReglaNegocioError(f"La reserva {self.reserva_id} no está activa (estado: {self.estado.value}).")
        politica_efectiva = CancelacionAdmin() if es_admin else self.politica
        self.estado = politica_efectiva.calcular_estado(self.franja.inicio_dt, fecha_cancelacion)
        return self.estado


class ReservaRecurrente:
    def __init__(self, recurrente_id: str, recurso_id: str, solicitante_id: str, sede: str, semanas: int, equipo: str = "", notas: str = ""):
        self.recurrente_id = recurrente_id
        self.recurso_id = recurso_id
        self.solicitante_id = solicitante_id
        self.sede = sede
        self.semanas = semanas
        self.equipo = equipo
        self.notas = notas
        self.reservas_ids: List[str] = []


class BuilderReservaRecurrente:
    """Builder que valida 2 a 8 semanas antes de construir la solicitud recurrente (RF-03, RF-10)."""
    def __init__(self):
        self._recurso_id = ""
        self._franja_base: Optional[FranjaHoraria] = None
        self._solicitante_id = ""
        self._sede = ""
        self._semanas = 0
        self._equipo = ""
        self._notas = ""

    def set_obligatorios(self, recurso_id: str, franja_base: FranjaHoraria, solicitante_id: str, sede: str) -> "BuilderReservaRecurrente":
        self._recurso_id = recurso_id
        self._franja_base = franja_base
        self._solicitante_id = solicitante_id
        self._sede = sede
        return self

    def set_semanas(self, semanas: int) -> "BuilderReservaRecurrente":
        if not (2 <= semanas <= 8):
            raise ValueError("Las reservas recurrentes deben ser de 2 a 8 semanas.")
        self._semanas = semanas
        return self

    def set_equipo(self, equipo: str) -> "BuilderReservaRecurrente":
        self._equipo = equipo
        return self

    def set_notas(self, notas: str) -> "BuilderReservaRecurrente":
        self._notas = notas
        return self

    def build(self) -> Tuple[ReservaRecurrente, List[FranjaHoraria]]:
        if not self._recurso_id or self._franja_base is None or self._semanas < 2:
            raise ValueError("Faltan datos obligatorios para construir la reserva recurrente.")
        rr = ReservaRecurrente(
            recurrente_id=f"rec-{uuid.uuid4().hex[:8]}",
            recurso_id=self._recurso_id,
            solicitante_id=self._solicitante_id,
            sede=self._sede,
            semanas=self._semanas,
            equipo=self._equipo,
            notas=self._notas,
        )
        franjas = [
            FranjaHoraria(
                fecha=self._franja_base.fecha + timedelta(days=7 * i),
                inicio=self._franja_base.inicio,
                duracion_min=self._franja_base.duracion_min,
            )
            for i in range(self._semanas)
        ]
        return rr, franjas


class Bloqueo:
    """Prototype para clonar bloqueos administrativos sobre múltiples recursos y fechas (RF-08)."""
    def __init__(self, motivo: str, equipo_montaje: str = "Ninguno"):
        self.motivo = motivo
        self.equipo_montaje = equipo_montaje
        self.recurso_id: Optional[str] = None
        self.franja: Optional[FranjaHoraria] = None

    def clone(self, recurso_id: str, franja: FranjaHoraria) -> "Bloqueo":
        clon = copy.copy(self)
        clon.recurso_id = recurso_id
        clon.franja = franja
        return clon


class OfertaEspera:
    """Oferta temporal con vigencia estricta de 15 minutos (RF-21)."""
    def __init__(self, oferta_id: str, recurso_id: str, franja: FranjaHoraria, solicitante_id: str, creada_en: datetime):
        self.oferta_id = oferta_id
        self.recurso_id = recurso_id
        self.franja = franja
        self.solicitante_id = solicitante_id
        self.creada_en = creada_en
        self.expira_en = creada_en + ConfiguracionReglas().ttl_oferta_espera
        self.estado = EstadoOferta.PENDIENTE

    def verificar_expiracion(self, ahora: datetime) -> bool:
        if self.estado == EstadoOferta.PENDIENTE and ahora > self.expira_en:
            self.estado = EstadoOferta.EXPIRADA
            return True
        return self.estado == EstadoOferta.EXPIRADA

    def aceptar(self, solicitante_id: str, ahora: datetime) -> None:
        if self.estado == EstadoOferta.CERRADA:
            raise ConflictoReservaError("La franja ya fue reservada directamente; la oferta está cerrada.")
        if self.verificar_expiracion(ahora):
            raise OfertaExpiradaError("La oferta expiró tras 15 minutos.")
        if self.estado != EstadoOferta.PENDIENTE:
            raise ReglaNegocioError(f"La oferta no puede aceptarse en estado {self.estado.value}.")
        if self.solicitante_id != solicitante_id:
            raise ReglaNegocioError("La oferta pertenece a otro estudiante.")
        self.estado = EstadoOferta.ACEPTADA

    def cerrar_por_ocupacion(self) -> None:
        if self.estado == EstadoOferta.PENDIENTE:
            self.estado = EstadoOferta.CERRADA


class ListaDeEspera:
    """Gestiona la fila FIFO y la oferta activa de una franja específica (RF-21)."""
    def __init__(self, recurso_id: str, franja: FranjaHoraria):
        self.recurso_id = recurso_id
        self.franja = franja
        self.cola: Deque[str] = deque()
        self.oferta_activa: Optional[OfertaEspera] = None

    def encolar(self, solicitante_id: str) -> int:
        if solicitante_id in self.cola or (
            self.oferta_activa and self.oferta_activa.estado == EstadoOferta.PENDIENTE and self.oferta_activa.solicitante_id == solicitante_id
        ):
            raise ReglaNegocioError("El estudiante ya se encuentra en esta lista de espera.")
        self.cola.append(solicitante_id)
        return len(self.cola)

    def avanzar_oferta(self, ahora: datetime) -> Optional[OfertaEspera]:
        if self.oferta_activa and self.oferta_activa.estado == EstadoOferta.PENDIENTE:
            if not self.oferta_activa.verificar_expiracion(ahora):
                return self.oferta_activa
        if not self.cola:
            self.oferta_activa = None
            return None
        siguiente_id = self.cola.popleft()
        self.oferta_activa = OfertaEspera(
            oferta_id=f"of-{uuid.uuid4().hex[:8]}",
            recurso_id=self.recurso_id,
            franja=self.franja,
            solicitante_id=siguiente_id,
            creada_en=ahora,
        )
        return self.oferta_activa

    def cerrar_por_reserva_directa(self) -> Optional[str]:
        if self.oferta_activa and self.oferta_activa.estado == EstadoOferta.PENDIENTE:
            destinatario = self.oferta_activa.solicitante_id
            self.oferta_activa.cerrar_por_ocupacion()
            return destinatario
        return None


class CalendarioRecurso:
    """
    Raíz de Agregado del calendario de cada recurso.
    Protege:
      - No solapamiento de reservas ni bloqueos.
      - Máximo 2 reservas activas por estudiante el mismo día en este recurso (RF-20 / RNF-05).
      - Atomicidad ante rechazo: nunca muta estado si falla una validación.
      - Emisión de eventos 'ocupada' y 'liberada' solo DESPUÉS de cambiar el estado (Observer).
    """
    def __init__(self, recurso_id: str):
        self.recurso_id = recurso_id
        self._reservas: List[Reserva] = []
        self._bloqueos: List[Bloqueo] = []
        self._listas_espera: Dict[FranjaHoraria, ListaDeEspera] = {}
        self._observadores: Dict[str, List[Callable[[str, str, FranjaHoraria], None]]] = {
            "ocupada": [],
            "liberada": [],
        }

    def suscribir(self, evento: str, callback: Callable[[str, str, FranjaHoraria], None]) -> None:
        if evento not in self._observadores:
            raise ValueError(f"Evento desconocido: {evento}")
        self._observadores[evento].append(callback)

    def _notificar(self, evento: str, franja: FranjaHoraria) -> None:
        for callback in self._observadores[evento]:
            callback(evento, self.recurso_id, franja)

    def reservas_activas(self) -> Tuple[Reserva, ...]:
        """Devuelve una tupla inmutable para evitar mutaciones externas."""
        return tuple(r for r in self._reservas if r.estado == EstadoReserva.CONFIRMADA)

    def todas_las_reservas(self) -> Tuple[Reserva, ...]:
        return tuple(self._reservas)

    def bloqueos(self) -> Tuple[Bloqueo, ...]:
        return tuple(self._bloqueos)

    def listas_espera(self) -> Dict[FranjaHoraria, ListaDeEspera]:
        return dict(self._listas_espera)

    def restaurar_estado(
        self,
        reservas: List[Reserva],
        bloqueos: List[Bloqueo],
        listas_espera: Dict[FranjaHoraria, ListaDeEspera],
    ) -> None:
        self._reservas = list(reservas)
        self._bloqueos = list(bloqueos)
        self._listas_espera = dict(listas_espera)

    def esta_libre(self, franja: FranjaHoraria) -> bool:
        for r in self._reservas:
            if r.estado == EstadoReserva.CONFIRMADA and r.franja.se_solapa_con(franja):
                return False
        for b in self._bloqueos:
            if b.franja and b.franja.se_solapa_con(franja):
                return False
        return True

    def contar_reservas_dia(self, solicitante_id: str, franja: FranjaHoraria) -> int:
        return sum(
            1 for r in self._reservas
            if r.estado == EstadoReserva.CONFIRMADA
            and r.solicitante_id == solicitante_id
            and r.franja.fecha == franja.fecha
        )

    def validar_puede_reservar(self, solicitante: Solicitante, franja: FranjaHoraria) -> None:
        if not self.esta_libre(franja):
            raise ConflictoReservaError(f"El recurso '{self.recurso_id}' ya está ocupado en esa franja.")
        if solicitante.tipo == "Estudiante":
            actuales = self.contar_reservas_dia(solicitante.solicitante_id, franja)
            if actuales >= ConfiguracionReglas().max_reservas_dia_recurso:
                raise ReglaNegocioError(
                    f"Límite alcanzado: '{solicitante.solicitante_id}' ya tiene 2 reservas en '{self.recurso_id}' el {franja.fecha}."
                )

    def reservar(
        self,
        solicitante: Solicitante,
        franja: FranjaHoraria,
        sede: str,
        reserva_id: Optional[str] = None,
        grupo_cancha_id: Optional[str] = None,
        es_por_oferta: bool = False,
    ) -> Tuple[Reserva, Optional[str]]:
        # 1. Validación previa sin tocar el estado
        self.validar_puede_reservar(solicitante, franja)

        # 2. Mutación del estado
        politica = CancelacionCapitan() if solicitante.tipo == "Capitan" else CancelacionEstudiante()
        reserva = Reserva(
            reserva_id=reserva_id or f"res-{uuid.uuid4().hex[:8]}",
            recurso_id=self.recurso_id,
            solicitante_id=solicitante.solicitante_id,
            tipo_solicitante=solicitante.tipo,
            franja=franja,
            sede=sede,
            politica=politica,
            grupo_cancha_id=grupo_cancha_id,
        )
        self._reservas.append(reserva)

        desplazado_id: Optional[str] = None
        lista = self._listas_espera.get(franja)
        if lista and not es_por_oferta:
            desplazado_id = lista.cerrar_por_reserva_directa()

        # 3. Notificar observadores SOLO después de mutar el estado
        self._notificar("ocupada", franja)
        return reserva, desplazado_id

    def cancelar(
        self,
        reserva_id: str,
        solicitante: Solicitante,
        ahora: datetime,
        es_admin: bool = False,
    ) -> Tuple[Reserva, Optional[OfertaEspera]]:
        objetivo = next((r for r in self._reservas if r.reserva_id == reserva_id), None)
        if objetivo is None:
            raise RecursoNoEncontradoError(f"No existe la reserva '{reserva_id}' en '{self.recurso_id}'.")

        estado_final = objetivo.cancelar(ahora, es_admin=es_admin)
        if estado_final == EstadoReserva.NO_SHOW:
            solicitante.registrar_no_show(ahora)

        oferta_generada: Optional[OfertaEspera] = None
        lista = self._listas_espera.get(objetivo.franja)
        if lista:
            oferta_generada = lista.avanzar_oferta(ahora)

        # Emitir evento 'liberada' DESPUÉS de liberar la franja
        self._notificar("liberada", objetivo.franja)
        return objetivo, oferta_generada

    def aplicar_bloqueo(self, bloqueo: Bloqueo, ahora: datetime) -> List[Reserva]:
        if bloqueo.franja is None:
            raise ValueError("El bloqueo clonado debe tener franja asignada.")
        self._bloqueos.append(bloqueo)
        anuladas: List[Reserva] = []
        for r in self._reservas:
            if r.estado == EstadoReserva.CONFIRMADA and r.franja.se_solapa_con(bloqueo.franja):
                r.cancelar(ahora, es_admin=True)
                anuladas.append(r)
        self._notificar("ocupada", bloqueo.franja)
        return anuladas

    def unir_lista_espera(self, solicitante: Solicitante, franja: FranjaHoraria) -> int:
        if self.esta_libre(franja):
            raise ReglaNegocioError("La franja está libre; puedes reservarla directamente sin lista de espera.")
        if solicitante.esta_suspendido(franja.inicio_dt):
            raise ReglaNegocioError("Un solicitante suspendido no puede unirse a la lista de espera.")
        lista = self._listas_espera.setdefault(franja, ListaDeEspera(self.recurso_id, franja))
        return lista.encolar(solicitante.solicitante_id)

    def procesar_expiraciones_ofertas(self, ahora: datetime) -> List[OfertaEspera]:
        nuevas_ofertas: List[OfertaEspera] = []
        for lista in self._listas_espera.values():
            if lista.oferta_activa and lista.oferta_activa.estado == EstadoOferta.PENDIENTE:
                if lista.oferta_activa.verificar_expiracion(ahora):
                    siguiente = lista.avanzar_oferta(ahora)
                    if siguiente:
                        nuevas_ofertas.append(siguiente)
        return nuevas_ofertas

    def aceptar_oferta(self, oferta_id: str, solicitante: Solicitante, sede: str, ahora: datetime) -> Reserva:
        for franja, lista in self._listas_espera.items():
            oferta = lista.oferta_activa
            if oferta and oferta.oferta_id == oferta_id:
                oferta.aceptar(solicitante.solicitante_id, ahora)
                reserva, _ = self.reservar(solicitante, franja, sede, es_por_oferta=True)
                return reserva
        raise RecursoNoEncontradoError(f"No se encontró la oferta activa '{oferta_id}'.")