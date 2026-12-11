FROM python:3.11-slim

WORKDIR /app

COPY dominio/ ./dominio/
COPY casos_de_uso/ ./casos_de_uso/
COPY adaptadores/ ./adaptadores/
COPY simulacion.py ./

CMD ["python", "simulacion.py"]