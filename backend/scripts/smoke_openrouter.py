import asyncio

from backend.config.settings import get_settings
from backend.db.session import get_database
from backend.llm import LlmAuthenticationError, OpenRouterClient
from backend.logging.structured import configure_logging
from backend.models.llm import ChatMessage


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    client = OpenRouterClient(settings, database=get_database())  # the keys added in Settings
    messages = [
        ChatMessage(
            role="system",
            content="You are a concise assistant. Answer in one sentence.",
        ),
        ChatMessage(
            role="user",
            content="Say hello and name the model family you are served through.",
        ),
    ]

    print(f"Model: {await client.default_model()}")
    print("Streaming response:")

    try:
        async for chunk in client.stream_chat(messages, max_tokens=120):
            if chunk.content:
                print(chunk.content, end="", flush=True)
            if chunk.usage:
                print(f"\nUsage: {chunk.usage.model_dump()}")
    except LlmAuthenticationError as exc:
        print(str(exc))
        return

    print()


if __name__ == "__main__":
    asyncio.run(main())

