---
name: otel-collector-review
description: Review OpenTelemetry Collector configuration (otelcol, otelcol-contrib and the Helm chart config block) with a deterministic linter and a production baseline - components used in pipelines but not defined or defined but unused, pipelines without receivers or exporters, connectors (spanmetrics, count, routing) wired on one side only, missing or misplaced memory_limiter and batch processors, memory_limiter without limits, the removed logging exporter, debug exporter at detailed verbosity, receivers listening on 0.0.0.0, TLS disabled or insecure_skip_verify towards remote backends, hard-coded API keys and tokens in headers (values never printed), disabled retry and sending queues, extensions not enabled and no health_check. Use when the user shares an OTel Collector config.yaml or Helm values, asks why traces, metrics or logs are not arriving, the collector is OOM-killed or dropping data, wants to send telemetry to Tempo, Jaeger, Prometheus, Loki or a vendor, or asks for a production-ready collector config.
license: MIT
compatibility: Python 3.8+ standard library only (PyYAML optional). Offline; the collector's own `otelcol validate --config` is the authoritative syntax check.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# OpenTelemetry Collector review

Most collector problems are wiring (a component defined but not in a pipeline), missing
back-pressure (no memory_limiter) or unsafe exporters (no TLS, keys in the file). The
linter finds those; you check the data flow matches what the user wants.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- A collector `config.yaml`, the `config:` block of the opentelemetry-collector Helm chart,
  or an OpenTelemetryCollector CRD `spec.config` is shared
- "Traces are not reaching Tempo", "collector OOMKilled", "exporter queue is full"
- Building a gateway or agent collector for production

## When not to use

- Instrumenting application code (SDK setup, auto-instrumentation): out of scope here
- Querying the resulting metrics: `promql-helper`; reviewing alert rules on them:
  `prometheus-alert-rules`

## Workflow

1. **Get the effective config.** For Helm, render it: `helm template otel open-telemetry/opentelemetry-collector -f values.yaml`
   and take the ConfigMap's `relay` key (or ask for the values file's `config:` block).
   Ask which distribution and version (`otelcol-contrib --version`) and whether it runs as
   agent (DaemonSet/sidecar) or gateway (Deployment).
2. **Lint (read-only).**
   ```bash
   python3 scripts/otelcol_lint.py config.yaml
   python3 scripts/otelcol_lint.py config.yaml --json --min-severity low
   python3 scripts/otelcol_lint.py agent.yaml gateway.yaml --fail-on high
   ```
   Exit 1 = findings at or above `--fail-on` (default `medium`), 2 = unreadable file.
   Then have the user run the authoritative check with their binary:
   `otelcol-contrib validate --config=config.yaml`.
3. **Triage** (each check explained in [references/checks.md](references/checks.md)):
   1. `secret.hardcoded`: tell the user to rotate the key and use `${env:VAR}`.
   2. Wiring: `component.undefined`, `pipeline.no_*`, `connector.one_sided`
      (the collector refuses to start or silently drops a signal).
   3. Data loss and OOM: `processor.no_memory_limiter`, `memory_limiter.*`,
      `exporter.*_disabled`, `processor.batch_order`.
   4. Security: `tls.skip_verify`, `tls.disabled`, `receiver.binds_all_interfaces`.
   5. Hygiene: unused components, `exporter.debug_detailed`, `exporter.logging_removed`.
4. **Check the intent** the linter cannot see: each signal goes to the right backend;
   sampling happens at the gateway (tail sampling needs all spans of a trace on one
   collector: `loadbalancing` exporter in front); `k8sattributes` / `resourcedetection` add
   the labels dashboards expect; the collector's own metrics are scraped
   (`service.telemetry.metrics`).
5. **Propose a corrected config**, starting from
   [assets/collector-gateway.yaml](assets/collector-gateway.yaml) when the user wants a
   production baseline. Show the diff; do not apply it to a cluster. Recommend a rollout to
   one replica first and watching `otelcol_exporter_send_failed_*`,
   `otelcol_processor_refused_*` and `otelcol_exporter_queue_size`.
6. **Re-run the linter** on the new config and report before/after counts.

## Output

```
OTel Collector review: config.yaml - 5 high, 5 medium, 6 low

HIGH  exporters.otlphttp/vendor.headers.x-api-key hard-coded -> rotate it; ${env:VENDOR_API_KEY}
HIGH  logs pipeline exports to 'otlp/missing' (not defined) -> collector will not start
HIGH  spanmetrics connector only used as exporter -> add it to metrics.receivers
MED   traces: memory_limiter after batch -> processors: [memory_limiter, filter/drop-health, batch]
MED   otlp/remote: insecure TLS to collector.example.net -> ca_file, remove insecure_skip_verify
Corrected config attached (diff below). Validate: otelcol-contrib validate --config=config.yaml
```
