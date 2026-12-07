"""Casos de uso: coordinan agregados y puertos; no importan adaptadores."""
from collections import defaultdict
from datetime import timedelta
import threading
from dominio.modelo import (
    ErrorDominio, Reglas, Franja, Reserva, EstadoReserva, CalendarioRecurso,
    Oferta, EstadoOferta, ListaEspera, Solicitante, Estudiante, Capitan, PoliticaEstudiante, PoliticaCapitan,
    PoliticaAdministrativa, CreadorEstudiante, CreadorEquipo,
    ConstructorRecurrente, BloqueoPlantilla, ReglaPrioridadEquipo, EventoCalendario,
)
from casos_de_uso.puertos import (PuertoRepositorioReservas, PuertoReloj,
                                   PuertoNotificador, PuertoPasarelaPagos)


class ServicioReservas:
    """Sustituye a la Facade: fachada de aplicación + casos de uso hexagonales.
    Un lock compartido abarca verificar -> mutar agregados -> guardar. En producción,
    transacciones/constraints en BD cumplirían la misma función entre procesos.
    """
    def __init__(self, repositorio: PuertoRepositorioReservas, reloj: PuertoReloj,
                 cache, cola, pagos, arbol, recursos, lock=None):
        self.repositorio = repositorio
        self.reloj = reloj
        self.cache = cache
        self.cola = cola
        self.pagos = pagos
        self.arbol = arbol
        self.recursos = recursos
        self.lock = lock or threading.RLock()
        self.usuarios = {}
        self.esperando: dict[tuple, ListaEspera] = {}
        self.ofertas = {}
        self.bloqueos = defaultdict(list)
        self.avisos_de_espera = []
        self.conflictos = {}  # solicitudes que requieren decisión administrativa
        self._conflicto_seq = 0
        self._secuencia = 0
        self._oferta_seq = 0

    def _id(self):
        self._secuencia += 1
        return f'R{self._secuencia:05d}'

    def _usuario(self, banner, tipo=None):
        if banner not in self.usuarios:
            self.usuarios[banner] = Capitan(banner) if tipo=='CAPITAN' else Estudiante(banner)
        elif tipo=='CAPITAN' and not isinstance(self.usuarios[banner],Capitan):
            raise ErrorDominio('SOLICITANTE_NO_ES_CAPITAN_REGISTRADO')
        return self.usuarios[banner]

    def _cals(self, recurso):
        return [self.repositorio.leer_calendario(cid)
                for cid in self.recursos[recurso].calendario_ids]

    def _suscribir(self, cal):
        # Calendario solo conoce un callback; nunca importa a los observers.
        cal.suscribir(self.cache.al_evento)
        cal.suscribir(self._al_evento_lista)

    def _bloqueado(self, recurso, f):
        return any(x.solapa(f) for x in self.bloqueos[recurso])

    def _verificar(self, usuario, recurso, franja, calendarios, tipo="ESTUDIANTE"):
        self.recursos[recurso].validar_franja(franja)
        if self._bloqueado(recurso, franja):
            raise ErrorDominio('FRANJA_BLOQUEADA')
        for cal in calendarios:
            cal.verificar(usuario,franja,tipo)

    def buscar(self, nodo_id, franja):
        with self.lock:
            nodo = self.arbol[nodo_id]
            clave = (nodo_id,franja.fecha.isoformat(),franja.inicio.strftime('%H:%M'),franja.duracion_min)
            def libre(cid, f):
                if self._bloqueado(cid, f):
                    return False
                return not self.repositorio.leer_calendario(cid).hay_conflicto(f)
            return self.cache.consultar(clave, lambda:nodo.buscar(franja,libre))

    def reservar(self, usuario, recurso, franja, tipo='ESTUDIANTE',
                clave_pago=None, origen='directa'):
        with self.lock:
            solicitante=self._usuario(usuario,tipo)
            if solicitante.suspendido(self.reloj.ahora()):
                raise ErrorDominio('SOLICITANTE_SUSPENDIDO')
            if recurso not in self.recursos:
                raise ErrorDominio('RECURSO_INEXISTENTE')
            if tipo not in ('ESTUDIANTE','CAPITAN'):
                raise ErrorDominio('TIPO_SOLICITANTE_INVALIDO')
            cals=self._cals(recurso)
            try:
                self._verificar(usuario,recurso,franja,cals,tipo)
            except ErrorDominio as exc:
                if (tipo=='CAPITAN' and solicitante.regla_prioridad.aplica(franja)
                        and 'OCUPADA' in str(exc)):
                    afectados=[v for cal in cals for v in cal.vistas()
                         if v.estado==EstadoReserva.CONFIRMADA and v.franja.solapa(franja)]
                    anteriores=[self.repositorio.obtener_reserva(v.id) for v in afectados]
                    anteriores=[x for x in anteriores if x and x.tipo_usuario=='ESTUDIANTE']
                    if anteriores:
                        self._conflicto_seq+=1
                        cid=f'CON{self._conflicto_seq:03d}'
                        self.conflictos[cid]=(usuario,recurso,franja,anteriores[0].id)
                        raise ErrorDominio(f'CONFLICTO_DERIVADO_ADMINISTRADOR:{cid}')
                raise
            res=self.recursos[recurso]
            creador=CreadorEquipo() if tipo=='CAPITAN' else CreadorEstudiante()
            r=creador.crear(self._id(),usuario,recurso,res.calendario_ids,franja,res.sede)
            r.historial.append((EstadoReserva.CONFIRMADA.value,self.reloj.ahora().isoformat()))
            # Garantía sólo para estudiante en cancha (no salas, ni equipos, ni capitanes).
            se_cobra = tipo=='ESTUDIANTE' and res.clase=='CANCHA'
            if se_cobra:
                self.pagos.cobrar(r.id, str(Reglas().garantia_cancha_usd),
                                  clave_pago or f'garantia-{r.id}')
            for c in cals:
                self._suscribir(c)
                c.insertar(r, origen)
            try:
                self.repositorio.guardar(cals,[r])
            except Exception:
                if se_cobra:
                    self.pagos.al_resultado({'reserva_id':r.id,'estado_reserva':'ANULADA'})
                raise
            for c in cals:
                c.publicar()  # observer después de persistir
            self.cola.publicar('NOTIFICACION',{'sede':r.sede,'usuario':usuario,
                'mensaje':f'Reserva {r.id} confirmada ({recurso}, {franja.clave()})'})
            return r

    def reservar_recurrentemente(self, usuario, recurso, franja, semanas, equipo=(), notas=''):
        with self.lock:
            self._usuario(usuario,'CAPITAN')
            if self.usuarios[usuario].suspendido(self.reloj.ahora()):
                raise ErrorDominio('SOLICITANTE_SUSPENDIDO')
            constructor = ConstructorRecurrente(recurso,franja,usuario).con_semanas(semanas)
            constructor.con_equipo_prestado(equipo).con_notas(notas)
            franjas = constructor.construir()
            # Verificar cancha Y equipo prestado, por todas las semanas, antes de escribir.
            recursos=[recurso]+list(equipo)
            for otro in recursos:
                if otro not in self.recursos or self.recursos[otro].sede!=self.recursos[recurso].sede:
                    raise ErrorDominio('EQUIPO_PRESTADO_INVALIDO_O_DE_OTRA_SEDE')
            juegos = []
            for i, f in enumerate(franjas,1):
                coleccion=[]
                try:
                    for rec in recursos:
                        cals=self._cals(rec)
                        self._verificar(usuario,rec,f,cals,"CAPITAN")
                        coleccion.extend(cals)
                except ErrorDominio as e:
                    raise ErrorDominio(f'RECURRENCIA_RECHAZADA_SEMANA_{i}: {e}')
                juegos.append((f,coleccion))
            reservas=[]; todos={}
            calendarios_ids=tuple(dict.fromkeys(cid for rec in recursos
                                        for cid in self.recursos[rec].calendario_ids))
            for f,cals in juegos:
                x=self.recursos[recurso]
                r=CreadorEquipo().crear(self._id(),usuario,recurso,calendarios_ids,f,x.sede)
                r.historial.append((EstadoReserva.CONFIRMADA.value,self.reloj.ahora().isoformat()))
                reservas.append(r)
                for cal in cals:
                    if cal.recurso_id not in todos:
                        todos[cal.recurso_id] = cal
                    todos[cal.recurso_id].insertar(r)
            for c in todos.values():
                self._suscribir(c)
            self.repositorio.guardar(list(todos.values()),reservas)
            for c in todos.values():
                c.publicar()
            for r in reservas:
                self.cola.publicar('NOTIFICACION',{'sede':r.sede,'usuario':usuario,
                    'mensaje':f'Serie confirmada {r.id}'})
            return reservas

    def cancelar(self, reserva_id, usuario, administrador=False, estado_forzado=None):
        with self.lock:
            r=self.repositorio.obtener_reserva(reserva_id)
            if not r:
                raise ErrorDominio('RESERVA_INEXISTENTE')
            if not administrador and usuario!=r.usuario:
                raise ErrorDominio('NO_ES_TITULAR')
            # Strategy asignada por Factory Method al crear/restaurar la reserva.
            estado=(estado_forzado or
                    (PoliticaAdministrativa().decidir(r.franja,self.reloj.ahora())
                     if administrador else r.decidir_cancelacion(self.reloj.ahora())))
            r.transicionar(estado,self.reloj.ahora())
            cals=[self.repositorio.leer_calendario(cid) for cid in r.recursos_calendario]
            for c in cals:
                self._suscribir(c)
                c.liberar(r.id,estado,self.reloj.ahora())
            self.repositorio.guardar(cals,[r])
            if estado==EstadoReserva.NO_SHOW:
                self._usuario(r.usuario).registrar_no_show(self.reloj.ahora())
            # Evento del calendario tras persistir; ofrece a primera persona de la cola.
            for c in cals:
                c.publicar()
            self.cola.publicar('NOTIFICACION',{'sede':r.sede,'usuario':r.usuario,
                'mensaje':f'Reserva {r.id}: {estado.value}'})
            # Integración asíncrona: NO accede a Garantia, solo publica resultado.
            self.cola.publicar('PAGOS_RESULTADO',{'reserva_id':r.id,'estado_reserva':estado.value})
            return r

    def resolver_conflicto(self, identificador, administrador, favorecer_capitan):
        with self.lock:
            if identificador not in self.conflictos:
                raise ErrorDominio('CONFLICTO_INEXISTENTE')
            usuario,recurso,franja,anterior=self.conflictos.pop(identificador)
            if not favorecer_capitan:
                return {'resultado':'MANTIENE_EXISTENTE','reserva':anterior}
            self.cancelar(anterior,administrador,administrador=True,
                          estado_forzado=EstadoReserva.REASIGNADA)
            creada=self.reservar(usuario,recurso,franja,'CAPITAN')
            return {'resultado':'PRIORIDAD','reserva':creada.id,'anterior':anterior}

    def bloquear(self, administrador, plantilla: BloqueoPlantilla, destinos):
        with self.lock:
            clones=[plantilla.clonar(recurso,fecha) for recurso,fecha in destinos]
            for b in clones:
                if b['recurso'] not in self.recursos:
                    raise ErrorDominio('RECURSO_INEXISTENTE')
            anuladas=[]
            for b in clones:
                self.bloqueos[b['recurso']].append(b['franja'])
                # Al crear un bloqueo, el estado operativo acaba de cambiar.
                evento=EventoCalendario('ocupada', b['recurso'], b['franja'],
                                        'BLOQUEO', administrador, 'bloqueo')
                self.cache.al_evento(evento)
                self._al_evento_lista(evento)
                cals=self._cals(b['recurso'])
                ids=set(v.id for c in cals for v in c.vistas()
                    if v.estado == EstadoReserva.CONFIRMADA and v.franja.solapa(b['franja']))
                for rid in ids:
                    anuladas.append(self.cancelar(rid,administrador,administrador=True))
            return clones,anuladas

    def unirse_espera(self,usuario,recurso,franja):
        with self.lock:
            self._usuario(usuario)
            if recurso not in self.recursos:
                raise ErrorDominio('RECURSO_INEXISTENTE')
            self.recursos[recurso].validar_franja(franja)
            clave=(recurso,franja.clave())
            if clave not in self.esperando:
                self.esperando[clave] = ListaEspera(recurso,franja)
            return self.esperando[clave].unirse(usuario)

    def _crear_oferta(self,clave,franja):
        lista=self.esperando.get(clave)
        if lista is None or lista.oferta_activa or not lista.hay_pendientes():
            return None
        recurso=clave[0]
        if self._bloqueado(recurso,franja) or any(c.hay_conflicto(franja)
                 for c in self._cals(recurso)):
            return None
        usuario=lista.siguiente()
        self._oferta_seq+=1
        o=Oferta(f'O{self._oferta_seq:04d}',usuario,recurso,franja,self.reloj.ahora())
        lista.activar(o)
        self.ofertas[o.id]=o
        self.avisos_de_espera.append((usuario,'OFERTA',o.id))
        sede=self.recursos[recurso].sede
        self.cola.publicar('NOTIFICACION',{'sede':sede,'usuario':usuario,
            'mensaje':f'Oferta {o.id}: aceptar hasta {o.creada+timedelta(minutes=15)}'})
        return o

    def _al_evento_lista(self, evento):
        # Observer recibe eventos después del cambio; no importa clases de servicio.
        keys=[clave for clave,lista in self.esperando.items()
              if clave[0]==evento.recurso_id or
              (clave[0] in self.recursos and evento.recurso_id in
               self.recursos[clave[0]].calendario_ids)]
        for clave in keys:
            lista=self.esperando[clave]
            if not lista.franja.solapa(evento.franja):
                continue
            if evento.tipo=='liberada':
                self._crear_oferta(clave,lista.franja)
            elif evento.tipo=='ocupada':
                o=lista.oferta_activa
                if o and o.estado==EstadoOferta.ABIERTA:
                    if evento.origen=='oferta' and evento.usuario==o.usuario:
                        continue
                    o.cerrar()
                    self.avisos_de_espera.append((o.usuario,'YA_NO_DISPONIBLE',o.id))
                    lista.finalizar(o)

    def procesar_vencimientos(self):
        with self.lock:
            vencidas=[]
            for clave,lista in list(self.esperando.items()):
                o=lista.oferta_activa
                if o and o.vencer_si_corresponde(self.reloj.ahora())==EstadoOferta.VENCIDA:
                    lista.finalizar(o)
                    vencidas.append(o.id)
                    self._crear_oferta(clave,lista.franja)
            return vencidas

    def aceptar_oferta(self,oferta_id,usuario):
        with self.lock:
            o=self.ofertas.get(oferta_id)
            if o is None or usuario!=o.usuario:
                raise ErrorDominio('OFERTA_NO_AUTORIZADA')
            o.vencer_si_corresponde(self.reloj.ahora())
            if o.estado!=EstadoOferta.ABIERTA:
                raise ErrorDominio('OFERTA_NO_VIGENTE')
            # Observer identifica el origen 'oferta': no cierra ni avisa al aceptante.
            r=self.reservar(usuario,o.recurso,o.franja,origen='oferta')
            o.aceptar(self.reloj.ahora())
            clave=(o.recurso,o.franja.clave())
            self.esperando[clave].finalizar(o)
            return r
