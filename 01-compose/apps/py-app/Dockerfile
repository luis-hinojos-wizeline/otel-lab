FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# --- The only "OTel" bit in the image (in Milestone 3 the Operator removes it) ---
RUN pip install --no-cache-dir opentelemetry-distro opentelemetry-exporter-otlp \
 && opentelemetry-bootstrap -a install     # detects flask/requests and installs their instrumentations
COPY app.py .
CMD ["opentelemetry-instrument", "python", "app.py"]
