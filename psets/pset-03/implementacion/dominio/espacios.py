from abc import ABC, abstractmethod
from datetime import datetime

from dominio.reservas import CalendarioRecurso, Estudiante
from dominio.valores import BLOQUE_CANCHA, FranjaHoraria, ReglaBloqueHorario, ReglaSede


class NodoEspacio(ABC):
    def __init__(self, codigo: str, nombre: str, sede: ReglaSede):
        if not isinstance(codigo, str) or not codigo.strip():
            raise ValueError("Codigo de nodo obligatorio.")
        self.codigo = codigo
        self.nombre = nombre
        self.sede = sede

    @abstractmethod
    def buscar_disponibles(self, franja: FranjaHoraria) -> list:
        pass

    @abstractmethod
    def encontrar(self, codigo: str):
        pass

    @abstractmethod
    def obtener_recursos_hoja(self) -> list:
        pass

    def es_reservable(self) -> bool:
        return False


class ContenedorEspacio(NodoEspacio):
    def __init__(self, codigo: str, nombre: str, sede: ReglaSede):
        super().__init__(codigo, nombre, sede)
        self._hijos = []

    def agregar(self, nodo: NodoEspacio) -> "ContenedorEspacio":
        self._hijos.append(nodo)
        return self

    def buscar_disponibles(self, franja: FranjaHoraria) -> list:
        libres = []
        for hijo in self._hijos:
            libres.extend(hijo.buscar_disponibles(franja))
        return libres

    def encontrar(self, codigo: str):
        if self.codigo == codigo:
            return self
        for hijo in self._hijos:
            hallado = hijo.encontrar(codigo)
            if hallado is not None:
                return hallado
        return None

    def obtener_recursos_hoja(self) -> list:
        hojas = []
        for hijo in self._hijos:
            hojas.extend(hijo.obtener_recursos_hoja())
        return hojas


class RecursoReservable(NodoEspacio):
    CATEGORIAS_VALIDAS = ("cancha", "media_cancha", "sala", "proyector", "equipo")

    def __init__(
        self,
        codigo: str,
        nombre: str,
        categoria: str,
        sede: ReglaSede,
        regla_bloque: ReglaBloqueHorario,
        habilitado: bool = True,
    ):
        super().__init__(codigo, nombre, sede)
        if categoria not in self.CATEGORIAS_VALIDAS:
            raise ValueError(f"Categoria de recurso invalida: {categoria}")
        self.categoria = categoria
        self.regla_bloque = regla_bloque
        self.habilitado = habilitado
        self.calendario = CalendarioRecurso(codigo, sede.codigo)
        self._subrecursos = []

    def es_reservable(self) -> bool:
        return True

    def requiere_garantia_regular(self) -> bool:
        return self.categoria in ("cancha", "media_cancha")

    def agregar_subrecurso(self, nodo: NodoEspacio) -> "RecursoReservable":
        self._subrecursos.append(nodo)
        return self

    def habilitar(self) -> None:
        self.habilitado = True

    def deshabilitar(self) -> None:
        self.habilitado = False

    def admite_franja(self, franja: FranjaHoraria) -> bool:
        try:
            self.sede.validar_horario(franja)
            self.regla_bloque.validar(franja)
            return True
        except ValueError:
            return False

    def esta_libre(self, franja: FranjaHoraria) -> bool:
        if not self.habilitado or not self.admite_franja(franja):
            return False
        return self.calendario.esta_libre(franja)

    def validar_previo(self, solicitante: Estudiante, franja: FranjaHoraria, ahora: datetime, permitir_prioridad: bool = True) -> list:
        if not self.habilitado:
            raise ValueError(f"Recurso {self.codigo} deshabilitado.")
        self.sede.validar_horario(franja)
        self.regla_bloque.validar(franja)
        return self.calendario.validar_disponibilidad_y_tope(
            solicitante, franja, ahora, permitir_prioridad=permitir_prioridad
        )

    def reservar(
        self,
        id_reserva: str,
        solicitante: Estudiante,
        franja: FranjaHoraria,
        ahora: datetime,
        id_garantia: str = "",
        notas: str = "",
    ) -> tuple:
        self.validar_previo(solicitante, franja, ahora, permitir_prioridad=(self.categoria in ("cancha", "media_cancha")))
        resumen, desplazadas = self.calendario.reservar(
            id_reserva=id_reserva,
            solicitante=solicitante,
            franja=franja,
            ahora=ahora,
            id_garantia=id_garantia,
            notas=notas,
            permitir_prioridad=(self.categoria in ("cancha", "media_cancha")),
        )
        return (resumen,), desplazadas

    def buscar_disponibles(self, franja: FranjaHoraria) -> list:
        disponibles = []
        if self.esta_libre(franja):
            disponibles.append(self.codigo)
        for sub in self._subrecursos:
            disponibles.extend(sub.buscar_disponibles(franja))
        return disponibles

    def encontrar(self, codigo: str):
        if self.codigo == codigo:
            return self
        for sub in self._subrecursos:
            hallado = sub.encontrar(codigo)
            if hallado is not None:
                return hallado
        return None

    def obtener_recursos_hoja(self) -> list:
        hojas = [self]
        for sub in self._subrecursos:
            hojas.extend(sub.obtener_recursos_hoja())
        return hojas


class CanchaDivisible(NodoEspacio):
    def __init__(self, codigo: str, nombre: str, sede: ReglaSede):
        super().__init__(codigo, nombre, sede)
        self.categoria = "cancha"
        self.regla_bloque = BLOQUE_CANCHA
        self.habilitado = True
        self.mitad_a = RecursoReservable(f"{codigo}-A", f"{nombre} Mitad A", "media_cancha", sede, BLOQUE_CANCHA)
        self.mitad_b = RecursoReservable(f"{codigo}-B", f"{nombre} Mitad B", "media_cancha", sede, BLOQUE_CANCHA)

    def es_reservable(self) -> bool:
        return True

    def requiere_garantia_regular(self) -> bool:
        return True

    def esta_libre(self, franja: FranjaHoraria) -> bool:
        if not self.habilitado:
            return False
        return self.mitad_a.esta_libre(franja) and self.mitad_b.esta_libre(franja)

    def buscar_disponibles(self, franja: FranjaHoraria) -> list:
        if not self.habilitado:
            return []
        libres = []
        libre_a = self.mitad_a.esta_libre(franja)
        libre_b = self.mitad_b.esta_libre(franja)
        if libre_a and libre_b:
            libres.append(self.codigo)
        if libre_a:
            libres.append(self.mitad_a.codigo)
        if libre_b:
            libres.append(self.mitad_b.codigo)
        return libres

    def encontrar(self, codigo: str):
        if self.codigo == codigo:
            return self
        if self.mitad_a.codigo == codigo:
            return self.mitad_a
        if self.mitad_b.codigo == codigo:
            return self.mitad_b
        return None

    def obtener_recursos_hoja(self) -> list:
        return [self.mitad_a, self.mitad_b]

    def reservar(
        self,
        id_reserva: str,
        solicitante: Estudiante,
        franja: FranjaHoraria,
        ahora: datetime,
        id_garantia: str = "",
        notas: str = "",
    ) -> tuple:
        if not self.habilitado:
            raise ValueError(f"Cancha {self.codigo} deshabilitada.")
        self.sede.validar_horario(franja)
        self.regla_bloque.validar(franja)

        if not self.mitad_a.esta_libre(franja) or not self.mitad_b.esta_libre(franja):
            raise ValueError(
                f"Cancha completa {self.codigo} requiere ambas mitades libres; no se reservo ninguna."
            )

        self.mitad_a.validar_previo(solicitante, franja, ahora, permitir_prioridad=False)
        self.mitad_b.validar_previo(solicitante, franja, ahora, permitir_prioridad=False)

        res_a, _ = self.mitad_a.calendario.reservar(
            id_reserva=f"{id_reserva}-A",
            solicitante=solicitante,
            franja=franja,
            ahora=ahora,
            id_garantia=id_garantia,
            notas=notas,
            permitir_prioridad=False,
        )
        res_b, _ = self.mitad_b.calendario.reservar(
            id_reserva=f"{id_reserva}-B",
            solicitante=solicitante,
            franja=franja,
            ahora=ahora,
            id_garantia=id_garantia,
            notas=notas,
            permitir_prioridad=False,
        )
        return (res_a, res_b), ()
