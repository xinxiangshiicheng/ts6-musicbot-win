import pytest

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
    assert session.post_calls[0][1] == {"targetmode": 2, "msg": "hello"}


@pytest.mark.asyncio
async def test_get_channels(client):
    client.session = FakeSession(gets=[{"body": [{"channel_name": "TendroAudio"}]}])
    result = await client.get_channels()
    assert result["body"][0]["channel_name"] == "TendroAudio"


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
async def test_join_channel_returns_false_when_not_found(client):
    client.session = FakeSession(gets=[{"body": [{"channel_name": "Lobby", "cid": "1"}]}])
    assert await client.join_channel("TendroAudio") is False
