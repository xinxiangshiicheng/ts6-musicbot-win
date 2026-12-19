import pytest

from ts6.markdown import build_message_cards, render_markdown_cards
from ts6.webquery import WebQueryClient


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def raise_for_status(self):
        return None

    async def json(self):
        return self.payload


class FakeSession:
    def __init__(self, *, gets=None, posts=None):
        self.gets = list(gets or [])
        self.posts = list(posts or [])
        self.closed = False
        self.post_calls = []

    def get(self, url, params=None):
        return FakeResponse(self.gets.pop(0))

    def post(self, url, json=None):
        self.post_calls.append((url, json))
        return FakeResponse(self.posts.pop(0))

    async def close(self):
        self.closed = True


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TS_WEBQUERY_HOST", "localhost")
    monkeypatch.setenv("TS_WEBQUERY_PORT", "10081")
    return WebQueryClient()


@pytest.mark.asyncio
async def test_start_creates_session(client):
    await client.start()
    assert client.session is not None
    await client.stop()


@pytest.mark.asyncio
async def test_get_clientlist(client):
    client.session = FakeSession(gets=[{"body": [{"client_nickname": "alice"}]}])
    result = await client.get_clients()
    assert result["body"][0]["client_nickname"] == "alice"


@pytest.mark.asyncio
async def test_send_channel_message(client):
    session = FakeSession(posts=[{"status": {"code": 0}}])
    client.session = session
    await client.send_channel_message("hello")
    payload = session.post_calls[0][1]
    assert payload["targetmode"] == 2
    assert payload["msg"].startswith("> ### :notes: MusicBot")
    assert "> hello" in payload["msg"]


def test_usage_message_becomes_markdown_card():
    cards = build_message_cards("用法: !seek <秒|mm:ss>")
    assert len(cards) == 1
    assert "### :bulb: 使用方法" in cards[0]
    assert "`!seek <秒|mm:ss>`" in cards[0]


def test_long_markdown_message_is_complete_and_byte_safe():
    body = "\n".join(f"{index}. 第{index}个结果" for index in range(1, 101))
    cards = render_markdown_cards(body, title="📚 搜索结果", max_bytes=900)
    assert len(cards) > 1
    assert all(len(card.encode("utf-8")) <= 900 for card in cards)
    combined = "\n".join(cards)
    assert "1. 第1个结果" in combined
    assert "100. 第100个结果" in combined


def test_preformatted_lyric_card_is_not_wrapped_twice():
    card = "> ### :notes: 歌词\n> ---\n> 第一行"
    assert build_message_cards(card) == [card]


@pytest.mark.parametrize(
    ("message", "title"),
    [
        ("[网易云]\n1. 测试歌曲", ":mag: 音乐列表"),
        ("正在播放: 测试歌曲\n\n后续队列为空。", ":notes: 播放队列"),
        ("[1] 测试歌曲 (3:00)", ":inbox_tray: 已加入队列"),
        ("VIP 状态:\n网易云: VIP", ":crown: VIP 状态"),
    ],
)
def test_contextual_card_titles(message, title):
    assert f"> ### {title}" in build_message_cards(message)[0]


@pytest.mark.asyncio
async def test_get_channels(client):
    client.session = FakeSession(gets=[{"body": [{"channel_name": "TendroAudio"}]}])
    result = await client.get_channels()
    assert result["body"][0]["channel_name"] == "TendroAudio"


@pytest.mark.asyncio
async def test_find_client_id_by_nickname(client):
    client.session = FakeSession(gets=[{"body": [
        {"client_nickname": "Alice", "clid": "3"},
        {"client_nickname": "MusicBotAudio", "clid": "6"},
    ]}])
    assert await client.find_client_id_by_nickname("musicbotaudio") == "6"


@pytest.mark.asyncio
async def test_join_channel_moves_client(client):
    session = FakeSession(
        gets=[
            {"body": [{"channel_name": "TendroAudio", "cid": "7"}]},
            {"body": [{"client_id": "2"}]},
        ],
        posts=[{"status": {"code": 0}}],
    )
    client.session = session
    assert await client.join_channel("TendroAudio") is True
    assert client._channel_id == "7"
    assert session.post_calls[0][1] == {"clid": "2", "cid": "7"}


@pytest.mark.asyncio
async def test_join_channel_id_uses_stable_id(client):
    session = FakeSession(
        gets=[{"body": [{"client_id": "2"}]}],
        posts=[{"status": {"code": 0}}],
    )
    client.session = session
    assert await client.join_channel_id("7") is True
    assert client._channel_id == "7"
    assert session.post_calls[0][1] == {"clid": "2", "cid": "7"}


@pytest.mark.asyncio
async def test_join_channel_returns_false_when_not_found(client):
    client.session = FakeSession(gets=[{"body": [{"channel_name": "Lobby", "cid": "1"}]}])
    assert await client.join_channel("TendroAudio") is False
