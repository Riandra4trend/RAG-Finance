import asyncio

from backend.config.settings import get_settings
from backend.logging.structured import configure_logging
from backend.mcp import MrscraperMcpClient


async def main() -> None:
    configure_logging(get_settings().log_level)
    client = MrscraperMcpClient()

    tools = await client.list_tools()
    print("Available Mrscraper MCP tools:")
    for tool in tools:
        print(f"- {tool}")

    print("\nSearch smoke test:")
    results = await client.search("OpenRouter deepseek v4 flash", limit=2)
    for result in results:
        print(f"{result.rank}. {result.title}")
        print(f"   {result.url}")
        if result.snippet:
            print(f"   {result.snippet}")

    if results:
        print("\nFetch smoke test:")
        page = await client.fetch_page(str(results[0].url))
        print(f"Title: {page.title or results[0].title}")
        print(f"Status: {page.status_code}")
        print(f"Chars: {len(page.text)}")
        print(f"Excerpt: {page.excerpt}")


if __name__ == "__main__":
    asyncio.run(main())
