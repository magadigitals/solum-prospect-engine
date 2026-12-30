# Solum Buying Signal Engine | v0.5.2

Built by Oghenemaga Emmanuel as an independent SDR application work sample for Solum Health. Not an official Solum Health product. No live prospect lists, credentials or private workspace data are included.

A portable Codex and Claude Code skill and Python/SQLite prospecting system for Solum's US outpatient healthcare market. It retrieves active organization records from public data, qualifies accounts with factual evidence, ranks based on fit and timing, selects and ranks multiple relevant buying contacts per account before enrichment, and produces clean account-grouped, ready-to-work lists. It does not write cold emails or call scripts. Export history prevents duplicate accounts across batches. Scheduling, follow-ups, replies, reporting and pipeline management belong in the team's existing CRM.

## Quick start

1. Clone this repository or download it as a ZIP. Open the repository folder in Codex or Claude Code.
2. Tell your assistant: **"Install this skill for the assistant I am using and run its first-time setup."** In Codex use the installer with `--agent codex`; in Claude Code use `--agent claude`. No GitHub account, database setup, or paid AI API is required. Python 3.9+ is required.
3. Open or refresh your session. In Claude Code type `/solum-prospect-engine` followed by your request; in Codex ask: **"Use solum-prospect-engine to find 10 ABA practices in Arizona that accept insurance."**

The installer copies the skill to the selected assistant’s personal skills directory and creates a private, persistent workspace outside the skill. It detects local API-key availability without printing keys, and reports whether Treg is installed. Existing connected apps must be discovered in the current assistant. Choose the team's existing provider once; connect it through its approved integration or environment key, never by pasting secrets into chat. No provider calls, credit spend or downloads occur during installation. If no enrichment provider is available, sourcing and qualification still work; verified contact availability is reported honestly.

No need to run commands for daily use. For an operator who prefers the terminal, from the extracted skill folder:
```sh
python3 install.py --agent codex   # Codex
python3 install.py --agent claude  # Claude Code
python3 install.py --agent both    # Both on the same computer
```
On Windows, use `py -3 install.py` if Python is available as the Windows launcher. A custom configuration can specify `--codex-home` or `--claude-home`. Both assistants share the same private workspace, export history, and provider preference on one computer. Enrichment connectors and permissions must be available in the assistant actually running the skill; they do not automatically transfer. On upgrades the installer preserves the previous skill version in the private workspace backup folder. Use `--database PATH` on the initial setup if continuing an existing prospect database, or keep the current workspace unchanged. Run `python3 scripts/workspace.py status` to check readiness without making network calls.

The [operator guide](references/prospecting.md) describes natural-language execution and schemas; [provider setup](references/enrichment.md) describes native Apollo/Prospeo and any authorized connector or file import. [Source setup](references/setup.md) covers raw registry collection. [Validation](VALIDATION.md) records the engineering tests.
