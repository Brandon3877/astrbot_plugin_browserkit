"""One QQ/OneBot merged-forward card. Let AstrBot route it to the originating bot and group."""
from astrbot.api.message_components import Node, Nodes, Plain

CARD_TITLE = "群聊的聊天记录"
CARD_PROMPT = "我正在使用浏览器"
CARD_PREVIEW = "BrowserKit: 我正在使用浏览器"


class WatchNotice(Nodes):
    async def to_dict(self):
        payload = await super().to_dict()
        # Some bridges generate their own preview. Never put the live URL in
        # explicitly supplied preview fields, or send a second card as a retry.
        payload.update(source=CARD_TITLE, prompt=CARD_PROMPT, news=[{"text": CARD_PREVIEW}])
        return payload


def watch_card(event, text, link):
    bot_id = str(event.get_self_id() or "")
    if not bot_id:
        raise ValueError("Missing QQ bot identity")
    nodes = [Node(uin=bot_id, name="BrowserKit", content=[Plain(value)])
             for value in (text, link)]
    return event.chain_result([WatchNotice(nodes)])
