# otel-lab · OpenTelemetry hands-on lab

A guided lab in 4 milestones (≈ 20 h) to practice OpenTelemetry fundamentals: from a first pipeline with Docker Compose to multi-cluster GitOps with the OpenTelemetry Operator. The guides, supporting material and self-assessment live in [`guides/`](guides/README.md).

## How to use this repo

`master` is the **shared starting point**: it only contains the guides and an empty `NOTES.md`. Each person does the exercises **on their own branch**.

```bash
git clone <this-repo-url> otel-lab && cd otel-lab
git switch -c practice/<your-username>      # e.g. practice/jdoe
```

Then follow the [Milestone 1 guide](guides/Milestone_1_First_Pipeline_Compose.md). Each guide tells you which directories to create and where to run each command; none of them exist on `master`. After the 4 milestones your branch will contain:

```
otel-lab/
├── CLAUDE.md       # context for Claude Code (purpose, branch model, conventions)
├── .gitignore      # comes from master: ignores the jar, HELP.md, target/, logs and secrets the lab generates
├── guides/         # the guides (come from master; don't modify them on your branch)
├── NOTES.md        # your logbook
├── 01-compose/     # Milestones 1 and 2
├── 02-k8s/         # Milestone 3
└── 03-gitops/      # Milestone 4 (ArgoCD reads from your branch)
```

### Rules

- **Don't commit or open PRs against `master` with your practice work.** Push your branch if you want a backup or a review: `git push -u origin HEAD`.
- Don't version secrets: tokens, kubeconfigs or `03-gitops/bootstrap/`.
- Don't remove entries from the root `.gitignore`: it comes from `master` so that generated files (the Java agent, `HELP.md`, `target/`…) stay ignored on **every** branch, including when you switch back to `master`.
- Found a mistake in the guides? Fix it on a separate branch created from `master` (not from your practice branch) and open a PR against `master`.
