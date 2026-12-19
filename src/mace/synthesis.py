"""Route synthesis and field extraction to the provider selected in Settings."""

from .anthropic_provider import AnthropicProvider
from .provider import LocalProvider, OpenAIProvider


class ConfiguredProvider:
    def __init__(self, credentials):
        self.credentials = credentials
        self.providers = {
            "openai": OpenAIProvider(credentials),
            "anthropic": AnthropicProvider(credentials),
            "local": LocalProvider(credentials),
        }

    def current(self):
        return self.providers[self.credentials.settings()["provider"]]

    async def synthesize(self, evidence, context, wiki_map=None, guidance=None):
        if guidance:
            return await self.current().synthesize(evidence, context, wiki_map, guidance=guidance)
        return await self.current().synthesize(evidence, context, wiki_map)

    async def select_pages(self, evidence, wiki_map):
        return await self.current().select_pages(evidence, wiki_map)

    async def structured(self, content, instructions, schema):
        return await self.current().structured(content, instructions, schema)

    async def extract_fields(self, text):
        return await self.current().extract_fields(text)

    async def test(self):
        return await self.current().test()

    async def local_models(self):
        return await self.providers["local"].models()
