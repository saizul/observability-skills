# Dashboard design checklist

## Structure

1. **One audience, one question.** "Is checkout healthy?" (on-call), "Where is the time
   spent?" (developers), "Are we within budget?" (managers) are three dashboards.
2. **Top row = status.** Stat panels for the SLIs (availability, p99 latency, error budget
   remaining) with thresholds that match the SLO, not arbitrary green/red.
3. **Then RED per service** (Rate, Errors, Duration), then **USE per resource**
   (Utilisation, Saturation, Errors), then details in collapsed rows.
4. **Left to right, cause follows symptom.** Errors next to the deploy annotations and the
   dependency latency that explains them.
5. **Drill down with links**, not with 60 panels: data links from a route to the per-route
   dashboard, from an error spike to Explore with the matching logs.

## Panels

- Units on everything; percent as `percentunit` (0-1) or `percent` (0-100), never mixed.
- Time series for rates and latencies; stat for current values; table for top-N; heatmap
  for latency distributions (native or classic histograms with `format: heatmap`).
- Legends: `{{route}}` rather than the full label set; sort by max or last.
- Thresholds and colours mean the same on every panel (green = within SLO).
- Add a description to every non-obvious panel (hover "i" icon): what it shows, what normal is.

## Variables

- `datasource` (type datasource), then `cluster`/`namespace`/`job` chained with
  `label_values(up{cluster="$cluster"}, namespace)`.
- Multi-value + Include All with custom all value `.*`.
- Refresh "On dashboard load" unless values change during the day.

## Annotations

- Deploys and incidents as annotations (from a metric like `changes(app_build_info[5m]) > 0`
  or from the CI system) make cause-and-effect visible.

## Performance

- Fewer than ~30 panels per dashboard; collapsed rows load lazily.
- Default time range 6h-24h; heavy queries (30d SLIs) as recording rules.
- `max data points` and min interval set on panels that cover long ranges.
- Refresh 1m or slower except for NOC wallboards.

## Provisioning

- Store JSON in Git, provision with a `dashboards` provider (`foldersFromFilesStructure: true`).
- Keep `uid` stable, `id: null`, `version` irrelevant when provisioned.
- Run `dashboard_audit.py dashboards/ --fail-on medium` in CI.
