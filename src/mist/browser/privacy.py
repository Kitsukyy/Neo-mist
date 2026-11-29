"""Reuse the existing OutputGuard signatures before journaling browser arguments.

This rejects recognized credentials, not every possible secret. Credential entry
belongs to the user in Manual mode. Arbitrary page data remains LOCAL_ONLY.
"""
import json
from mist.safety import OutputGuard

def validate_arguments(arguments):
    encoded=json.dumps(arguments,ensure_ascii=False)
    if any(pattern.search(encoded) for pattern in OutputGuard()._secret_patterns):
        raise ValueError('Recognized credential forbidden in browser arguments; use manual control')
