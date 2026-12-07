"""PSet 3, once escenarios. Sólo utiliza solicitudes HTTP SIMULADAS al balanceador.
Las inspecciones de estado y fallos inyectados NO hacen operaciones de ReservaU.
"""
from datetime import date, datetime, timedelta
from adaptadores.api import SolicitudHTTP
from adaptadores.composicion import AplicacionSimulada


def imprimir(t):
    print('\n'+'='*74+'\n'+t+'\n'+'='*74)


def pedir(app, metodo, ruta, cuerpo=None, key=None, mostrar=True):
    h = {'Idempotency-Key':key} if key else {}
    r=app.balanceador.enviar(SolicitudHTTP(metodo,ruta,cuerpo or {},h))
    if mostrar:
        print(f'HTTP {metodo} {ruta} -> {r.codigo} {r.cuerpo}')
    return r


def franja(fecha, inicio, minutos):
    return {'fecha':fecha,'inicio':inicio,'duracion_min':minutos}


def reserva(app, usuario, recurso, fecha, inicio, minutos, key, tipo='ESTUDIANTE', mostrar=True):
    cuerpo={'usuario':usuario,'recurso':recurso,'tipo':tipo,**franja(fecha,inicio,minutos)}
    return pedir(app,'POST','/v2/reservas',cuerpo,key,mostrar)


def escenario_1():
    imprimir('1. COMPOSITE: búsqueda 18:00-19:00 en campus / biblioteca / piso / sala')
    a=AplicacionSimulada()
    d='2027-02-09'; f=franja(d,'18:00',60)
    inicial=reserva(a,'00100001','sala_a',d,'18:00',60,'e1-sala',mostrar=False)
    assert inicial.codigo==201
    resultados=[]
    for i,nodo in enumerate(('norte','biblioteca_norte','piso_2','sala_a'),1):
        r=pedir(a,'GET',f'/v2/disponibilidad/{nodo}',f)
        assert r.codigo==200
        resultados.append(r.cuerpo['cantidad'])
        print(f'{i}. {nodo}: {r.cuerpo["cantidad"]} recursos libres')
    assert len(set(resultados))==4, resultados
    print('Composite OK: 4 resultados distintos y soporte para Ala Este.')


def escenario_2():
    imprimir('2. CANCHA DIVISIBLE: media cancha y rechazo atómico de cancha completa')
    a=AplicacionSimulada(); d='2027-02-10'
    mitad=reserva(a,'00100002','mitad_a',d,'10:00',60,'e2-mitad')
    assert mitad.codigo==201
    c_a=a.repo.leer_calendario('mitad_a').vistas(); c_b=a.repo.leer_calendario('mitad_b').vistas()
    completo=reserva(a,'00100003','cancha_completa',d,'10:00',60,'e2-completa')
    assert completo.codigo==409
    assert len(a.repo.leer_calendario('mitad_a').vistas())==len(c_a)==1
    assert len(a.repo.leer_calendario('mitad_b').vistas())==len(c_b)==0
    print('No se reservó ninguna mitad adicional: agregado intacto.')


def demostrar_tercera(tipo):
    a=AplicacionSimulada(tipo); d='2027-02-11'
    codigos=[]
    for i,h in enumerate(('09:00','10:00','11:00'),1):
        codigos.append(reserva(a,'00100004','sala_b',d,h,30,f'e3-{tipo}-{i}',mostrar=False).codigo)
    return codigos, len(a.repo.leer_calendario('sala_b').vistas())


def escenario_3():
    imprimir('3. AGREGADO: tercera reserva del mismo recurso/día es rechazada')
    codigos, guardadas=demostrar_tercera('memoria')
    print('1. Reserva 09:00 ->',codigos[0], '2. Reserva 10:00 ->',codigos[1],
          '3a. Reserva 11:00 ->',codigos[2]); print('Total guardadas:',guardadas)
    assert codigos == [201,201,409] and guardadas==2


def escenario_4():
    imprimir('4. ESPERA: primera oferta vence a 15 minutos; segunda se acepta')
    a=AplicacionSimulada(); d='2027-02-12'; f=franja(d,'18:00',60)
    r=reserva(a,'00100005','sala_b',d,'18:00',60,'e4-base')
    assert r.codigo==201
    for n,u in enumerate(('00100006','00100007'),1):
        pedir(a,'POST','/v2/espera',{'usuario':u,'recurso':'sala_b',**f})
    print('1. La titular cancela la reserva; Observer observa LIBERADA después del commit.')
    can=pedir(a,'POST',f'/v2/reservas/{r.cuerpo["id"]}/cancelar',{'usuario':'00100005'})
    assert can.codigo==200
    ofertas=list(a.servicio.ofertas.values())
    assert len(ofertas)==1 and ofertas[0].usuario=='00100006'
    print('2. Primera oferta:',ofertas[0].id,'ABIERTA, máximo 15 min')
    a.reloj.avanzar(minutos=16)
    vencidas=pedir(a,'POST','/v2/_sim/vencer-ofertas',{}).cuerpo['vencidas']
    assert ofertas[0].id in vencidas
    ofertas=list(a.servicio.ofertas.values())
    segunda=ofertas[-1]
    assert segunda.usuario=='00100007'
    print('3a. Primera oferta VENCIDA; segunda oferta:',segunda.id)
    aceptada=pedir(a,'POST',f'/v2/ofertas/{segunda.id}/aceptar',{'usuario':'00100007'})
    assert aceptada.codigo==201 and segunda.estado.value=='ACEPTADA'
    avisos=[x for x in a.servicio.avisos_de_espera if x[0]=='00100007' and x[1]=='YA_NO_DISPONIBLE']
    assert not avisos
    print('4. Segunda ACEPTADA: no recibió aviso contradictorio de indisponible.')


def escenario_5():
    imprimir('5. CACHÉ: 50 consultas; invalidación por Observer y lectura fresca')
    a=AplicacionSimulada(); d='2027-02-14'; f=franja(d,'10:00',60)
    anterior=a.repo.lecturas
    for _ in range(50):
        r=pedir(a,'GET','/v2/disponibilidad/sala_c',f,mostrar=False)
        assert r.codigo==200 and r.cuerpo['cantidad']==1
    consultas=a.repo.lecturas-anterior
    print(f'1. 50 consultas HTTP, lecturas reales al repositorio = {consultas}; hits = {a.cache.aciertos}')
    assert consultas==1 and a.cache.aciertos==49
    b=reserva(a,'00100008','sala_c',d,'10:00',60,'e5-cambio')
    assert b.codigo==201
    print('2. Reserva confirmada, invalidaciones por evento:',a.cache.invalidaciones)
    assert a.cache.invalidaciones>=1
    fresco=pedir(a,'GET','/v2/disponibilidad/sala_c',f)
    assert fresco.cuerpo['cantidad']==0
    print('3. La disponibilidad se recalculó desde la fuente autoritativa.')


def escenario_6():
    imprimir('6. COLA: proveedor SMS Sur caído, recuperación y DLQ al tercer fallo')
    a=AplicacionSimulada(); a.notificadores['SUR'].disponible=False
    r=reserva(a,'00100009','cancha_sur','2027-02-15','18:00',60,'e6-sur')
    assert r.codigo==201
    intento=pedir(a,'POST','/v2/_sim/procesar-cola',{'veces':1},mostrar=False).cuerpo['resultados'][0]
    print('1. Reserva confirmada pese a caída de SMS. Trabajador:',intento)
    assert 'PENDIENTE' in intento and len(a.cola.pendientes)>0
    a.notificadores['SUR'].disponible=True
    print('2. Proveedor recuperado:',pedir(a,'POST','/v2/_sim/procesar-cola',{'veces':1},mostrar=False).cuerpo['resultados'][0])
    assert len(a.notificadores['SUR'].entregados)==1
    a.notificadores['SUR'].disponible=False
    a.cola.publicar('NOTIFICACION',{'sede':'SUR','usuario':'00100009','mensaje':'aviso que fallará'})
    for n in range(1,4):
        print(f'3.{n}.',pedir(a,'POST','/v2/_sim/procesar-cola',{'veces':1},mostrar=False).cuerpo['resultados'][0])
    assert len(a.cola.dlq)==1 and a.cola.dlq[0].intentos==3
    print('DLQ:',a.cola.dlq[0].id)


def escenario_7():
    imprimir('7. GARANTÍA: dos respuestas perdidas, un cargo y 422 por cambio de monto')
    a=AplicacionSimulada(); a.pasarela.respuestas_perdidas=2
    cuerpo={'reserva_id':'RP-PRUEBA','monto':'5.00'}
    clave='pago-7'
    pago=pedir(a,'POST','/v2/pagos',cuerpo,clave)
    assert pago.codigo==201 and len(a.pasarela.cargos)==1
    mismo=pedir(a,'POST','/v2/pagos',cuerpo,clave)
    assert mismo==pago
    otro=pedir(a,'POST','/v2/pagos',{'reserva_id':'RP-PRUEBA','monto':'7.00'},clave)
    assert otro.codigo==422 and len(a.pasarela.cargos)==1
    print('Pasarela sólo contiene un cargo pese a 3 ejecuciones intentadas.')


def escenario_8():
    imprimir('8. PAGOS POR COLA: cancelación reembolsa; no-show retiene')
    a=AplicacionSimulada(); d='2027-02-19'
    a.reloj._instante=datetime(2027,2,18,8)
    r1=reserva(a,'00100010','cancha_2',d,'10:00',60,'e8-a')
    r2=reserva(a,'00100011','cancha_2',d,'14:00',60,'e8-b')
    assert r1.codigo==r2.codigo==201
    c1=pedir(a,'POST',f'/v2/reservas/{r1.cuerpo["id"]}/cancelar',{'usuario':'00100010'})
    assert c1.codigo==200 and c1.cuerpo['estado']=='CANCELADA'
    a.reloj._instante=datetime(2027,2,19,13,0)
    c2=pedir(a,'POST',f'/v2/reservas/{r2.cuerpo["id"]}/cancelar',{'usuario':'00100011'})
    assert c2.codigo==200 and c2.cuerpo['estado']=='NO_SHOW'
    print('1. Antes de procesar la cola:',[(rid,g.estado) for rid,g in a.pagos.garantias.items()])
    while a.cola.pendientes:
        resultado=pedir(a,'POST','/v2/_sim/procesar-cola',{'veces':1},mostrar=False).cuerpo['resultados'][0]
        assert 'CONFIRMADO' in resultado
    print('2. Después de procesar:',[(rid,g.estado) for rid,g in a.pagos.garantias.items()])
    assert a.pagos.garantias[r1.cuerpo['id']].estado=='REEMBOLSADA'
    assert a.pagos.garantias[r2.cuerpo['id']].estado=='RETENIDA'
    assert len(a.pasarela.reembolsos)==1


def escenario_9():
    imprimir('9. CONTRATOS V1/V2: formatos distintos, reservas compartidas')
    a=AplicacionSimulada(); d='2027-02-20'
    viejo=pedir(a,'POST','/v1/reservas',{
        'usuario':'00100012','recurso':'cancha_2','fecha':d,'hora':18})
    nuevo=reserva(a,'00100013','sala_b',d,'18:30',90,'e9-v2')
    assert viejo.codigo==nuevo.codigo==201
    print('1. App vieja consulta reserva nueva:')
    v1=pedir(a,'GET',f'/v1/reservas/{nuevo.cuerpo["id"]}')
    print('2. App nueva consulta reserva vieja:')
    v2=pedir(a,'GET',f'/v2/reservas/{viejo.cuerpo["id"]}')
    assert 'hora' in v1.cuerpo and 'inicio' in v2.cuerpo
    assert v2.cuerpo['duracion_min']==60


def escenario_10():
    imprimir('10. FALLA DE INSTANCIA: reintento llega a otra sin doble cobro')
    a=AplicacionSimulada()
    a.instancias[0].fallar_una_vez_despues_cobro=True
    cuerpo={'reserva_id':'RP-CAIDA','monto':'5.00'}; k='pago-caida'
    primera=pedir(a,'POST','/v2/pagos',cuerpo,k)
    assert primera.codigo==503 and not a.instancias[0].health()
    segunda=pedir(a,'POST','/v2/pagos',cuerpo,k)
    assert segunda.codigo==201
    assert len(a.pasarela.cargos)==1
    print('1. Primero: 503 en api-1 tras cargo. 2. Reintento atendido por',a.balanceador.rutas[-1][0])
    print('3. Cargos externos:',len(a.pasarela.cargos),'(único).')


def escenario_11():
    imprimir('11. PORTABILIDAD: misma tercera reserva con memoria y SQLite')
    memoria=demostrar_tercera('memoria')
    sqlite=demostrar_tercera('sqlite')
    print('Memoria:',memoria,'| SQLite:',sqlite)
    assert memoria==sqlite==([201,201,409],2)
    print('La regla vive en el agregado, no en el repositorio.')


def validaciones_adicionales():
    imprimir('VALIDACIONES COMPLEMENTARIAS: PSet 1/2 y reglas límite')
    a=AplicacionSimulada()
    # Franja inmutable con validación inmediata.
    from dominio.modelo import Franja, Dinero, ErrorDominio, EstadoReserva
    from decimal import Decimal
    try:
        Dinero(Decimal('-1.00'))
        raise AssertionError('Se aceptó dinero negativo')
    except ErrorDominio:
        print('VO Dinero: monto inválido rechazado.')
    try:
        Franja(date(2027,3,2),datetime.strptime('18:15','%H:%M').time(),90)
        # Franja es VO válido; validación de la sala le corresponde al recurso.
        a.recursos['sala_a'].validar_franja(Franja(date(2027,3,2),datetime.strptime('18:15','%H:%M').time(),90))
        raise AssertionError('Se aceptó 18:15 en sala')
    except ErrorDominio:
        print('Sala: horario debe comenzar a :00 o :30.')
    r=reserva(a,'00100020','cancha_2','2027-03-02','12:00',60,'extra-base')
    assert r.codigo==201
    rr=pedir(a,'POST','/v2/recurrentes',{'usuario':'00100021','recurso':'cancha_2',
        **franja('2027-03-02','12:00',60),'semanas':3,'notas':'Entrenamiento'})
    assert rr.codigo==409 and len(a.repo.leer_calendario('cancha_2').vistas())==1
    print('Recurrencia todo o nada: semana 1 rechazada sin escrituras.')
    rg=pedir(a,'POST','/v2/recurrentes',{'usuario':'00100021','recurso':'cancha_2',
        **franja('2027-03-03','12:00',60),'semanas':3})
    assert rg.codigo==201 and len(rg.cuerpo['reservas'])==3
    print('Recurrencia PSet 2: 3 semanas confirmadas.')
    b=pedir(a,'POST','/v2/bloqueos',{'administrador':'00000001','motivo':'Mantenimiento',
       'inicio':'12:00','duracion_min':60,'equipo_montaje':['red'],
       'destinos':[{'recurso':'cancha_2','fecha':'2027-03-02'},
                   {'recurso':'cancha_sur','fecha':'2027-03-02'}]})
    assert b.codigo==201 and r.cuerpo['id'] in b.cuerpo['anuladas']
    print('Bloqueo clonado: reserva afectada ANULADA y aviso en cola.')
    # Prueba de concurrencia real: tres peticiones simultáneas, máximo dos.
    import threading
    otra=AplicacionSimulada()
    barrera=threading.Barrier(3)
    codigos=[]
    def correr(n,h):
        barrera.wait()
        resp=reserva(otra,'00100030','sala_a','2027-03-10',h,30,
                     f'extra-concurrente-{n}',mostrar=False)
        codigos.append(resp.codigo)
    hilos=[threading.Thread(target=correr,args=(i,h)) for i,h in enumerate(('09:00','10:00','11:00'))]
    for h in hilos:h.start()
    for h in hilos:h.join()
    assert sorted(codigos)==[201,201,409]
    print('RNF-14: 3 hilos, exactamente 2 confirmaciones y 1 rechazo.')
    # Validación de Factory por sede (heredada del PSet 2).
    from adaptadores.infraestructura import EntornoSede,ValidadorHorarioNorte
    try:
        EntornoSede('SUR',ValidadorHorarioNorte(),otra.notificadores['SUR'])
        raise AssertionError('Familia incompatible aceptada')
    except ValueError:
        print('PSet 2: EntornoSede rechaza mezclar validador Norte con SMS Sur.')
    # Prioridad heredada y resolución por administrador.
    pri=AplicacionSimulada()
    original=reserva(pri,'00100031','cancha_2','2027-03-11','16:00',60,'p-contra')
    conflict=reserva(pri,'00100032','cancha_2','2027-03-11','16:00',60,
                     'p-capitan',tipo='CAPITAN')
    assert original.codigo==201 and conflict.codigo==409
    import re
    con_id=re.search(r'CON\d+',conflict.cuerpo['error']).group()
    resuelto=pedir(pri,'POST',f'/v2/conflictos/{con_id}/resolver',
                   {'administrador':'00000001','favorece_capitan':True})
    assert resuelto.codigo==200
    anterior=pedir(pri,'GET',f'/v2/reservas/{original.cuerpo["id"]}',mostrar=False)
    assert anterior.cuerpo['estado']=='REASIGNADA'
    print('PSet 2: conflicto derivado al administrador y reserva previa REASIGNADA.')
    # Tres no-shows mismo mes -> suspensión (PSet 2).
    penal=AplicacionSimulada();u='00100040'
    penal.reloj._instante=datetime(2027,3,1,8,0)
    for i,(rec,h) in enumerate((('cancha_2','09:00'),('cancha_sur','09:00'),('mitad_a','09:00')),1):
        rr=reserva(penal,u,rec,'2027-03-12',h,60,f'no-show-res-{i}',mostrar=False)
        assert rr.codigo==201
        penal.reloj._instante=datetime(2027,3,12,8,30)
        can=pedir(penal,'POST',f'/v2/reservas/{rr.cuerpo["id"]}/cancelar',
                  {'usuario':u},mostrar=False)
        assert can.cuerpo['estado']=='NO_SHOW'
        penal.reloj._instante=datetime(2027,3,1,8,0) if i<3 else datetime(2027,3,12,8,30)
    susp=reserva(penal,u,'sala_a','2027-03-13','11:00',60,'extra-susp',mostrar=False)
    assert susp.codigo==403
    print('PSet 2: tercer no-show mensual activa suspensión de 7 días.')


def main():
    for funcion in (escenario_1,escenario_2,escenario_3,escenario_4,
                    escenario_5,escenario_6,escenario_7,escenario_8,
                    escenario_9,escenario_10,escenario_11,validaciones_adicionales):
        funcion()
    print('\nSIMULACIÓN COMPLETA: 11 ESCENARIOS OBLIGATORIOS + VALIDACIONES, OK.')


if __name__=='__main__':
    main()
