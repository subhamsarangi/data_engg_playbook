"""Configuration comes from environment variables (App Settings in Azure).

Secrets are NOT read from Key Vault by our code. In Azure you set the App Setting
value to a Key Vault reference, e.g.
    @Microsoft.KeyVault(SecretUri=https://<vault>.vault.azure.net/secrets/carrier-swiftfreight-api-key/)
and the platform resolves it using the Function App's managed identity. Locally the
same variable simply holds a dummy value (see local.settings.json.example).
"""
from __future__ import annotations

import json
import os


def carrier_base_url(carrier: str) -> str:
    urls = json.loads(os.environ["CARRIER_BASE_URLS"])
    return urls[carrier]


def carrier_credentials(carrier: str) -> tuple[str, str]:
    name = carrier.upper()
    return os.environ[f"CARRIER_{name}_API_KEY"], os.environ[f"CARRIER_{name}_API_SECRET"]
