# Milestone 4 · Multi-cluster GitOps, on-prem → S3, "ECS" and operations

> **Week 4** · Hands-on ≈ 5 h (+ optional on real AWS)
> **Builds on:** the manifests from [Milestone 3](Milestone_3_Kubernetes_Operator.md), which now become a Helm chart deployed by ArgoCD.
> **Outcome:** (1) a `git push` changes the collector config in **2 clusters**; (2) "on-prem" logs arrive via **S3**; (3) a gateway runs **outside K8s** as if it were an ECS task; and (4) a dashboard tells you whether the collectors are healthy.

```
          this repo, YOUR branch (charts + ApplicationSets)
                                 │  pull
                    ┌────────────▼────────────┐
                    │ ArgoCD (in region-a)    │
                    └──────┬───────────┬──────┘
          ApplicationSet   │           │   (cluster registered via Secret)
         ┌─────────────────▼──┐    ┌───▼────────────────┐
         │ kind: region-a     │    │ kind: region-b     │
         │ env=prod           │    │ env=dev            │
         │ agent → gateway ×2 │    │ agent ─────────────┼──┐ (step 3: "ECS" gateway)
         └─────────┬──────────┘    └────────────────────┘  │
   ════════════════╪══════ docker network "kind" ══════════╪══════════════════
                   ▼                                       ▼
          lgtm  ·  jaeger  ◄────────────────────── gateway-ecs (standalone container)
                                                           ▲ awss3receiver
 loggen ─► onprem-collector ──awss3exporter──► MinIO (S3) ─┘
```

**Difference from Milestone 3:** the backends move out of the cluster and become shared Docker containers on the `kind` network, like an external SaaS that both "regions" send to.

### Supporting material (optional)

- ArgoCD: [*ApplicationSet*](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/) with the [`list`](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Generators-List/) and [`cluster`](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Generators-Cluster/) generators.
- AWS Blog: [collector deployment patterns on ECS](https://aws.amazon.com/blogs/opensource/deployment-patterns-for-the-aws-distro-for-opentelemetry-collector-with-amazon-elastic-container-service) (sidecar vs. central service) and [centralized ADOT gateway](https://aws.amazon.com/blogs/containers/centralize-cross-account-amazon-ecs-telemetry-with-an-adot-gateway/).
- The [`awss3receiver`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/receiver/awss3receiver) README (it's *alpha*, with *time-range* and *SQS* modes).
- Docs → Collector → [*Internal telemetry*](https://opentelemetry.io/docs/collector/internal-telemetry/) and [*Troubleshooting*](https://opentelemetry.io/docs/collector/troubleshooting/), plus the [`health_check`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/extension/healthcheckextension) and [`zpages`](https://github.com/open-telemetry/opentelemetry-collector/tree/main/extension/zpagesextension) extensions.

---

## 0. Before you start (20 min)

- Docker with **≥ 10 GB** of RAM (2 clusters + backends). If you're short on memory, use `gateway.replicas: 1` in `region-b`.
- `brew install argocd` · a GitHub account.
- **ArgoCD reads from this same repo, from your branch.** Publish your practice branch to the organization's remote: `git push -u origin HEAD`. Never push to `master` or open PRs against `master`: `master` is everyone's starting point.
- If the repo is private, create a **read-only** token (on GitHub: a *fine-grained personal access token* with `Contents: Read-only` on this repo). ArgoCD will use it to read the repo. Don't store it in the repo.

Create the milestone directories from the repo **root**, on your branch (`03-gitops/` does not exist on `master`):

```bash
cd "$(git rev-parse --show-toplevel)"
mkdir -p 03-gitops/shared 03-gitops/charts/otel-stack 03-gitops/charts/demo-apps \
         03-gitops/appsets 03-gitops/bootstrap 03-gitops/dashboards
```

File paths in this milestone (`03-gitops/…`) are relative to the root. Each command block tells you with a `cd` where to run it. When done you'll have:

```
otel-lab/03-gitops/
├── shared/                     # "the world outside K8s" (docker compose)
│   ├── docker-compose.yaml
│   ├── gateway-ecs.yaml
│   ├── onprem-collector.yaml
│   └── loggen.py               # copy from Milestone 2, writes to onprem-logs/
├── charts/
│   ├── otel-stack/             # agent, gateway, rbac, instrumentation (from Milestone 3)
│   └── demo-apps/              # apps, loadgen, legacy, telemetrygen
├── appsets/                    # ArgoCD ApplicationSets
│   ├── cert-manager.yaml
│   ├── otel-operator.yaml
│   ├── otel-stack.yaml
│   └── demo-apps.yaml
└── bootstrap/                  # NOT versioned (contains tokens)
    └── cluster-region-b.yaml
```

`03-gitops/bootstrap/` (tokens) and `03-gitops/shared/onprem-logs/` are already ignored by the root `.gitignore` that comes from `master`. Confirm it before creating any secret:

```bash
cd "$(git rev-parse --show-toplevel)"
git check-ignore -v 03-gitops/bootstrap/cluster-region-b.yaml 03-gitops/shared/onprem-logs/legacy.log
```

---

## 1. Base infrastructure (30 min)

### 1.1 Two clean clusters

ArgoCD must **own** everything inside the clusters, so recreate `region-a` without what you installed by hand in Milestone 3:

```bash
kind delete cluster --name region-a
kind create cluster --name region-a
kind create cluster --name region-b
for c in region-a region-b; do kind load docker-image lab/py-app:1 lab/java-app:1 --name $c; done
kubectl config get-contexts        # kind-region-a, kind-region-b
```

### 1.2 Shared backends on the `kind` network

`03-gitops/shared/docker-compose.yaml` (initial version; steps 3 and 4 add more services):

```yaml
# File: 03-gitops/shared/docker-compose.yaml
name: shared
services:
  lgtm:
    image: grafana/otel-lgtm:latest
    container_name: lgtm
    ports: ["3000:3000"]
  jaeger:
    image: jaegertracing/jaeger:latest
    container_name: jaeger
    ports: ["16686:16686"]
networks:
  default:
    name: kind          # the network kind creates: pods can resolve "lgtm" and "jaeger" by name
    external: true
```

```bash
cd "$(git rev-parse --show-toplevel)/03-gitops/shared" && docker compose up -d
# Test: can a region-b pod resolve the "lgtm" container?
kubectl --context kind-region-b run dnstest --rm -it --restart=Never --image=busybox:1.36 -- nslookup lgtm
```

> If `nslookup` fails, use the container IP (`docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' lgtm`) in the backends values.

---

## 2. Multi-cluster GitOps with ArgoCD (2 h)

### 2.1 Install ArgoCD in `region-a`

```bash
kubectl config use-context kind-region-a
kubectl create namespace argocd
kubectl apply -n argocd -f https://raw.githubusercontent.com/argoproj/argo-cd/stable/manifests/install.yaml
kubectl -n argocd rollout status deploy/argocd-server
kubectl -n argocd port-forward svc/argocd-server 8080:443 &      # UI: https://localhost:8080
argocd admin initial-password -n argocd                           # user: admin
argocd login localhost:8080 --username admin --insecure
```

Register this repo (use the URL from `git remote get-url origin`, in HTTPS form):

```bash
REPO_URL=https://github.com/<org>/otel-lab.git      # the organization's remote
argocd repo add "$REPO_URL" --username git --password <READ_ONLY_TOKEN>   # if it's public, omit user and token
```

### 2.2 Register `region-b`

`argocd cluster add` doesn't work as-is: it uses `127.0.0.1:<port>`, which is **not** reachable from the ArgoCD pods. Inside the `kind` network, `region-b`'s API server is `https://region-b-control-plane:6443`. Create the ServiceAccount and the Secret by hand (from `03-gitops/shared/`, where you are after 1.2):

```bash
kubectl --context kind-region-b -n kube-system create serviceaccount argocd-manager
kubectl --context kind-region-b create clusterrolebinding argocd-manager \
  --clusterrole cluster-admin --serviceaccount kube-system:argocd-manager
TOKEN=$(kubectl --context kind-region-b -n kube-system create token argocd-manager --duration 720h)

mkdir -p ../bootstrap && cat > ../bootstrap/cluster-region-b.yaml <<EOF
# File: 03-gitops/bootstrap/cluster-region-b.yaml (NOT versioned: contains a token)
apiVersion: v1
kind: Secret
metadata:
  name: cluster-region-b
  namespace: argocd
  labels: { argocd.argoproj.io/secret-type: cluster }
type: Opaque
stringData:
  name: region-b
  server: https://region-b-control-plane:6443
  config: |
    { "bearerToken": "${TOKEN}", "tlsClientConfig": { "insecure": true } }
EOF
kubectl --context kind-region-a apply -f ../bootstrap/cluster-region-b.yaml
argocd cluster list           # region-b should show up ("Unknown" until something is deployed)
```

> `insecure: true` is for the lab only. In production you use `caData` and, on EKS, IRSA or *EKS Pod Identity* instead of tokens. With dozens of clusters this gets automated (Terraform, or the `cluster` generator with labels).

### 2.3 The `otel-stack` chart

Turn the Milestone 3 manifests into a chart with per-cluster values. Paths below are relative to `03-gitops/`.

`charts/otel-stack/Chart.yaml`:

```yaml
# File: 03-gitops/charts/otel-stack/Chart.yaml
apiVersion: v2
name: otel-stack
version: 0.1.0
```

`charts/otel-stack/values.yaml`:

```yaml
# File: 03-gitops/charts/otel-stack/values.yaml
cluster: local
region: local
env: dev                      # → deployment.environment.name (the gateway routing depends on it)
gateway:
  mode: k8s                   # k8s | external  (external = "ECS" gateway outside the cluster)
  endpoint: ""                # only with mode=external, e.g. gateway-ecs:4317
  replicas: 2
backends:
  lgtm: http://lgtm:4318
  jaeger: jaeger:4317
logFilter:
  conditions:                 # ← THE RULE YOU'LL CHANGE WITH A git push
    - 'resource.attributes["service.name"] == "svc-new" and severity_number < SEVERITY_NUMBER_WARN'
```

Copy `02-k8s/collectors/rbac.yaml` as-is to `charts/otel-stack/templates/rbac.yaml`:

```bash
cd "$(git rev-parse --show-toplevel)"
mkdir -p 03-gitops/charts/otel-stack/templates
cp 02-k8s/collectors/rbac.yaml 03-gitops/charts/otel-stack/templates/rbac.yaml
```

`charts/otel-stack/templates/instrumentation.yaml`:

```yaml
# File: 03-gitops/charts/otel-stack/templates/instrumentation.yaml
apiVersion: v1
kind: Namespace
metadata: { name: apps }
---
apiVersion: opentelemetry.io/v1alpha1
kind: Instrumentation
metadata: { name: default, namespace: apps }
spec:
  exporter:
    endpoint: http://agent-collector.observability.svc.cluster.local:4318
  propagators: [tracecontext, baggage]
  sampler: { type: parentbased_traceidratio, argument: "1" }
  env:
    - name: OTEL_RESOURCE_ATTRIBUTES
      value: "deployment.environment.name={{ .Values.env }}"
  python:
    env:
      - { name: OTEL_LOGS_EXPORTER, value: otlp }
      - { name: OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED, value: "true" }
```

`charts/otel-stack/templates/agent.yaml` (the Milestone 3 agent with values and a conditional exporter):

```yaml
# File: 03-gitops/charts/otel-stack/templates/agent.yaml
apiVersion: opentelemetry.io/v1beta1
kind: OpenTelemetryCollector
metadata: { name: agent, namespace: observability }
spec:
  mode: daemonset
  securityContext: { runAsUser: 0, runAsGroup: 0 }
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
          - /var/log/pods/observability_*/*/*.log
          - /var/log/pods/kube-system_*/*/*.log
          - /var/log/pods/argocd_*/*/*.log
          - /var/log/pods/apps_*/*/*.log
        start_at: end
        operators:
          - { type: container, id: container-parser }
          - { type: json_parser, if: 'body matches "^[{]"', severity: { parse_from: attributes.level } }
          - { type: move, if: 'attributes.msg != nil', from: attributes.msg, to: body }
    processors:
      memory_limiter: { check_interval: 1s, limit_percentage: 80, spike_limit_percentage: 20 }
      k8sattributes:
        auth_type: serviceAccount
        filter: { node_from_env_var: K8S_NODE_NAME }
        extract:
          metadata: [k8s.namespace.name, k8s.pod.name, k8s.pod.uid, k8s.deployment.name, k8s.node.name]
        pod_association:
          - sources: [{ from: resource_attribute, name: k8s.pod.uid }]
          - sources: [{ from: resource_attribute, name: k8s.pod.ip }]
          - sources: [{ from: connection }]
      transform/service-name:
        error_mode: ignore
        log_statements:
          - context: resource
            statements:
              - set(attributes["service.name"], attributes["k8s.deployment.name"]) where attributes["service.name"] == nil
      resource:
        attributes:
          - { key: k8s.cluster.name, value: {{ .Values.cluster | quote }}, action: upsert }
          - { key: cloud.region,     value: {{ .Values.region | quote }},  action: upsert }
      batch: {}
    exporters:
{{- if eq .Values.gateway.mode "k8s" }}
      loadbalancing:
        routing_key: traceID
        protocol: { otlp: { tls: { insecure: true } } }
        resolver:
          dns: { hostname: gateway-collector-headless.observability.svc.cluster.local, port: 4317 }
      otlp/gateway:
        endpoint: gateway-collector.observability.svc.cluster.local:4317
        tls: { insecure: true }
{{- else }}
      otlp/gateway:
        endpoint: {{ .Values.gateway.endpoint | quote }}
        tls: { insecure: true }
        sending_queue: { enabled: true }
        retry_on_failure: { enabled: true }
{{- end }}
    service:
      pipelines:
        traces:
          receivers: [otlp]
          processors: [memory_limiter, k8sattributes, resource, batch]
          exporters: [{{ if eq .Values.gateway.mode "k8s" }}loadbalancing{{ else }}otlp/gateway{{ end }}]
        metrics:
          receivers: [otlp]
          processors: [memory_limiter, k8sattributes, resource, batch]
          exporters: [otlp/gateway]
        logs:
          receivers: [otlp, filelog]
          processors: [memory_limiter, k8sattributes, transform/service-name, resource, batch]
          exporters: [otlp/gateway]
```

`charts/otel-stack/templates/gateway.yaml` (the Milestone 3 gateway + filter from values + self-telemetry):

```yaml
{{- if eq .Values.gateway.mode "k8s" }}
# File: 03-gitops/charts/otel-stack/templates/gateway.yaml (rendered only when gateway.mode is k8s)
apiVersion: opentelemetry.io/v1beta1
kind: OpenTelemetryCollector
metadata: { name: gateway, namespace: observability }
spec:
  mode: deployment
  replicas: {{ .Values.gateway.replicas }}
  resources: { limits: { memory: 512Mi } }
  env:
    - name: POD_NAME
      valueFrom: { fieldRef: { fieldPath: metadata.name } }
  config:
    receivers:
      otlp:
        protocols:
          grpc: { endpoint: 0.0.0.0:4317 }
          http: { endpoint: 0.0.0.0:4318 }
      prometheus/self:
        config:
          scrape_configs:
            - job_name: otelcol
              scrape_interval: 10s
              static_configs:
                - targets: ["localhost:8888"]
                  labels: { cluster: {{ .Values.cluster | quote }}, pod: "${env:POD_NAME}" }
    processors:
      memory_limiter: { check_interval: 1s, limit_percentage: 80, spike_limit_percentage: 20 }
      filter/noisy-logs:
        error_mode: ignore
        logs:
          log_record:
{{- range .Values.logFilter.conditions }}
            - {{ . | quote }}
{{- end }}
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
        endpoint: {{ .Values.backends.lgtm | quote }}
        sending_queue: { enabled: true }
        retry_on_failure: { enabled: true }
      otlp/jaeger:
        endpoint: {{ .Values.backends.jaeger | quote }}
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
          receivers: [otlp, prometheus/self]
          processors: [memory_limiter, batch]
          exporters: [otlphttp/lgtm]
        logs:
          receivers: [otlp]
          processors: [memory_limiter, filter/noisy-logs, transform/pii, batch]
          exporters: [otlphttp/lgtm]
      telemetry:
        metrics:
          level: detailed
          readers:
            - pull: { exporter: { prometheus: { host: 0.0.0.0, port: 8888 } } }
{{- end }}
```

Validate locally **before** pushing:

```bash
cd "$(git rev-parse --show-toplevel)/03-gitops"
helm template t charts/otel-stack --set cluster=region-a --set env=prod | less
helm template t charts/otel-stack --set gateway.mode=external --set gateway.endpoint=gateway-ecs:4317 \
  | grep -A4 "otlp/gateway:"
```

### 2.4 The `demo-apps` chart

From `03-gitops/`:

```bash
mkdir -p charts/demo-apps/templates
printf 'apiVersion: v2\nname: demo-apps\nversion: 0.1.0\n' > charts/demo-apps/Chart.yaml
cp ../02-k8s/apps/apps.yaml ../02-k8s/apps/loadgen.yaml ../02-k8s/apps/legacy.yaml charts/demo-apps/templates/
```

Add `charts/demo-apps/templates/telemetrygen.yaml` (the "noisy" service the rule filters):

```yaml
# File: 03-gitops/charts/demo-apps/templates/telemetrygen.yaml
apiVersion: apps/v1
kind: Deployment
metadata: { name: svc-new, namespace: apps }
spec:
  replicas: 1
  selector: { matchLabels: { app: svc-new } }
  template:
    metadata: { labels: { app: svc-new } }
    spec:
      containers:
        - name: tg
          image: ghcr.io/open-telemetry/opentelemetry-collector-contrib/telemetrygen:latest
          args: [logs, --otlp-endpoint, agent-collector.observability.svc.cluster.local:4317, --otlp-insecure,
                 --rate, "5", --duration, 8760h, --service, svc-new,
                 --severity-text, WARN, --severity-number, "13", --body, "reconciliation warning"]
```

> It emits **WARN** on purpose: the current rule (`< WARN`) does **not** drop it. In step 2.7 you'll change the rule so it does.

### 2.5 The ApplicationSets

`appsets/cert-manager.yaml`:

```yaml
# File: 03-gitops/appsets/cert-manager.yaml
apiVersion: argoproj.io/v1alpha1
kind: ApplicationSet
metadata: { name: cert-manager, namespace: argocd }
spec:
  goTemplate: true
  generators:
    - list:
        elements:
          - { cluster: region-a, url: https://kubernetes.default.svc }
          - { cluster: region-b, url: https://region-b-control-plane:6443 }
  template:
    metadata: { name: 'cert-manager-{{.cluster}}' }
    spec:
      project: default
      source:
        repoURL: https://charts.jetstack.io
        chart: cert-manager
        targetRevision: v1.16.2            # PIN the current version: helm search repo jetstack/cert-manager
        helm: { valuesObject: { crds: { enabled: true } } }
      destination: { server: '{{.url}}', namespace: cert-manager }
      syncPolicy:
        automated: { prune: true, selfHeal: true }
        syncOptions: [CreateNamespace=true, ServerSideApply=true]
```

`appsets/otel-operator.yaml`: copy `appsets/cert-manager.yaml` and change `metadata.name` to `otel-operator`, plus these fields of `spec.template` (`goTemplate` and `generators` stay the same):

```yaml
# File: 03-gitops/appsets/otel-operator.yaml · fields that differ from cert-manager.yaml (inside spec.template)
    metadata: { name: 'otel-operator-{{.cluster}}' }
      source:
        repoURL: https://open-telemetry.github.io/opentelemetry-helm-charts
        chart: opentelemetry-operator
        targetRevision: <version>            # helm search repo open-telemetry/opentelemetry-operator
        helm:
          valuesObject:
            manager: { collectorImage: { repository: otel/opentelemetry-collector-contrib } }
      destination: { server: '{{.url}}', namespace: opentelemetry-operator-system }
      syncPolicy:
        automated: { prune: true, selfHeal: true }
        syncOptions: [CreateNamespace=true, ServerSideApply=true]
        retry: { limit: 10, backoff: { duration: 30s, factor: 2, maxDuration: 5m } }   # waits for cert-manager
```

`appsets/otel-stack.yaml` (**this is where per-cluster differences live**):

```yaml
# File: 03-gitops/appsets/otel-stack.yaml
apiVersion: argoproj.io/v1alpha1
kind: ApplicationSet
metadata: { name: otel-stack, namespace: argocd }
spec:
  goTemplate: true
  goTemplateOptions: ["missingkey=error"]
  generators:
    - list:
        elements:
          - { cluster: region-a, url: https://kubernetes.default.svc,        region: mx-central-sim, env: prod, gatewayMode: k8s, gatewayEndpoint: "" }
          - { cluster: region-b, url: https://region-b-control-plane:6443,  region: us-east-sim,    env: dev,  gatewayMode: k8s, gatewayEndpoint: "" }
  template:
    metadata: { name: 'otel-stack-{{.cluster}}' }
    spec:
      project: default
      source:
        repoURL: https://github.com/<org>/otel-lab.git     # this same repo ($REPO_URL)
        targetRevision: practice/<your-username>          # YOUR branch, not master
        path: 03-gitops/charts/otel-stack
        helm:
          valuesObject:
            cluster: '{{.cluster}}'
            region: '{{.region}}'
            env: '{{.env}}'
            gateway: { mode: '{{.gatewayMode}}', endpoint: '{{.gatewayEndpoint}}' }
      destination: { server: '{{.url}}', namespace: observability }
      syncPolicy:
        automated: { prune: true, selfHeal: true }
        syncOptions: [CreateNamespace=true, ServerSideApply=true, SkipDryRunOnMissingResource=true]  # the CRDs don't exist yet
        retry: { limit: 10, backoff: { duration: 30s, factor: 2, maxDuration: 5m } }
```

`appsets/demo-apps.yaml`: same skeleton as `otel-stack` (same `repoURL` and the same branch in `targetRevision`), with `path: 03-gitops/charts/demo-apps`, `destination.namespace: apps`, no `valuesObject` and `name: 'demo-apps-{{.cluster}}'`.

### 2.6 Deploy

```bash
cd "$(git rev-parse --show-toplevel)"
git status --short 03-gitops/bootstrap     # must be empty: the token is NOT versioned
git add . && git commit -m "Milestone 4: charts and ApplicationSets" && git push -u origin HEAD
kubectl --context kind-region-a apply -n argocd -f 03-gitops/appsets/
argocd app list            # 8 Applications (4 per cluster)
```

Wait until everything is `Synced/Healthy` (5–10 min). The first `otel-stack` attempts will fail until the Operator's CRDs exist: that's `retry` at work.

> **Ordering lesson (Milestone 3 again):** if `demo-apps` created the pods **before** the `Instrumentation` existed, they don't have the initContainer. Check and fix it:
> ```bash
> for c in region-a region-b; do kubectl --context kind-$c -n apps rollout restart deploy/java-app deploy/py-app; done
> ```
> In a real deployment this is solved with *sync waves* (`argocd.argoproj.io/sync-wave`) or dependencies between apps, and coordinated with the teams that own each service.

**Verify in Grafana** (<http://localhost:3000>): traces with `k8s.cluster.name = region-a` (prod) and logs from both clusters. **Jaeger** shows traces from **both** clusters, because `region-b` is `dev` and, per the routing rule, only goes to Jaeger.

### 2.7 The change that propagates: one `git push`, two clusters

Tighten the rule to also drop `svc-new`'s WARN logs. In `03-gitops/charts/otel-stack/values.yaml`:

```yaml
# File: 03-gitops/charts/otel-stack/values.yaml · replace logFilter:
logFilter:
  conditions:
    - 'resource.attributes["service.name"] == "svc-new" and severity_number < SEVERITY_NUMBER_ERROR'
```

```bash
cd "$(git rev-parse --show-toplevel)"
git commit -am "Filter: drop WARN from svc-new" && git push
argocd app get otel-stack-region-a --refresh >/dev/null; argocd app get otel-stack-region-b --refresh >/dev/null
for c in region-a region-b; do
  kubectl --context kind-$c -n observability get otelcol gateway -o yaml | grep -A2 log_record
done
```

- The Operator detects the config change and does a *rolling restart* of the gateways.
- In Loki, `{service_name="svc-new"}` stops receiving new logs from **both** clusters.
- Roll back with `git revert HEAD && git push` and watch them come back.

> **What a cluster fleet looks like in miniature:** the rule lives in a single place and per-cluster values in the generator. With dozens of clusters you'd replace the `list` generator with the `cluster` generator (with labels on the registration Secrets: `env=prod`, `region=…`) and roll out in waves: `dev` first, then a canary `prod` cluster, then the rest (*progressive syncs* or separate ApplicationSets per wave).

---

## 3. On-prem → S3 (1 h)

### 3.1 MinIO as "S3"

Add to `03-gitops/shared/docker-compose.yaml`, under `services:`:

```yaml
# File: 03-gitops/shared/docker-compose.yaml · add under services:
  minio:
    image: minio/minio:RELEASE.2025-04-22T22-12-26Z   # community image: pin an existing tag
    container_name: minio
    command: server /data --console-address :9001
    environment: { MINIO_ROOT_USER: minioadmin, MINIO_ROOT_PASSWORD: minioadmin }
    ports: ["9001:9001"]                               # web console
  minio-init:
    image: amazon/aws-cli:latest
    depends_on: [minio]
    environment: { AWS_ACCESS_KEY_ID: minioadmin, AWS_SECRET_ACCESS_KEY: minioadmin, AWS_DEFAULT_REGION: us-east-1 }
    entrypoint: ["/bin/sh", "-c", "sleep 5; aws --endpoint-url http://minio:9000 s3 mb s3://onprem-telemetry || true"]
```

> If the MinIO image isn't available, any S3-compatible server works (e.g. SeaweedFS with `server -s3`). Just change the `endpoint`.

### 3.2 "On-prem" collector with `awss3exporter`

`03-gitops/shared/onprem-collector.yaml`:

```yaml
# File: 03-gitops/shared/onprem-collector.yaml
receivers:
  filelog:
    include: [/var/log/onprem/*.log]
    start_at: beginning
    operators:
      - type: json_parser
        timestamp: { parse_from: attributes.ts, layout_type: gotime, layout: "2006-01-02T15:04:05.999999Z07:00" }
        severity: { parse_from: attributes.level }
      - { type: move, from: attributes.msg, to: body }
      - { type: remove, field: attributes.ts }
      - { type: add, field: 'resource["service.name"]', value: payments-onprem }
      - { type: add, field: 'resource["deployment.environment.name"]', value: prod }
processors:
  batch: { timeout: 10s }
exporters:
  awss3:
    s3uploader:
      region: us-east-1
      s3_bucket: onprem-telemetry
      s3_prefix: logs
      s3_partition_format: "year=%Y/month=%m/day=%d/hour=%H/minute=%M"
      endpoint: http://minio:9000
      s3_force_path_style: true
    marshaler: otlp_json
service:
  pipelines:
    logs: { receivers: [filelog], processors: [batch], exporters: [awss3] }
```

Add the service to `03-gitops/shared/docker-compose.yaml`, under `services:`:

```yaml
# File: 03-gitops/shared/docker-compose.yaml · add under services:
  onprem-collector:
    image: otel/opentelemetry-collector-contrib:latest
    container_name: onprem-collector
    command: ["--config=/etc/otelcol/config.yaml"]
    volumes:
      - ./onprem-collector.yaml:/etc/otelcol/config.yaml:ro
      - ./onprem-logs:/var/log/onprem:ro
    environment: { AWS_ACCESS_KEY_ID: minioadmin, AWS_SECRET_ACCESS_KEY: minioadmin }
    depends_on: [minio-init]
```

Copy `loggen.py` from Milestone 2 into `03-gitops/shared/`, change the file path to `onprem-logs/legacy.log` and run it:

```bash
cd "$(git rev-parse --show-toplevel)/03-gitops/shared"
cp ../../01-compose/loggen.py .
sed -i '' 's#logs/legacy.log#onprem-logs/legacy.log#' loggen.py   # on Linux: sed -i (without '')
mkdir -p onprem-logs && python3 loggen.py &
docker compose up -d minio minio-init onprem-collector
# after 2–3 min:
docker compose run --rm --entrypoint sh minio-init -c \
  "aws --endpoint-url http://minio:9000 s3 ls --recursive s3://onprem-telemetry/ | tail"
```

You should see objects like `logs/year=2026/month=12/day=03/hour=17/minute=42/logs_….json`.

### 3.3 Read from S3 with `awss3receiver` (in the "ECS" gateway)

The receiver is **alpha** and has two modes:
- **time-range:** reads a fixed range (`starttime`–`endtime`) and finishes. Useful for *backfill*.
- **SQS:** listens for S3 notifications on a queue and processes each new object. This is the mode for continuous operation on real AWS.

The lab uses time-range. The config goes inside `03-gitops/shared/gateway-ecs.yaml` (you create it in section 4) and takes the range from environment variables:

```yaml
# File: 03-gitops/shared/gateway-ecs.yaml · add under receivers: (section 4)
receivers:
  awss3:
    starttime: "${env:S3_START}"
    endtime: "${env:S3_END}"
    s3downloader:
      region: us-east-1
      s3_bucket: onprem-telemetry
      s3_prefix: logs
      s3_partition: minute          # must match the exporter's partitioning
      endpoint: http://minio:9000
      s3_force_path_style: true
```

> Check the field names in the `awss3receiver` and `awss3exporter` READMEs for your version: being alpha, they change.

---

## 4. "ECS" gateway outside Kubernetes (1 h)

An ECS *task definition* is basically: image + config (file or variable) + environment variables + ports + health check. That's simulated with a standalone container.

`03-gitops/shared/gateway-ecs.yaml`: copy the `config:` section of the `gateway.yaml` template, de-indented and without the `{{ }}` lines, with these changes:

- Add the `awss3` receiver from section 3.3.
- In `prometheus/self`, use `labels: { cluster: ecs, pod: gateway-ecs }`.
- In `filter/noisy-logs`, put the current condition directly.
- Exporters: `endpoint: http://lgtm:4318` and `endpoint: jaeger:4317`.
- Logs pipeline: `receivers: [otlp, awss3]`.

Add the service to `03-gitops/shared/docker-compose.yaml`, under `services:`:

```yaml
# File: 03-gitops/shared/docker-compose.yaml · add under services:
  gateway-ecs:
    image: otel/opentelemetry-collector-contrib:latest
    container_name: gateway-ecs
    command: ["--config=/etc/otelcol/config.yaml"]
    volumes: ["./gateway-ecs.yaml:/etc/otelcol/config.yaml:ro"]
    environment:
      AWS_ACCESS_KEY_ID: minioadmin
      AWS_SECRET_ACCESS_KEY: minioadmin
      S3_START: ${S3_START:-2026-01-01 00:00}
      S3_END: ${S3_END:-2026-01-01 00:01}
    ports: ["13133:13133", "8889:8888"]
```

Run the *backfill* for the last 15 min (from `03-gitops/shared/`):

```bash
export S3_START="$(date -u -v-15M '+%Y-%m-%d %H:%M')" S3_END="$(date -u '+%Y-%m-%d %H:%M')"   # on Linux: date -u -d '15 min ago' …
docker compose up -d --force-recreate gateway-ecs
curl -s localhost:13133 | jq .status
docker logs gateway-ecs 2>&1 | grep -i s3 | tail
```

In Loki, `{service_name="payments-onprem"}` should show the logs with their **original** timestamp.

### 4.1 Point `region-b` at the "ECS" gateway (via Git)

In `03-gitops/appsets/otel-stack.yaml`, change the `region-b` element:

```yaml
# File: 03-gitops/appsets/otel-stack.yaml · replace the region-b element in generators[0].list.elements
          - { cluster: region-b, url: https://region-b-control-plane:6443, region: us-east-sim, env: dev, gatewayMode: external, gatewayEndpoint: "gateway-ecs:4317" }
```

```bash
cd "$(git rev-parse --show-toplevel)"
git commit -am "region-b uses the ECS gateway" && git push
kubectl --context kind-region-a apply -n argocd -f 03-gitops/appsets/otel-stack.yaml   # the appset doesn't manage itself
kubectl --context kind-region-b -n observability get otelcol      # the gateway is gone (prune)
```

Check in Prometheus that `otelcol_receiver_accepted_spans` with `cluster="ecs"` now **goes up**.

> **For the sidecar vs. central service discussion on ECS:**
> - **Sidecar:** one collector per task. Isolates failures and scales on its own, but multiplies CPU and memory per task and forces changes to every *task definition*.
> - **Central service (gateway):** lower cost, a single place to apply filters, PII and sampling. Needs its own autoscaling, a load balancer and high availability, and is a shared point of failure.
> - The usual approach combines both: a lightweight sidecar (or the SDK) sending to a central gateway.

### 4.2 (Optional, costs money) Real ECS Fargate

Only if you have a personal AWS account and budget, and **tearing everything down afterwards**:

1. Store the config in SSM Parameter Store (`/otel-lab/gateway-config`).
2. Create a *task definition* with the `otel/opentelemetry-collector-contrib` or ADOT (`public.ecr.aws/aws-observability/aws-otel-collector`) image, with `command: ["--config=env:OTELCOL_CONFIG"]` and `secrets: [{ name: OTELCOL_CONFIG, valueFrom: <parameter ARN> }]`.
3. Create a Fargate service with an NLB on 4317.
4. **Gotcha:** the contrib image is *distroless* (no `curl` or `sh`), so the ECS health check can't use `curl`. ADOT ships a `/healthcheck` binary for this.
5. `aws ecs delete-service --force`, delete the cluster, the NLB and the parameter, and check **Billing** the next day.

---

## 5. Operations: the collector watches itself (45 min)

In Grafana, create an **"OTel Collectors"** dashboard with these panels. First confirm the exact names in *Explore → Metrics browser*, filtering by `otelcol_`:

| Panel | PromQL (adjust suffixes like `_total` if needed) |
|---|---|
| Accepted spans/s | `sum by (cluster) (rate(otelcol_receiver_accepted_spans_total[1m]))` |
| Refused spans/s (backpressure) | `sum by (cluster) (rate(otelcol_receiver_refused_spans_total[1m]))` |
| Sent per exporter | `sum by (cluster, exporter) (rate(otelcol_exporter_sent_spans_total[1m]))` |
| Failed per exporter | `sum by (cluster, exporter) (rate(otelcol_exporter_send_failed_spans_total[1m]))` |
| Queue usage (%) | `100 * max by (cluster, exporter) (otelcol_exporter_queue_size / otelcol_exporter_queue_capacity)` |
| RSS memory per pod | `max by (cluster, pod) (otelcol_process_memory_rss_bytes)` |
| Logs dropped by filter | `sum by (cluster) (rate(otelcol_processor_incoming_items_total{processor="filter/noisy-logs"}[1m])) - sum by (cluster) (rate(otelcol_processor_outgoing_items_total{processor="filter/noisy-logs"}[1m]))` |
| Collectors up | `count by (cluster) (up{job="otelcol"} == 1)` |

**Simulate a backend outage:**

```bash
docker stop jaeger      # 5 minutes
```

Watch the dashboard: "Failed" and "Queue usage" for `otlp/jaeger` rise in every cluster, while `otlphttp/lgtm` stays flat. Then:

```bash
docker start jaeger     # the queue drops to 0
```

Create a Grafana **alert**: queue > 80 % for 5 min. Write down which thresholds you'd propose for a production environment.

**Health check:** `curl localhost:13133` (ECS) and, in K8s, `kubectl -n observability describe pod -l app.kubernetes.io/component=opentelemetry-collector | grep -i liveness`. The Operator configures probes automatically when the `health_check` extension exists.

Export the dashboard (*Share → Export → JSON*) to `03-gitops/dashboards/otel-collectors.json` and push it to your branch.

> **For a 99.95 % SLO:** watch the refused rate (saturation), failures per exporter (backend problems), queue usage (time before data loss), memory vs. the `memory_limiter` limit and the number of healthy replicas. 99.95 % is ~22 min of downtime per month: you need replicas, a PodDisruptionBudget and a persistent queue (`file_storage`) in the gateway.

---

## 6. Common problems

| Symptom | Cause | Fix |
|---|---|---|
| `region-b` is `Unknown`/`Failed` in ArgoCD | The server URL uses `127.0.0.1`, or the token expired | Use `https://region-b-control-plane:6443` and regenerate the token |
| `otel-stack` fails with "no matches for kind OpenTelemetryCollector" | The Operator hasn't installed the CRDs yet | `SkipDryRunOnMissingResource=true` and `retry`; wait |
| ArgoCD doesn't see the Git change | Polling every ~3 min | `argocd app get <app> --refresh` or *Refresh* in the UI |
| App pods have no initContainer | They were created before the `Instrumentation` | `rollout restart`; *sync waves* |
| Pods can't resolve `lgtm` | DNS for the `kind` network isn't propagated | Use the container IP in the backends values |
| `awss3receiver` reads nothing | Range in local time instead of UTC, or a different partitioning | `date -u`; `s3_partition` equal to the exporter's partitioning |
| The S3 exporter returns `AccessDenied` or `NoSuchBucket` | Missing credentials, the bucket doesn't exist or *path style* is missing | Check `minio-init`, the `AWS_*` variables and `s3_force_path_style: true` |
| `helm template` fails | A stray `{{ }}` in the YAML or bad indentation in `range` | `helm template --debug` |

---

## 7. You've got it if… ✅

- [ ] A **single `git push`** changes the filtering rule in `region-a` and `region-b`, and a `git revert` undoes it.
- [ ] The `payments-onprem` logs reach Loki through S3 (MinIO), with their original timestamp.
- [ ] `region-b` sends to a gateway running **outside** Kubernetes, and the change was made through Git.
- [ ] With the dashboard you can tell whether the collectors are healthy and see the effect of a backend outage.
- [ ] You answer questions 7 to 10 of the [self-assessment](README.md#self-assessment) with examples from your lab.

## 8. For `NOTES.md`

- How a cluster is registered in ArgoCD and how you'd do it for dozens (`cluster` generator + labels + waves).
- Ordering problems (CRDs, `Instrumentation` before pods) and how they're solved.
- `awss3receiver` modes and why production uses SQS.
- Sidecar vs. gateway trade-offs on ECS, and the health check gotcha with distroless images.
- Your list of metrics and thresholds for the 99.95 % SLO.

## 9. Cleanup

```bash
kind delete cluster --name region-a; kind delete cluster --name region-b
cd "$(git rev-parse --show-toplevel)/03-gitops/shared" && docker compose down -v
kill %1 2>/dev/null   # loggen
```

If you used real AWS, confirm in the console that **nothing** is left running.

---

## What's next?

With all 4 milestones done you can:
1. Answer the 10 [self-assessment](README.md#self-assessment) questions with your own examples. Record yourself explaining 3 of them.
2. Turn your `NOTES.md` into review questions for other people on the team (the question plus each red flag in the answer).
3. Share findings that are useful for everyone (e.g. deployment ordering risks or the cost of sidecars on ECS) with whoever maintains this repo, so they can be folded into the guides on `master`.
4. If you have access to a commercial vendor (Datadog, New Relic, Honeycomb…), change **only the exporters** (the apps are untouched) and repeat the verification.
5. Optional: the CNCF [OpenTelemetry Certified Associate (OTCA)](https://www.cncf.io/training/certification/otca/) certification. This lab covers a good part of the curriculum, especially the Collector.

**Previous:** [Milestone 3](Milestone_3_Kubernetes_Operator.md) · **Index:** [README](README.md)
