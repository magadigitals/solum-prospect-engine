# v0.5.2 dual-assistant installation validation

121/121 automated tests passed, including seven new cross-assistant tests. Both installation targets are supported from one package. A synthetic prospect exported through the Claude Code installation's Python entry point was correctly excluded by Codex from the shared database. Fresh installation, Claude configuration override, existing workspace preservation and unrelated-folder protection passed. The Claude Code app itself was not launched; no authenticated Claude session or live enrichment was tested. No paid credits, live prospect searches or outreach.

# v0.5.1 installation and setup validation

114/114 automated tests passed, including 13 new installation/workspace tests: clean install, persistent configuration, exact installed CLI export from a synthetic fixture, unique batch folders, upgrades preserving data and preferences, missing-database protection, custom existing database, no credentials in settings or output, local provider detection, no unexpected replacement, and no enrichment calls during setup. No live provider calls, CRM writes, outreach, or live prospect searches were performed for this release. Local Mac installation tested; Windows instructions are provided but Windows execution was not tested.

# Solum prospecting engine validation | v0.5.0

101/101 automated regression tests passed. Scope: registry sourcing, eligibility, verified payer fit, account and parent deduplication, dated buying signals, role-aware buying-group ranking, named work-contact verification, provider adapters, credit limits and recovery, exact account/contact counts, clean exports, migration, exclusion imports and failed-export rollback.

The CLI end-to-end test exports a three-contact buying group from a fixture database, then verifies that the same account cannot be exported again. Fresh databases create no outreach, task, event or CRM tables. Older export reservations migrate into the export history without changing legacy tables.

## Offline prospect export benchmark

Three consecutive batches from 16,000 pre-reviewed synthetic accounts:

| Distinct companies | Verified fixture contacts | Export time |
| ---: | ---: | ---: |
| 1,000 | 3,000 | 8.553 sec |
| 5,000 | 15,000 | 8.801 sec |
| 10,000 | 30,000 | 9.028 sec |

Zero account overlap; 48,000 synthetic contacts exported. These timings measure local processing, not live research or provider coverage.

## Prior live registry baseline

The underlying registry source engine previously retrieved 1,000 / 5,000 / 10,000 distinct organization candidates in 5.86 / 22.15 / 68.09 seconds from the live public CMS registry. These were raw registry candidates, not contact-ready prospects.

Native Apollo and Prospeo request/response and credit-budget behavior are tested using fixtures; live enrichment requires approved credentials and credits. Other authorized providers can import the same normalized work-contact records. No new live prospect search, paid reveal, CRM write or outreach occurred in this release.

Reproduce:
```sh
python3 -m unittest discover -s tests -v
python3 scripts/benchmark_prospects.py --output /tmp/prospect-export-scale.json
```

Machine-readable benchmark evidence: benchmarks/prospect-export-scale.json and benchmarks/results.json. Current regression transcript: benchmarks/regression-v050.txt.
