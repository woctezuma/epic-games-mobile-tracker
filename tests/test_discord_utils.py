from unittest.mock import Mock

import pytest
import requests

from src import discord_utils


def test_post_message_to_discord_raises_for_http_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = Mock()
    response.raise_for_status.side_effect = requests.HTTPError("403 Client Error")
    post = Mock(return_value=response)
    monkeypatch.setattr(discord_utils.requests, "post", post)

    with pytest.raises(requests.HTTPError, match="403 Client Error"):
        discord_utils.post_message_to_discord("Hello", "webhook-id")

    response.raise_for_status.assert_called_once_with()
