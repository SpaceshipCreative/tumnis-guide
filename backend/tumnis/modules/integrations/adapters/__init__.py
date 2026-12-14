"""integrations adapters: one file per outside dependency, each with a fake.

Connectors register here through `register_connector` (adapter name
`integrations.connector.<provider>`). The scripted connector is a demo with no outside
dependency: its real side is the same class, and its contract runs on recordings.

P3-02: `integrations.oauth` is the OAuth port of MCP providers (`oauth.py` over HTTP,
`fake_oauth.py` in memory), and provider `fake` is the sync framework's scriptable source
(listed only when TUMNIS_ADAPTERS=fake).
"""

from tumnis.core.adapters.registry import register_adapter
from tumnis.modules.integrations.adapters.chat_discord import Discord, DiscordFake
from tumnis.modules.integrations.adapters.fake import ScriptedConnector
from tumnis.modules.integrations.adapters.fake_granola import GranolaFake
from tumnis.modules.integrations.adapters.fake_inbox_zero import InboxZeroFake
from tumnis.modules.integrations.adapters.fake_oauth import RESOURCE, FakeOAuthServer
from tumnis.modules.integrations.adapters.fake_source import FakeSource
from tumnis.modules.integrations.adapters.granola import Granola
from tumnis.modules.integrations.adapters.inbox_zero import InboxZero
from tumnis.modules.integrations.adapters.oauth import McpOAuthClient
from tumnis.modules.integrations.api import ProviderSpec, register_connector, register_provider
from tumnis.modules.integrations.oauth_port import ADAPTER as OAUTH_ADAPTER
from tumnis.modules.integrations.oauth_port import OAuthPort
from tumnis.modules.integrations.rules import DISCORD_BACKFILL_DAYS

register_connector("scripted", "email", real=ScriptedConnector, fake=ScriptedConnector)
register_connector("fake", "email", real=FakeSource, fake=FakeSource)
register_adapter(OAUTH_ADAPTER, port=OAuthPort, real=McpOAuthClient, fake=FakeOAuthServer)
register_provider(ProviderSpec("fake", "email", "Fake mail", server_url=RESOURCE, fake_only=True))
register_connector("granola", "notes", real=Granola, fake=GranolaFake)
register_provider(
    ProviderSpec(
        "granola",
        "notes",
        "Granola",
        server_url="https://mcp.granola.ai/mcp",
        backfill_cap_days=30,
        consent_notice=(
            "Granola records and summarizes meetings. Before you connect it, make sure the "
            "people in your meetings know they may be recorded, as required where you and "
            "they are. Tumnis will store meeting notes on your server and send parts of "
            "them to your project agents."
        ),
    )
)
register_connector("inbox_zero", "email", real=InboxZero, fake=InboxZeroFake)
# Each self-hosted server is selected at connection creation.
register_provider(ProviderSpec("inbox_zero", "email", "Inbox Zero"))
register_connector("discord", "chat", real=Discord, fake=DiscordFake)
register_provider(
    ProviderSpec(
        "discord",
        "chat",
        "Discord",
        auth="bot_token",
        backfill_cap_days=DISCORD_BACKFILL_DAYS,
        consent_notice=(
            "Only connect conversations you have permission to import. Tumnis stores messages "
            "from selected channels, their public threads and selected bot DMs on your server. "
            "Project agents can use these messages to suggest tasks."
        ),
    )
)
