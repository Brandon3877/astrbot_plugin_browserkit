"""Browser ownership is a sender account, never a conversation or group."""

import json


class IdentityError(ValueError):
    pass


def owner_key(event):
    # Sender IDs are meaningful within an adapter/account namespace. Do not
    # merge unrelated platforms, or invent a common anonymous-user profile.
    values = []
    for method in ("get_platform_name", "get_platform_id", "get_sender_id"):
        getter = getattr(event, method, None)
        value = getter() if callable(getter) else None
        if not isinstance(value, str) or not value.strip():
            raise IdentityError(
                "BROWSER_IDENTITY_MISSING: the messaging adapter must supply a stable "
                "platform type, platform instance ID, and sender UserID. No browser was selected."
            )
        values.append(value)
    return json.dumps(
        ["browserkit-user-v1", *values], ensure_ascii=False, separators=(",", ":")
    )
