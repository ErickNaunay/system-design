"""Composition root: adaptadores concretos se ensamblan fuera del dominio/casos."""
from datetime import datetime
import threading
from dominio.modelo import GrupoEspacios, RecursoEspacio
from casos_de_uso.servicios import ServicioReservas
from adaptadores.repositorios import RepositorioMemoria, RepositorioSQLite
from adaptadores.infraestructura import (RelojSimulado, ProveedorNotificaciones,
    ColaMensajes, CacheDisponibilidad, PasarelaSimulada, ContextoPagos, AlmacenIdempotencia, FabricaNorte, FabricaSur)
from adaptadores.api import APISinEstado, Balanceador


def construir_arbol():
    arbol={}; recursos={}
    def grupo(id,nombre,padre=None):
        nodo=GrupoEspacios(id,nombre)
        arbol[id]=nodo
        if padre: arbol[padre].agregar(nodo)
        return nodo
    def recurso(id,nombre,padre,sede,clase,ids=None):
        nodo=RecursoEspacio(id,nombre,sede,clase,tuple(ids or [id]))
        arbol[id]=nodo; recursos[id]=nodo; arbol[padre].agregar(nodo)
        return nodo
    grupo('universidad','Universidad')
    grupo('norte','Campus Norte','universidad')
    grupo('sur','Campus Sur','universidad')
    grupo('biblioteca_norte','Biblioteca Norte','norte')
    grupo('piso_2','Piso 2','biblioteca_norte')
    grupo('ala_este','Ala Este','piso_2') # nuevo nivel sin reescribir buscar()
    recurso('sala_a','Sala A','ala_este','NORTE','SALA')
    recurso('sala_b','Sala B','piso_2','NORTE','SALA')
    grupo('piso_3','Piso 3','biblioteca_norte')
    recurso('sala_c','Sala C','piso_3','NORTE','SALA')
    grupo('deportes_norte','Complejo deportivo','norte')
    recurso('mitad_a','Cancha principal: mitad A','deportes_norte','NORTE','CANCHA')
    recurso('mitad_b','Cancha principal: mitad B','deportes_norte','NORTE','CANCHA')
    recurso('cancha_completa','Cancha principal completa','deportes_norte','NORTE','CANCHA',
            ('mitad_a','mitad_b'))
    recurso('cancha_2','Cancha secundaria','deportes_norte','NORTE','CANCHA')
    grupo('bodega_norte','Bodega deportiva','norte')
    recurso('balon','Balones','bodega_norte','NORTE','EQUIPO')
    recurso('red','Red deportiva','bodega_norte','NORTE','EQUIPO')
    recurso('chalecos','Chalecos','bodega_norte','NORTE','EQUIPO')
    grupo('biblioteca_sur','Biblioteca Sur','sur')
    recurso('sala_sur','Sala Sur','biblioteca_sur','SUR','SALA')
    grupo('deportes_sur','Deportes Sur','sur')
    recurso('cancha_sur','Cancha Sur','deportes_sur','SUR','CANCHA')
    return arbol,recursos


class AplicacionSimulada:
    def __init__(self,tipo_repositorio='memoria',fecha_inicial=None):
        self.reloj=RelojSimulado(fecha_inicial or datetime(2027,1,4,7,0))
        self.repo=(RepositorioMemoria() if tipo_repositorio=='memoria' else
                   RepositorioSQLite(':memory:'))
        self.arbol,self.recursos=construir_arbol()
        self.cola=ColaMensajes()
        self.cache=CacheDisponibilidad(self.reloj)
        self.pasarela=PasarelaSimulada()
        self.pagos=ContextoPagos(self.pasarela)
        self.entornos={'NORTE':FabricaNorte().crear(),'SUR':FabricaSur().crear()}
        self.notificadores={k:v.notificador for k,v in self.entornos.items()}
        self.lock=threading.RLock() # almacén compartido, no guardado en API instance
        self.servicio=ServicioReservas(self.repo,self.reloj,self.cache,self.cola,self.pagos,
                                       self.arbol,self.recursos,lock=self.lock)
        self.idempotencia=AlmacenIdempotencia()
        self.instancias=[APISinEstado(f'api-{i}',self.servicio,self.idempotencia,
                                        trabajador=self.trabajador)
                         for i in (1,2,3)]
        self.balanceador=Balanceador(self.instancias)

    def manejar_notificacion(self,datos):
        self.notificadores[datos['sede']].enviar(datos['usuario'],datos['mensaje'])

    def manejar_pago(self,datos):
        self.pagos.al_resultado(datos)

    def trabajador(self,veces=1):
        manejadores={'NOTIFICACION':self.manejar_notificacion,
                     'PAGOS_RESULTADO':self.manejar_pago}
        return [self.cola.procesar_uno(manejadores) for _ in range(veces)]
