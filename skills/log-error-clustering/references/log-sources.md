# Getting logs out of common systems (read-only)

Bound the range and keep the raw format. Write to a file, then cluster.

| Source | Command |
| --- | --- |
| Kubernetes, one deployment | `kubectl logs deploy/checkout --all-containers --since=2h --timestamps > checkout.log` |
| Kubernetes, previous crash | `kubectl logs pod/checkout-7d9f --previous > crash.log` |
| Kubernetes, by label | `kubectl logs -l app=checkout --since=1h --prefix --max-log-requests=20 > checkout.log` |
| Docker | `docker logs --since 2h --timestamps checkout > checkout.log 2>&1` |
| Docker Compose | `docker compose logs --since 2h --no-color checkout > checkout.log` |
| systemd | `journalctl -u checkout --since "2 hours ago" -o cat > checkout.log` (or `-o json` for JSON lines) |
| Loki | `logcli query '{app="checkout"} \|= "error"' --since=2h --limit=50000 -o raw > checkout.log` |
| AWS CloudWatch | `aws logs tail /ecs/checkout --since 2h --format short > checkout.log` |
| GCP Cloud Logging | `gcloud logging read 'resource.labels.container_name="checkout" severity>=ERROR' --freshness=2h --format=json > checkout.json` |
| Files on a server | `sudo tail -n 200000 /var/log/app/checkout.log > checkout.log`, rotated: `zcat` or pass the `.gz` directly |

Before/after a deploy: take the same duration before and after the rollout timestamp.

## LogQL for alerts and panels (Loki)

Error rate per app (lines per second):

```logql
sum by (app) (rate({namespace="prod"} | json | level=~"error|fatal" [5m]))
```

Alert when a specific failure appears (from a cluster template):

```logql
sum(count_over_time({app="checkout"} |= "timed out after" [5m])) > 10
```

Top error messages (Loki 3 `pattern` parser):

```logql
topk(10, sum by (msg) (count_over_time({app="checkout"} | json | level="error" [1h])))
```

## Logging hygiene to recommend

- Structured JSON with `time`, `level`, `msg`, `trace_id`, `request_id`, `service`.
- Errors at `error` level with the exception and stack trace in one event (one JSON field),
  not one line per frame.
- Stable messages with variables in fields: `msg="payment failed" order_id=1042` clusters
  better than `"payment failed for order 1042"`.
- Never log tokens, passwords, full card numbers or session cookies; redact at the logger.
