"""Identity constants. Standard library only.

The TUI imports this module, not ``engine.py``, so reading the provider's
display name never pulls in the provider's SDK.
"""

PROVIDER_NAME = "WaveSpeed"
PROVIDER_HOMEPAGE = "https://wavespeed.ai"
PLATFORM = "wavespeed"
API_KEY_ENV_VAR = "WAVESPEED_API_KEY"
API_KEY_PATTERN = r".+"
# Where the provider can be reached and paid for: distinct values from {"global", "china"}.
SERVICE_REGIONS = ("global",)
# Distinct two-letter upper-case ISO 3166-1 codes of countries the provider refuses.
REFUSED_COUNTRIES: tuple[str, ...] = ()
