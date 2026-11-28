# dashboard_audit.py checks

| Check | Severity | Meaning | Fix |
| --- | --- | --- | --- |
| `dashboard.no_title` | medium | Untitled dashboards are unfindable | Add a title naming service + audience |
| `dashboard.no_uid` | low | Grafana generates a random uid on import, so links and provisioning break | Stable uid, max 40 chars, e.g. `checkout-overview` |
| `dashboard.old_schema` | info | schemaVersion < 36 (before Grafana 9) | Open and save in current Grafana (migrations run on load) |
| `dashboard.refresh_too_fast` | medium | Each viewer re-runs every query at that rate | 30s-1m for wallboards, off for investigation dashboards; set `min_refresh_interval` in grafana.ini |
| `dashboard.no_tags` | info | Tags drive search and dashboard lists | Tag team, service, environment |
| `dashboard.too_many_panels` | low | > 30 panels load slowly and hide the signal | Split, or move detail into collapsed rows (lazy loaded) |
| `panel.duplicate_id` | medium | Panel links, library panels and alert annotations use ids | Renumber |
| `panel.no_title` | low | Viewers cannot tell what it shows | Title = question it answers ("Error ratio by route") |
| `panel.deprecated_type` | medium | Angular plugins (`graph`, `singlestat`, `table-old`, `grafana-piechart-panel`, `grafana-worldmap-panel`, ...) do not load in Grafana 12 | Built-in migration to `timeseries`, `stat`, `table`, `piechart`, `geomap` |
| `panel.no_unit` | low | Without a unit, 0.25 could be seconds, ratio or requests | Standard options > Unit (`s`, `percentunit`, `reqps`, `bytes`) |
| `panel.no_queries` | low | Empty panel | Delete or add a query |
| `datasource.hardcoded` | medium | A datasource uid exists only in one Grafana; names break on rename | Datasource variable (`type: datasource`) and `${datasource}` in panels; for sharing, export externally (`${DS_...}` inputs) |
| `query.counter_without_rate` | medium | Raw counters only go up | `sum(rate(x_total[$__rate_interval]))` |
| `query.fixed_rate_window` | low | `[1m]` breaks with a 60s scrape and is noisy when zoomed out | `[$__rate_interval]` |
| `variable.undefined` | medium | `$cluster` without a variable is sent literally: no data | Define it or fix the name |
| `variable.unused` | low | Extra queries on every load; confusing | Remove (or `--allow-unused-vars` when used by links only) |
| `variable.all_without_custom_value` | low | "All" expands to `a|b|c|...` with every value: long, slow regex | Custom all value `.*` (Prometheus/Loki) |
| `variable.refresh_on_time_change` | info (opt-in) | Variable query re-runs on every zoom | "On dashboard load" unless values depend on time |

Known limits

- Library panels are referenced by uid; their content is not in the dashboard JSON and is
  not checked.
- Datasource checks look at panel and target `datasource` fields; queries inside
  transformations or plugins with custom datasource fields are skipped.
- Counter detection relies on the `_total` naming convention.
