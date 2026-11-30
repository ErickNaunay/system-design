from adaptadores.notificadores_sede import NotificadorNorte, NotificadorSur
from adaptadores.repositorio_garantias_memoria import RepositorioGarantiasMemoria
from adaptadores.repositorio_memoria import RepositorioReservasMemoria
from adaptadores.repositorio_sqlite import RepositorioReservasSQLite
from casos_de_uso.cola_notificaciones import ColaNotificaciones, ColaRevision
from casos_de_uso.reserva_facade import ReservaFacade
from casos_de_uso.sedes import SedeNorteFactory, SedeSurFactory

BASE_DE_DATOS = "memoria"
RUTA_SQLITE = ":memory:"

COLA_AVISOS = ColaNotificaciones()
REVISION_AVISOS = ColaRevision()


def crear_repositorio(base_de_datos=None):
    if (base_de_datos or BASE_DE_DATOS) == "sqlite":
        return RepositorioReservasSQLite(RUTA_SQLITE)
    return RepositorioReservasMemoria()


def crear_repositorio_garantias():
    return RepositorioGarantiasMemoria()


def crear_notificador_norte():
    return NotificadorNorte()


def crear_notificador_sur():
    return NotificadorSur()


def crear_sede_norte(cola=None):
    return SedeNorteFactory(cola if cola is not None else COLA_AVISOS, crear_notificador_norte())


def crear_sede_sur(cola=None):
    return SedeSurFactory(cola if cola is not None else COLA_AVISOS, crear_notificador_sur())


def crear_fachada(**opciones):
    opciones.setdefault("repositorio", crear_repositorio())
    opciones.setdefault("cola_avisos", COLA_AVISOS)
    opciones.setdefault("revision_avisos", REVISION_AVISOS)
    return ReservaFacade(**opciones)
