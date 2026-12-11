class ErrorDominio(Exception):
    """Excepción base para violaciones de invariantes del dominio."""


class ReglaNegocioError(ErrorDominio):
    """Violación de una regla de negocio (límite diario, suspensión, prioridad, bloque)."""


class ConflictoReservaError(ErrorDominio):
    """Conflicto de disponibilidad en una franja o cancha divisible."""


class RecursoNoEncontradoError(ErrorDominio):
    """El nodo, recurso, reserva u oferta solicitada no existe."""


class OfertaExpiradaError(ErrorDominio):
    """La oferta de lista de espera superó los 15 minutos de vigencia."""