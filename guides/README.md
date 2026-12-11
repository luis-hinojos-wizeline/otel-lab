# OpenTelemetry hands-on guides

A lab to practice **OpenTelemetry fundamentals**: signals and auto-instrumentation, the Collector and its pipelines, the Operator on Kubernetes, and operating at scale. The backend is [`grafana/otel-lgtm`](https://grafana.com/docs/opentelemetry/docker-lgtm/) (Grafana + Tempo + Prometheus + Loki in one container) with **Jaeger** as a second vendor. Switching backends in OTel is just switching an *exporter*: that idea runs through the whole lab.

Each guide builds on the result of the previous one and is done in order. The workflow (`master` branch → your practice branch) is described in the [root README](../README.md).

| Milestone | Guide | Time | What you build | Fundamentals you practice |
|---|---|---|---|---|
| 1 | [First pipeline with Docker Compose](Milestone_1_First_Pipeline_Compose.md) | ≈ 4 h | Python + Java apps auto-instrumented → your collector → `otel-lgtm` | Signals, *resource*, OTLP, context propagation, anatomy of the collector |
| 2 | [Processors, routing and logs](Milestone_2_Processors_Routing_Logs.md) | ≈ 5 h | 50 % filtering, tail sampling, PII, 2 backends, log patterns | Processor order, OTTL, sampling, masking, *routing connector*, log parsing |
| 3 | [Kubernetes and the Operator](Milestone_3_Kubernetes_Operator.md) | ≈ 5.5 h | `kind` + Operator, DaemonSet agent, gateway ×2, injection via annotation | Auto-instrumentation via initContainer, agent/gateway topology, `k8sattributes` |
| 4 | [GitOps, AWS and operations](Milestone_4_GitOps_AWS_Operations.md) | ≈ 5 h | ArgoCD ApplicationSet on 2 clusters, S3 (MinIO), "ECS" gateway, dashboard | Multi-cluster deployment, collectors outside K8s, self-telemetry and collector health |

**Out of scope:** in-depth manual instrumentation with SDKs, writing custom collector components, eBPF and designing storage backends.

## Structure of each guide

1. **Supporting material (optional):** readings and docs for the milestone's topic.
2. **Before you start:** requirements, directories to create and file layout.
3. **Numbered steps** with full config to copy, explained line by line where it matters.
4. **Verification:** what you should see and where.
5. **Common problems:** symptom → cause → fix.
6. **You've got it if…:** the milestone checklist.
7. **For `NOTES.md`:** what to write down in your logbook.

## Conventions

- Everything is built **in this same repo**, on your `practice/<your-username>` branch. `master` only holds the guides and an empty `NOTES.md`: you create the `01-compose/`, `02-k8s/` and `03-gitops/` directories at the start of each milestone and they **never go to `master`**.
- Paths in the guides are relative to the repo root, unless the guide says you're inside a directory. `cd "$(git rev-parse --show-toplevel)"` takes you to the root, wherever you cloned it.
- Every snippet that belongs to a file starts with a comment naming it, relative to the repo root: `# File: 01-compose/collector.yaml`. If it's only a fragment, the comment says where it goes (`· add under processors:`) or what it replaces.
- Docker Compose: after changing `collector.yaml` or a service in `docker-compose.yaml`, validate and run `docker compose up -d --force-recreate <service>`; after changing app code, `docker compose up -d --build <service>`. `docker compose restart` does **not** apply Compose changes. See [Milestone 2, section 0.4](Milestone_2_Processors_Routing_Logs.md#04-how-to-apply-a-change).
- The root `.gitignore` comes from `master` and already ignores what the lab generates (Java agent, `HELP.md`, `target/`, logs, `03-gitops/bootstrap/`), so those files don't show up as changes on any branch.
- The guides use `latest` for some images to avoid pinning versions that age. **Pin versions** as soon as you confirm them and write them down in `NOTES.md`.
- Always use the **contrib** distribution of the collector: the others don't include `filelog`, `k8sattributes`, `routing` or `awss3`.
- Collector components and CRD versions (`v1beta1`, `v1alpha1`) change often. If a `validate` fails, the component's README in [opentelemetry-collector-contrib](https://github.com/open-telemetry/opentelemetry-collector-contrib) wins. Check the current docs before copying examples from blog posts.
- Validate every config before using it: `otelcol-contrib validate --config=…` (or via `docker run … validate`).

## General supporting material (optional)

Each guide also lists the readings specific to its milestone.

| Resource | Type | What for |
|---|---|---|
| [Getting Started with OpenTelemetry (LFS148)](https://training.linuxfoundation.org/training/getting-started-with-opentelemetry-lfs148/) | Free Linux Foundation course, ~10 h, with labs | Signals, SDK/API and collector |
| [OpenTelemetry: Concepts](https://opentelemetry.io/docs/concepts/) | Docs | Signals, resource, context propagation, semantic conventions, OTLP |
| [Collector documentation](https://opentelemetry.io/docs/collector/) | Docs | Architecture, configuration and deployment patterns |
| [Operator: Injecting Auto-instrumentation](https://opentelemetry.io/docs/platforms/kubernetes/operator/automatic/) | Docs | The `Instrumentation` CRD and `inject-<lang>` annotations |
| [Learning OpenTelemetry (O'Reilly, Young & Parker, 2024)](https://www.oreilly.com/library/view/learning-opentelemetry/9781098147174/) | Book (~170 pages) | Architecture and operations; chapters on the Collector and on rolling out in an organization |
| [opentelemetry-collector-contrib](https://github.com/open-telemetry/opentelemetry-collector-contrib) | Repo | README for each component |
| [OTTL](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/pkg/ottl) | Repo | Condition language for `filter`, `transform` and `routing` |
| [OpenTelemetry Demo](https://opentelemetry.io/docs/demo/) | Demo | Polyglot microservices, already instrumented (heavy) |

**Certification (optional):** the CNCF [OpenTelemetry Certified Associate (OTCA)](https://www.cncf.io/training/certification/otca/), with 26 % of the weight on the Collector. See also [Is the OTCA for you?](https://opentelemetry.io/blog/2025/otca-for-newcomers-and-advanced-users/), the [Splunk community study guide](https://community.splunk.com/t5/Community-Blog/The-OpenTelemetry-Certified-Associate-OTCA-Exam/ba-p/757779) and the [OpenTelemetry training page](https://opentelemetry.io/training/).

## Self-assessment

After the 4 milestones you should be able to answer these with examples from your lab:

1. What's the difference between the agent and gateway deployment patterns? When would you use each, and where does `tail_sampling` go?
2. Why does `memory_limiter` go first and `batch` last?
3. An annotated pod doesn't get the initContainer. List 4 possible causes.
4. How would you send only production to a second vendor without doubling dev costs?
5. How would you cut log volume by 50 % without losing the ability to diagnose errors?
6. Where do you mask PII, and why in the collector rather than in the backend?
7. Which of the collector's own metrics would you watch to sustain 99.95 % uptime?
8. How do you deploy the same collector to dozens of clusters with per-region or per-environment variations using ArgoCD?
9. Sidecar vs. central service on ECS: what are the cost and operational trade-offs?
10. What happens to the data if the external backend is down for 10 minutes? (Think `sending_queue`, `retry_on_failure` and persistent storage.)
