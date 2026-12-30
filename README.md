# Solum Prospect Engine

**Find qualified healthcare accounts, identify the people responsible for insurance operations, and build prospect lists for outbound sales.**

Solum Prospect Engine is a prospecting skill designed for Solum Health's US outpatient healthcare market. It runs in Codex and Claude Code, using public healthcare registries, practice websites, job listings and the team's contact enrichment tools to find companies that fit Solum's ideal customer profile.

Instead of spending hours building lists manually, an SDR can request a batch of prospects in plain English, review the resulting list and start calling or emailing the right people.

## What you can ask it to do

> Find 100 ABA therapy practices in Texas that accept insurance. Prioritize companies with multiple locations or insurance verification and prior authorization hiring. Find the people responsible for those processes and return their contact information.

> Find 1,000 physical therapy practices across the US that accept insurance.

> Build my next batch of 50 prospects without repeating companies from previous lists.

Choose the number of accounts or contacts, specialty and geography for each campaign. The engine works across ABA, physical therapy, occupational therapy and speech therapy, and retains its export history so subsequent batches exclude accounts already delivered.

## What the engine does

| Step | What it does |
| --- | --- |
| **1. Find potential customers** | Search healthcare providers by specialty and location. Check insurance acceptance, practice size and other known ICP criteria. Group related locations under the buying organization and remove duplicates. |
| **2. Find reasons to approach them** | Research insurance verification and authorization hiring, dedicated insurance teams, payer participation, new locations and expansion. Record what is actually observed so reps have a specific reason to contact each account. |
| **3. Identify decision-makers** | Find and rank the people responsible for the relevant workflow. Prioritize owners or practice managers at independent clinics, and revenue cycle, operations or patient access leaders at larger organizations. Identify additional stakeholders where appropriate. |
| **4. Enrich contacts** | Use the team's existing enrichment provider to get named work emails, LinkedIn profiles and available business phone numbers. Check current roles and verify work emails before export. |
| **5. Deliver the prospect list** | Export one clean CSV grouped by company, with contacts listed in priority order. Import it into the team's CRM or sales engagement platform. |

Hiring and expansion are timing signals; accepting insurance is evidence of product fit. The engine does not assume a clinic has a problem or wants to change vendors before an SDR speaks with them.

## Data sources

| Source | What it provides |
| --- | --- |
| [CMS NPI Registry API](https://npiregistry.cms.hhs.gov/api-page) | US healthcare organizations, specialties and practice locations |
| [NPPES bulk files](https://download.cms.gov/nppes/NPI_Files.html) | Nationwide provider records for large sourcing batches |
| [CMS National Provider Directory](https://directory.cms.gov/developers) | Provider and organization records for identity matching |
| [Payer directories](https://www.cms.gov/initiatives/burden-reduction/overview/interoperability/frequently-asked-questions/provider-directory-api) | Insurance network participation; configurable FHIR integration |
| [Greenhouse](https://developers.greenhouse.io/) and [Lever](https://github.com/lever/postings-api) | Job postings from known company boards |
| Practice websites | Accepted insurance plans, locations, leadership and documented insurance workflows |

Additional sources include the [ACQ accreditation directory](https://autismcommission.org/accreditation-directory/), [CASP members](https://www.casproviders.org/casp-members), [BHCOE directory](https://www.bhcoe.org/aba-therapy-directory/) and [SAMHSA national directories](https://www.samhsa.gov/data/data-we-collect/n-sumhss-national-substance-use-and-mental-health-services-survey/national-directories). These can be researched and imported through the engine's account and evidence import workflow. They are not direct API integrations. See the [source guide](references/sources.md) for details.

## What the SDR receives

One spreadsheet-ready CSV, grouped by company, with these fields:

- Company, state(s) and website
- Contact priority, first name, last name and title
- Verified work email, business phone and available direct work phone
- LinkedIn profile
- Reason to approach

For example, a reason to approach might be: "Advertised a prior authorization specialist role; accepts Aetna and Cigna." Source URLs, verification records and scoring stay in the private workspace rather than cluttering the outbound list.

## Connect your enrichment tools

Use the provider your team already pays for. Apollo and Prospeo have built-in work-email adapters; AI Ark, Clay, Treg and other tools can be used through an available connector, the normalized CSV/JSON import or an approved adapter.

The engine checks current role and company matches before accepting a named contact. It distinguishes office numbers from verified direct work numbers and doesn't manufacture missing details. Set a credit budget for paid enrichment. If a provider doesn't have enough data, the engine continues sourcing where possible and reports the actual number of contact-ready accounts.

See [enrichment setup](references/enrichment.md).

## Quick start

**Requirements:** Python 3.9 or later, Codex or Claude Code, and internet access for live sourcing. No paid AI API key or separate database setup is required.

1. Clone this repository or download and extract its ZIP.
2. Open the repository folder in Codex or Claude Code and ask: **"Install this skill for the assistant I am using and run its first-time setup."**
3. Open or refresh the assistant session. In Codex, ask: **"Use solum-prospect-engine to find 10 ABA practices in Arizona that accept insurance."** In Claude Code, use `/solum-prospect-engine` followed by your request.
4. Choose your team's enrichment provider. Configure its approved connector or API credentials when prompted; never paste keys into a chat.

Terminal installation is also available:

```sh
python3 install.py --agent codex
python3 install.py --agent claude
python3 install.py --agent both
```

On Windows, use `py -3 install.py` if Python is installed through the Windows launcher. The installer creates a persistent private workspace, preserves existing account history and provider settings on upgrades, and performs no paid provider calls. Both assistants share the same workspace on one computer.

## Campaign workflow

Request a daily batch or a larger list for the month. The engine collects candidate accounts, researches and ranks them in batches, enriches the selected contacts and backfills where needed to meet the requested count. How many qualified contacts are available and how quickly they can be enriched depends on the target market and the connected providers' coverage, credits and rate limits.

Import the exported list into HubSpot or your existing CRM. Cold email, cold calls, LinkedIn outreach, campaign scheduling, follow-ups and pipeline reporting remain in your team's sales tools.

## Documentation

- [Operator guide](references/prospecting.md): workflow, targeting rules, buying groups and exports
- [Data sources](references/sources.md): registries, directories and evidence
- [Source collection setup](references/setup.md): registry and bulk import
- [Enrichment setup](references/enrichment.md): provider connections and contact verification
- [Validation](VALIDATION.md): automated tests and measured sourcing/export benchmarks

**Version:** 0.5.2

**Created by:** Oghenemaga Emmanuel (Maga), designed for Solum Health's outbound workflow.
