"""An agent declaring its streams: the declared set is what it offers, and a restart changes nothing.

An agent is one client, user and organization. Each test declares through the schema and then
asserts the rows, and that a declaration that changes nothing writes nothing.
"""

import threading

import pytest
from asgiref.sync import sync_to_async
from django.db import close_old_connections
from django.db.models.signals import post_delete, post_save
from kante.context import HttpContext

from bridge.models import Agent, Stream
from tests.support import AExecute

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.asyncio,
    pytest.mark.docker,
]


DECLARE = """
mutation ($input: DeclareStreamsInput!) {
  declareStreams(input: $input) { id key title kind description agent { id roomName } descriptors }
}
"""


def _video(key: str, **fields: object) -> dict:
    return {"video": {"key": key, **fields}}


CAMERAS = [
    _video("camera", title="Main camera"),
    _video("overview", title="Overview", description="The whole stage"),
]


async def _declare(
    aexecute: AExecute,
    streams: list[dict],
    context: HttpContext | None = None,
) -> list[dict]:
    res = await aexecute(DECLARE, {"input": {"streams": streams}}, context=context)
    assert not res.errors, res.errors
    assert res.data is not None
    return res.data["declareStreams"]


class _Writes:
    """Every save and delete of a stream while it is open: what a hub signal would be sent for."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, int]] = []

    def _saved(
        self, sender: type[Stream], instance: Stream, created: bool, **kwargs: object
    ) -> None:
        self.seen.append(("created" if created else "updated", instance.pk))

    def _deleted(
        self, sender: type[Stream], instance: Stream, **kwargs: object
    ) -> None:
        self.seen.append(("deleted", instance.pk))

    def __enter__(self) -> "_Writes":
        post_save.connect(self._saved, sender=Stream, weak=False)
        post_delete.connect(self._deleted, sender=Stream, weak=False)
        return self

    def __exit__(self, *exc: object) -> None:
        post_save.disconnect(self._saved, sender=Stream)
        post_delete.disconnect(self._deleted, sender=Stream)


async def test_an_agent_declares_its_streams(aexecute: AExecute) -> None:
    streams = await _declare(aexecute, CAMERAS)

    assert [(s["key"], s["title"], s["kind"]) for s in streams] == [
        ("camera", "Main camera", "VIDEO"),
        ("overview", "Overview", "VIDEO"),
    ]
    assert streams[1]["description"] == "The whole stage"
    # One agent, one room, both streams in it.
    assert streams[0]["agent"] == streams[1]["agent"]
    assert streams[0]["agent"]["roomName"] == f"agent-{streams[0]['agent']['id']}"
    assert streams[0]["descriptors"] == {"@lovekit/stream_kind": "video"}
    assert await Agent.objects.acount() == 1


async def test_a_title_defaults_to_the_key(aexecute: AExecute) -> None:
    [stream] = await _declare(aexecute, [{"audio": {"key": "microscope"}}])
    assert (stream["title"], stream["kind"]) == ("microscope", "AUDIO")


async def test_a_restart_finds_the_same_streams(aexecute: AExecute) -> None:
    first = await _declare(aexecute, CAMERAS)
    again = await _declare(aexecute, CAMERAS)
    assert [s["id"] for s in again] == [s["id"] for s in first]


async def test_a_restart_with_the_same_streams_writes_nothing(
    aexecute: AExecute,
) -> None:
    await _declare(aexecute, CAMERAS)
    with _Writes() as writes:
        await _declare(aexecute, CAMERAS)
    assert writes.seen == []


async def test_what_changed_is_saved_and_nothing_else(aexecute: AExecute) -> None:
    first = await _declare(aexecute, CAMERAS)
    changed = [
        _video("camera", title="Main camera"),
        _video("overview", title="The stage", description="The whole stage"),
    ]
    with _Writes() as writes:
        again = await _declare(aexecute, changed)
    assert writes.seen == [("updated", int(first[1]["id"]))]
    assert again[1]["id"] == first[1]["id"] and again[1]["title"] == "The stage"


async def test_a_stream_left_out_is_removed(aexecute: AExecute) -> None:
    first = await _declare(aexecute, CAMERAS)
    with _Writes() as writes:
        again = await _declare(
            aexecute, [_video("camera", title="Main camera"), _video("detector")]
        )
    assert [s["key"] for s in again] == ["camera", "detector"]
    assert ("deleted", int(first[1]["id"])) in writes.seen
    assert not await Stream.objects.filter(id=first[1]["id"]).aexists()


async def test_declaring_nothing_removes_every_stream(aexecute: AExecute) -> None:
    await _declare(aexecute, CAMERAS)
    assert await _declare(aexecute, []) == []
    assert await Stream.objects.acount() == 0
    # The agent stays: it is the same one when it declares again.
    assert await Agent.objects.acount() == 1


async def test_a_key_is_declared_once(aexecute: AExecute) -> None:
    res = await aexecute(
        DECLARE,
        {"input": {"streams": [_video("camera"), {"audio": {"key": "camera"}}]}},
    )
    assert res.errors and "camera" in res.errors[0].message
    assert await Stream.objects.acount() == 0


async def test_a_stream_needs_a_key(aexecute: AExecute) -> None:
    res = await aexecute(DECLARE, {"input": {"streams": [_video(" ")]}})
    assert res.errors


async def test_another_app_is_another_agent(
    aexecute: AExecute, second_app_context: HttpContext
) -> None:
    mine = await _declare(aexecute, CAMERAS)
    theirs = await _declare(aexecute, CAMERAS, context=second_app_context)
    assert mine[0]["agent"]["id"] != theirs[0]["agent"]["id"]
    # Each agent's declaration is its own: the second app's left mine alone.
    assert await Stream.objects.acount() == 4


async def test_another_user_of_the_same_app_is_another_agent(
    aexecute: AExecute, other_user_context: HttpContext
) -> None:
    mine = await _declare(aexecute, CAMERAS)
    theirs = await _declare(aexecute, [_video("camera")], context=other_user_context)
    assert mine[0]["agent"]["id"] != theirs[0]["agent"]["id"]
    assert await Stream.objects.filter(agent_id=mine[0]["agent"]["id"]).acount() == 2


async def test_two_processes_declaring_at_once_make_one_agent(
    authenticated_context: HttpContext,
) -> None:
    """Two replicas taking the first declaration at the same moment: real threads, each its own connection."""
    from asgiref.sync import async_to_sync

    from lovekit_server.schema import schema

    barrier = threading.Barrier(2)
    errors: list[object] = []

    def declare() -> None:
        try:
            barrier.wait()
            res = async_to_sync(schema.execute)(
                DECLARE,
                variable_values={"input": {"streams": CAMERAS}},
                context_value=authenticated_context,
            )
            if res.errors:
                errors.extend(res.errors)
        finally:
            close_old_connections()

    threads = [threading.Thread(target=declare) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert await Agent.objects.acount() == 1
    assert await sync_to_async(
        lambda: sorted(Stream.objects.values_list("key", flat=True))
    )() == ["camera", "overview"]


FORMAT = {
    "dtype": "float16",
    "shape": [512],
    "axes": [{"name": "wavelength", "type": "SPECTRUM"}],
    "calibration": [
        {"axis": "wavelength", "unit": "nm", "scale": 0.78, "offset": 400.0}
    ],
    "unit": "counts",
}
SPECTRUM = {"data": {"key": "spectrum", "format": FORMAT}}


def _spectrum(**format: object) -> dict:
    return {"data": {"key": "spectrum", "format": {**FORMAT, **format}}}


DECLARE_DATA = """
mutation ($input: DeclareStreamsInput!) {
  declareStreams(input: $input) { id kind format { dtype shape unit reference axes { name type } calibration { axis unit scale offset } } }
}
"""


async def test_a_data_stream_keeps_its_format_and_a_changed_one_is_written(
    aexecute: AExecute,
) -> None:
    res = await aexecute(DECLARE_DATA, {"input": {"streams": [SPECTRUM]}})
    assert not res.errors, res.errors
    assert res.data is not None
    [stream] = res.data["declareStreams"]
    assert stream["kind"] == "DATA"
    assert stream["format"] == {**FORMAT, "reference": None}

    with _Writes() as writes:
        await aexecute(DECLARE_DATA, {"input": {"streams": [SPECTRUM]}})
        assert writes.seen == []
        await aexecute(DECLARE_DATA, {"input": {"streams": [_spectrum(shape=[256])]}})
        assert writes.seen == [("updated", int(stream["id"]))]


async def test_a_frame_of_more_than_a_packet_is_refused(aexecute: AExecute) -> None:
    res = await aexecute(
        DECLARE_DATA, {"input": {"streams": [_spectrum(dtype="float32")]}}
    )
    assert res.errors and "2048 bytes" in res.errors[0].message
    assert await Stream.objects.acount() == 0


PIXELS = {
    "axes": [
        {"name": "y", "type": "SPACE"},
        {"name": "x", "type": "SPACE"},
        {"name": "c", "type": "CHANNEL"},
    ],
    "calibration": [
        {"axis": "y", "unit": "µm", "scale": 0.65, "offset": 0.0},
        {"axis": "x", "unit": "µm", "scale": 0.65, "offset": 0.0},
    ],
    "reference": "stage",
}
CAMERA = _video("camera", format=PIXELS)

DECLARE_VIDEO = """
mutation ($input: DeclareStreamsInput!) {
  declareStreams(input: $input) { id kind format { dtype } videoFormat { shape reference axes { name type } calibration { axis unit scale offset } } }
}
"""


async def test_a_video_stream_says_where_its_pixels_are(aexecute: AExecute) -> None:
    res = await aexecute(
        DECLARE_VIDEO, {"input": {"streams": [CAMERA, _video("plain")]}}
    )
    assert not res.errors, res.errors
    assert res.data is not None
    camera, plain = res.data["declareStreams"]
    assert camera["format"] is None
    assert camera["videoFormat"] == {**PIXELS, "shape": None}
    assert plain["videoFormat"] is None


async def test_a_video_format_is_checked(aexecute: AExecute) -> None:
    stray = _video(
        "camera", format={**PIXELS, "calibration": [{"axis": "z", "unit": "µm"}]}
    )
    res = await aexecute(DECLARE_VIDEO, {"input": {"streams": [stray]}})
    assert res.errors and "no axis of the format: z" in res.errors[0].message
    assert await Stream.objects.acount() == 0


async def test_a_declaration_is_exactly_one_kind(aexecute: AExecute) -> None:
    both = {"video": {"key": "camera"}, "audio": {"key": "camera"}}
    for declaration in (both, {}):
        res = await aexecute(DECLARE, {"input": {"streams": [declaration]}})
        assert res.errors and "exactly one" in res.errors[0].message.lower()
    assert await Stream.objects.acount() == 0


async def test_how_a_stream_is_sent_is_kept_with_it(aexecute: AExecute) -> None:
    await _declare(
        aexecute,
        [
            _video("camera", maxFramerate=10),
            {"audio": {"key": "microphone", "channels": 2}},
            SPECTRUM,
        ],
    )
    settings = {
        key: value async for key, value in Stream.objects.values_list("key", "settings")
    }
    assert settings == {
        "camera": {"max_framerate": 10.0, "max_bitrate": 3_000_000},
        "microphone": {"sample_rate": 48_000, "channels": 2},
        "spectrum": {"max_rate": 30.0},
    }

    res = await aexecute(
        DECLARE, {"input": {"streams": [_video("camera", maxFramerate=0)]}}
    )
    assert res.errors and "max_framerate is more than zero" in res.errors[0].message
