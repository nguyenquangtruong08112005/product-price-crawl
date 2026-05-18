# Tools

Ad hoc helper scripts that are useful during development and diagnostics.

- `check_credits.py`: check Tavily API key quota.
- `inspect_domain_knowledge.py`: inspect the local SQLite domain knowledge DB;
  use `--reset-domain <domain> --yes` to delete stale learned data for one site.
- `debug/`: local extractor experiments using fixtures.
- `live/`: live network/manual experiments, not part of the automated test suite.
