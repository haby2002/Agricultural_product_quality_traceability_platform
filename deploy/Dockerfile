FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/produce-trace
COPY requirements.txt .
COPY deploy/requirements-server.txt .
RUN pip install --no-cache-dir -r requirements.txt -r requirements-server.txt \
    && groupadd -r webapp \
    && useradd -r -g webapp -M webapp

COPY app.py lab.py query_support.py association.py retrieval.py extraction.py qa.py batch_extract.py build_case4_index.py glm.py openrouter_client.py spark.py verify_demo.py verify_case4.py verify_cases15.py verify_workflow.py ./
COPY data/version.txt data/case4-corpus.jsonl ./data/
COPY templates/ ./templates/
COPY static/ ./static/

USER webapp
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "4", "--timeout", "150", "--access-logfile", "-", "app:app"]
