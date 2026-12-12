from dataclasses import dataclass
from datetime import date, datetime, time, timedelta


@dataclass(frozen=True)
class FranjaHoraria:
    fecha: date
    inicio: time
    fin: time

    def __post_init__(self):
        if not isinstance(self.fecha, date) or isinstance(self.fecha, datetime):
            raise ValueError("La fecha debe ser un objeto date valido.")
        if not isinstance(self.inicio, time) or not isinstance(self.fin, time):
            raise ValueError("Inicio y fin deben ser objetos time validos.")
        if self.inicio.second != 0 or self.fin.second != 0:
            raise ValueError("Las franjas horarias no admiten segundos.")
        if self.inicio >= self.fin:
            raise ValueError("Franja invalida: inicio debe ser anterior a fin en el mismo dia.")

    @classmethod
    def desde_texto(cls, fecha_iso: str, inicio_hm: str, duracion_min: int) -> "FranjaHoraria":
        if type(duracion_min) is not int or duracion_min <= 0:
            raise ValueError("La duracion en minutos debe ser un entero positivo.")
        fecha_obj = date.fromisoformat(fecha_iso)
        partes = inicio_hm.split(":")
        if len(partes) != 2:
            raise ValueError("Formato de hora invalido; use HH:MM.")
        hora_ini, min_ini = int(partes[0]), int(partes[1])
        inicio_obj = time(hora_ini, min_ini)
        inicio_dt = datetime.combine(fecha_obj, inicio_obj)
        fin_dt = inicio_dt + timedelta(minutes=duracion_min)
        if fin_dt.date() != fecha_obj:
            raise ValueError("La franja no puede cruzar la medianoche.")
        return cls(fecha_obj, inicio_obj, fin_dt.time())

    @classmethod
    def desde_hora_entera(cls, fecha_iso: str, hora: int, duracion_min: int = 60) -> "FranjaHoraria":
        if type(hora) is not int or not (0 <= hora <= 23):
            raise ValueError("La hora entera debe estar entre 0 y 23.")
        return cls.desde_texto(fecha_iso, f"{hora:02d}:00", duracion_min)

    def duracion_min(self) -> int:
        ini_m = self.inicio.hour * 60 + self.inicio.minute
        fin_m = self.fin.hour * 60 + self.fin.minute
        return fin_m - ini_m

    def solapa(self, otra: "FranjaHoraria") -> bool:
        if self.fecha != otra.fecha:
            return False
        return self.inicio < otra.fin and otra.inicio < self.fin

    def desplazar_dias(self, dias: int) -> "FranjaHoraria":
        return FranjaHoraria(self.fecha + timedelta(days=dias), self.inicio, self.fin)

    def inicio_dt(self) -> datetime:
        return datetime.combine(self.fecha, self.inicio)

    def fin_dt(self) -> datetime:
        return datetime.combine(self.fecha, self.fin)

    def inicio_texto(self) -> str:
        return f"{self.inicio.hour:02d}:{self.inicio.minute:02d}"

    def fin_texto(self) -> str:
        return f"{self.fin.hour:02d}:{self.fin.minute:02d}"

    def texto_rango(self) -> str:
        return f"{self.fecha.isoformat()} {self.inicio_texto()}-{self.fin_texto()}"


@dataclass(frozen=True)
class Dinero:
    centavos: int
    moneda: str = "USD"

    def __post_init__(self):
        if type(self.centavos) is not int or self.centavos < 0:
            raise ValueError("Monto invalido: los centavos deben ser un entero no negativo.")
        if not isinstance(self.moneda, str) or len(self.moneda) != 3 or not self.moneda.isalpha() or not self.moneda.isupper():
            raise ValueError("Moneda invalida: debe ser codigo ISO de 3 letras mayusculas.")

    def sumar(self, otro: "Dinero") -> "Dinero":
        if self.moneda != otro.moneda:
            raise ValueError("No se pueden operar monedas distintas.")
        return Dinero(self.centavos + otro.centavos, self.moneda)

    def restar(self, otro: "Dinero") -> "Dinero":
        if self.moneda != otro.moneda:
            raise ValueError("No se pueden operar monedas distintas.")
        return Dinero(self.centavos - otro.centavos, self.moneda)

    def es_mayor_que(self, otro: "Dinero") -> bool:
        if self.moneda != otro.moneda:
            raise ValueError("No se pueden comparar monedas distintas.")
        return self.centavos > otro.centavos

    def texto(self) -> str:
        dolares = self.centavos // 100
        resto = self.centavos % 100
        return f"{self.moneda} {dolares}.{resto:02d}"


@dataclass(frozen=True)
class ReglaBloqueHorario:
    minutos_permitidos: tuple
    inicios_minuto: tuple

    def __post_init__(self):
        if not self.minutos_permitidos or not self.inicios_minuto:
            raise ValueError("Regla de bloque horario incompleta.")

    def validar(self, franja: FranjaHoraria) -> None:
        if franja.inicio.minute not in self.inicios_minuto:
            permitidos = ", ".join(f":{m:02d}" for m in self.inicios_minuto)
            raise ValueError(f"Inicio {franja.inicio_texto()} no permitido; minutos validos: {permitidos}.")
        if franja.duracion_min() not in self.minutos_permitidos:
            permitidos = ", ".join(str(d) for d in self.minutos_permitidos)
            raise ValueError(f"Duracion de {franja.duracion_min()} min no permitida; bloques validos: {permitidos} min.")


BLOQUE_CANCHA = ReglaBloqueHorario((60, 120, 180, 240), (0,))
BLOQUE_SALA = ReglaBloqueHorario((30, 60, 90), (0, 30))
BLOQUE_EQUIPO = ReglaBloqueHorario((30, 60, 90, 120), (0, 30))


@dataclass(frozen=True)
class ReglaSede:
    codigo: str
    apertura: time
    cierre: time
    canal: str

    def __post_init__(self):
        if not isinstance(self.codigo, str) or not self.codigo.strip():
            raise ValueError("Codigo de sede obligatorio.")
        if not isinstance(self.canal, str) or not self.canal.strip():
            raise ValueError("Canal de sede obligatorio.")
        if self.apertura >= self.cierre:
            raise ValueError("Horario de sede invalido.")

    def validar_horario(self, franja: FranjaHoraria) -> None:
        if not (self.apertura <= franja.inicio < franja.fin <= self.cierre):
            raise ValueError(
                f"Franja {franja.inicio_texto()}-{franja.fin_texto()} fuera del horario de sede {self.codigo} "
                f"({self.apertura.strftime('%H:%M')}-{self.cierre.strftime('%H:%M')})."
            )
