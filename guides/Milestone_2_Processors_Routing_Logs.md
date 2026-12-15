# Milestone 2 · Processors, filtering, PII, multi-backend and log patterns

> **Week 2** · Hands-on ≈ 5 h · **The heart of the collector**
> **Builds on:** the [Milestone 1](Milestone_1_First_Pipeline_Compose.md) lab running in `01-compose/`, on your practice branch.
> **Outcome:** a collector that (1) filters ~50 % of the volume without losing errors, (2) masks PII, (3) sends to **two backends** with different rules and survives one of them going down, and (4) feeds log pattern detection.

```
                 ┌──────────────────────── COLLECTOR ─────────────────────────┐
 apps + ──OTLP──►│ memory_limiter → filter → transform/redaction (PII)        │
 telemetrygen    │   → tail_sampling → batch → [routing connector] ──┬────────┼─► lgtm   (prod)
                 │                                                   └────────┼─► Jaeger (prod + dev)
 legacy.log ─────►│ filelog (json_parser) ───────────────────────────────────┼─► Loki → Patterns
 :8888 (self) ───►│ prometheus/self  (the collector's own metrics) ──────────┼─► Prometheus
                 └────────────────────────────────────────────────────────────┘
```

Work **in blocks**: add one piece, validate, measure and write it down in `NOTES.md`. Don't paste the full config all at once. At the end of the guide there's a [full reference config](#9-full-reference-config) to compare against.

### Supporting material (optional)

- Component READMEs: [`memory_limiter`](https://github.com/open-telemetry/opentelemetry-collector/tree/main/processor/memorylimiterprocessor) and [`batch`](https://github.com/open-telemetry/opentelemetry-collector/tree/main/processor/batchprocessor) (*core* repo); in contrib, [`filter`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/filterprocessor), [`transform`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/transformprocessor), [`attributes`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/attributesprocessor), [`redaction`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/redactionprocessor), [`probabilistic_sampler`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/probabilisticsamplerprocessor), [`tail_sampling`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor), [`routing` connector](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/connector/routingconnector) and [`filelog`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/receiver/filelogreceiver).
- OTTL: [README](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/pkg/ottl), [grammar (LANGUAGE.md)](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/pkg/ottl/LANGUAGE.md), [function catalog (ottlfuncs)](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/pkg/ottl/ottlfuncs) and [Transforming telemetry](https://opentelemetry.io/docs/collector/transforming-telemetry/) in the docs.
- [Routing Connector (SigNoz guide)](https://signoz.io/docs/opentelemetry-collection-agents/opentelemetry-collector/routing-connector/) and [multi-backend export from a collector (OneUptime)](https://oneuptime.com/blog/post/2026-02-06-multi-backend-export-opentelemetry-collector/view).
- [Log patterns in Grafana (Logs Drilldown)](https://grafana.com/docs/grafana/latest/visualizations/simplified-exploration/logs/patterns/).
- Book [*Learning OpenTelemetry*](https://www.oreilly.com/library/view/learning-opentelemetry/9781098147174/) (O'Reilly, 2024): the chapter on the Collector and pipelines.

---

## 0. Setup (20 min)

This whole milestone happens in `01-compose/`, the directory you created in Milestone 1 on your branch. Move into it (commands assume you're there):

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
git branch --show-current      # must be your practice/<your-username> branch, not master
```

Milestone 1 ended with `docker compose down`, so the stack is stopped. You'll start it at the end of this setup (0.5), once Jaeger and the self-scrape are in place.

### 0.1 Jaeger as a second vendor

In `01-compose/docker-compose.yaml`, under `services:`:

```yaml
# File: 01-compose/docker-compose.yaml · add under services:
  jaeger:
    image: jaegertracing/jaeger:latest     # Jaeger v2 (built on top of the OTel collector). Pin the version.
    container_name: jaeger
    ports:
      - "16686:16686"                       # UI
    # Receives OTLP on jaeger:4317 / jaeger:4318 inside the Compose network
```

### 0.2 The collector's own metrics into Prometheus

In Milestone 1 you exposed `:8888/metrics`. Now make the collector **scrape itself** and send those metrics to lgtm so you can chart them. In `01-compose/collector.yaml`:

```yaml
# File: 01-compose/collector.yaml · add under receivers:
receivers:
  prometheus/self:
    config:
      scrape_configs:
        - job_name: otelcol
          scrape_interval: 10s
          static_configs:
            - targets: ["localhost:8888"]
# …and in service.pipelines.metrics.receivers: [otlp, prometheus/self]
```

### 0.3 A script to measure

Create `01-compose/measure.sh`. It takes a "snapshot" of the internal counters, waits N seconds and shows the difference:

```bash
#!/usr/bin/env bash
# File: 01-compose/measure.sh
# usage: ./measure.sh 60 'otelcol_(receiver_accepted|exporter_sent)_(spans|log_records)'
SECS=${1:-60}; PATTERN=${2:-'otelcol_(receiver_accepted|exporter_sent|processor_(incoming|outgoing)_items)'}
snap() { curl -s localhost:8888/metrics | grep -E "^($PATTERN)" | sort; }
snap > /tmp/m0; sleep "$SECS"; snap > /tmp/m1
join -j1 <(awk '{print $1" "$2}' /tmp/m0) <(awk '{print $1" "$2}' /tmp/m1) \
  | awk -v s="$SECS" '{d=$3-$2; if (d>0) printf "%-110s %10.0f  (%.1f/s)\n", $1, d, d/s}'
```

```bash
chmod +x measure.sh
```

> Exact names vary by version (e.g. the `_total` suffix). If the `grep` finds nothing, run `curl -s localhost:8888/metrics | grep ^otelcol_ | cut -d'{' -f1 | sort -u` and adjust the pattern.

### 0.4 How to apply a change

You'll do this after every block.

The collector reads `collector.yaml` **only at startup**, and Compose only applies changes to `docker-compose.yaml` when it **recreates** a container. So every time this guide says "apply the change", run from `01-compose/`:

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
# 1. Validate the config (no output = valid)
docker run --rm -v "$PWD/collector.yaml:/c.yaml:ro" \
  otel/opentelemetry-collector-contrib:latest validate --config=/c.yaml
# 2. Recreate the collector so it picks up collector.yaml and any docker-compose.yaml change
docker compose up -d --force-recreate otelcol
# 3. Check it started cleanly
docker compose logs --tail 20 otelcol
curl -s localhost:13133 | jq .status       # "Server available"
```

| What you changed | Command |
|---|---|
| `collector.yaml` | `docker compose up -d --force-recreate otelcol` (after validating) |
| `otelcol` in `docker-compose.yaml` (volumes, ports) | `docker compose up -d --force-recreate otelcol` |
| `lgtm` in `docker-compose.yaml` (e.g. `LOKI_EXTRA_ARGS`) | `docker compose up -d --force-recreate lgtm` (wipes lgtm's data: it has no volume) |
| A new service in `docker-compose.yaml` (e.g. `jaeger`) | `docker compose up -d <service>` |
| App code (`apps/py-app/app.py`) | `docker compose up -d --build py-app` |

> `docker compose restart otelcol` is **not** enough: it reuses the container, ignores changes to `docker-compose.yaml` and, with editors that save by replacing the file, may keep reading the old `collector.yaml`.

### 0.5 Start the stack

First, turn on Loki's **pattern ingester**, which section 5.3 needs. Loki 3.x ships with it disabled, and `grafana/otel-lgtm` doesn't enable it, so the Patterns tab would stay empty. The image passes `LOKI_EXTRA_ARGS` straight to Loki. In `01-compose/docker-compose.yaml`, in the existing `lgtm` service:

```yaml
# File: 01-compose/docker-compose.yaml · add under services.lgtm:
    environment:
      LOKI_EXTRA_ARGS: "-pattern-ingester.enabled=true"   # Drain-based log patterns (Drilldown → Logs → Patterns)
```

Then start everything:

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
docker compose up -d              # lgtm, otelcol (with prometheus/self), py-app, java-app and the new jaeger
docker compose ps                 # 5 services "running"
curl -s localhost:13133 | jq .status
```

Open Jaeger at <http://localhost:16686>. In Grafana (**Explore → Prometheus**) the `otelcol_*` metrics should show up after ~30 s: that's `prometheus/self` working.

---

## 1. Processor order (15 min, applied theory)

Recommended order inside a pipeline:

```
memory_limiter → (filter / sampling) → (transform / attributes / redaction) → batch
```

| Position | Why |
|---|---|
| `memory_limiter` **first** | If the collector is saturated, it rejects data **at the entrance** (applying *backpressure* to the client) before spending CPU and memory processing it. Placed later, resources have already been spent. |
| `filter` and sampling **early** | What you're going to drop shouldn't go through expensive transformations. Less data = less CPU in later steps. |
| PII **before exporting** | It must apply to everything that leaves. If you filter first, you mask less data. |
| `batch` **last** | Groups right before the exporter. If placed earlier, other processors would break or rebuild the batches. |

> **Important exception:** `tail_sampling` needs to see **all** spans of a trace. In an agent → gateway topology it goes in the **gateway**, never in the agent. You'll see this in Milestone 3.

Write this order in `NOTES.md` in your own words. You should be able to explain it without looking.

---

## 2. Filtering 50 % (1 h 30 min)

### 2.1 Logs: drop DEBUG/INFO from a "new" service

Scenario: a newly onboarded service (`svc-new`) is very noisy. The goal is to reduce volume (and cost) without losing the ability to diagnose problems.

```yaml
# File: 01-compose/collector.yaml · add under processors:
processors:
  filter/noisy-logs:
    error_mode: ignore
    logs:
      log_record:
        # Each OTTL condition that evaluates to TRUE => the log is DROPPED
        - 'resource.attributes["service.name"] == "svc-new" and severity_number < SEVERITY_NUMBER_WARN'
```

Logs pipeline in `01-compose/collector.yaml` (`service.pipelines.logs`): `processors: [memory_limiter, filter/noisy-logs, batch]`. **Don't apply it yet**: first you'll measure without the filter.

Generate controlled load (in another terminal). There are 3 generators totaling 10 logs/s, and 5 of them (50 %) are INFO from `svc-new`:

```bash
NET=01-compose_default
TG=ghcr.io/open-telemetry/opentelemetry-collector-contrib/telemetrygen:latest
common=(--otlp-endpoint otelcol:4317 --otlp-insecure --duration 10m)   # an array: works in zsh and bash

docker run -d --name tg-new-info  --network $NET $TG logs "${common[@]}" --rate 5 \
  --service svc-new --severity-text INFO --severity-number 9 --body "routine event"
docker run -d --name tg-new-error --network $NET $TG logs "${common[@]}" --rate 1 \
  --service svc-new --severity-text ERROR --severity-number 17 --body "reconciliation failed"
docker run -d --name tg-legacy    --network $NET $TG logs "${common[@]}" --rate 4 \
  --service svc-legacy --severity-text INFO --severity-number 9 --body "legacy operation"

docker ps -a --filter name=tg-     # all 3 must be "Up"; "Exited" means they failed (see below)
```

> **Why an array and `"${common[@]}"`:** with `common="--otlp-endpoint … --duration 10m"` and an unquoted `$common`, bash splits the string into separate flags, but **zsh (the macOS default) doesn't**: telemetrygen receives the whole string as one argument, fails with `unknown flag: --otlp-endpoint otelcol:4317 --otlp-insecure --duration 10m` and the container exits right away. An array expands to one argument per element in both shells.
>
> If a generator shows `Exited`, read its error with `docker logs tg-new-info 2>&1 | grep -i error`, remove it with `docker rm -f tg-new-info tg-new-error tg-legacy` and run it again. `telemetrygen` flags also change between versions: if one is rejected, check `docker run --rm $TG logs --help`.

**Measure before and after** (from `01-compose/`):

1. **Without the filter:** comment out `filter/noisy-logs` in the logs pipeline of `collector.yaml` and apply the change:
   ```bash
   docker compose up -d --force-recreate otelcol
   ./measure.sh 60 'otelcol_(receiver_accepted|exporter_sent)_log_records'
   ```
2. **With the filter:** uncomment it, validate and apply again ([0.4](#04-how-to-apply-a-change)), then measure:
   ```bash
   docker compose up -d --force-recreate otelcol
   ./measure.sh 60 'otelcol_(receiver_accepted|exporter_sent)_log_records'
   ```

Expected: `receiver_accepted_log_records` ≈ 10/s in both measurements, and `exporter_sent_log_records{exporter="otlphttp/lgtm"}` goes from ≈ 10/s to ≈ 5/s.

In Loki, check that `{service_name="svc-new"}` now only shows ERROR.

```bash
docker rm -f tg-new-info tg-new-error tg-legacy
```

### 2.2 Traces: probabilistic vs. tail sampling

Trace load (≈ 12 traces/s): 10 normal, 1 with an error and 1 slow. The variables are defined again in case you're in a new terminal:

```bash
NET=01-compose_default
TG=ghcr.io/open-telemetry/opentelemetry-collector-contrib/telemetrygen:latest
common=(--otlp-endpoint otelcol:4317 --otlp-insecure --duration 10m)
docker run -d --name tg-normal --network $NET $TG traces "${common[@]}" --rate 10 \
  --service checkout --span-duration 50ms --otlp-attributes 'deployment.environment.name="dev"'
docker run -d --name tg-error  --network $NET $TG traces "${common[@]}" --rate 1 \
  --service checkout --status-code Error  --otlp-attributes 'deployment.environment.name="prod"'
docker run -d --name tg-slow   --network $NET $TG traces "${common[@]}" --rate 1 \
  --service checkout --span-duration 800ms --otlp-attributes 'deployment.environment.name="prod"'

docker ps -a --filter name=tg-     # all 3 must be "Up"
```

**Experiment A: `probabilistic_sampler` at 50 %.**

```yaml
# File: 01-compose/collector.yaml · add under processors:
processors:
  probabilistic_sampler:
    sampling_percentage: 50
```

Traces pipeline in `01-compose/collector.yaml`: `[memory_limiter, probabilistic_sampler, batch]`. Validate and apply the change (`docker compose up -d --force-recreate otelcol`), measure with `./measure.sh 60 'otelcol_(receiver_accepted|exporter_sent)_spans'`, then search Tempo for traces with `status = error`. **You lost ~50 % of the errors.** That's why a probabilistic sampler alone isn't enough.

**Experiment B: `tail_sampling`**, which keeps what matters:

```yaml
# File: 01-compose/collector.yaml · add under processors:
processors:
  tail_sampling:
    decision_wait: 10s          # how long to wait for the full trace before deciding
    num_traces: 50000           # traces held in memory (size it: it's pure memory)
    policies:                   # all are evaluated; if ANY says "sample", the trace is kept
      - name: errors
        type: status_code
        status_code: { status_codes: [ERROR] }
      - name: slow
        type: latency
        latency: { threshold_ms: 500 }
      - name: rest-50
        type: probabilistic
        probabilistic: { sampling_percentage: 50 }
```

Traces pipeline: `[memory_limiter, tail_sampling, batch]` (remove `probabilistic_sampler` from it). **Don't combine both samplers**: the probabilistic one would drop errors before tail sampling sees them. Validate, apply (`docker compose up -d --force-recreate otelcol`) and measure again.

Expected: ≈ 12 traces/s in and ≈ 7 out (1 error + 1 slow + ~5 normal). In Tempo, **100 %** of the error traces are still there.

Tail sampling exposes its own metrics, e.g. `otelcol_processor_tail_sampling_count_traces_sampled`, with `policy` and `sampled` labels. Use them to explain which policy decided each trace.

> **To review:** "Where does tail sampling go?" In the gateway, because it needs all spans of a trace on **the same replica**. With several replicas you need the `loadbalancing` exporter with `routing_key: traceID` (Milestone 3).

Leave the 3 trace generators running: you'll use them in section 4.

---

## 3. PII: mask email, card number and tax ID (1 h)

### 3.1 Generate "fake" PII from the app

Add to `01-compose/apps/py-app/app.py`, **before** the `if __name__ == "__main__":` block (routes registered after `app.run()` never exist):

```python
# File: 01-compose/apps/py-app/app.py · add before if __name__ == "__main__":
@app.get("/payment")
def payment():
    # tax_id uses the Mexican RFC format; adapt the regex in 3.2 to your country's ID format
    email, card, tax_id = "john.doe@example.com", "4111 1111 1111 1111", "PEPJ800101AB1"
    try:  # span attribute (the OTel API is available thanks to auto-instrumentation)
        from opentelemetry import trace
        span = trace.get_current_span()
        span.set_attribute("user.email", email)
        span.set_attribute("payment.card", card)
    except ImportError:
        pass
    log.info("payment accepted customer=%s card=%s tax_id=%s", email, card, tax_id)
    return "ok\n"
```

Rebuild and recreate only `py-app` (the code is baked into the image, so a `restart` would keep running the old code):

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
docker compose up -d --build py-app
for i in $(seq 1 20); do curl -s localhost:5000/payment >/dev/null; done
```

**First** check that the PII does show up in Loki (`{service_name="checkout-py"} |= "payment accepted"`) and in the Tempo span. That way you know your test is valid.

### 3.2 `transform` with OTTL (logs and spans)

Regex **without backslashes** (`[0-9]`, `[.]`) to avoid escaping problems between YAML and OTTL:

```yaml
# File: 01-compose/collector.yaml · add under processors:
processors:
  transform/pii:
    error_mode: ignore
    log_statements:
      - context: log
        statements:
          - replace_pattern(body, "[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+[.][a-zA-Z]{2,}", "[EMAIL]")
          - replace_pattern(body, "[0-9]{4}[ -]?[0-9]{4}[ -]?[0-9]{4}[ -]?[0-9]{4}", "[CARD]")
          - replace_pattern(body, "[A-ZÑ&]{3,4}[0-9]{6}[A-Z0-9]{3}", "[TAX_ID]")
    trace_statements:
      - context: span
        statements:
          - replace_all_patterns(attributes, "value", "[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+[.][a-zA-Z]{2,}", "[EMAIL]")
```

### 3.3 `redaction` (blocklist over span attributes)

```yaml
# File: 01-compose/collector.yaml · add under processors:
processors:
  redaction:
    allow_all_keys: true            # don't delete keys; only mask VALUES that match
    blocked_values:
      - "[0-9]{4}[ -]?[0-9]{4}[ -]?[0-9]{4}[ -]?[0-9]{4}"   # card
    summary: info                   # adds redaction.* attributes describing what was masked
```

Pipelines in `01-compose/collector.yaml`:
- traces: `[memory_limiter, transform/pii, redaction, tail_sampling, batch]`
- logs: `[memory_limiter, filter/noisy-logs, transform/pii, batch]`

Validate and apply the change, then repeat the 20 calls to `/payment`:

```bash
docker compose up -d --force-recreate otelcol
for i in $(seq 1 20); do curl -s localhost:5000/payment >/dev/null; done
```

Only data sent **after** the collector was recreated is masked. Loki should show `customer=[EMAIL] card=[CARD] tax_id=[TAX_ID]`. Tempo should show `user.email=[EMAIL]` and `payment.card=****`.

| | `transform` (OTTL) | `redaction` |
|---|---|---|
| Approach | Explicit rules: "replace this pattern here" | Policy: list of allowed keys and blocked values |
| Strong at | Log bodies and precise transformations | Span attributes, strict *allowlist* (`allow_all_keys: false`) |
| Risk | Forgetting a field | Breaking useful data if the *allowlist* is too strict |

> **Why in the collector and not in the backend:** once the data leaves your network for an external vendor, the exposure has already happened. Also, the collector is a single point that applies the rule **the same way for every backend**, regardless of vendor.

---

## 4. Multi-backend with the `routing` connector (1 h)

Exercise rule: traces with `deployment.environment.name = prod` go to **lgtm and Jaeger**; everything else (dev) goes **only to Jaeger**.

A *connector* is an exporter of one pipeline and a receiver of another at the same time. In `01-compose/collector.yaml`, add the `connectors:` section, add `otlp/jaeger` and the queue/retry settings to `exporters:`, and **replace** the `traces` pipeline with the three below (leave `metrics` and `logs` as they are):

```yaml
# File: 01-compose/collector.yaml · add connectors:, update exporters: and service.pipelines.traces
connectors:
  routing:
    default_pipelines: [traces/jaeger]          # anything that doesn't match a rule
    error_mode: ignore
    table:
      - statement: route() where attributes["deployment.environment.name"] == "prod"   # resource context by default
        pipelines: [traces/lgtm, traces/jaeger]

exporters:
  otlp/jaeger:
    endpoint: jaeger:4317
    tls: { insecure: true }
    sending_queue: { enabled: true, queue_size: 5000 }
    retry_on_failure: { enabled: true, initial_interval: 5s, max_interval: 30s, max_elapsed_time: 300s }
  otlphttp/lgtm:
    endpoint: http://lgtm:4318
    sending_queue: { enabled: true, queue_size: 5000 }
    retry_on_failure: { enabled: true }

service:
  pipelines:
    traces:                       # entry pipeline: processes ONCE
      receivers: [otlp]
      processors: [memory_limiter, transform/pii, redaction, tail_sampling, batch]
      exporters: [routing]
    traces/lgtm:
      receivers: [routing]
      exporters: [otlphttp/lgtm]
    traces/jaeger:
      receivers: [routing]
      exporters: [otlp/jaeger]
```

> The routing connector syntax has evolved (`statement` vs. `condition`, and the `context` field). If `validate` fails, check the `routingconnector` README for your version.

Make sure Jaeger is running (you started it in 0.5), then validate and apply:

```bash
docker compose up -d jaeger                       # no-op if it's already running
docker compose up -d --force-recreate otelcol
docker compose logs --tail 20 otelcol             # no "connection refused" to jaeger:4317
```

**Verify:**
- Jaeger (<http://localhost:16686>) shows both `dev` and `prod` traces.
- In Tempo, `{ resource.deployment.environment.name = "dev" }` returns **no** new results and `"prod"` does.

### 4.1 Resilience: shut down a backend

```bash
docker compose stop jaeger
./measure.sh 60 'otelcol_exporter_(sent_spans|send_failed_spans|queue_size|queue_capacity)'
```

Expected:
- `exporter_sent_spans{exporter="otlphttp/lgtm"}` **keeps growing**: lgtm is unaffected.
- `exporter_queue_size{exporter="otlp/jaeger"}` **grows**.
- Once `max_elapsed_time` runs out, `send_failed_spans` appears (lost data).

```bash
docker compose start jaeger      # the queue drains; watch queue_size go back to 0
```

Extra experiment: disable `sending_queue` on `otlp/jaeger` and repeat. Write down what changes. Then read about the `file_storage` extension (a persistent on-disk queue, so you don't lose data if the collector restarts) and note when you'd use it.

```bash
docker rm -f tg-normal tg-error tg-slow
```

---

## 5. Logs and patterns (1 h 15 min)

### 5.1 File-based "legacy" log generator

Create `01-compose/loggen.py` (runs on your machine, no dependencies, writes to `01-compose/logs/`):

```python
# File: 01-compose/loggen.py
import datetime, json, random, sys, time, uuid

INCIDENT = "--incident" in sys.argv
BASE = [
    ("INFO", "user {u} logged in from {ip}"),
    ("INFO", "order {o} created by user {u} amount={m}"),
    ("INFO", "payment {o} authorized in {ms} ms"),
    ("WARN", "retrying inventory lookup order={o} attempt={n}"),
]
NEW = ("ERROR", "timeout connecting to bank-provider order={o} attempt={n}")

with open("logs/legacy.log", "a", buffering=1) as f:
    while True:
        lvl, tpl = NEW if INCIDENT and random.random() < 0.3 else random.choice(BASE)
        msg = tpl.format(u=random.randint(1000, 9999), ip=f"10.0.{random.randint(0,255)}.{random.randint(1,254)}",
                         o=uuid.uuid4().hex[:8], m=round(random.uniform(10, 900), 2),
                         ms=random.randint(20, 400), n=random.randint(1, 3))
        f.write(json.dumps({"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                            "level": lvl, "msg": msg}) + "\n")
        time.sleep(0.05)
```

From `01-compose/` (`01-compose/logs/` is already ignored by the root `.gitignore`):

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
mkdir -p logs
python3 loggen.py &     # baseline (leave it running in this terminal)
```

### 5.2 `filelog` with JSON parsing

Mount the folder into the collector, in `01-compose/docker-compose.yaml` under `otelcol.volumes` (below the `collector.yaml` mount):

```yaml
# File: 01-compose/docker-compose.yaml · add under services.otelcol.volumes:
      - ./logs:/var/log/lab:ro
```

Add the receiver to `01-compose/collector.yaml`:

```yaml
# File: 01-compose/collector.yaml · add under receivers:
receivers:
  filelog/legacy:
    include: [/var/log/lab/*.log]
    start_at: end
    operators:
      - type: json_parser                    # parses the line into attributes.*
        timestamp:
          parse_from: attributes.ts
          layout_type: gotime
          layout: "2006-01-02T15:04:05.999999Z07:00"
        severity:
          parse_from: attributes.level       # INFO/WARN/ERROR → severity_number
      - type: move                           # the clean message becomes the body
        from: attributes.msg
        to: body
      - type: remove
        field: attributes.ts
      - type: add                            # without service.name, Loki labels it unknown_service
        field: resource["service.name"]
        value: payments-legacy
# service.pipelines.logs.receivers: [otlp, filelog/legacy]
```

Validate and apply. Here **both** files changed, and the new volume only exists once the container is recreated (a `restart` would leave `/var/log/lab` empty):

```bash
docker compose up -d --force-recreate otelcol
docker inspect otelcol --format '{{json .Mounts}}' | jq   # must include ./logs → /var/log/lab
```

> The contrib image is *distroless* (no shell or `ls` inside), so check the mount from the outside with `docker inspect`.

Check in Loki with `{service_name="payments-legacy"}`:
- `body` = only the message (no JSON).
- Correct `detected_level` / severity (`WARN` shows in yellow).
- The timestamp matches `ts`, not the read time.

### 5.3 Patterns: baseline vs. novelty

> Patterns come from Loki's pattern ingester, which you enabled in [0.5](#05-start-the-stack). If you skipped it, add `LOKI_EXTRA_ARGS` to the `lgtm` service now and apply with `docker compose up -d --force-recreate lgtm`. lgtm has no volume, so this **wipes** its data, and patterns only cover lines ingested after the restart: the collector's `sending_queue` buffers in the meantime, and the generator keeps writing.

1. Leave the baseline running ~10 min.
2. In Grafana, go to **Drilldown → Logs**, pick `payments-legacy` and open the **Patterns** tab. You should see ~4 patterns with the variable parts as `<_>`, e.g. `user <_> logged in from <_>`. That's what the **Drain** algorithm does: it groups lines that differ only in variable tokens.
3. Write down the patterns and their volume. That's your **baseline**.
4. Simulate the incident:
   ```bash
   kill %1; python3 loggen.py --incident &
   ```
5. Within a few minutes a **new** pattern shows up (`timeout connecting to bank-provider order=<_> attempt=<_>`) with a rising slope in the chart.

> **Why it matters:** comparing patterns against a baseline is a cheap way to detect incidents in logs. Commercial vendors have equivalent features (e.g. *Log Explorer → Patterns* in Datadog). What depends on you is that **parsing is correct** (clean body and correct severity). If the body carries the whole JSON, the patterns come out wrong.

```bash
kill %1
```

---

## 6. Common problems

| Symptom | Likely cause | Fix |
|---|---|---|
| Nothing from `svc-new`/`svc-legacy` in Loki; `tg-*` containers `Exited` | `unknown flag` because zsh didn't split `$common` into separate flags | Use the `common=(…)` array and `"${common[@]}"`; check with `docker logs <container>` |
| `filter` drops nothing | Badly written condition, or attribute in *resource* vs. *log* | Use the `debug` exporter with `detailed` to see where the attribute lives |
| `filter` drops **everything** | Condition always true (e.g. `!=` instead of `==`) | Try `error_mode: propagate` first to surface errors |
| Tail sampling doesn't keep errors | The error span arrives after `decision_wait` | Raise `decision_wait`; check the `..._late_span_...` metrics |
| `replace_pattern` doesn't replace | `\` escaping between YAML and OTTL | Regex with classes `[0-9]` and `[.]`; no `\d` or `\.` |
| A `$` gets "eaten" in the config | The collector expands `${...}` as an environment variable | Write `$$` for a literal `$` |
| A config change has no effect | The collector wasn't recreated, or you used `restart` after editing `docker-compose.yaml` | `docker compose up -d --force-recreate otelcol` ([0.4](#04-how-to-apply-a-change)) |
| `filelog` reads nothing | `start_at: end` and the file gets no new lines, or the volume isn't mounted (container not recreated after editing `docker-compose.yaml`) | `docker compose up -d --force-recreate otelcol`; `docker inspect otelcol --format '{{json .Mounts}}'`; keep the generator running |
| Patterns tab: "Pattern matching has not been configured … `--pattern-ingester.enabled=true`" | Loki's pattern ingester is off (the default in Loki 3.x and in `grafana/otel-lgtm`) | Add `LOKI_EXTRA_ARGS: "-pattern-ingester.enabled=true"` to `lgtm` ([0.5](#05-start-the-stack)); `docker compose up -d --force-recreate lgtm`; wait a few minutes for new lines |
| The Patterns tab shows no patterns (ingester enabled) | Low volume, a short time window, or the lines arrived before the ingester was enabled | Widen the range to the last hour and wait a few minutes |

---

## 7. You've got it if… ✅

- [ ] You show **with numbers** (`measure.sh` or PromQL) that volume drops ~50 % and that 100 % of errors reach the backend.
- [ ] You explain why `probabilistic_sampler` alone does **not** work and how `tail_sampling` policies combine (OR).
- [ ] Neither Loki nor Tempo shows email, card or tax ID.
- [ ] `prod` reaches lgtm and Jaeger, `dev` only Jaeger, and shutting down Jaeger doesn't stop delivery to lgtm.
- [ ] You show the baseline and a new pattern appearing in Patterns.

## 8. For `NOTES.md`

- Before/after table for each experiment (logs/s and traces/s).
- Processor order and the tail sampling exception.
- OTTL gotchas: escaping, `$$`, `resource` vs. `log` vs. `span` context.
- What happens to the queue when a backend goes down and which data is lost.

---

## 9. Full reference config

Use it to **compare** with your `01-compose/collector.yaml`, not to copy at the start.

```yaml
# File: 01-compose/collector.yaml (full reference)
receivers:
  otlp:
    protocols:
      grpc: { endpoint: 0.0.0.0:4317 }
      http: { endpoint: 0.0.0.0:4318 }
  filelog/legacy:
    include: [/var/log/lab/*.log]
    start_at: end
    operators:
      - type: json_parser
        timestamp: { parse_from: attributes.ts, layout_type: gotime, layout: "2006-01-02T15:04:05.999999Z07:00" }
        severity: { parse_from: attributes.level }
      - { type: move, from: attributes.msg, to: body }
      - { type: remove, field: attributes.ts }
      - { type: add, field: 'resource["service.name"]', value: payments-legacy }
  prometheus/self:
    config:
      scrape_configs:
        - job_name: otelcol
          scrape_interval: 10s
          static_configs: [{ targets: ["localhost:8888"] }]

processors:
  memory_limiter: { check_interval: 1s, limit_percentage: 80, spike_limit_percentage: 20 }
  filter/noisy-logs:
    error_mode: ignore
    logs:
      log_record:
        - 'resource.attributes["service.name"] == "svc-new" and severity_number < SEVERITY_NUMBER_WARN'
  transform/pii:
    error_mode: ignore
    log_statements:
      - context: log
        statements:
          - replace_pattern(body, "[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+[.][a-zA-Z]{2,}", "[EMAIL]")
          - replace_pattern(body, "[0-9]{4}[ -]?[0-9]{4}[ -]?[0-9]{4}[ -]?[0-9]{4}", "[CARD]")
          - replace_pattern(body, "[A-ZÑ&]{3,4}[0-9]{6}[A-Z0-9]{3}", "[TAX_ID]")
    trace_statements:
      - context: span
        statements:
          - replace_all_patterns(attributes, "value", "[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+[.][a-zA-Z]{2,}", "[EMAIL]")
  redaction:
    allow_all_keys: true
    blocked_values: ["[0-9]{4}[ -]?[0-9]{4}[ -]?[0-9]{4}[ -]?[0-9]{4}"]
    summary: info
  tail_sampling:
    decision_wait: 10s
    num_traces: 50000
    policies:
      - { name: errors,  type: status_code,   status_code: { status_codes: [ERROR] } }
      - { name: slow,    type: latency,       latency: { threshold_ms: 500 } }
      - { name: rest-50, type: probabilistic, probabilistic: { sampling_percentage: 50 } }
  resource:
    attributes: [{ key: collector.name, value: lab-collector, action: upsert }]
  batch: {}

connectors:
  routing:
    default_pipelines: [traces/jaeger]
    error_mode: ignore
    table:
      - statement: route() where attributes["deployment.environment.name"] == "prod"
        pipelines: [traces/lgtm, traces/jaeger]

exporters:
  otlphttp/lgtm:
    endpoint: http://lgtm:4318
    sending_queue: { enabled: true, queue_size: 5000 }
    retry_on_failure: { enabled: true }
  otlp/jaeger:
    endpoint: jaeger:4317
    tls: { insecure: true }
    sending_queue: { enabled: true, queue_size: 5000 }
    retry_on_failure: { enabled: true, initial_interval: 5s, max_interval: 30s, max_elapsed_time: 300s }
  debug: { verbosity: basic }

extensions:
  health_check: { endpoint: 0.0.0.0:13133 }

service:
  extensions: [health_check]
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, transform/pii, redaction, tail_sampling, resource, batch]
      exporters: [routing]
    traces/lgtm:   { receivers: [routing], exporters: [otlphttp/lgtm] }
    traces/jaeger: { receivers: [routing], exporters: [otlp/jaeger] }
    metrics:
      receivers: [otlp, prometheus/self]
      processors: [memory_limiter, resource, batch]
      exporters: [otlphttp/lgtm]
    logs:
      receivers: [otlp, filelog/legacy]
      processors: [memory_limiter, filter/noisy-logs, transform/pii, resource, batch]
      exporters: [otlphttp/lgtm]
  telemetry:
    metrics:
      level: detailed
      readers:
        - pull: { exporter: { prometheus: { host: 0.0.0.0, port: 8888 } } }
```

Keep this config: in Milestone 3 it becomes the **gateway** inside Kubernetes.

When you're done, stop the generator and the stack, and commit on your branch:

```bash
cd "$(git rev-parse --show-toplevel)/01-compose"
kill %1 2>/dev/null          # loggen.py, if it's still running in this terminal
docker compose down          # keeps the images: Milestone 3 rebuilds them from apps/
cd "$(git rev-parse --show-toplevel)"
git status --short           # logs/ doesn't show up: the root .gitignore covers it
git add . && git commit -m "Milestone 2: processors, routing and logs"
```

**Previous:** [Milestone 1](Milestone_1_First_Pipeline_Compose.md) · **Next:** [Milestone 3 · Kubernetes and the Operator](Milestone_3_Kubernetes_Operator.md)
