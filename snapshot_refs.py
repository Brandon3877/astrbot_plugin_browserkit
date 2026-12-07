"""Reference attributes in agent-browser's line-oriented accessibility snapshot."""

import re


# A node has a role, an optional JSON-quoted name, then an attribute block.
# Match that block only: reference-looking text inside labels/values is content.
_NODE_ATTRIBUTES = re.compile(
    r'^(?P<prefix>[ \t]*- [^\s"\[\]]+(?: "(?:[^"\\\r\n]|\\.)*")? )'
    r"\[(?P<attributes>[^\]\r\n]*)\]",
    re.MULTILINE,
)
_REFERENCE = re.compile(
    r"(?P<separator>^|,\s*)ref=(?P<ref>(?:v[0-9a-f]{8}:)?e\d+)(?=,|$)"
)


def snapshot_references(snapshot: str):
    """Yield real node references, including those alongside state attributes."""
    for node in _NODE_ATTRIBUTES.finditer(snapshot):
        for reference in _REFERENCE.finditer(node["attributes"]):
            yield reference["ref"]


def scope_snapshot_references(snapshot: str, view: str) -> str:
    """Attach the observation ID to raw refs without changing other page text."""

    def scope_node(node):
        def scope_reference(reference):
            ref = reference["ref"]
            if ":" in ref:
                return reference[0]
            return f"{reference['separator']}ref={view}:{ref}"

        attributes = _REFERENCE.sub(scope_reference, node["attributes"])
        return f"{node['prefix']}[{attributes}]"

    return _NODE_ATTRIBUTES.sub(scope_node, snapshot)
