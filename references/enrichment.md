# Provider-independent enrichment

The engine doesn't require Apollo, Prospeo or Treg. It accepts the same canonical CSV from any permitted source, including a CRM export, API connector, or a new provider adapter. No provider API key is embedded.

## Configure whichever provider Solum uses

The first-run workspace stores a provider preference only (no secrets). For native Apollo or Prospeo, configure the approved credential in the environment where the current assistant runs; the status command tests presence only. For an existing connected tool (for example Clay or AI Ark), the current assistant should discover and use the actual connected tool if available, then normalize its output. Treg is an optional CLI integration, not a requirement. `auto` means discover available capabilities and honor the team's preference; do not authorize a spend merely because a key exists. No provider configured does not prevent public account sourcing. Ask only for the missing access or approved credit cap when necessary for named work-contact enrichment.


1. Use `prospects.py --db DATABASE contacts-queue --count 100 --output queue.csv` after account research. This private queue lists ranked actual names, roles, domains and existing email availability per account. Target only missing named work contacts. For raw legacy source collection, `engine.py queue` remains available.
2. Use the team's configured provider tool or upload the queue's business domains to that provider's people-search workflow. Filter to current employees, target roles and company. If only names are available, corroborate current role and domain; use the provider's named-person enrichment to retrieve the work email and verify its status. Do not buy data or reach out without authorization; a paid plan may still meter API requests.
3. Generate a CSV with the following fields, either directly via the provider integration or with `provider_bridge.py`.

Canonical columns:
`account_id,domain,name,title,email,email_status,phone,phone_type,phone_source,source,checked,linkedin`

Account ID or exact matched company domain is required. Named role and explicit source are required. Use ISO date/time for checked. Accepted email statuses: `valid` (independently confirmed), `provider_valid` (provider reports valid), `unverified`, `catch_all`, `invalid`. Map only documented verified statuses to provider_valid. Don't mark returned emails valid merely because present; discard generic inboxes and personal domains. Direct phone is preserved only with source and `direct_business` classification; an unlabelled mobile is not necessarily a business number. Record provider/contact provenance, not credentials or raw sensitive responses.

4. Import via `python3 scripts/engine.py --db DATABASE import-contacts canonical.csv`. The engine rejects mismatched domain/account IDs and unsuitable roles, withholds unverifiable emails, and checks current age before contact export.

## CSV normalization (any provider)
Copy provider-mapping.example.json and change the mapping values to the actual exported headers and status values. It is an illustrative mapping, **not** a claim that Apollo or Prospeo currently exports those exact headers. Default `source` should name the actual provider and date. Do not map personal-email columns.

```bash
python3 scripts/provider_bridge.py --input provider-export.csv --mapping your-mapping.json --output canonical.csv
python3 scripts/engine.py --db DATABASE import-contacts canonical.csv
```

For an API/MCP connector, an assistant or a small adapter calls the approved provider and writes the same canonical CSV. The bridge also accepts nested JSON: use `--format json --rows-path data.people` (choose the real response array path), and map nested fields such as `company.domain` or `work.email` using dot notation. No new engine code is necessary to normalize a new provider response. No engine changes are required. Multiple providers can be combined; negative verification supersedes an older positive and stale records are withheld from contact-ready exports.

## Optional live Treg adapter
If Treg is installed and authenticated, use the free-only route:
```bash
python3 scripts/treg_free.py --queue queue.csv --output canonical-treg.csv --max-calls 10
python3 scripts/engine.py --db DATABASE import-contacts canonical-treg.csv
```
The bundled adapter uses GetLeads colleagues via Treg's free route. It has a bounded call count, stops on an error/rate limit/nonzero reported charge, checks domain and target role, and does not fall back to paid calls. There was no free direct business phone route in the demonstration. No personal mobiles are saved.

## Provider documentation
- Apollo: https://docs.apollo.io/docs/enrich-people-data and https://docs.apollo.io/docs/retrieve-mobile-phone-numbers-for-contacts. API phone results can be asynchronous; do not confuse an employer's main phone with a direct business dial.
- Prospeo: https://prospeo.io/api-docs and https://help.prospeo.io/en/article/csv-enrichment-overview-1por6yb/. Person search and enrichment are distinct; select work emails, preserve documented verification state.
- AI Ark: https://docs.ai-ark.com/reference/people-mobile-phone-finder. Credit-based matching by name/domain or profile.
- Treg: https://treg.to/ . Use installed CLI catalog and current limits.

Apollo, Prospeo and AI Ark are supported through the provider-independent import and configured connector workflow; Apollo and Prospeo also have native email-only API adapters in v0.2. Their paid APIs were **not** called live in this test. Run a five-record pilot with the team's actual credentials and confirm cost/coverage before scaling.

## Native email-only API adapters (v0.2)

- Apollo: set the team-approved `APOLLO_API_KEY` in the environment; pass `--provider apollo --provider-limit N --allow-paid --credit-budget C` to generate.py.
- Prospeo: set `PROSPEO_API_KEY`; select `--provider prospeo` with the same approved limits.
- Both search relevant people at exact company domains using the documented public API, then bulk-enrich selected people. Apollo batches up to 10; Prospeo API supports up to 50, and this implementation uses smaller domain groups to improve coverage. Verified work emails are admitted only if current-employer domain and intended role match. The adapters explicitly avoid personal emails, ambiguous mobiles and waterfall credit charges. Credit reservations stop at the budget, and no retries occur on paid-call failures. Apollo reserves documented worst-case email-only credits; Prospeo reconciles the actual returned cost. Prospect enrichment runs rank-by-rank in a shared authorized credit budget and keeps per-person attempt receipts, allowing a second contact at the same account to be enriched without re-buying the first. Neither provider was live-tested without Solum's credentials. Both request and response paths, exact matching, mismatch rejection, and credit gates are regression-tested using fixtures.
- For AI Ark, Clay, or any other connected tool, the external adapter contract can resolve missing domains, record reviewed fit, and enrich in one pipeline. Configure a trusted local executable. The engine calls: `ADAPTER --queue <CSV> --output-dir <DIRECTORY>`. It sets `SOLUM_MAX_CREDITS` and `SOLUM_ALLOW_PAID` in the subprocess environment. The adapter writes any applicable normalized `accounts.csv`, `evidence.csv`, and `contacts.csv` and outputs a JSON object with integer `credits_spent` to stdout. Diagnostics belong on stderr. It must enforce the budget before provider calls. Example invocation: `--provider external --provider-adapter /path/to/approved-adapter --provider-limit 2000 --credit-budget 5000 --allow-paid`. The contract was tested via a real subprocess from an empty registry database through qualified contact export. CSV and nested JSON import are also supported for any authorized tool without needing a custom executable.

Limits: API providers have imperfect coverage and quotas. An email-only test is not proof that work-assigned direct mobile numbers are available; use an approved business-phone product and import only source-backed direct business lines. Costs are controlled by actual provider contract and current plan, not invented estimates.
