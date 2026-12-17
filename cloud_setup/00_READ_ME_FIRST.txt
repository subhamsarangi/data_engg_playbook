CLOUD SETUP GUIDE (do this AFTER the local code works)
======================================================
Everything in this folder is a manual-UI checklist for when you are ready to run the
project in Azure. The code in the repo already runs 100% locally:

    pip install -r requirements-dev.txt
    pytest
    python scripts/run_local_pipeline.py

Azure portal labels change often. If a button name differs, search the portal for the
concept (the bold terms below), not the exact wording.

ORDER
  01 account, budget, resource group
  02 storage account (ADLS Gen2) + containers + upload synthetic data
  03 Key Vault + secrets
  04 Function App (create, identity, RBAC, deploy, test)       <- code goes live here
  05 Data Factory + linked services + datasets
  06 PHASE 1: pure-ADF CSV pipeline
  07 PHASE 2: call parse_invoice from ADF
  08 PHASE 3: call the Durable Function from ADF (start + poll)
  09 Data Flow: join ERP shipments + carrier events
  10 match_and_validate + notify at the end of the pipeline
  11 Application Insights / monitoring
  12 CI/CD with GitHub Actions
  13 Triggers
  14 Power BI
  99 Cleanup & cost control   <- read this BEFORE you start, and run it when done

NAMING (replace <suffix> with 4-6 random lowercase letters/digits; storage and Key Vault
names must be globally unique)
  Resource group     rg-freightaudit-dev
  Region             pick ONE region and use it for everything (e.g. eastus2 / westeurope)
  Storage account    stfreightaudit<suffix>        (3-24 chars, lowercase+digits only)
  Key Vault          kv-freightaudit-<suffix>
  Function App       func-freightaudit-<suffix>
  Data Factory       adf-freightaudit-<suffix>
  App Insights       appi-freightaudit-dev
  Containers         bronze  silver  gold  reference  state

COST RULES OF THUMB
  * Mapping Data Flows are the only thing that can cost real money (Spark clusters billed
    per minute). Never leave a Data Flow DEBUG session on.
  * Use the Flex Consumption plan for Functions (pay per execution, scales to zero).
  * Set a budget alert first (file 01). Delete the resource group when you finish (file 99).

WHAT THE CODE EXPECTS (keep these exact names)
  Storage containers: bronze, silver, gold, reference, state
  App settings: STORAGE_ACCOUNT_URL, CARRIER_BASE_URLS, CARRIER_<NAME>_API_KEY,
                CARRIER_<NAME>_API_SECRET, TEAMS_WEBHOOK_URL
  Functions: parse_invoice, start_fetch_events (route events/start), match_and_validate
             (route), notify_disputes (route)
