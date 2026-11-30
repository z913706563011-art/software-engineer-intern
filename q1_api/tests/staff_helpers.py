"""Synthetic unit-test identities; production/demo keys are generated locally."""
import hashlib
import json

TOKENS = {"officer": "unit-officer-token-not-for-deployment", "supervisor": "unit-supervisor-token-not-for-deployment",
          "both": "unit-combined-token-not-for-deployment"}


def identities_json():
    return json.dumps([{"user_id": name, "roles": ["officer", "supervisor"] if name == "both" else [name],
                        "token_sha256": hashlib.sha256(token.encode()).hexdigest()}
                       for name, token in TOKENS.items()])


def headers(role="officer"):
    return {"Authorization": "Bearer " + TOKENS[role]}
