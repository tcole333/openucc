# OpenUCC

Open source UCC filing aggregator.

## Installation

```bash
uv pip install -e .           # Core dependencies
uv pip install -e ".[sftp]"   # + SFTP support (required for FL scraper)
uv pip install -e ".[dev]"    # + Development/test dependencies
```

## Optional Dependencies

| Extra | Package | Used By |
|-------|---------|---------|
| `sftp` | paramiko | Florida (FL) SFTP bulk download scraper |
