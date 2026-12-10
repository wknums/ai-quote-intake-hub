FROM python:3.11-slim AS runtime
ARG PIP_INDEX_URL=https://pypi.org/simple
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AZURE_HOSTED=true
COPY ui/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home runtime
COPY api/__init__.py api/config.py api/
COPY ui/*.py ui/
COPY schemas/*.json schemas/
USER runtime
EXPOSE 8501
# Publish only to host loopback for local testing, or put behind authenticated private ingress.
# Container networking requires a non-loopback listener; this is not browser-user authentication.
CMD ["python", "-m", "streamlit", "run", "ui/app.py", "--server.address", "0.0.0.0", "--server.port", "8501", "--server.maxUploadSize", "50", "--browser.gatherUsageStats", "false"]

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
