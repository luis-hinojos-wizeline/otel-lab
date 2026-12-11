# Milestone 1 · First pipeline with Docker Compose

## Versions used (2026-12-08)

| Component | Version | Where it's set |
|---|---|---|
| `otel/opentelemetry-collector-contrib` | 0.166.0 | `01-compose/.env` (`OTELCOL_VERSION`) |
| `grafana/otel-lgtm` | 0.42.0 | `01-compose/.env` (`LGTM_VERSION`) |
| OTel Java agent | 2.34.0 | `otel/opentelemetry-javaagent.jar` (`latest` download; check with `unzip -p otel/opentelemetry-javaagent.jar META-INF/MANIFEST.MF \| grep Implementation-Version`) |
| Python | 3.12.16 (`python:3.12-slim`) | `apps/py-app/Dockerfile` |
| OTel Python SDK / API | 1.46.1 | installed unpinned by `pip install opentelemetry-distro opentelemetry-exporter-otlp` |
| OTel Python contrib (`distro`, `instrumentation-*`) | 0.67b1 | same; instrumentations added by `opentelemetry-bootstrap -a install` |

Why write this down: the Java agent and the Python packages are **not pinned** (agent = `latest` URL, pip = no version). Rebuilding next month can silently change behavior. The collector and lgtm are pinned through `.env`.

## Concepts

### Receivers must listen on `0.0.0.0`, not `localhost`
- Since collector v0.104 the `otlp` receiver's default endpoint is `localhost:4317` / `localhost:4318` (a security hardening: don't expose ports by accident).
- Inside a container, `localhost` means *that container only*. The apps run in other containers and reach the collector through the Docker network (`otelcol:4318`), which arrives on the container's network interface, not on loopback. With the default, the port is open but nobody outside can connect: `connection refused` from the apps, while `docker compose ps` shows the collector as healthy.
- Fix (in `collector.yaml`): `endpoint: 0.0.0.0:4317` and `0.0.0.0:4318` = listen on all interfaces. Same for `health_check` (13133) and the self-telemetry Prometheus endpoint (8888).
- The mirror image on the client side: `OTEL_EXPORTER_OTLP_ENDPOINT` defaults to `http://localhost:4318`, which inside the app container is the app itself, not the collector. That's why Compose sets it to `http://otelcol:4318`.
- In K8s (Milestone 3) the same rule applies: the pod IP, not loopback, receives the traffic.

### gRPC on 4317 vs. HTTP on 4318
- OTLP has two transports: **gRPC** (port 4317, HTTP/2) and **HTTP/protobuf** (port 4318, plain HTTP/1.1 with paths `/v1/traces`, `/v1/metrics`, `/v1/logs`). Same data model, different wire.
- Defaults are **not the same across SDKs**:
  - **Java agent 2.x** → `http/protobuf` (changed from gRPC in agent 1.x; old blog posts are wrong now).
  - **Python** → `grpc`. The `opentelemetry-distro` does `os.environ.setdefault(OTEL_EXPORTER_OTLP_PROTOCOL, "grpc")` (checked in the built image).
- Consequence: pointing Python at `:4318` without setting the protocol sends gRPC to an HTTP port and fails with cryptic errors (or quietly drops data). That's why Compose sets `OTEL_EXPORTER_OTLP_PROTOCOL: http/protobuf` on **both** apps explicitly.
- Rule of thumb: always set endpoint **and** protocol together, and make the port match (4317 ↔ grpc, 4318 ↔ http/protobuf).
- With HTTP, `OTEL_EXPORTER_OTLP_ENDPOINT` is a *base* URL: the SDK appends `/v1/traces` etc. The per-signal variables (`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`) are used as-is, without that suffix.

### Logs: Java sends them by default, Python depends on the version
- **Java agent:** logs are on by default (`OTEL_LOGS_EXPORTER=otlp` is the default in 2.x). The agent instruments Logback/Log4j automatically, so `log.info(...)` in `PriceController` becomes an OTel log record with `trace_id`/`span_id` attached. Nothing to configure.
- **Python, what the guide says:** you need `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true`, otherwise no logs are sent. That was true for older SDKs, where the logging handler lived in the SDK and was opt-in because Python logs were experimental.
- **Python, what my versions do (SDK 1.46.1 / contrib 0.67b1):** that variable is **no longer supported**. The SDK only logs a warning if it's set: `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED is no longer supported. To export standard library logs, install opentelemetry-instrumentation-logging and unset ...`. The handler moved to the `opentelemetry-instrumentation-logging` package, which `opentelemetry-bootstrap -a install` already installed, and it's **on by default** (turn it off with `OTEL_PYTHON_LOG_AUTO_INSTRUMENTATION=false`).
- Takeaway: the underlying idea still holds (each language's SDK has its own maturity and defaults for logs), but the exact switch has changed. When a variable seems to do nothing, check the SDK startup logs (`docker compose logs py-app`) for deprecation warnings.
- To confirm: `py-app` logs should show up in Loki with `service_name="checkout-py"` with or without the variable.

## Gotchas

### Port 5000 already in use on macOS (hit it)
- Symptom: `docker compose up` → `ports are not available: ... listen tcp 0.0.0.0:5000: bind: address already in use`. The image builds fine; the container fails to start.
- Cause: macOS AirPlay Receiver (`ControlCenter` process) listens on ports 5000 and 7000.
- Diagnose: `lsof -nP -iTCP:5000 -sTCP:LISTEN`
- Fix: turn off System Settings → General → AirDrop & Handoff → AirPlay Receiver, or map another host port (`"5001:5000"`) and use `localhost:5001` from the host.
- Only the host side of `host:container` is affected; container-to-container traffic (collector, java-app) doesn't use host ports.

### Java agent: not in the image, injected at runtime
- The Dockerfile has no OTel at all. Compose adds it with a read-only volume (`./otel/opentelemetry-javaagent.jar` → `/otel/`) plus `JAVA_TOOL_OPTIONS=-javaagent:...`.
- The JVM reads `JAVA_TOOL_OPTIONS` at startup as extra flags, so `ENTRYPOINT` doesn't change. Check: `docker compose logs java-app | head` should show `Picked up JAVA_TOOL_OPTIONS`.
- This is the same mechanism the Operator uses in Milestone 3 (initContainer copies the jar into an `emptyDir` instead of a bind mount).
- Watch out: if the jar hasn't been downloaded before `docker compose up`, Docker creates an empty *directory* at that path and the JVM fails (`Error opening zip file or JAR manifest missing`).


---

# Milestone 2 · Processors, routing and logs

## Concepts

### Processor order
En un pipeline de telemetría con OTEL es buena práctica primero esclarecer un memory_limiter para evitar saturación de memoria y ahorrar recursos. Seguido a esto conviene aplicar filtros y sampleos, así nos aseguramos de tratar unicamente la data util. Después, es conveniente aplicar enmascaramiento a data sensible. Finalmente 

<!-- TODO: finish in your own words: why batch goes LAST, and the tail_sampling exception (gateway, not agent; loadbalancing by traceID) -->

## Measurements

### 2.1 Filter `svc-new` INFO logs (`./measure.sh 60 'otelcol_(receiver_accepted|exporter_sent)_log_records'`)

| | `receiver_accepted_log_records` (/s) | `exporter_sent_log_records{exporter="otlphttp/lgtm"}` (/s) |
|---|---|---|
| Without `filter/noisy-logs` | | |
| With `filter/noisy-logs` | | |

Expected: ≈ 10/s accepted in both; sent goes from ≈ 10/s to ≈ 5/s. In Loki, `{service_name="svc-new"}` only shows ERROR after the filter.

## Gotchas

### A receiver only feeds the signals it produces (hit it)
- Symptom: `validate` → `failed to create "prometheus/self" receiver for data type "logs": telemetry type is not supported`.
- Cause: I added `prometheus/self` to the `traces`, `metrics` **and** `logs` pipelines. A Prometheus scrape only produces **metrics**.
- Fix: `prometheus/self` only in `service.pipelines.metrics.receivers`; `traces` and `logs` keep `[otlp]`.
- Rule: each component's README has a "Supported pipeline types" table. `otlp` = all three; `prometheus` = metrics; `filelog` = logs. `validate` stops at the first error, so fixing one pipeline can reveal the next.

### Applying changes: `up -d --force-recreate`, not `restart`
- The collector reads `collector.yaml` only at startup.
- `docker compose restart` reuses the same container: it ignores changes to `docker-compose.yaml` (new volumes, ports), and with editors that save by replacing the file, a single-file bind mount can keep the old `collector.yaml`.
- Workflow: `validate` → `docker compose up -d --force-recreate otelcol` → `docker compose logs --tail 20 otelcol`. For app code: `docker compose up -d --build py-app`.

### zsh doesn't split unquoted variables (hit it)
- Symptom: Loki empty, `tg-*` containers `Exited (1)`; `docker logs tg-new-info` → `unknown flag: --otlp-endpoint otelcol:4317 --otlp-insecure --duration 10m`.
- Cause: `common="--otlp-endpoint … --duration 10m"` + unquoted `$common`. bash splits it into separate flags; zsh (macOS default) passes it as **one** argument.
- Fix: an array, which works in both shells: `common=(--otlp-endpoint otelcol:4317 --otlp-insecure --duration 10m)` and `"${common[@]}"`.
- Lesson: after starting load generators, check `docker ps -a --filter name=tg-` before assuming the pipeline is wrong. "No data in the backend" can be a dead generator, not the collector.
