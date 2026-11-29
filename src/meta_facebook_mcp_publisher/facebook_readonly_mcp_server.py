from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from .facebook_readonly import MetaPageReadOnlyClient

server = FastMCP("cineforge-facebook-readonly")


@server.tool()
def facebook_page_info() -> dict:
    """Read the identity of the single Facebook Page configured for this server."""
    return MetaPageReadOnlyClient.from_environment().page_info()


@server.tool()
def facebook_page_published_posts(limit: int = 25, cursor: str = "") -> dict:
    """Read published posts and available aggregate counts for the configured Page.

    This endpoint does not return Facebook Reels. The cursor is an opaque Graph API
    paging cursor, not a URL or an access token.
    """
    return MetaPageReadOnlyClient.from_environment().published_posts(limit=limit, cursor=cursor)


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
