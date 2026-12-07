"""Reloj, notificaciones, cache-aside, mensajes, pasarela e idempotencia simulados."""
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
import json
import threading
from dominio.modelo import Dinero, ErrorDominio, Garantia, Reglas


class RelojSimulado:
    def __init__(self, inicio):
        self._instante = inicio
    def ahora(self):
        return self._instante
    def avanzar(self, minutos=0, horas=0, dias=0):
        self._instante += timedelta(minutes=minutos, hours=horas, days=dias)


class ProveedorNotificaciones:
    """Adaptador del puerto notificador. Caída configurable, sin red real."""
    def __init__(self, sede, canal):
        self.sede, self.canal = sede, canal
        self.disponible = True
        self.entregados = []

    def enviar(self, destino, mensaje):
        if not self.disponible:
            raise ConnectionError(f'{self.canal} caído en {self.sede}')
        self.entregados.append((destino,mensaje))


@dataclass
class Mensaje:
    id: str
    tipo: str
    datos: dict
    intentos: int = 0


class ColaMensajes:
    """Ack solamente después del éxito o tras envío a DLQ en el tercer fallo."""
    def __init__(self):
        self.pendientes = deque()
        self.dlq = []
        self._numero = 0

    def publicar(self, tipo, datos):
        self._numero += 1
        m = Mensaje(f'M{self._numero:04d}',tipo,dict(datos))
        self.pendientes.append(m)
        return m.id

    def procesar_uno(self, manejadores):
        if not self.pendientes:
            return 'VACIA'
        m = self.pendientes.popleft()
        try:
            manejadores[m.tipo](m.datos)
            return f'{m.id} CONFIRMADO'
        except Exception as ex:
            m.intentos += 1
            if m.intentos >= Reglas().max_envios:
                self.dlq.append(m)
                return f'{m.id} DLQ tras 3 intentos: {ex}'
            self.pendientes.append(m)
            return f'{m.id} PENDIENTE intento {m.intentos}: {ex}'

    def procesar(self, manejadores, max_pasos=100):
        return [self.procesar_uno(manejadores) for _ in range(min(max_pasos,len(self.pendientes)))]


class CacheDisponibilidad:
    def __init__(self, reloj):
        self.reloj = reloj
        self._registros = {}
        self.aciertos = 0
        self.fallos = 0
        self.invalidaciones = 0

    def consultar(self, clave, calcular):
        almacenado = self._registros.get(clave)
        if almacenado and self.reloj.ahora() < almacenado[1]:
            self.aciertos += 1
            return list(almacenado[0])
        self.fallos += 1
        resultado = list(calcular())
        self._registros[clave] = (tuple(resultado),
            self.reloj.ahora()+timedelta(seconds=Reglas().cache_ttl_seg))
        return resultado

    def al_evento(self, evento):
        if evento.tipo not in ('ocupada','liberada'):
            return
        # Invalidación conservadora: abarca también búsquedas en cualquier antecesor.
        por_borrar = [k for k in self._registros if k[1] == evento.franja.fecha.isoformat()
                      and self._solapan_claves(k,evento)]
        for k in por_borrar:
            del self._registros[k]
        self.invalidaciones += len(por_borrar)

    def _solapan_claves(self, k, evento):
        # La franja cacheada puede solapar (y no sólo igualar) la que cambió.
        from dominio.modelo import Franja
        from datetime import date, time
        f=Franja(date.fromisoformat(k[1]),time.fromisoformat(k[2]),k[3])
        return f.solapa(evento.franja)


class PasarelaSimulada:
    """Idempotencia también en proveedor, incluso si se pierde respuesta de red."""
    def __init__(self):
        self.cargos = {}
        self.reembolsos = set()
        self.respuestas_perdidas = 0
        self._numero = 0

    def cobrar(self, key, monto):
        if key not in self.cargos:
            self._numero += 1
            self.cargos[key] = (f'C{self._numero:04d}',str(monto))
        elif self.cargos[key][1] != str(monto):
            raise ErrorDominio('CLAVE_Y_MONTO_INCONSISTENTES')
        if self.respuestas_perdidas > 0:
            self.respuestas_perdidas -= 1
            raise ConnectionError('Respuesta de pago perdida (cobro sí realizado)')
        return self.cargos[key][0]

    def reembolsar(self,cargo_id):
        self.reembolsos.add(cargo_id)


class ContextoPagos:
    """Agregado Garantía: Reservas sólo publica resultado, nunca lo muta."""
    def __init__(self, pasarela):
        self.pasarela = pasarela
        self.garantias = {}
        self.operaciones = {}

    def cobrar(self, reserva_id, monto, key):
        valor = Dinero(Decimal(str(monto)))
        if key in self.operaciones:
            anterior = self.operaciones[key]
            if anterior['monto'] != str(valor.monto) or anterior['reserva'] != reserva_id:
                raise ErrorDominio('CLAVE_Y_CUERPO_DIFERENTES')
            return anterior
        # Un identificador de reserva tiene una sola garantía, aun con otra clave.
        if reserva_id in self.garantias:
            anterior_g = self.garantias[reserva_id]
            if anterior_g.monto != valor:
                raise ErrorDominio('GARANTIA_EXISTENTE_CON_MONTO_DISTINTO')
            respuesta = {'reserva':reserva_id,'monto':str(valor.monto),
                         'cargo_id':anterior_g.cargo_id,'estado':anterior_g.estado}
            self.operaciones[key] = respuesta
            return respuesta
        # Hasta tres reintentos con la MISMA clave del proveedor.
        for intento in range(3):
            try:
                cargo = self.pasarela.cobrar(key, str(valor.monto))
                break
            except ConnectionError:
                if intento == 2:
                    raise
        g = Garantia(f'G-{reserva_id}', reserva_id, valor, cargo)
        self.garantias[reserva_id] = g
        respuesta = {'reserva':reserva_id,'monto':str(valor.monto),'cargo_id':cargo,'estado':g.estado}
        self.operaciones[key] = respuesta
        return respuesta

    def al_resultado(self, evento):
        r_id, estado = evento['reserva_id'], evento['estado_reserva']
        g=self.garantias.get(r_id)
        if not g:
            return
        resultado = g.resultado(estado)
        if resultado == 'REEMBOLSADA':
            self.pasarela.reembolsar(g.cargo_id)


class AlmacenIdempotencia:
    def __init__(self):
        self._respuestas = {}
        self._lock = threading.RLock()

    def verificar(self, clave, cuerpo):
        huella = hashlib.sha256(json.dumps(cuerpo,sort_keys=True,default=str).encode()).hexdigest()
        if clave in self._respuestas:
            viejo, respuesta = self._respuestas[clave]
            if viejo != huella:
                return 'CONFLICTO', None
            return 'REPETIDA', respuesta
        return 'NUEVA', huella

    def recordar(self, clave, huella, respuesta):
        self._respuestas[clave] = (huella,respuesta)


class ValidadorHorarioNorte:
    sede='NORTE'
    def permite(self,franja):
        from datetime import time
        return time(6)<=franja.inicio and franja.fin_dt().time()<=time(22)


class ValidadorHorarioSur:
    sede='SUR'
    def permite(self,franja):
        from datetime import time
        return time(7)<=franja.inicio and franja.fin_dt().time()<=time(23)


class EntornoSede:
    """Abstract Factory heredada: rechaza familias cruzadas."""
    def __init__(self,sede,validador,notificador):
        if validador.sede!=sede or notificador.sede!=sede:
            raise ValueError('FAMILIAS_DE_SEDE_INCOMPATIBLES')
        self.sede=sede
        self.validador=validador
        self.notificador=notificador


class FabricaNorte:
    def crear(self):
        return EntornoSede('NORTE',ValidadorHorarioNorte(),
                            ProveedorNotificaciones('NORTE','correo'))


class FabricaSur:
    def crear(self):
        return EntornoSede('SUR',ValidadorHorarioSur(),
                            ProveedorNotificaciones('SUR','SMS'))