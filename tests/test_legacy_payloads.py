"""Legacy deployment receipts depend on these payloads staying byte-identical.

Review deployment migration support before changing a frozen payload digest.
"""

import hashlib
from pathlib import Path


def test_server_payloads_match_existing_deployment_receipts():
    root = Path(__file__).parents[1] / "src/plane_toolchain"
    expected = {
        # PTC-13: digest changed (canonical UUIDs, SDK guard, FASTMCP_HOST); see docs/extensions.md.
        # PTC-44: digest changed (ce_page update action); see docs/extensions.md.
        # PTC-29: digest changed (comment wording only; provenance line removed).
        # PTC-70: digest changed (update tool description mentions late_store_check).
        # PTC-71: digest changed (relation_result docstring: cross-project ids).
        # PTC-70: digest changed again (async ce_page update confirms the late store itself).
        # ce_intake tool added (decide via the routed detail PATCH); see docs/extensions.md.
        # PTC-92: digest changed (update refuses an empty body; access refuses bool).
        # PTC-97: digest changed (ce_page runs every SDK call in a thread).
        # PTC-111: digest changed (tool bodies are module-level functions; one SDK thread helper).
        # PTC-109: digest changed (validate snoozed_till, relation rows, FASTMCP_PORT).
        # PTC-154: digest changed (update refuses name and access; late-store mismatch wording).
        "ce_tools.py": "860ad7a50af9e06009962cf6bd88c9af6213db921cabca850556ad330036babc",
        # PTC-19: digest changed (client messages from a fixed table; CodeQL stack-trace alerts).
        # PTC-44: digest changed (page update route, force_close via Redis); see docs/extensions.md.
        # PTC-29: digest changed (comment and docstring wording only).
        # PTC-69: digest changed (non-object request bodies and Live replies are 400/502, not 500).
        # PTC-70: digest changed (update returns at once with late_store_check; no post-commit polling).
        # PTC-70: digest changed again (late_store_check carries html_sha256).
        # PTC-92: digest changed (update refuses an empty body; access refuses bool).
        # PTC-154: digest changed (late_store_check on_difference asks to compare first).
        # PTC-160: digest changed (startup pins permission URL kwargs; PATCH role check).
        # PTC-160: digest changed again (ast kwargs parse, distinct message, "kwargs" strings fail).
        # PTC-171: digest changed (startup checks the model fields the adapter touches and PageSerializer.create context keys).
        "pages_backend.py": "8d173df0be5e0b564ecf1f32c711f34890cae7c6b7005279ffb164c0d907a9c7",
    }
    for name, digest in expected.items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest
