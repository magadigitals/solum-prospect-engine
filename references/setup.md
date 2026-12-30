# Install and operate

## Requirements
Python 3.9+, internet access for live sources, and writable storage. No dependencies or LLM subscription for the engine itself. Contact enrichment is optional and may require a provider account.

Extract the ZIP. The folder name must remain `solum-prospect-engine`. For Codex, copy it to `$CODEX_HOME/skills/solum-prospect-engine` (usually `~/.codex/skills/solum-prospect-engine`) and reload skill discovery if needed. For Claude Code use `python3 install.py --agent claude`, which installs to `~/.claude/skills/solum-prospect-engine` (or the configured Claude home). For both run `python3 install.py --agent both`. Both installations use the same private workspace by default; restart either assistant if required. [Claude Code skills documentation](https://code.claude.com/docs/en/skills). The CLI works independently of any assistant.

From the extracted folder:

```bash
python3 -m unittest discover -s tests -v
mkdir -p ./work
python3 scripts/engine.py --db ./work/prospects.sqlite discover --states TX FL CA NY --specialties aba pt speech --max-records 2400
python3 scripts/engine.py --db ./work/prospects.sqlite stats
python3 scripts/engine.py --db ./work/prospects.sqlite export --stage candidate --limit 100 --preview --output ./work/candidates-preview.csv
```

**Keep the same database:** it tracks aliases, provenance, export history and API checkpoints. Repeating the discovery command advances through the next pages of each query; `--refresh` explicitly rescans first pages. API pages have a bounded window; for exhaustive coverage use the bulk release. Changing territories or specialties requires no code edits. Never distribute the private database containing contact records.

Available specialties: `aba`, `pt`, `speech`, `ot`, `home-health`, `behavioral-health`, `imaging`, `infusion`. They are initial taxonomy filters, not the complete addressable market. NPI-2 records are organizations; some are solo incorporated practices or branches. Review scope and fit before exporting.

## Monthly/weekly registry refresh
Download the official NPPES v2 ZIP from https://download.cms.gov/nppes/NPI_Files.html. Import the current monthly file, then later weekly incremental files in chronological order. The streaming importer avoids loading the whole CSV in memory. Large releases take time and disk space. Follow the published monthly deactivation release; use dates in chronological order and refresh from the newer file if a provider reactivates. Do not apply an older deactivation snapshot to a newer database.

```bash
python3 scripts/engine.py --db ./work/prospects.sqlite import-bulk /path/to/current-NPPES.zip --specialties aba pt speech
python3 scripts/engine.py --db ./work/prospects.sqlite apply-deactivations /path/to/deactivation.csv
```

The bulk importer was fixture-tested, not run against the entire ~1 GB compressed monthly file during this demonstration.

## Qualification and source evidence

```bash
python3 scripts/engine.py --db ./work/prospects.sqlite source-batch npd --limit 25
python3 scripts/engine.py --db ./work/prospects.sqlite source-batch payer --limit 25 --base https://flexinterop.optum.com/ophca/fhirpublic/R4 --payer Optum
python3 scripts/engine.py --db ./work/prospects.sqlite queue --missing website --limit 100 --output ./work/websites-needed.csv
python3 scripts/engine.py --db ./work/prospects.sqlite import-accounts ./work/reviewed-websites.csv
python3 scripts/engine.py --db ./work/prospects.sqlite qualify-web --limit 25
python3 scripts/engine.py --db ./work/prospects.sqlite import-evidence ./work/reviewed-evidence.csv
python3 scripts/engine.py --db ./work/prospects.sqlite queue --missing contacts --limit 100 --output ./work/enrichment.csv
```

`import-accounts` expects `name,website,source,states,specialties`; optional `account_id,npi,parent_id,detail,checked`. For a row from the website queue, use matching account ID and exact organization name; provide evidence linking the website to the organization. Use parent_id only when public corporate evidence establishes shared purchasing ownership. Source URL is required. Website scraping is bounded and honors robots rules; check site terms first. Candidate payer mentions require review.

`import-evidence` expects `account_id,kind,detail,url,checked`. Allowed kinds: fit_reviewed, payer_network, hiring_verified, expansion_verified, website_verified. Only import evidence that a researcher has actually validated. In particular, only confirmed payer participation or reviewed relevant fit qualifies an account; never promote an insurance mention blindly.

`job-board ACCOUNT_ID greenhouse|lever BOARD_SLUG` searches a known company's current public board, not a global job aggregator. Confirm identity and verify the actual listing and date before using it as a strong signal.

NPD exact NPI matching uses its public FHIR organization endpoint; the optional pseudo-EIN is hashed locally to help group records, not exported. A conflicting identity is quarantined rather than guessed. The Optum adapter requires an exact active organization NPI and an active network affiliation. A listing without an affiliation is not counted as verified participation.

## Export modes

```bash
python3 scripts/engine.py --db ./work/prospects.sqlite export --stage contact --limit 100 --output ./work/today.csv
python3 scripts/engine.py --db ./work/prospects.sqlite export --stage contact --limit 2200 --output ./work/month.csv
```

A contact export only contains records with recent reviewed fit evidence and a recent, named, domain-matched business email that is valid or provider-reported valid. The fit export may have incomplete contacts and candidates are not qualified. Add `--preview` to generate a non-consuming preview. Final export history is account-based, so do not export raw candidates in production unless you deliberately want to reserve them. The engine refuses to overwrite output files, reports actual counts and shortfalls, and does not invent data to fill a quota. Retry with a different filename. A current professional role still requires judgment; a mailbox check does not establish buying authority. No calls or emails are sent.

## Security and operational notes
Only query public provider directories, never patient resources. Use the team's existing credentials in connector settings or environment variables, not SKILL.md, mapping files, CSVs or Git. Keep provider costs explicit and use source terms and access controls. Use backups of the local database before importing new snapshots; one operating team should use a single authoritative database.

## Arbitrary-count single-command workflow (v0.2)

The new entry point orchestrates actual collection and export. Specify **any positive count**, not a fixed daily limit. Defaults cover all US states and initial supported specialties; provide filters when needed.

```bash
mkdir -p ./work
python3 scripts/generate.py --db ./work/prospects.sqlite --count 1000 --stage candidate --specialties aba pt speech --output ./work/candidates-1k.csv
python3 scripts/generate.py --db ./work/prospects.sqlite --count 5000 --stage candidate --specialties aba pt speech --output ./work/candidates-5k.csv
python3 scripts/generate.py --db ./work/prospects.sqlite --count 10000 --stage candidate --specialties aba pt speech --output ./work/candidates-10k.csv
```

These reserve three separate candidate batches. Use separate **preview** runs for discovery when you are not ready to reserve accounts. Live benchmarks on a shared database yielded all three requested counts with no overlapping normalized names. Bounded concurrent registry requests (default 4, maximum 6) batch public source reads, SQLite indexes speed deduplication, and each successful cursor is persisted. If CMS caps a search window, the orchestrator proceeds to other windows. Use the official monthly/weekly file via `--bulk-zip` for broader coverage without downloading it repeatedly.

**Actually contact-ready, not just discovered:** 
```bash
# If the team already has verified-fit and contact evidence in CSV files:
python3 scripts/generate.py --db ./work/prospects.sqlite --count 5000 --stage contact \
  --reviewed-csv qualified-accounts.csv --contacts-csv verified-prospects.csv \
  --output ./work/outbound-5k.csv

# Example: approved payer-network checks + native Prospeo API (team budget is an example, not a price recommendation)
export PROSPEO_API_KEY="set securely in your environment"
python3 scripts/generate.py --db ./work/prospects.sqlite --count 1000 --stage contact \
  --specialties aba pt speech --payer-base https://flexinterop.optum.com/ophca/fhirpublic/R4 \
  --payer-name Optum --payer-limit 2500 --npd-limit 2500 \
  --provider prospeo --provider-limit 2000 --allow-paid --credit-budget 5000 \
  --output ./work/outbound-1k.csv
```
Use an explicit approved credit budget and adequate source attempts. Adjust payer endpoints and source evidence to the target territory. API matches often do not include a website; import a checked company identity list via `--accounts-csv` or configure an external provider to resolve websites, qualify accounts and enrich current contacts. The native contact providers require an established company domain and reviewed fit evidence. They do not fabricate domain matches or assume an NPI implies insurance participation. The native free Treg adapter is available with `--provider treg-free --provider-limit N`. A contact run without credentials, qualification evidence, sufficient provider credits, or enough valid available matches returns the exact shortfall with a nonzero completion code rather than padding the list or exhausting arbitrary paid credits. Provide a new output file on subsequent runs, and keep the database.

Outputs are clean 10-column (11 if there are confirmed direct business lines) SDR CSVs with a **separate audit CSV** for source/verification metadata. `candidate` and `fit` exports retain their appropriate audit fields; they must not be sent as contact-ready lists. The engine returns actual count, measured elapsed time, source errors, raw record count, reserved/spent provider credits and remaining shortfall. The skill should communicate these results accurately, not hedge a completed task.
