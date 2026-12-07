"""API REST simulada y versionada; tres nodos SIN estado local de usuarios.
Sólo dependencia hacia casos de uso; parsea HTTP simulado y devuelve códigos.
"""
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal
from dominio.modelo import Franja, ErrorDominio, BloqueoPlantilla


@dataclass(frozen=True)
class SolicitudHTTP:
    metodo: str
    ruta: str
    cuerpo: dict
    headers: dict | None = None


@dataclass(frozen=True)
class RespuestaHTTP:
    codigo: int
    cuerpo: dict


class APISinEstado:
    def __init__(self, identificador: str, servicio, idempotencia, trabajador=None):
        self.identificador = identificador
        self.servicio = servicio
        self.idempotencia = idempotencia
        self.sana = True
        self.trabajador = trabajador
        self.fallar_una_vez_despues_cobro = False  # fallo inyectado, solo demostración
        # No existen listas de estudiantes/reservas ni claves idempotentes en self.

    def health(self):
        return self.sana

    def atender(self, req: SolicitudHTTP):
        partes = [x for x in req.ruta.split('?')[0].split('/') if x]
        if not partes or partes[0] not in ('v1','v2'):
            return RespuestaHTTP(404, {'error':'VERSION_INEXISTENTE'})
        version=partes[0]
        idempotente = req.metodo == 'POST' and req.ruta in ('/v2/reservas','/v2/pagos')
        clave=(req.headers or {}).get('Idempotency-Key')
        with self.servicio.lock:
            huella=None; clave_almacen=None
            if idempotente:
                if not clave:
                    return RespuestaHTTP(400, {'error':'IDEMPOTENCY_KEY_OBLIGATORIA'})
                clave_almacen = (req.ruta,clave)
                estado, valor = self.idempotencia.verificar(clave_almacen,req.cuerpo)
                if estado=='CONFLICTO':
                    return RespuestaHTTP(422, {'error':'IDEMPOTENCY_KEY_REUTILIZADA_CON_OTRO_CUERPO'})
                if estado=='REPETIDA':
                    return valor
                huella=valor
            try:
                respuesta=self._procesar(version,req,partes)
            except ErrorDominio as ex:
                motivo=str(ex)
                codigo=(403 if motivo=='SOLICITANTE_SUSPENDIDO' else
                        404 if 'INEXISTENTE' in motivo else
                        409 if any(x in motivo for x in ('OCUPADA','OCUPADO','LIMITE','BLOQUEADA',
                             'SUSPENDIDA','RECURRENCIA_RECHAZADA','CONFLICTO_DERIVADO','YA_ESTA','ESTADO')) else 422)
                respuesta=RespuestaHTTP(codigo,{'error':motivo})
            except (ValueError, TypeError, KeyError) as ex:
                respuesta=RespuestaHTTP(422,{'error':'CUERPO_INVALIDO: '+str(ex)})
            except ConnectionError as ex:
                respuesta=RespuestaHTTP(503,{'error':str(ex)})
            if (self.fallar_una_vez_despues_cobro and req.ruta=='/v2/pagos'
                    and respuesta.codigo==201):
                # Servidor muere tras el cargo, antes de guardar respuesta idempotente.
                self.fallar_una_vez_despues_cobro=False
                self.sana=False
                return RespuestaHTTP(503, {'error':'INSTANCIA_CAIDA_TRAS_COBRO'})
            if idempotente and respuesta.codigo!=503:
                self.idempotencia.recordar(clave_almacen,huella,respuesta)
            return respuesta

    @staticmethod
    def _franja(datos, version):
        f=date.fromisoformat(datos['fecha'])
        if version=='v1':
            h=int(datos['hora'])
            if not 0<=h<=23: raise ErrorDominio('HORA_INVALIDA')
            return Franja(f,time(h),60)
        return Franja(f,time.fromisoformat(datos['inicio']),int(datos['duracion_min']))

    @staticmethod
    def _vista(reserva, version):
        base={'id':reserva.id,'usuario':reserva.usuario,'recurso':reserva.recurso,
              'estado':reserva.estado.value,'fecha':reserva.franja.fecha.isoformat()}
        if version=='v1':
            base['hora'] = reserva.franja.inicio.hour
        else:
            base['inicio'] = reserva.franja.inicio.strftime('%H:%M')
            base['duracion_min'] = reserva.franja.duracion_min
        return base

    def _procesar(self,version,req,partes):
        s=self.servicio; b=req.cuerpo
        if req.metodo=='GET' and len(partes)==3 and partes[1]=='disponibilidad':
            resultado=s.buscar(partes[2],self._franja(b,version))
            return RespuestaHTTP(200,{'disponibles':resultado,'cantidad':len(resultado)})
        if req.metodo=='POST' and len(partes)==2 and partes[1]=='reservas':
            f=self._franja(b,version)
            r=s.reservar(b['usuario'],b['recurso'],f,b.get('tipo','ESTUDIANTE'),
                         clave_pago=(req.headers or {}).get('Idempotency-Key'))
            return RespuestaHTTP(201,self._vista(r,version))
        if req.metodo=='GET' and len(partes)==3 and partes[1]=='reservas':
            r=s.repositorio.obtener_reserva(partes[2])
            if not r: raise ErrorDominio('RESERVA_INEXISTENTE')
            return RespuestaHTTP(200,self._vista(r,version))
        if req.metodo=='GET' and len(partes)==3 and partes[1]=='mis-reservas':
            rs=s.repositorio.listar_usuario(partes[2])
            return RespuestaHTTP(200,{'reservas':[self._vista(r,version) for r in rs]})
        if req.metodo=='POST' and len(partes)==4 and partes[1]=='reservas' and partes[3]=='cancelar':
            r=s.cancelar(partes[2],b['usuario'],b.get('administrador',False))
            return RespuestaHTTP(200,self._vista(r,version))
        if version=='v2':
            if req.metodo=='POST' and partes==['v2','_sim','procesar-cola']:
                return RespuestaHTTP(200,{'resultados':self.trabajador(int(b.get('veces',1)))})
            if req.metodo=='POST' and partes==['v2','_sim','vencer-ofertas']:
                return RespuestaHTTP(200,{'vencidas':s.procesar_vencimientos()})
            if req.metodo=='POST' and len(partes)==4 and partes[1]=='conflictos' and partes[3]=='resolver':
                resultado=s.resolver_conflicto(partes[2],b['administrador'],b['favorece_capitan'])
                return RespuestaHTTP(200,resultado)
            if req.metodo=='POST' and partes==['v2','espera']:
                n=s.unirse_espera(b['usuario'],b['recurso'],self._franja(b,'v2'))
                return RespuestaHTTP(201,{'posicion':n})
            if req.metodo=='POST' and len(partes)==4 and partes[1]=='ofertas' and partes[3]=='aceptar':
                r=s.aceptar_oferta(partes[2],b['usuario'])
                return RespuestaHTTP(201,self._vista(r,'v2'))
            if req.metodo=='POST' and partes==['v2','pagos']:
                datos=s.pagos.cobrar(b['reserva_id'],str(Decimal(str(b['monto']))),
                                     (req.headers or {})['Idempotency-Key'])
                return RespuestaHTTP(201,datos)
            if req.metodo=='POST' and partes==['v2','recurrentes']:
                rs=s.reservar_recurrentemente(b['usuario'],b['recurso'],
                    self._franja(b,'v2'),int(b['semanas']),b.get('equipo_prestado',()),b.get('notas',''))
                return RespuestaHTTP(201,{'reservas':[r.id for r in rs]})
            if req.metodo=='POST' and partes==['v2','bloqueos']:
                plantilla=BloqueoPlantilla(b['motivo'],time.fromisoformat(b['inicio']),
                                            int(b['duracion_min']),list(b['equipo_montaje']))
                destinos=[(x['recurso'],date.fromisoformat(x['fecha'])) for x in b['destinos']]
                clones,anuladas=s.bloquear(b['administrador'],plantilla,destinos)
                return RespuestaHTTP(201,{'bloqueos':len(clones),'anuladas':[a.id for a in anuladas]})
        return RespuestaHTTP(404,{'error':'RUTA_NO_EXISTE'})


class Balanceador:
    """Round-robin con health checks. El balanceador no guarda sesiones."""
    def __init__(self, instancias):
        if len(instancias)<3:
            raise ValueError('Se requieren al menos tres instancias')
        self.instancias = instancias
        self._indice=0
        self.rutas=[]

    def enviar(self,solicitud):
        for _ in range(len(self.instancias)):
            servidor=self.instancias[self._indice % len(self.instancias)]
            self._indice+=1
            if servidor.health():
                respuesta=servidor.atender(solicitud)
                self.rutas.append((servidor.identificador,solicitud.ruta,respuesta.codigo))
                return respuesta
        return RespuestaHTTP(503,{'error':'SIN_INSTANCIAS_SANAS'})
