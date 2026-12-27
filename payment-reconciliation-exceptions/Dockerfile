FROM python:3.12-slim
WORKDIR /srv
RUN pip install --no-cache-dir fastapi "pydantic>=2.8" "uvicorn[standard]"
COPY app ./app
COPY frontend ./frontend
RUN useradd -m appuser
USER appuser
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/healthz')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
