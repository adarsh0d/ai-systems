FROM python:3.12-slim
WORKDIR /app
COPY app ./app
COPY scripts ./scripts
COPY tests ./tests
COPY pyproject.toml README.md ./
RUN pip install --no-cache-dir pytest
CMD ["python", "scripts/demo.py"]
