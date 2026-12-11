from abc import ABC, abstractmethod
from typing import Dict, List, Optional
from .value_objects import FranjaHoraria


class NodoEspacio(ABC):
    """Componente base del patrón Composite para la jerarquía de espacios (RF-17, RF-18)."""
    def __init__(self, nodo_id: str, nombre: str, sede: str):
        self.nodo_id = nodo_id
        self.nombre = nombre
        self.sede = sede

    @abstractmethod
    def buscar_disponibles(self, franja: FranjaHoraria, calendarios: Dict[str, object]) -> List["RecursoReservable"]:
        pass

    @abstractmethod
    def buscar_nodo(self, nodo_id: str) -> Optional["NodoEspacio"]:
        pass


class ContenedorEspacio(NodoEspacio):
    """Nodo compuesto (Campus, Edificio, Complejo Deportivo, Piso, Ala)."""
    def __init__(self, nodo_id: str, nombre: str, sede: str, nivel: str):
        super().__init__(nodo_id, nombre, sede)
        self.nivel = nivel
        self._hijos: List[NodoEspacio] = []

    def agregar(self, nodo: NodoEspacio) -> "ContenedorEspacio":
        self._hijos.append(nodo)
        return self

    def buscar_disponibles(self, franja: FranjaHoraria, calendarios: Dict[str, object]) -> List["RecursoReservable"]:
        disponibles: List[RecursoReservable] = []
        for hijo in self._hijos:
            disponibles.extend(hijo.buscar_disponibles(franja, calendarios))
        return disponibles

    def buscar_nodo(self, nodo_id: str) -> Optional[NodoEspacio]:
        if self.nodo_id == nodo_id:
            return self
        for hijo in self._hijos:
            encontrado = hijo.buscar_nodo(nodo_id)
            if encontrado is not None:
                return encontrado
        return None


class RecursoReservable(NodoEspacio):
    """Hoja del árbol Composite (SalaEstudio, Cancha estándar, Proyector, Balón, Red, Chaleco)."""
    def __init__(self, nodo_id: str, nombre: str, sede: str, tipo_recurso: str):
        super().__init__(nodo_id, nombre, sede)
        self.tipo_recurso = tipo_recurso

    @property
    def ids_calendarios_requeridos(self) -> List[str]:
        return [self.nodo_id]

    def requiere_garantia(self, tipo_solicitante: str) -> bool:
        return self.tipo_recurso in ("cancha", "media_cancha") and tipo_solicitante == "Estudiante"

    def buscar_disponibles(self, franja: FranjaHoraria, calendarios: Dict[str, object]) -> List["RecursoReservable"]:
        try:
            franja.validar_para_tipo_recurso(self.tipo_recurso)
        except ValueError:
            return []
        cal = calendarios.get(self.nodo_id)
        if cal is not None and cal.esta_libre(franja):
            return [self]
        return []

    def buscar_nodo(self, nodo_id: str) -> Optional[NodoEspacio]:
        return self if self.nodo_id == nodo_id else None


class CanchaDivisible(RecursoReservable):
    """Cancha principal compuesta por dos mitades: reservar completa exige ambas libres (RF-19)."""
    def __init__(self, nodo_id: str, nombre: str, sede: str, mitad_a: RecursoReservable, mitad_b: RecursoReservable):
        super().__init__(nodo_id, nombre, sede, tipo_recurso="cancha")
        self.mitad_a = mitad_a
        self.mitad_b = mitad_b

    @property
    def ids_calendarios_requeridos(self) -> List[str]:
        return [self.mitad_a.nodo_id, self.mitad_b.nodo_id]

    def buscar_disponibles(self, franja: FranjaHoraria, calendarios: Dict[str, object]) -> List[RecursoReservable]:
        try:
            franja.validar_para_tipo_recurso("cancha")
        except ValueError:
            return []

        libre_a = bool(self.mitad_a.buscar_disponibles(franja, calendarios))
        libre_b = bool(self.mitad_b.buscar_disponibles(franja, calendarios))

        resultado: List[RecursoReservable] = []
        if libre_a and libre_b:
            resultado.append(self)
        if libre_a:
            resultado.append(self.mitad_a)
        if libre_b:
            resultado.append(self.mitad_b)
        return resultado

    def buscar_nodo(self, nodo_id: str) -> Optional[NodoEspacio]:
        if self.nodo_id == nodo_id:
            return self
        if self.mitad_a.nodo_id == nodo_id:
            return self.mitad_a
        if self.mitad_b.nodo_id == nodo_id:
            return self.mitad_b
        return None