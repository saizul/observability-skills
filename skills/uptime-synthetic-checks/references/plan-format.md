# Plan format

YAML or JSON. Top level:

| Key | Meaning |
| --- | --- |
| `checks` | list of checks (required) |
| `defaults` | values merged into every check (a check's own keys win) |
| `exporter_address` | Blackbox Exporter host:port for generated scrape configs (default `blackbox-exporter:9115`) |

Check keys:

| Key | Types | Meaning |
| --- | --- | --- |
| `name` | all | unique id; becomes the module and job name (`blackbox_<name>`) |
| `type` | all | `http` (default for http/https URLs), `tcp`, `icmp`, `dns` |
| `url` | http | full URL |
| `target` | tcp, icmp | `host:port` (tcp) or host (icmp) |
| `query_name`, `query_type`, `resolver` | dns | name to resolve, record type (default A), resolver host:port |
| `interval`, `timeout` | all | `30s`, `1m`, `5m` |
| `regions` | all | probe locations; entries starting with `private` are probes inside your network |
| `alert_after` | all | consecutive failures before alerting (default 1 for lint, 2 for generated `for`) |
| `expect_status` | http | code or list of codes (default 200) |
| `keyword` / `expect_body` / `expect_json` | http | content assertion; `keyword` becomes `fail_if_body_not_matches_regexp` |
| `expect_redirect` | http | do not follow redirects (check the redirect itself) |
| `method` | http | GET (default) / HEAD; others need `allow_side_effects: true` |
| `tls` | tcp | TLS handshake on connect (e.g. port 465/993) |
| `tls_expiry_days` | https | generate a certificate expiry alert at this many days |
| `slo` | all | SLO in percent; lint compares detection time with the monthly budget |
| `tier` | all | `critical` makes intervals over 5 minutes a finding |
| `severity` | all | label for the generated EndpointDown alert (default `critical`) |
| `owner`, `runbook` | all | who is paged and where the first steps are |

Detection time = `interval x alert_after`. With a 99.9% SLO (43 minutes a month), a check
that needs 30 minutes to alert spends most of the budget before anyone knows.
