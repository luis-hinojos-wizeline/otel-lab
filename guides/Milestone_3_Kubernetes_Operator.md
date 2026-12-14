# Milestone 3 · Kubernetes and the OpenTelemetry Operator

> **Week 3** · Hands-on ≈ 5.5 h · **Auto-instrumentation without touching images**
> **Builds on:** the app images from [Milestone 1](Milestone_1_First_Pipeline_Compose.md) and the gateway config from [Milestone 2](Milestone_2_Processors_Routing_Logs.md#9-full-reference-config).
> **Outcome:** a `kind` cluster where the Operator **injects auto-instrumentation via annotation** (initContainer) into apps whose image contains nothing OTel-related. There is an **agent** collector (DaemonSet) and a **gateway** (Deployment ×2), and you know how to debug why a pod "isn't sending traces".

```
 ┌──────────────────────────── kind: region-a ───────────────────────────────┐
 │  ns apps                          ns observability                        │
 │  ┌───────────────┐  OTLP :4318   ┌──────────────────┐ loadbalancing       │
 │  │ java-app      │──────────────►│ agent (DaemonSet)│ (traceID) ┌───────┐ │
 │  │  initContainer│               │ k8sattributes    │──────────►│gateway│─┼─► lgtm
 │  │  (Operator)   │               │ filelog /var/log │           │  ×2   │─┼─► jaeger
 │  ├───────────────┤               └──────────────────┘           │ tail  │ │
 │  │ py-app        │                    ▲ stdout                  │ PII   │ │
 │  └───────────────┘   ns legacy ───────┘ (not instrumented)      └───────┘ │
 │  Instrumentation CRD   OpenTelemetryCollector CRD ×2   cert-manager       │
 └───────────────────────────────────────────────────────────────────────────┘
```

### Supporting material (optional)

- Docs → Kubernetes: [Collector Helm chart](https://opentelemetry.io/docs/platforms/kubernetes/helm/collector/) (`mode`, `presets.logsCollection` and `presets.kubernetesAttributes`; watch out for the "log explosion").
- Docs → [Operator](https://opentelemetry.io/docs/platforms/kubernetes/operator/): the `OpenTelemetryCollector` CRD (modes `daemonset`, `deployment`, `sidecar` and `statefulset`, described in the [Operator README](https://github.com/open-telemetry/opentelemetry-operator)) and [Injecting Auto-instrumentation](https://opentelemetry.io/docs/platforms/kubernetes/operator/automatic/) (`Instrumentation` CRD).
- The [`k8sattributesprocessor`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/k8sattributesprocessor) README and the summary [Important components for Kubernetes](https://opentelemetry.io/docs/platforms/kubernetes/collector/components/).

---

## 0. Before you start

```bash
brew install kind kubectl helm k9s   # k9s is optional
kind version && kubectl version --client && helm version
```

Docker with **≥ 8 GB** of RAM: this milestone runs lgtm, Jaeger, 3 collectors and 2 apps on a single node.

Create the milestone directories from the repo **root**, on your practice branch (`02-k8s/` does not exist on `master`):

```bash
cd "$(git rev-parse --show-toplevel)"
git branch --show-current      # your practice/<your-username> branch
mkdir -p 02-k8s/backends 02-k8s/collectors 02-k8s/instrumentation 02-k8s/apps
```

All files in this milestone are created with paths relative to the root (`02-k8s/…`) and the `kubectl apply -f 02-k8s/…` commands run from there. When done you'll have:

```
otel-lab/02-k8s/
├── backends/backends.yaml
├── collectors/{rbac.yaml, agent.yaml, gateway.yaml}
├── instrumentation/instrumentation.yaml
└── apps/{apps.yaml, legacy.yaml, loadgen.yaml}
```

---

## 1. "Clean" images and cluster (30 min)

The whole point of the Operator is that **the image contains nothing OTel-related**.

- **Java:** the Milestone 1 image is already clean (the agent was mounted as a volume).
- **Python:** create `01-compose/apps/py-app/Dockerfile.k8s`, without `opentelemetry-*`:

```dockerfile
# File: 01-compose/apps/py-app/Dockerfile.k8s
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
CMD ["python", "app.py"]
```

> Use a **glibc**-based image (`slim`, not `alpine`). For musl, the Operator needs the annotation `instrumentation.opentelemetry.io/otel-python-platform: "musl"`.

```bash
cd "$(git rev-parse --show-toplevel)/01-compose/apps"
docker build -t lab/py-app:1   -f py-app/Dockerfile.k8s py-app
docker build -t lab/java-app:1 java-app

kind create cluster --name region-a
kind load docker-image lab/py-app:1 lab/java-app:1 --name region-a
kubectl config current-context        # kind-region-a

cd "$(git rev-parse --show-toplevel)"       # the rest of the milestone runs from the repo root
```

---

## 2. cert-manager and the Operator (30 min)

The Operator uses an **admission webhook** (which needs TLS), and cert-manager issues that certificate.

```bash
# cert-manager (check the latest version at https://github.com/cert-manager/cert-manager/releases)
helm repo add jetstack https://charts.jetstack.io
helm install cert-manager jetstack/cert-manager -n cert-manager --create-namespace \
  --set crds.enabled=true --wait

# OpenTelemetry Operator
helm repo add open-telemetry https://open-telemetry.github.io/opentelemetry-helm-charts
helm repo update
helm install opentelemetry-operator open-telemetry/opentelemetry-operator \
  -n opentelemetry-operator-system --create-namespace \
  --set manager.collectorImage.repository=otel/opentelemetry-collector-contrib \
  --wait
```

> `manager.collectorImage.repository` is mandatory in recent chart versions. With **contrib** you get `filelog`, `k8sattributes`, `tail_sampling`, `routing` and `loadbalancing`.

Verify:

```bash
kubectl get pods -n opentelemetry-operator-system
kubectl get crd | grep opentelemetry          # opentelemetrycollectors, instrumentations, opampbridges…
kubectl get mutatingwebhookconfiguration | grep opentelemetry
kubectl api-resources | grep -i opentelemetry # write down the apiVersions (v1beta1 / v1alpha1)
```

---

## 3. Backends inside the cluster (20 min)

`02-k8s/backends/backends.yaml`:

```yaml
# File: 02-k8s/backends/backends.yaml
apiVersion: v1
kind: Namespace
metadata: { name: observability }
---
apiVersion: apps/v1
kind: Deployment
metadata: { name: lgtm, namespace: observability }
spec:
  replicas: 1
  selector: { matchLabels: { app: lgtm } }
  template:
    metadata: { labels: { app: lgtm } }
    spec:
      containers:
        - name: lgtm
          image: grafana/otel-lgtm:latest
          ports: [{ containerPort: 3000 }, { containerPort: 4317 }, { containerPort: 4318 }]
          resources: { requests: { memory: 1Gi }, limits: { memory: 2Gi } }
---
apiVersion: v1
kind: Service
metadata: { name: lgtm, namespace: observability }
spec:
  selector: { app: lgtm }
  ports:
    - { name: grafana,   port: 3000 }
    - { name: otlp-grpc, port: 4317 }
    - { name: otlp-http, port: 4318 }
---
apiVersion: apps/v1
kind: Deployment
metadata: { name: jaeger, namespace: observability }
spec:
  replicas: 1
  selector: { matchLabels: { app: jaeger } }
  template:
    metadata: { labels: { app: jaeger } }
    spec:
      containers:
        - name: jaeger
          image: jaegertracing/jaeger:latest
          ports: [{ containerPort: 16686 }, { containerPort: 4317 }]
---
apiVersion: v1
kind: Service
metadata: { name: jaeger, namespace: observability }
spec:
  selector: { app: jaeger }
  ports:
    - { name: ui,        port: 16686 }
    - { name: otlp-grpc, port: 4317 }
```

```bash
kubectl apply -f 02-k8s/backends/backends.yaml
kubectl -n observability rollout status deploy/lgtm
# In separate terminals:
kubectl -n observability port-forward svc/lgtm 3000:3000
kubectl -n observability port-forward svc/jaeger 16686:16686
```

---

## 4. Gateway collector (Deployment × 2) (40 min)

`02-k8s/collectors/gateway.yaml`. It's the Milestone 2 config without `filelog` (file logs are now read by the agent):

```yaml
# File: 02-k8s/collectors/gateway.yaml
apiVersion: opentelemetry.io/v1beta1
kind: OpenTelemetryCollector
metadata: { name: gateway, namespace: observability }
spec:
  mode: deployment
  replicas: 2
  resources: { limits: { memory: 512Mi } }
  config:
    receivers:
      otlp:
        protocols:
          grpc: { endpoint: 0.0.0.0:4317 }
          http: { endpoint: 0.0.0.0:4318 }
    processors:
      memory_limiter: { check_interval: 1s, limit_percentage: 80, spike_limit_percentage: 20 }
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
      tail_sampling:
        decision_wait: 10s
        num_traces: 20000
        policies:
          - { name: errors,  type: status_code,   status_code: { status_codes: [ERROR] } }
          - { name: slow,    type: latency,       latency: { threshold_ms: 500 } }
          - { name: rest-50, type: probabilistic, probabilistic: { sampling_percentage: 50 } }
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
        endpoint: http://lgtm.observability.svc.cluster.local:4318
        sending_queue: { enabled: true }
        retry_on_failure: { enabled: true }
      otlp/jaeger:
        endpoint: jaeger.observability.svc.cluster.local:4317
        tls: { insecure: true }
        sending_queue: { enabled: true }
        retry_on_failure: { enabled: true }
    extensions:
      health_check: { endpoint: 0.0.0.0:13133 }
    service:
      extensions: [health_check]
      pipelines:
        traces:
          receivers: [otlp]
          processors: [memory_limiter, transform/pii, redaction, tail_sampling, batch]
          exporters: [routing]
        traces/lgtm:   { receivers: [routing], exporters: [otlphttp/lgtm] }
        traces/jaeger: { receivers: [routing], exporters: [otlp/jaeger] }
        metrics:
          receivers: [otlp]
          processors: [memory_limiter, batch]
          exporters: [otlphttp/lgtm]
        logs:
          receivers: [otlp]
          processors: [memory_limiter, transform/pii, batch]
          exporters: [otlphttp/lgtm]
```

```bash
kubectl apply -f 02-k8s/collectors/gateway.yaml
kubectl -n observability get otelcol,deploy,svc
```

Among other things, the Operator created `deploy/gateway-collector`, `svc/gateway-collector` and `svc/gateway-collector-headless`. **Note the `<name>-collector` naming pattern**: you'll use it in endpoints.

> If the config has an error, the webhook **rejects the `apply`** with a message. If the error is semantic (e.g. a pipeline using a non-existent component), the pod goes into `CrashLoopBackOff`. Check `kubectl logs deploy/gateway-collector -n observability`.

---

## 5. Agent collector (DaemonSet) (1 h)

### 5.1 RBAC for `k8sattributes`

`02-k8s/collectors/rbac.yaml` (the Operator creates the `agent-collector` ServiceAccount):

```yaml
# File: 02-k8s/collectors/rbac.yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata: { name: otel-agent }
rules:
  - apiGroups: [""]
    resources: [pods, namespaces, nodes]
    verbs: [get, list, watch]
  - apiGroups: [apps]
    resources: [replicasets, deployments]
    verbs: [get, list, watch]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata: { name: otel-agent }
roleRef: { apiGroup: rbac.authorization.k8s.io, kind: ClusterRole, name: otel-agent }
subjects:
  - { kind: ServiceAccount, name: agent-collector, namespace: observability }
```

> `replicasets` is needed to get `k8s.deployment.name`: the processor walks pod → ReplicaSet → Deployment.

### 5.2 The agent

`02-k8s/collectors/agent.yaml`:

```yaml
# File: 02-k8s/collectors/agent.yaml
apiVersion: opentelemetry.io/v1beta1
kind: OpenTelemetryCollector
metadata: { name: agent, namespace: observability }
spec:
  mode: daemonset
  securityContext: { runAsUser: 0, runAsGroup: 0 }   # read the node's /var/log/pods
  env:
    - name: K8S_NODE_NAME
      valueFrom: { fieldRef: { fieldPath: spec.nodeName } }
  volumes:
    - { name: varlogpods, hostPath: { path: /var/log/pods } }
  volumeMounts:
    - { name: varlogpods, mountPath: /var/log/pods, readOnly: true }
  config:
    receivers:
      otlp:
        protocols:
          grpc: { endpoint: 0.0.0.0:4317 }
          http: { endpoint: 0.0.0.0:4318 }
      filelog:
        include: [/var/log/pods/*/*/*.log]
        exclude:
          # Avoid the "log explosion"! If the agent reads its own logs and the debug exporter
          # prints them, it feeds back on itself. Exclude observability and kube-system.
          - /var/log/pods/observability_*/*/*.log
          - /var/log/pods/kube-system_*/*/*.log
          # Instrumented apps send their logs over OTLP (with trace_id). If they're also read
          # from file, they get DUPLICATED. Lab decision: files only for what is NOT instrumented.
          - /var/log/pods/apps_*/*/*.log
        start_at: end
        include_file_path: true
        operators:
          - type: container                    # parses the CRI format and extracts k8s.* from the path
            id: container-parser
          - type: json_parser
            if: 'body matches "^[{]"'
            severity: { parse_from: attributes.level }
          - type: move
            if: 'attributes.msg != nil'
            from: attributes.msg
            to: body
    processors:
      memory_limiter: { check_interval: 1s, limit_percentage: 80, spike_limit_percentage: 20 }
      k8sattributes:
        auth_type: serviceAccount
        filter: { node_from_env_var: K8S_NODE_NAME }   # each agent only watches the pods on ITS node
        extract:
          metadata: [k8s.namespace.name, k8s.pod.name, k8s.pod.uid, k8s.deployment.name, k8s.node.name]
        pod_association:
          - sources: [{ from: resource_attribute, name: k8s.pod.uid }]
          - sources: [{ from: resource_attribute, name: k8s.pod.ip }]
          - sources: [{ from: connection }]
      transform/service-name:                   # non-instrumented workloads have no service.name
        error_mode: ignore
        log_statements:
          - context: resource
            statements:
              - set(attributes["service.name"], attributes["k8s.deployment.name"]) where attributes["service.name"] == nil
      resource:
        attributes:
          - { key: k8s.cluster.name, value: region-a, action: upsert }
      batch: {}
    exporters:
      loadbalancing:                            # all spans of a trace → the SAME gateway replica
        routing_key: traceID
        protocol:
          otlp: { tls: { insecure: true } }
        resolver:
          dns:
            hostname: gateway-collector-headless.observability.svc.cluster.local
            port: 4317
      otlp/gateway:
        endpoint: gateway-collector.observability.svc.cluster.local:4317
        tls: { insecure: true }
    service:
      pipelines:
        traces:
          receivers: [otlp]
          processors: [memory_limiter, k8sattributes, resource, batch]
          exporters: [loadbalancing]
        metrics:
          receivers: [otlp]
          processors: [memory_limiter, k8sattributes, resource, batch]
          exporters: [otlp/gateway]
        logs:
          receivers: [otlp, filelog]
          processors: [memory_limiter, k8sattributes, transform/service-name, resource, batch]
          exporters: [otlp/gateway]
```

```bash
kubectl apply -f 02-k8s/collectors/rbac.yaml -f 02-k8s/collectors/agent.yaml
kubectl -n observability get ds,pods
kubectl -n observability logs ds/agent-collector | grep -iE "error|warn" | head
```

> **Why `loadbalancing`:** the gateway has 2 replicas and `tail_sampling`. If a trace's spans are spread across replicas, none of them sees the full trace and the decisions come out wrong. The `loadbalancing` exporter does *consistent hashing* by `traceID` over the IPs of the **headless** Service. It's a detail anyone operating collectors at scale should know.

---

## 6. The `Instrumentation` resource (30 min)

`02-k8s/instrumentation/instrumentation.yaml`:

```yaml
# File: 02-k8s/instrumentation/instrumentation.yaml
apiVersion: v1
kind: Namespace
metadata: { name: apps }
---
apiVersion: opentelemetry.io/v1alpha1
kind: Instrumentation
metadata: { name: default, namespace: apps }
spec:
  exporter:
    # Python (Operator) only supports http/protobuf → port 4318. Java 2.x also defaults to HTTP.
    endpoint: http://agent-collector.observability.svc.cluster.local:4318
  propagators: [tracecontext, baggage]
  sampler:
    type: parentbased_traceidratio
    argument: "1"                      # 100 % in the app; smart sampling happens in the gateway
  resource:
    addK8sUIDAttributes: true
  env:
    - { name: OTEL_RESOURCE_ATTRIBUTES, value: "deployment.environment.name=prod" }
    - { name: OTEL_METRIC_EXPORT_INTERVAL, value: "15000" }
  java:
    env:
      - { name: OTEL_LOGS_EXPORTER, value: otlp }
  python:
    env:
      - { name: OTEL_LOGS_EXPORTER, value: otlp }
```

```bash
kubectl apply -f 02-k8s/instrumentation/instrumentation.yaml
kubectl -n apps get instrumentation
```

> **Python logs:** don't add `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED`. Recent Python auto-instrumentation images export logs through `opentelemetry-instrumentation-logging`, which skips its handler when that variable is `true`, so no logs are sent. If the Python app sends traces but no logs, check the pod's startup output (`kubectl -n apps logs deploy/py-app`) for *"Skipping installation of LoggingHandler"*. Only an older Operator whose Python image predates this change still needs the variable: verify against your version.

> **Agent endpoint:** here we use the DaemonSet's Service for simplicity, so traffic may land on the agent of **another** node. In production you usually send to the agent on the **same node** (with `hostPort` and the node IP via `status.hostIP`) so that `k8sattributes` and load distribution are consistent. Note it down as a design question.

---

## 7. Apps without an agent + annotation (40 min)

`02-k8s/apps/apps.yaml`:

```yaml
# File: 02-k8s/apps/apps.yaml
apiVersion: apps/v1
kind: Deployment
metadata: { name: java-app, namespace: apps }
spec:
  replicas: 1
  selector: { matchLabels: { app: java-app } }
  template:
    metadata:
      labels: { app: java-app }
      annotations:
        instrumentation.opentelemetry.io/inject-java: "true"     # ← THIS is all that changes in the app
    spec:
      containers:
        - name: java-app
          image: lab/java-app:1
          imagePullPolicy: IfNotPresent
          ports: [{ containerPort: 8080 }]
---
apiVersion: v1
kind: Service
metadata: { name: java-app, namespace: apps }
spec: { selector: { app: java-app }, ports: [{ port: 8080 }] }
---
apiVersion: apps/v1
kind: Deployment
metadata: { name: py-app, namespace: apps }
spec:
  replicas: 1
  selector: { matchLabels: { app: py-app } }
  template:
    metadata:
      labels: { app: py-app }
      annotations:
        instrumentation.opentelemetry.io/inject-python: "true"
    spec:
      containers:
        - name: py-app
          image: lab/py-app:1
          imagePullPolicy: IfNotPresent
          ports: [{ containerPort: 5000 }]
          env:
            - { name: JAVA_URL, value: "http://java-app:8080" }
---
apiVersion: v1
kind: Service
metadata: { name: py-app, namespace: apps }
spec: { selector: { app: py-app }, ports: [{ port: 5000 }] }
```

`02-k8s/apps/loadgen.yaml`:

```yaml
# File: 02-k8s/apps/loadgen.yaml
apiVersion: apps/v1
kind: Deployment
metadata: { name: loadgen, namespace: apps }
spec:
  replicas: 1
  selector: { matchLabels: { app: loadgen } }
  template:
    metadata: { labels: { app: loadgen } }
    spec:
      containers:
        - name: curl
          image: curlimages/curl:latest
          command: ["/bin/sh", "-c"]
          args:
            - |
              while true; do
                curl -s py-app:5000/checkout >/dev/null
                curl -s py-app:5000/payment >/dev/null
                [ $((RANDOM % 10)) -eq 0 ] && curl -s py-app:5000/slow  >/dev/null
                [ $((RANDOM % 15)) -eq 0 ] && curl -s py-app:5000/error >/dev/null
                sleep 1
              done
```

`02-k8s/apps/legacy.yaml` (a **non-instrumented** app that only writes to stdout):

```yaml
# File: 02-k8s/apps/legacy.yaml
apiVersion: v1
kind: Namespace
metadata: { name: legacy }
---
apiVersion: apps/v1
kind: Deployment
metadata: { name: payments-legacy, namespace: legacy }
spec:
  replicas: 1
  selector: { matchLabels: { app: payments-legacy } }
  template:
    metadata: { labels: { app: payments-legacy } }
    spec:
      containers:
        - name: app
          image: busybox:1.36
          command: ["/bin/sh", "-c"]
          args:
            - |
              while true; do
                echo "{\"level\":\"INFO\",\"msg\":\"order $RANDOM processed in $((RANDOM % 300)) ms\"}"
                [ $((RANDOM % 20)) -eq 0 ] && echo "{\"level\":\"ERROR\",\"msg\":\"bank timeout order $RANDOM\"}"
                sleep 1
              done
```

```bash
kubectl apply -f 02-k8s/apps/
kubectl -n apps get pods        # java-app and py-app show "Init:0/1" briefly: that's the initContainer!
```

> **Note:** the `loadgen`'s `/payment` calls generate PII. Check in Loki and Tempo that it arrives masked: the rule now lives in the gateway.

---

## 8. Inspect what the Operator injected (30 min) — **the most important part of the milestone**

```bash
kubectl -n apps describe pod -l app=java-app
```

Find and explain each piece:

| What to look for | What it is |
|---|---|
| `Init Containers: opentelemetry-auto-instrumentation-java` | A container with the auto-instrumentation image that **copies** `javaagent.jar` into a shared volume and exits |
| `Volumes: opentelemetry-auto-instrumentation-java (EmptyDir)` | The volume holding the agent, also mounted into your container |
| `JAVA_TOOL_OPTIONS: -javaagent:/otel-auto-instrumentation-java/javaagent.jar` | How the JVM loads the agent **without changing your ENTRYPOINT** (same as Milestone 1) |
| `OTEL_SERVICE_NAME: java-app` | Derived from the Deployment |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_PROPAGATORS`, `OTEL_TRACES_SAMPLER*` | Come from the `Instrumentation` CRD |
| `OTEL_RESOURCE_ATTRIBUTES: k8s.namespace.name=…,k8s.pod.name=…` | K8s metadata added by the Operator |

For Python, compare: the mechanism is `PYTHONPATH` pointing at `/otel-auto-instrumentation-python/...` instead of `JAVA_TOOL_OPTIONS`.

```bash
kubectl -n apps get pod -l app=py-app -o jsonpath='{.items[0].spec.containers[0].env}' | jq
kubectl -n apps get pod -l app=py-app -o jsonpath='{.items[0].spec.initContainers[*].name}'
```

**Explain it in 2 minutes (out loud, timed):**

> The Operator registers a *mutating admission webhook*. When a pod with the `inject-<language>` annotation is **created**, the webhook looks up the matching `Instrumentation` and modifies the pod before it's stored: it adds an initContainer that copies the agent into an `emptyDir`, mounts that volume into the app container, and adds the `OTEL_*` variables plus the language's loading mechanism (`JAVA_TOOL_OPTIONS`, `PYTHONPATH`, `NODE_OPTIONS`…). The app image doesn't change.

### Verification in Grafana

- **Tempo:** a `py-app → java-app` trace with the attributes `k8s.pod.name`, `k8s.deployment.name` and `k8s.cluster.name=region-a`.
- **Loki:** `{service_name="payments-legacy"}` with a clean `body`, correct severity and `k8s_namespace_name="legacy"`. Also check that `{service_name="py-app"}` is **not** duplicated.
- **Jaeger:** `prod` traces arrive too.

---

## 9. Break things on purpose (1 h)

For each case: apply the change, observe the symptom, diagnose **before** looking at the solution, then revert. Diagnostic tools:

```bash
kubectl -n apps describe pod -l app=<app> | grep -A3 -iE "init|OTEL_|JAVA_TOOL|PYTHONPATH"
kubectl -n opentelemetry-operator-system logs deploy/opentelemetry-operator | tail -30
kubectl -n apps logs deploy/<app> | grep -i otel
kubectl -n observability logs ds/agent-collector | tail
```

### 9.1 Misspelled annotation

```bash
kubectl -n apps patch deploy java-app --type merge -p \
 '{"spec":{"template":{"metadata":{"annotations":{"instrumentation.opentelemetry.io/inject-java":null,"instrumentation.opentelemetry.io/injet-java":"true"}}}}}'
```

- **Symptom:** the pod starts normally, without an initContainer, and there are no `java-app` traces. There is **no error** anywhere.
- **Lesson:** the webhook silently ignores what it doesn't recognize. Check the pod's *describe* first.

### 9.2 `Instrumentation` in another namespace

```bash
kubectl -n apps get instrumentation default -o yaml | sed 's/namespace: apps/namespace: observability/' \
  | grep -vE 'uid:|resourceVersion:|creationTimestamp:' | kubectl apply -f -
kubectl -n apps delete instrumentation default
kubectl -n apps rollout restart deploy/py-app
```

- **Symptom:** nothing is injected. The Operator logs say no `Instrumentation` instance is available.
- **Fix:** use the `ns/name` annotation syntax, i.e. `inject-python: "observability/default"`. The value `"true"` only looks in the pod's **own** namespace.

### 9.3 The pod existed before the `Instrumentation`

```bash
kubectl -n apps delete instrumentation --all; kubectl -n observability delete instrumentation --all
kubectl -n apps rollout restart deploy/java-app      # created without injection
kubectl apply -f 02-k8s/instrumentation/instrumentation.yaml
kubectl -n apps get pods                             # does it have an initContainer? No
```

- **Lesson:** the webhook only acts when pods are **created**. After creating or changing the CRD you must restart them (`rollout restart`). In a real organization, that means coordinating restart windows with each team.

### 9.4 Endpoint with the wrong port (gRPC vs. HTTP)

Change the endpoint in `02-k8s/instrumentation/instrumentation.yaml` to `:4317`, apply it and restart both apps (from the repo root):

```bash
kubectl apply -f 02-k8s/instrumentation/instrumentation.yaml
kubectl -n apps rollout restart deploy/java-app deploy/py-app
```

- **Symptom:** export errors appear in the app logs (Python: *"Failed to export … "*). Nothing useful shows up in the collector.
- **Lesson:** Python only exports over HTTP; an HTTP endpoint against a gRPC port fails. Always match protocol and port.

### 9.5 (Extra) No RBAC for `k8sattributes`

```bash
kubectl delete clusterrolebinding otel-agent
kubectl -n observability rollout restart ds/agent-collector
```

- **Symptom:** `forbidden` errors in the agent logs, and traces arrive **without** `k8s.deployment.name`.

Re-apply `rbac.yaml` when done.

Once all cases are done, leave the cluster healthy: `kubectl apply -f 02-k8s/ -R` and restart the apps.

---

## 10. Common problems

| Symptom | Cause | Fix |
|---|---|---|
| The collector `kubectl apply` fails with a webhook error | cert-manager isn't ready or the Operator is still starting | Wait; `kubectl get pods -A`; retry |
| `ErrImagePull` on the apps | You didn't load the image into kind, or `imagePullPolicy: Always` | `kind load docker-image …` and `IfNotPresent` |
| The agent can't read logs (`permission denied`) | The container runs as non-root | `securityContext.runAsUser: 0` in the CRD |
| Duplicated logs | The same app ships via OTLP and via `filelog` | Exclude its namespace in `filelog` or disable `OTEL_LOGS_EXPORTER` |
| Incomplete or badly sampled traces | `tail_sampling` with several replicas and no `loadbalancing` | Use the `loadbalancing` exporter in the agent |
| The Python initContainer fails | The image is alpine/musl or the Python version isn't supported | Use a `-slim` image, or the `musl` platform annotation |

---

## 11. You've got it if… ✅

- [ ] Your app images contain nothing OTel-related and you still see their traces, metrics and logs.
- [ ] You explain the webhook → initContainer → volume → environment variables flow in **2 minutes**.
- [ ] You diagnosed the 4 failures in section 9 **without looking at the solution**, or at least you know the order in which to check things.
- [ ] You can justify agent vs. gateway, where `k8sattributes` goes (agent) and where `tail_sampling` goes (gateway), and why `loadbalancing` is needed.
- [ ] You can name 4 reasons why an annotated pod doesn't get the initContainer.

## 12. For `NOTES.md`

- Diagnostic checklist for "the pod isn't sending traces", in order.
- Names the Operator creates (`<name>-collector`, `-headless`, `-monitoring`).
- Logs decision: OTLP vs. `filelog`, and how to avoid duplicates.
- Current CRD `apiVersion`s in your Operator version.

## 13. Cleanup

Commit on your branch (`git add 02-k8s 01-compose NOTES.md && git commit -m "Milestone 3: Kubernetes and Operator"`).

Don't delete the cluster: Milestone 4 starts from `region-a`. To pause, run `docker stop region-a-control-plane` and later `docker start region-a-control-plane`.

**Previous:** [Milestone 2](Milestone_2_Processors_Routing_Logs.md) · **Next:** [Milestone 4 · GitOps, AWS and operations](Milestone_4_GitOps_AWS_Operations.md)
