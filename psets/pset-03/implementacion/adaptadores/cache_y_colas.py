from datetime import datetime
from threading import RLock

from casos_de_uso.puertos import CacheDisponibilidadPuerto, ColaPublicacion
from dominio.espacios import NodoEspacio
from dominio.reservas import ObservadorCalendario
from dominio.valores import FranjaHoraria


class CacheDisponibilidad(CacheDisponibilidadPuerto, ObservadorCalendario):
    def __init__(self, ttl_segundos: int = 60, emitir=print):
        self.ttl_segundos = ttl_segundos
        self._entradas = {}
        self._lock = RLock()
        self.hits = 0
        self.misses = 0
        self.invalidaciones = 0
        self._emitir = emitir

    def suscribir_en_arbol(self, raiz: NodoEspacio) -> None:
        for hoja in raiz.obtener_recursos_hoja():
            hoja.calendario.suscribir("ocupada", self)
            hoja.calendario.suscribir("liberada", self)

    def obtener(self, clave: tuple, ahora: datetime):
        with self._lock:
            registro = self._entradas.get(clave)
            if registro is None:
                self.misses += 1
                return None
            disponibles, guardado_en = registro
            edad = (ahora - guardado_en).total_seconds()
            if edad >= self.ttl_segundos:
                del self._entradas[clave]
                self.misses += 1
                return None
            self.hits += 1
            return disponibles

    def guardar(self, clave: tuple, disponibles: tuple, ahora: datetime) -> None:
        with self._lock:
            self._entradas[clave] = (tuple(disponibles), ahora)

    def _invalidar_por_fecha_y_franja(self, evento: str, recurso_id: str, franja: FranjaHoraria) -> None:
        fecha_iso = franja.fecha.isoformat()
        with self._lock:
            claves_borrar = []
            for clave in self._entradas:
                _, fecha_c, ini_c, fin_c = clave
                if fecha_c != fecha_iso:
                    continue
                ini_m = int(ini_c[:2]) * 60 + int(ini_c[3:])
                fin_m = int(fin_c[:2]) * 60 + int(fin_c[3:])
                franja_cache = FranjaHoraria.desde_texto(fecha_c, ini_c, fin_m - ini_m)
                if franja_cache.solapa(franja):
                    claves_borrar.append(clave)
            for clave in claves_borrar:
                del self._entradas[clave]
            if claves_borrar:
                self.invalidaciones += 1
                self._emitir(
                    f"[CacheDisponibilidad] Invalidada por evento '{evento}' de {recurso_id} ({len(claves_borrar)} entrada(s))"
                )

    def al_ocuparse(self, recurso_id: str, franja: FranjaHoraria) -> None:
        self._invalidar_por_fecha_y_franja("ocupada", recurso_id, franja)

    def al_liberarse(self, recurso_id: str, franja: FranjaHoraria) -> None:
        self._invalidar_por_fecha_y_franja("liberada", recurso_id, franja)


class ColaDeMensajes(ColaPublicacion):
    def __init__(self, nombre: str):
        self.nombre = nombre
        self.disponibles = []
        self.en_proceso = {}
        self._siguiente_id = 0
        self._lock = RLock()

    def publicar(self, cuerpo: dict) -> int:
        with self._lock:
            self._siguiente_id += 1
            mensaje = {"id": self._siguiente_id, "cuerpo": dict(cuerpo), "intentos": 0}
            self.disponibles.append(mensaje)
            return mensaje["id"]

    def recibir(self):
        with self._lock:
            if not self.disponibles:
                return None
            mensaje = self.disponibles.pop(0)
            mensaje["intentos"] += 1
            self.en_proceso[mensaje["id"]] = mensaje
            return mensaje

    def confirmar(self, id_mensaje: int) -> None:
        with self._lock:
            self.en_proceso.pop(id_mensaje, None)

    def vencer_visibilidad(self) -> None:
        with self._lock:
            devueltos = list(self.en_proceso.values())
            self.en_proceso.clear()
            self.disponibles = devueltos + self.disponibles

    def cantidad_disponibles(self) -> int:
        with self._lock:
            return len(self.disponibles)

    def cantidad_en_proceso(self) -> int:
        with self._lock:
            return len(self.en_proceso)

    def mensajes_disponibles(self) -> list:
        with self._lock:
            return [dict(m) for m in self.disponibles]


class TrabajadorNotificaciones:
    def __init__(
        self,
        cola_notificaciones: ColaDeMensajes,
        cola_mensajes_muertos: ColaDeMensajes,
        notificadores_por_sede: dict,
        max_intentos: int = 3,
        emitir=print,
    ):
        self.cola = cola_notificaciones
        self.dlq = cola_mensajes_muertos
        self.notificadores = notificadores_por_sede
        self.max_intentos = max_intentos
        self._emitir = emitir

    def procesar_uno(self) -> str:
        mensaje = self.cola.recibir()
        if mensaje is None:
            return "vacia"
        cuerpo = mensaje["cuerpo"]
        sede = cuerpo["sede"]
        destinatario = cuerpo["destinatario_id"]
        texto = cuerpo["mensaje"]
        intento = mensaje["intentos"]

        notificador = self.notificadores[sede]
        try:
            notificador.enviar(destinatario, texto)
            self.cola.confirmar(mensaje["id"])
            return "entregado"
        except Exception as err:
            self._emitir(
                f"[TrabajadorNotificaciones] Fallo intento {intento}/{self.max_intentos} msg #{mensaje['id']}: {err}"
            )
            if intento >= self.max_intentos:
                self.dlq.publicar(
                    {
                        "mensaje_original_id": mensaje["id"],
                        "destinatario_id": destinatario,
                        "sede": sede,
                        "mensaje": texto,
                        "intentos": intento,
                        "error": str(err),
                    }
                )
                self.cola.confirmar(mensaje["id"])
                self._emitir(
                    f"[TrabajadorNotificaciones] Mensaje #{mensaje['id']} movido a DLQ tras {intento} intentos."
                )
                return "dlq"
            return "reintentar_luego"

    def drenar_disponibles(self) -> list:
        resultados = []
        while self.cola.cantidad_disponibles() > 0:
            resultados.append(self.procesar_uno())
        return resultados


class TrabajadorPagos:
    def __init__(self, cola_pagos: ColaDeMensajes, caso_uso_liquidar, emitir=print):
        self.cola = cola_pagos
        self.caso_uso = caso_uso_liquidar
        self._emitir = emitir

    def procesar_pendientes(self) -> list:
        resultados = []
        while self.cola.cantidad_disponibles() > 0:
            mensaje = self.cola.recibir()
            if mensaje is None:
                break
            res = self.caso_uso.procesar_evento(mensaje["cuerpo"])
            self.cola.confirmar(mensaje["id"])
            resultados.append(res)
        return resultados
