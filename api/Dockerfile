FROM python:3.11-slim AS runtime
ARG PIP_INDEX_URL=https://pypi.org/simple
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AZURE_HOSTED=true
COPY api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home runtime
COPY api/*.py api/
COPY schemas/*.json schemas/
USER runtime
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM runtime AS local
USER root
COPY requirements-container.txt /tmp/requirements-container.txt
RUN python -m venv /opt/azure-cli \
    && /opt/azure-cli/bin/pip install --no-cache-dir -r /tmp/requirements-container.txt \
    && mkdir -p /home/runtime/.azure \
    && chown runtime:runtime /home/runtime/.azure
RUN ln -s /opt/azure-cli/bin/az /usr/local/bin/az
ENV AZURE_HOSTED=false
USER runtime

FROM runtime AS production
