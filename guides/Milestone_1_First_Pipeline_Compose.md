# Milestone 1 · First pipeline with Docker Compose

> **Week 1** · Hands-on ≈ 4 h
> **Outcome:** two apps (Python and Java) auto-instrumented **without touching their logic**, sending traces, metrics and logs to **your** collector, which forwards them to `grafana/otel-lgtm` (the lab's backend: it plays the role of any observability vendor).

```
 py-app (Flask)  ──┐                                ┌──► Tempo      (traces)
  opentelemetry-   │  OTLP HTTP :4318               │
  instrument       ├──────────────►  YOUR COLLECTOR ┼──► Prometheus (metrics)
                   │                (contrib)       │
 java-app (Spring) ┘                  │ debug       └──► Loki       (logs)
  -javaagent                          ▼                  inside "lgtm"
                                   console               (Grafana :3000)
```

---

## 0. Before you start

| Requirement | How to check |
|---|---|
| Docker Desktop (or Colima) with ≥ 8 GB of RAM | `docker info \| grep -i memory` |
| Docker Compose v2 | `docker compose version` |
| `curl` and `jq` | `brew install jq` if missing |
| OTel basics ([official docs](https://opentelemetry.io/docs/concepts/)) | You should be able to explain what a *signal*, a *resource* and *OTLP* are |

**Versions.** Images change often. This lab uses a variable to pin them. Before you start, look up the latest stable collector version in the [opentelemetry-collector-contrib releases](https://github.com/open-telemetry/opentelemetry-collector-contrib/releases) and write it down in `NOTES.md`.

### Supporting material (optional)

- Free course [Getting Started with OpenTelemetry (LFS148)](https://training.linuxfoundation.org/training/getting-started-with-opentelemetry-lfs148/): modules "Why do we need OpenTelemetry?", "Overview of the OpenTelemetry Framework" and "Hands-on Lab".
- Docs → Concepts: [*Signals*](https://opentelemetry.io/docs/concepts/signals/) ([traces](https://opentelemetry.io/docs/concepts/signals/traces/), [metrics](https://opentelemetry.io/docs/concepts/signals/metrics/), [logs](https://opentelemetry.io/docs/concepts/signals/logs/)), [*Resource*](https://opentelemetry.io/docs/concepts/resources/), [*Context propagation*](https://opentelemetry.io/docs/concepts/context-propagation/), [*Semantic conventions*](https://opentelemetry.io/docs/concepts/semantic-conventions/) and [*OTLP*](https://opentelemetry.io/docs/specs/otlp/).
- Docs → Collector: [*Architecture*](https://opentelemetry.io/docs/collector/architecture/), [*Configuration*](https://opentelemetry.io/docs/collector/configuration/) and [*Deployment*](https://opentelemetry.io/docs/collector/deploy/) ([agent](https://opentelemetry.io/docs/collector/deploy/agent/) vs. [gateway](https://opentelemetry.io/docs/collector/deploy/gateway/)).
- [`grafana/otel-lgtm`](https://grafana.com/docs/opentelemetry/docker-lgtm/): the local backend used by the lab.

---

## 1. Your branch and file layout

The whole lab is built **inside this same repository**. `master` is only the starting point (guides + an empty `NOTES.md`): **do not commit to `master`**. Create your own practice branch and work there for all 4 milestones:

```bash
cd "$(git rev-parse --show-toplevel)"          # repo root, wherever you cloned it
git switch master && git pull
git switch -c practice/<your-username>          # e.g. practice/jdoe
```

Create the milestone directories and move into `01-compose/`:

```bash
mkdir -p 01-compose/apps/py-app 01-compose/apps/java-app 01-compose/otel
cd 01-compose
```

> `01-compose/` **does not exist on `master`**: you create it and it only lives on your branch. The same goes for `02-k8s/` and `03-gitops/` in the next milestones.
>
> In the guides, `cd "$(git rev-parse --show-toplevel)/…"` takes you to a repo folder regardless of where you cloned it. `NOTES.md` (at the root) already exists: it's your logbook and it is versioned on your branch.
>
> **From here on, unless stated otherwise, commands run inside `01-compose/`.** Paths such as `apps/py-app/app.py` are relative to that folder.

When you finish the milestone you'll have:

```
otel-lab/                           # root of this repo (on your branch)
├── CLAUDE.md
├── README.md
├── guides/                         # these guides (come from master)
├── NOTES.md
└── 01-compose/
    ├── .env
    ├── docker-compose.yaml
    ├── collector.yaml
    ├── otel/                       # the Java agent is downloaded here (not versioned)
    └── apps/
        ├── py-app/   (app.py, requirements.txt, Dockerfile)
        └── java-app/ (Spring Boot project + Dockerfile)
```

You don't need to create a `.gitignore`: the one at the repo root **comes from `master`** and already ignores everything the lab generates (the Java agent `01-compose/otel/*.jar`, Spring Initializr's `HELP.md`, `target/`, `__pycache__/`, the Milestone 2 logs and the Milestone 4 secrets). Check it:

```bash
cd "$(git rev-parse --show-toplevel)"
git check-ignore -v 01-compose/otel/opentelemetry-javaagent.jar   # prints the .gitignore rule that matches
cd 01-compose
```

> **Why it lives on `master`:** an ignore rule only applies while the `.gitignore` that holds it is checked out. When you `git switch master`, the files tracked on your branch disappear, but ignored files (the agent `.jar`, `HELP.md`, `target/`) **stay on disk**. If the rules only existed on your branch, `git status` on `master` would list them as untracked. If you need to ignore something else, add it to this root `.gitignore` on your branch, and propose it via PR to `master` if every practitioner will hit it.

---

## 2. Step 1: start the `grafana/otel-lgtm` backend (20 min)

Create `01-compose/.env` (you are inside `01-compose/`, so the file is `.env`):

```dotenv
# File: 01-compose/.env
# Pin concrete versions as soon as you confirm them (avoid "latest" day to day)
OTELCOL_VERSION=latest
LGTM_VERSION=latest
```

Create `01-compose/docker-compose.yaml` (initial version, backend only):

```yaml
# File: 01-compose/docker-compose.yaml
services:
  lgtm:
    image: grafana/otel-lgtm:${LGTM_VERSION}
    container_name: lgtm
    ports:
      - "3000:3000"   # Grafana (user/password: admin/admin)
    # NOTE: we do NOT publish lgtm's 4317/4318 on the host. YOUR collector will use those ports.
    # Inside the Compose network, lgtm still listens for OTLP on lgtm:4317 and lgtm:4318.
```

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
docker compose up -d lgtm
docker compose logs -f lgtm     # wait for "The OpenTelemetry collector and the Grafana LGTM stack are up and running"
```

Open <http://localhost:3000> (admin/admin). Under **Connections → Data sources** you should see Tempo, Prometheus and Loki.

> **Why not publish lgtm's 4317/4318:** the exercise requires **your** collector to sit between the apps and the backend. If lgtm publishes those ports, they clash with your collector's, and it would be easy to send data straight to the backend without noticing. `lgtm` ships its own internal collector. Think of it as an external vendor's ingestion endpoint.

---

## 3. Step 2: add YOUR collector (45 min)

Create `01-compose/collector.yaml`:

```yaml
# File: 01-compose/collector.yaml
# ───────── RECEIVERS: where data COMES IN ─────────
receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317     # since v0.104 the default is localhost: in Docker you must open it explicitly
      http:
        endpoint: 0.0.0.0:4318

# ───────── PROCESSORS: what is DONE to the data ─────────
processors:
  memory_limiter:                  # protects the collector from running out of memory (goes FIRST)
    check_interval: 1s
    limit_percentage: 80
    spike_limit_percentage: 20
  resource:                        # tags everything that passes through here
    attributes:
      - key: collector.name
        value: lab-collector
        action: upsert
  batch: {}                        # groups sends for efficiency (goes LAST)

# ───────── EXPORTERS: where data GOES OUT ─────────
exporters:
  otlphttp/lgtm:                   # "type/name": you can have several of the same type
    endpoint: http://lgtm:4318
  debug:
    verbosity: basic               # basic = 1 line per batch; detailed = full content

# ───────── EXTENSIONS: collector capabilities that don't touch data ─────────
extensions:
  health_check:
    endpoint: 0.0.0.0:13133

# ───────── SERVICE: what is ENABLED and how it's wired ─────────
service:
  extensions: [health_check]
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, resource, batch]
      exporters: [otlphttp/lgtm, debug]
    metrics:
      receivers: [otlp]
      processors: [memory_limiter, resource, batch]
      exporters: [otlphttp/lgtm, debug]
    logs:
      receivers: [otlp]
      processors: [memory_limiter, resource, batch]
      exporters: [otlphttp/lgtm, debug]
  telemetry:
    logs:
      level: info
    metrics:
      level: detailed
      readers:                     # collector's internal metrics on :8888/metrics (you'll use them in Milestone 2)
        - pull:
            exporter:
              prometheus:
                host: 0.0.0.0
                port: 8888
```

> **Golden rule:** a component you define but do **not** list in `service.pipelines` (or `service.extensions`) **does not run**. It's beginners' mistake #1.

Add the collector to `01-compose/docker-compose.yaml`, under `services:` (same indentation as `lgtm:`):

```yaml
# File: 01-compose/docker-compose.yaml · add under services:
  otelcol:
    image: otel/opentelemetry-collector-contrib:${OTELCOL_VERSION}
    container_name: otelcol
    command: ["--config=/etc/otelcol/config.yaml"]
    volumes:
      - ./collector.yaml:/etc/otelcol/config.yaml:ro
    ports:
      - "4317:4317"     # OTLP gRPC
      - "4318:4318"     # OTLP HTTP
      - "8888:8888"     # collector internal metrics
      - "13133:13133"   # health_check
    depends_on:
      - lgtm
```

Validate the configuration **before** starting (from `01-compose/`):

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
docker run --rm -v "$PWD/collector.yaml:/c.yaml:ro" \
  otel/opentelemetry-collector-contrib:latest validate --config=/c.yaml
# No output = valid config
docker compose up -d otelcol
curl -s localhost:13133 | jq      # {"status":"Server available", ...}
```

### Smoke test without apps (with `telemetrygen`)

```bash
docker run --rm --network 01-compose_default \
  ghcr.io/open-telemetry/opentelemetry-collector-contrib/telemetrygen:latest \
  traces --otlp-endpoint otelcol:4317 --otlp-insecure --traces 5 --service smoke
docker compose logs otelcol | tail -5     # the debug exporter should show "Traces ... spans: N"
```

> The network name is `<folder>_default`. Confirm it with `docker network ls`.

In Grafana, go to **Explore → Tempo → Search**, filter by `service.name = smoke` and you should see 5 traces.

---

## 4. Step 3a: auto-instrumented Python app (40 min)

The three files in this section go in `01-compose/apps/py-app/` (you created it in step 1). From `01-compose/`:

```bash
cd apps/py-app
```

`01-compose/apps/py-app/requirements.txt`:

```text
# File: 01-compose/apps/py-app/requirements.txt
flask==3.*
requests==2.*
```

`01-compose/apps/py-app/app.py`:

```python
# File: 01-compose/apps/py-app/app.py
import logging
import os
import random
import time

import requests
from flask import Flask, jsonify

logging.basicConfig(level=logging.INFO)   # without this, INFO isn't emitted (the default is WARNING)
log = logging.getLogger("py-app")

app = Flask(__name__)
JAVA_URL = os.getenv("JAVA_URL", "http://java-app:8080")


@app.get("/checkout")
def checkout():
    sku = random.choice(["A1", "B2", "C3"])
    # Call to another service: this is where CONTEXT PROPAGATION shows up (distributed trace)
    price = requests.get(f"{JAVA_URL}/price/{sku}", timeout=5).json()
    log.info("checkout ok sku=%s total=%s", sku, price["price"])
    return jsonify(sku=sku, price=price)


@app.get("/slow")
def slow():
    time.sleep(random.uniform(0.6, 1.5))
    log.warning("slow response")
    return "slow\n"


@app.get("/error")
def error():
    log.error("simulated payment failure")
    raise RuntimeError("simulated failure")


if __name__ == "__main__":
    # no debug/reloader: Flask's reloader breaks auto-instrumentation
    app.run(host="0.0.0.0", port=5000)
```

`01-compose/apps/py-app/Dockerfile`:

```dockerfile
# File: 01-compose/apps/py-app/Dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# --- The only "OTel" bit in the image (in Milestone 3 the Operator removes it) ---
RUN pip install --no-cache-dir opentelemetry-distro opentelemetry-exporter-otlp \
 && opentelemetry-bootstrap -a install     # detects flask/requests and installs their instrumentations
COPY app.py .
CMD ["opentelemetry-instrument", "python", "app.py"]
```

> `opentelemetry-bootstrap` checks which libraries are installed and adds their instrumentation. That's why it runs **after** installing `flask` and `requests`.
>
> **Logs:** `opentelemetry-bootstrap` also installs `opentelemetry-instrumentation-logging`, which attaches an OTLP handler to Python's `logging` module. Recent releases attach it by default, and `OTEL_LOGS_EXPORTER=otlp` makes the SDK send those records to the collector. **Don't set `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED`**, which older tutorials recommend: current SDKs no longer support it, and with it set to `true` the instrumentation skips its own handler, so **no logs are exported at all**. The app's startup output then shows two warnings: *"… is no longer supported"* and *"Skipping installation of LoggingHandler …"*.
>
> These `pip install` lines aren't pinned, so every `--build` can pull a newer SDK with different behavior. Write the installed versions in `NOTES.md` (`docker compose exec py-app pip list | grep opentelemetry`).

---

## 5. Step 3b: Java app (Spring Boot) with `-javaagent` (50 min)

Move into the Java app directory and generate the project with Spring Initializr:

```bash
cd "$(git rev-parse --show-toplevel)/01-compose/apps/java-app"
curl -s https://start.spring.io/starter.tgz \
  -d type=maven-project -d language=java -d javaVersion=21 \
  -d groupId=lab -d artifactId=java-app -d packageName=lab.javaapp \
  -d dependencies=web | tar -xzf -
```

> Initializr also generates a `HELP.md` and its own `.gitignore`. `HELP.md` is ignored by the root `.gitignore`, so it won't show up as a change on your branch or on `master`.

Stay inside `01-compose/apps/java-app/`. Create `01-compose/apps/java-app/src/main/java/lab/javaapp/PriceController.java`:

```java
// File: 01-compose/apps/java-app/src/main/java/lab/javaapp/PriceController.java
package lab.javaapp;

import java.util.Map;
import java.util.concurrent.ThreadLocalRandom;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.bind.annotation.*;

@RestController
public class PriceController {
    private static final Logger log = LoggerFactory.getLogger(PriceController.class);

    @GetMapping("/price/{sku}")
    public Map<String, Object> price(@PathVariable String sku) throws InterruptedException {
        Thread.sleep(ThreadLocalRandom.current().nextInt(20, 120));
        double price = ThreadLocalRandom.current().nextDouble(10, 500);
        log.info("price computed sku={} price={}", sku, price);
        return Map.of("sku", sku, "price", Math.round(price * 100) / 100.0);
    }
}
```

`01-compose/apps/java-app/Dockerfile` (**the image does NOT include the agent**: it's mounted at runtime, just like the Operator will do):

```dockerfile
# File: 01-compose/apps/java-app/Dockerfile
FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY . .
RUN mvn -q -DskipTests package

FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --from=build /src/target/*.jar app.jar
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
```

Go back to `01-compose/` and download the agent:

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
curl -sL -o otel/opentelemetry-javaagent.jar \
  https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/latest/download/opentelemetry-javaagent.jar
```

---

## 6. Step 4: `OTEL_*` variables and the full Compose file (30 min)

Add the apps to `01-compose/docker-compose.yaml`, under `services:` (from here on, commands run in `01-compose/`):

```yaml
# File: 01-compose/docker-compose.yaml · add under services:
  py-app:
    build: ./apps/py-app
    container_name: py-app
    ports: ["5000:5000"]
    environment:
      OTEL_SERVICE_NAME: checkout-py
      OTEL_RESOURCE_ATTRIBUTES: deployment.environment.name=dev,team=payments,service.version=1.0.0
      OTEL_EXPORTER_OTLP_ENDPOINT: http://otelcol:4318
      OTEL_EXPORTER_OTLP_PROTOCOL: http/protobuf     # explicit: avoids surprises between gRPC (4317) and HTTP (4318)
      OTEL_TRACES_EXPORTER: otlp
      OTEL_METRICS_EXPORTER: otlp
      OTEL_LOGS_EXPORTER: otlp
      OTEL_METRIC_EXPORT_INTERVAL: "10000"                         # 10 s to see metrics quickly in the lab
      JAVA_URL: http://java-app:8080
    depends_on: [otelcol, java-app]

  java-app:
    build: ./apps/java-app
    container_name: java-app
    ports: ["8080:8080"]
    volumes:
      - ./otel/opentelemetry-javaagent.jar:/otel/opentelemetry-javaagent.jar:ro
    environment:
      JAVA_TOOL_OPTIONS: -javaagent:/otel/opentelemetry-javaagent.jar   # the JVM picks it up: no ENTRYPOINT change
      OTEL_SERVICE_NAME: pricing-java
      OTEL_RESOURCE_ATTRIBUTES: deployment.environment.name=dev,team=pricing,service.version=1.0.0
      OTEL_EXPORTER_OTLP_ENDPOINT: http://otelcol:4318
      OTEL_EXPORTER_OTLP_PROTOCOL: http/protobuf
      OTEL_LOGS_EXPORTER: otlp
      OTEL_METRIC_EXPORT_INTERVAL: "10000"
    depends_on: [otelcol]
```

| Variable | What it does | What happens if missing |
|---|---|---|
| `OTEL_SERVICE_NAME` | Service name (`service.name`) | Shows up as `unknown_service:java` and you can't find it |
| `OTEL_RESOURCE_ATTRIBUTES` | *Resource* attributes (env, team, version) | You can't filter or route by environment (you'll do that in Milestone 2) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Where data is sent | Goes to `localhost`, which inside the container is not the collector |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `grpc` (4317) or `http/protobuf` (4318) | Port/protocol mismatch: fails silently or with cryptic errors |

> In the current semantic conventions the environment attribute is `deployment.environment.name`. You'll see `deployment.environment` in older blog posts.

Bring everything up and generate traffic. `up -d --build` builds the two app images and starts every service in the file; services that are already running and unchanged (`lgtm`, `otelcol`) are left alone:

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
docker compose up -d --build
docker compose ps        # all 4 services "running"

# Traffic for ~2 min (leave it running in another terminal)
for i in $(seq 1 200); do
  curl -s localhost:5000/checkout >/dev/null
  (( i % 10 == 0 )) && curl -s localhost:5000/slow  >/dev/null
  (( i % 15 == 0 )) && curl -s localhost:5000/error >/dev/null
  sleep 0.5
done
```

---

## 7. Step 5: the `debug` exporter (15 min)

```bash
docker compose logs -f otelcol
```

You'll see lines like `Traces {"resource spans": 2, "spans": 7}`. To see the **full content**, switch to `verbosity: detailed` in `01-compose/collector.yaml`, recreate the collector and inspect a span:

```bash
docker compose up -d --force-recreate otelcol   # the collector only reads its config at startup
docker compose logs -f otelcol
```

> **Why `--force-recreate` and not `restart`:** `docker compose restart` reuses the existing container, so it ignores any change you made to `docker-compose.yaml` (volumes, ports, environment). Also, many editors save by replacing the file, and a single-file bind mount (`./collector.yaml:/etc/otelcol/config.yaml`) can keep pointing at the old version. Recreating the container avoids both surprises. You'll use this command every time you change `collector.yaml`.

Identify:

- `Resource attributes`: `service.name`, `deployment.environment.name`, `team`, `collector.name` (added by your `resource` processor), `telemetry.sdk.language`.
- `Span`: `Trace ID`, `Parent ID`, `Name` (`GET /checkout`), `Kind` (`Server` or `Client`) and `Status`.
- Span attributes (`http.request.method`, `http.response.status_code`, `url.path`…) follow the *semantic conventions*.

Switch back to `basic` when done: `detailed` is very noisy.

---

## 8. Verification in Grafana (30 min)

| Signal | Where | What to look for |
|---|---|---|
| **Traces** | Explore → **Tempo** → Search, `service.name = checkout-py` | A `/checkout` trace spanning **two services** (`checkout-py` → `pricing-java`). That proves context propagation (`traceparent`). The `/error` ones show up in red. |
| **Metrics** | Explore → **Prometheus** → metric browser | `http_server_request_duration_seconds_*` (or similar), with the `service_name` label. Example: `histogram_quantile(0.95, sum by (le, service_name) (rate(http_server_request_duration_seconds_bucket[5m])))` |
| **Logs** | Explore → **Loki**, `{service_name="checkout-py"}` | `checkout ok sku=...`, `simulated payment failure`. Open a log line: it has a `trace_id`. Use the **"Tempo"** link to jump to the trace. |

> Exact metric names depend on the instrumentation version and on how Prometheus translates dots to underscores. Use the *metric browser* rather than memorizing names.

---

## 9. Common problems

| Symptom | Likely cause | Fix |
|---|---|---|
| The collector starts and crashes | YAML error or unknown component | `validate --config` and `docker compose logs otelcol` |
| Apps don't reach the collector | `localhost` endpoint or crossed port/protocol | Check `OTEL_EXPORTER_OTLP_ENDPOINT` and `PROTOCOL` |
| `connection refused` from the app | The collector listens on `localhost` inside the container | `endpoint: 0.0.0.0:4318` in the receiver |
| Python sends traces but no logs | `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true` with a recent SDK (startup warning *"Skipping installation of LoggingHandler"*), `OTEL_LOGS_EXPORTER` missing, or logger level | Remove the variable and `docker compose up -d --force-recreate py-app`; set `OTEL_LOGS_EXPORTER: otlp` and `logging.basicConfig(level=INFO)` |
| Python trace without the Java span | `requests` isn't instrumented | Make sure `opentelemetry-bootstrap` ran **after** installing `requests` |
| `unknown_service` in Grafana | Missing `OTEL_SERVICE_NAME` | Set it |
| The collector reports `Exporting failed` | lgtm still starting | Wait and check lgtm's logs; `retry_on_failure` recovers on its own |
| A change to `collector.yaml` or `docker-compose.yaml` has no effect | The container wasn't recreated (`restart` doesn't reapply Compose changes) | `docker compose up -d --force-recreate otelcol` |
| `HELP.md` or the agent `.jar` show up in `git status` | You're on a branch without the root `.gitignore` | Make sure your branch includes the `.gitignore` from `master` (`git checkout master -- .gitignore`) |

---

## 10. You've got it if… ✅

- [ ] You see **traces** (Tempo), **metrics** (Prometheus) and **logs** (Loki) from both apps in Grafana.
- [ ] You see a distributed trace `checkout-py → pricing-java` and can jump from a log to its trace.
- [ ] You can explain, without looking, what each section of `collector.yaml` does: `receivers`, `processors`, `exporters`, `extensions` and `service.pipelines`, and why a component that is defined but not listed does nothing.
- [ ] You can explain the difference between a *resource* attribute and a *span* attribute.
- [ ] You know what you'd change to send everything to another vendor (Datadog, New Relic, Honeycomb…): only the exporter. The apps are untouched.

## 11. For `NOTES.md`

- Versions used (collector, Java agent, Python).
- The `0.0.0.0` vs. `localhost` gotcha in receivers.
- gRPC 4317 vs. HTTP 4318 and which default each SDK uses.
- That Python needs logs enabled explicitly (`OTEL_LOGS_EXPORTER=otlp`) and Java doesn't, and how its log setup changed between SDK versions.

## 12. Cleanup and commit

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
docker compose down          # keeps the built images for Milestone 2 (it starts again with "docker compose up -d")
cd "$(git rev-parse --show-toplevel)"
git status --short           # no .jar, HELP.md or target/ in the list: the root .gitignore covers them
git add . && git commit -m "Milestone 1: first pipeline with Docker Compose"
```

**Next:** [Milestone 2 · Processors, routing and logs](Milestone_2_Processors_Routing_Logs.md)
