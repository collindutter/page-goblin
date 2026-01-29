# Locust Load Testing

Load testing scripts for Page Goblin using [Locust](https://locust.io/).

## Files

- **`locustfile.py`** - Locust load testing configuration with 3 user classes
- **`test_users.csv`** - Load test user credentials (gitignored)
- **`test_users.csv.example`** - Example credential file format

## Quick Start

```bash
# From project root:
mise run loadtest
```

Or directly:

```bash
uv run locust -f scripts/locust/locustfile.py --host https://pagegoblin.club
```

## Documentation

See [../../docs/load-testing.md](../../docs/load-testing.md) for complete instructions including:
- Setting up test user credentials
- Configuring load intensity
- Understanding user classes
- Interpreting results
