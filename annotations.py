"""Filter the pinned backend's temporary overlay without changing reference IDs.

Native annotations expose numbers/geometry, not DOM IDs. Ambiguous geometry and
role/name matches are omitted. Website controls and native prototypes stay intact.
"""

import json
from pathlib import Path

FILTER_JS = Path(__file__).with_name("annotation_filter.js").read_text(encoding="utf-8")


def install_script(registry, refs, position="auto", crop=None):
    return (
        "("
        + FILTER_JS
        + ")("
        + json.dumps(registry)
        + ","
        + json.dumps(refs, ensure_ascii=False)
        + ","
        + json.dumps({"position": position, "crop": crop})
        + ")"
    )


def receipt_expression(registry):
    return (
        "(()=>{const k="
        + json.dumps(registry)
        + ";const s=window[k];if(!s)return null;s.observer?.disconnect();s.root?.remove();delete window[k];return s.receipt;})()"
    )


def collect_script(registry):
    return "JSON.stringify(" + receipt_expression(registry) + ")"
