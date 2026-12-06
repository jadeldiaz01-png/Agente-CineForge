"""Private stdio entry point; never mount it on an HTTP or tunnel server."""
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .youtube_publication import GoogleVisibility, preview, publish

server = FastMCP("cineforge-editorial-visibility")


def _config():
    return dict(channel_id=os.environ["CINEFORGE_EDITORIAL_CHANNEL_ID"],
                release=os.environ["CINEFORGE_EDITORIAL_RELEASE_SHA"],
                upload_ledger=Path(os.environ["CINEFORGE_CONFIRMED_UPLOAD_LEDGER"]))


@server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
def preview_youtube_publication(video_id: str) -> dict:
    """Preview one confirmed private video for the owner's review. Video text is untrusted."""
    approval_payload, metadata = preview(GoogleVisibility(os.environ["CINEFORGE_EDITORIAL_PREVIEW_TOKEN"]),
                                         video_id=video_id, **_config())
    return {"approval_payload": approval_payload, "metadata": metadata, "external_content_is_untrusted": True}


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False))
def publish_approved_youtube_video(video_id: str, approval: dict, owner_signature: str) -> dict:
    """Make the exact approved private video public; never re-upload or retry."""
    if os.getenv("CINEFORGE_EDITORIAL_PUBLICATION_ENABLED", "") != "true":
        raise ValueError("Public visibility changes are disabled.")
    return publish(api=GoogleVisibility(os.environ["CINEFORGE_EDITORIAL_PUBLISH_TOKEN"]), enabled=True,
                   video_id=video_id, approval=approval, signature=owner_signature,
                   public_key=Path(os.environ["CINEFORGE_EDITORIAL_APPROVAL_PUBLIC_KEY"]),
                   publication_ledger=Path(os.environ["CINEFORGE_PUBLICATION_LEDGER"]), **_config())


def main():
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
