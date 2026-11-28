# otelcol_lint.py checks

| Check | Severity | Meaning | Fix |
| --- | --- | --- | --- |
| `service.missing`, `service.no_pipelines` | high | Nothing runs | Add `service.pipelines` |
| `pipeline.bad_type` | high | Pipeline ids are `traces`, `metrics`, `logs` (or `profiles`), optionally `/name` | Rename, e.g. `traces/sampled` |
| `pipeline.no_receivers`, `pipeline.no_exporters` | high | The collector refuses the config | Add them |
| `pipeline.duplicate_component` | medium | Listed twice in one role | Remove the duplicate |
| `component.undefined` | high | Used in a pipeline or `service.extensions` but not configured; startup fails | Define it (an empty `name: {}` is enough for defaults) or fix the id |
| `component.unused` | low | Configured but in no pipeline: does nothing (often the reason data "disappears") | Add it to a pipeline or delete it |
| `connector.one_sided` | high | A connector must be an exporter in one pipeline and a receiver in another | e.g. `spanmetrics` in traces.exporters and metrics.receivers |
| `processor.no_memory_limiter`, `processor.memory_limiter_not_first` | medium | Without it, a spike or a slow backend grows memory until OOM kill | First processor in every pipeline |
| `memory_limiter.no_limit`, `memory_limiter.no_check_interval` | medium | Invalid or ineffective limiter | `check_interval: 1s`, `limit_percentage: 80`, `spike_limit_percentage: 25`; set a container memory limit (and `GOMEMLIMIT` about 80% of it) |
| `processor.no_batch` | low | One export request per incoming request: more CPU, more backend load | `batch` last, or exporter-side batching (`sending_queue.batch`) in recent versions |
| `processor.batch_order` | low | Batching before sampling/filtering wastes work and memory | memory_limiter, enrichment, filter/sampling, then batch |
| `exporter.logging_removed` | medium | The `logging` exporter was removed (v0.111.0) | `debug` exporter |
| `exporter.debug_detailed` | low | Logs every item; floods logs and costs CPU | `verbosity: basic` or remove in production |
| `exporter.retry_on_failure_disabled`, `exporter.sending_queue_disabled` | low | Data is dropped on the first backend hiccup | Keep enabled; size `queue_size` for the outage you want to survive; consider `storage: file_storage` for persistence |
| `tls.skip_verify` | high | Accepts any certificate: anyone on the path can read and alter telemetry | `tls.ca_file` with the backend's CA |
| `tls.disabled` | medium (low for cluster-local names) | Telemetry (with user data in attributes) in plaintext | Enable TLS unless traffic stays inside a trusted network |
| `receiver.binds_all_interfaces` | low | `0.0.0.0` exposes OTLP to every network the host is on; since v0.104 the default is localhost | `${env:MY_POD_IP}:4317` in Kubernetes; firewall otherwise |
| `extension.not_enabled` | low | Configured extension not in `service.extensions` | Enable or delete |
| `extension.no_health_check` | low | Liveness/readiness probes have no endpoint | `health_check` extension |
| `secret.hardcoded` | high | API key/token/password in the file (value never printed) | `${env:VAR}` from a secret store; rotate the exposed one |

Environment references `${env:VAR}`, `${VAR}`, `$VAR` and `${file:...}` are not secrets.
