# CLAUDE.md

## Purpose

`otel-lab` is a hands-on lab for practicing **OpenTelemetry fundamentals**, shared across the organization. It is a learning resource, not a product: there is no application code to ship. The content is a sequence of 4 guided milestones (≈ 20 h) in `guides/`:

1. **Docker Compose:** auto-instrumented Python and Java apps → your own collector → `grafana/otel-lgtm`.
2. **Collector processors:** filtering, tail sampling, PII masking with OTTL/`redaction`, multi-backend via the `routing` connector, log parsing and patterns.
3. **Kubernetes (`kind`):** OpenTelemetry Operator, injection via `Instrumentation` and initContainers, agent (DaemonSet) + gateway (Deployment) topology.
4. **Operations:** multi-cluster GitOps with ArgoCD ApplicationSets, on-prem → S3 (MinIO), a gateway outside K8s ("ECS"), and collector self-telemetry.

Backends are local and free: `grafana/otel-lgtm` (Tempo, Prometheus, Loki, Grafana) and Jaeger as a second vendor. Commercial vendors (Datadog, etc.) only appear as examples of "you'd just swap the exporter".

## Branch model (important)

- **`master` is the clean starting point.** It contains only `README.md`, `CLAUDE.md`, `NOTES.md` (empty) and `guides/`. Never add lab output to `master`.
- **Practitioners work on `practice/<username>` branches.** The directories `01-compose/`, `02-k8s/` and `03-gitops/` are created by following the guides and exist **only** on those branches. In Milestone 4, ArgoCD reads from the practitioner's branch (`targetRevision: practice/<username>`).
- Changes to the guides themselves go on a separate branch from `master` and come back via PR to `master`.

Check the current branch before doing anything: what's appropriate differs a lot between `master` and a practice branch.

## Layout

```
README.md            # how to use the repo (clone → branch → Milestone 1)
CLAUDE.md            # this file
NOTES.md             # empty on master; the practitioner's logbook on their branch
guides/
  README.md          # index, conventions, general supporting material, self-assessment (10 questions)
  Milestone_1_First_Pipeline_Compose.md
  Milestone_2_Processors_Routing_Logs.md
  Milestone_3_Kubernetes_Operator.md
  Milestone_4_GitOps_AWS_Operations.md
```

## When editing the guides (on a branch off `master`)

- **Language:** English throughout, including code comments, log messages, commit messages and identifiers.
- **Narrative:** focus on OTel fundamentals. Don't reference specific clients, internal projects or private documents; the repo is shared organization-wide. Any links must be public.
- **Paths:** all file operations target this repo. Use `cd "$(git rev-parse --show-toplevel)/<dir>"` instead of absolute paths like `~/code/...`. Every step that creates files must say which directory to create/enter and where commands run.
- **Each guide keeps the same structure:** Supporting material (optional) → Before you start → numbered steps → verification → common problems → "You've got it if…" checklist → "For `NOTES.md`" → cleanup/commit.
- **Identifiers are shared across milestones.** If you rename one, update it in every guide. Key ones: services `checkout-py`, `pricing-java`, `svc-new`, `svc-legacy`, `payments-legacy`, `payments-onprem`; processors `filter/noisy-logs`, `transform/pii`, `redaction`, `tail_sampling` (policies `errors`, `slow`, `rest-50`); exporters `otlphttp/lgtm`, `otlp/jaeger`; endpoint `/payment`; masks `[EMAIL]`, `[CARD]`, `[TAX_ID]`; clusters `region-a`, `region-b`; script `measure.sh`, generator `loggen.py`.
- Milestone 2's "full reference config" becomes the Milestone 3 gateway and the Milestone 4 chart template: keep those three in sync.
- Collector components (especially *alpha* ones like `awss3receiver`, and `routingconnector` syntax) and CRD `apiVersion`s change often. When updating config, check the component READMEs in `opentelemetry-collector-contrib` and keep the "verify against your version" notes.
- Validate collector configs you change: `docker run --rm -v "$PWD/<file>:/c.yaml:ro" otel/opentelemetry-collector-contrib:latest validate --config=/c.yaml`. For the chart: `helm template`.

## When helping a practitioner (on a `practice/*` branch)

- The goal is **learning**. Prefer explaining why something fails and pointing to the relevant guide section over silently writing the whole solution, unless they ask for it directly.
- Follow the guide's paths and names so their work stays comparable with the reference configs.
- Never push to or open PRs against `master` from a practice branch. Never commit tokens, kubeconfigs or `03-gitops/bootstrap/`.
- Encourage writing findings and gotchas in `NOTES.md`.
