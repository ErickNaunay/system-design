import threading
from dataclasses import dataclass
from datetime import timedelta

CABECERA_CLAVE = "idempotency-key"

@dataclass
class Instancia:
    nombre: str
    api: object
    sana: bool = True
    fallos_seguidos: int = 0
    exitos_seguidos: int = 0


class BalanceadorCarga:

    def __init__(self, ruta_salud="/salud", umbral_fallos=2, umbral_exitos=2, reloj=None, intervalo_segundos=10):
        self._ruta_salud = ruta_salud
        self._umbral_fallos = umbral_fallos
        self._umbral_exitos = umbral_exitos
        self._reloj = reloj
        self._intervalo = timedelta(seconds=intervalo_segundos)
        self._ultima_revision = None
        self._instancias = []
        self._turno = 0
        self._candado = threading.Lock()


    def conectar(self, api, nombre=None):
        with self._candado:
            nombre = nombre or f"api-{len(self._instancias) + 1}"
            if any(i.nombre == nombre for i in self._instancias):
                raise ValueError(f"Ya hay una API conectada con el nombre '{nombre}'.")
            self._instancias.append(Instancia(nombre, api))
            return nombre

    def desconectar(self, nombre):
        with self._candado:
            self._instancias = [i for i in self._instancias if i.nombre != nombre]

    def estado(self):
        with self._candado:
            return {i.nombre: i.sana for i in self._instancias}


    def revisar_salud(self):
        with self._candado:
            instancias = list(self._instancias)
        for instancia in instancias:
            self._registrar(instancia, self._sondear(instancia))
        if self._reloj is not None:
            self._ultima_revision = self._reloj.ahora()
        return self.estado()

    def revisar_si_toca(self):
        if self._reloj is None:
            return
        if self._ultima_revision is None or self._reloj.ahora() - self._ultima_revision >= self._intervalo:
            self.revisar_salud()

    def _sondear(self, instancia):
        try:
            codigo, _ = instancia.api.manejar("GET", self._ruta_salud)
            return codigo == 200
        except Exception:
            return False

    def _registrar(self, instancia, ok):
        with self._candado:
            if ok:
                instancia.fallos_seguidos = 0
                instancia.exitos_seguidos += 1
                if not instancia.sana and instancia.exitos_seguidos >= self._umbral_exitos:
                    instancia.sana = True
            else:
                instancia.exitos_seguidos = 0
                instancia.fallos_seguidos += 1
                if instancia.sana and instancia.fallos_seguidos >= self._umbral_fallos:
                    instancia.sana = False

    def _marcar_caida(self, instancia):
        with self._candado:
            instancia.sana = False
            instancia.exitos_seguidos = 0
            instancia.fallos_seguidos = max(instancia.fallos_seguidos, self._umbral_fallos)


    def manejar(self, metodo, ruta, cuerpo=None, cabeceras=None):
        self.revisar_si_toca()
        probadas = set()
        while True:
            instancia = self._siguiente_sana(probadas)
            if instancia is None:
                if probadas:
                    return 502, {"error": "Las APIs fallaron al atender la petición."}
                return 503, {"error": "No hay APIs sanas disponibles."}
            if probadas:
                print(f"[balanceador] reintento enviado a {instancia.nombre}")
            probadas.add(instancia.nombre)
            try:
                return instancia.api.manejar(metodo, ruta, cuerpo, cabeceras)
            except Exception as error:
                self._marcar_caida(instancia)
                seguro = self._es_seguro_reintentar(instancia, metodo, cabeceras)
                print(f"[balanceador] {instancia.nombre} falló ({error}); se marca caída"
                      + ("" if seguro else " y no se reintenta"))
                if not seguro:
                    return 502, {"error": f"La API '{instancia.nombre}' falló ({error}). No se reintenta: podría duplicar la operación."}

    def _siguiente_sana(self, probadas):
        with self._candado:
            total = len(self._instancias)
            for paso in range(total):
                posicion = (self._turno + paso) % total
                instancia = self._instancias[posicion]
                if instancia.sana and instancia.nombre not in probadas:
                    self._turno = (posicion + 1) % total
                    return instancia
            return None

    @staticmethod
    def _es_seguro_reintentar(instancia, metodo, cabeceras):
        if metodo.upper() == "GET":
            return True
        tiene_clave = CABECERA_CLAVE in {k.lower() for k in (cabeceras or {})}
        return tiene_clave and getattr(instancia.api, "ACEPTA_IDEMPOTENCIA", False)
