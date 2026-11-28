# alert_rules_lint.py checks

| Check | Severity | Why it matters | Fix |
| --- | --- | --- | --- |
| `file.unreadable`, `rule.invalid`, `group.invalid` | high | Not valid YAML/JSON or not rule-shaped | Fix the structure; `promtool check rules` gives the exact parser error |
| `group.no_name`, `group.duplicate_name` | high | Prometheus rejects a file with duplicate group names | Rename the second group |
| `group.empty` | low | Leftover group | Delete it |
| `rule.alert_and_record`, `rule.no_name` | high | A rule is either `alert:` or `record:` | Split or name it |
| `rule.invalid_name` | high | Names must match `[a-zA-Z_:][a-zA-Z0-9_:]*` | `DiskAlmostFull`, not `Disk Full` |
| `expr.missing`, `expr.unbalanced` | high | Rule cannot be parsed | Fix the expression |
| `duration.invalid` | high | `for: 10` (no unit) or `5 m` | `for: 10m`; units ms, s, m, h, d, w, y |
| `record.has_for`, `record.has_annotations` | high | Only alerting rules have these | Remove them |
| `record.naming` | low | Convention `level:metric:operations` makes recording rules discoverable | `job:http_requests:rate5m` |
| `alert.value_in_labels` | high | Labels identify an alert. `{{ $value }}` in a label makes a new alert at every evaluation: flapping, re-notifications, broken silences | Move it to `annotations` |
| `alert.missing_for` | medium | One bad scrape or evaluation pages someone | `for: 5m` for pages, `15m`-`1h` for tickets |
| `alert.for_below_interval` | low | A `for` shorter than the evaluation interval is the same as none | At least 2x the group/global interval |
| `alert.missing_severity`, `alert.unknown_severity` | medium / low | Alertmanager routes on `severity`; a typo means it goes to the default receiver (or nowhere) | Use the exact values your routes match (`--severities`) |
| `alert.missing_summary` | low | Notification titles become just the alert name | One line with the key labels |
| `alert.missing_description` | info | Responder lacks impact and current value | Impact plus `{{ $value }}` with a humanize function |
| `alert.missing_runbook` | medium for critical, low otherwise | 3 a.m. responder has no first step | `runbook_url` to a page with checks, mitigation, owner |
| `alert.high_cardinality_label` | medium | Copying `user_id`, `path`, `request_id` into alert labels creates one alert per value | Keep identifiers in annotations |
| `expr.high_cardinality_by` | medium | `sum by (user_id)` produces one series (or alert) per user | Aggregate them away; investigate per-user in logs/traces |
| `expr.no_threshold` | medium | Without a comparison the alert fires whenever the series exists | Add `> 0.05`, or use `absent()` |
| `expr.short_rate_window` | medium | `rate()` needs at least two samples per window, ideally 4: `[30s]` with a 15s-30s scrape returns gaps | `[5m]` for alerts; at least 4x the scrape interval |
| `expr.irate_in_alert` | low | `irate` uses only the last two samples: spiky, flaps | `rate(...[5m])` |
| `expr.rate_on_non_counter` | low | `rate()` on a gauge (queue depth, memory) gives nonsense when values go down | `deriv()`, `delta()` or alert on the gauge level |
| `alert.duplicate` | medium | Same name, labels and expr twice: double notifications | Delete one |

Known false positives

- `expr.rate_on_non_counter` on counters that do not follow the `_total` naming convention
  (old exporters): ignore with `--ignore expr.rate_on_non_counter`.
- `expr.no_threshold` for alerts that intentionally select a filtered set, e.g.
  `ALERTS{alertstate="firing"} unless ...`: fine if `unless`/`and` is used (not reported).
- The `Watchdog` pattern (`expr: vector(1)`) is recognised and needs no `for`.
