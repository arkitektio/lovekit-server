import strawberry

from bridge import enums


@strawberry.input(
    description="One axis of a data stream's frames: its name and its semantic kind. Units belong to a calibration"
)
class AxisInput:
    name: str = strawberry.field(description="The name of the axis, e.g. 'wavelength'")
    type: enums.AxisType = strawberry.field(description="The semantic kind of the axis")


@strawberry.input(
    description="What a step along one axis measures: position = offset + scale * index, in unit"
)
class CalibrationInput:
    axis: str = strawberry.field(description="The name of the axis this calibrates")
    unit: str = strawberry.field(
        description="The unit of the calibrated position, e.g. 'nm'"
    )
    scale: float = strawberry.field(
        default=1.0, description="The step between two neighbouring values"
    )
    offset: float = strawberry.field(
        default=0.0, description="The position of the first value"
    )


@strawberry.input(description="What every frame of a data stream holds")
class DataFormatInput:
    dtype: str = strawberry.field(
        description="The type of one value, as numpy names it: uint8, int16, float16, float32, ..."
    )
    shape: list[int] = strawberry.field(
        description="The shape of one frame; a frame is at most 1024 bytes"
    )
    axes: list[AxisInput] = strawberry.field(
        description="One axis per dimension of the shape, in its order"
    )
    calibration: list[CalibrationInput] = strawberry.field(
        default_factory=list, description="The axes that measure something, and what"
    )
    unit: str | None = strawberry.field(
        default=None, description="The unit of the values themselves, e.g. 'counts'"
    )
    reference: str | None = strawberry.field(
        default=None,
        description="The space the axes are in, named as mikro names a coordinate system's reference: stored data of the same reference is in the same space",
    )


@strawberry.input(
    description="Where a video stream's pixels are: its axes, their calibration and the space they are in"
)
class VideoFormatInput:
    axes: list[AxisInput] = strawberry.field(
        description="The axes of a frame in its order, e.g. y, x, c"
    )
    shape: list[int] | None = strawberry.field(
        default=None,
        description="The size of a frame, one value per axis; none when it is known only from the first frame",
    )
    calibration: list[CalibrationInput] = strawberry.field(
        default_factory=list, description="The axes that measure something, and what"
    )
    reference: str | None = strawberry.field(
        default=None,
        description="The space the axes are in, named as mikro names a coordinate system's reference",
    )


@strawberry.input(description="A video stream an agent offers: a camera, a detector")
class VideoStreamInput:
    key: str = strawberry.field(
        description="The agent's own name for the stream, the same on every start; its track is published under this name"
    )
    title: str | None = strawberry.field(
        default=None, description="What the stream is called; the key when not given"
    )
    description: str | None = strawberry.field(
        default=None, description="What the stream shows"
    )
    format: VideoFormatInput | None = strawberry.field(
        default=None, description="Where a frame's pixels are"
    )
    max_framerate: float = strawberry.field(
        default=15.0, description="The most frames a second the publisher sends"
    )
    max_bitrate: int = strawberry.field(
        default=3_000_000, description="The most bits a second the publisher sends"
    )


@strawberry.input(description="An audio stream an agent offers: a microphone")
class AudioStreamInput:
    key: str = strawberry.field(
        description="The agent's own name for the stream, the same on every start; its track is published under this name"
    )
    title: str | None = strawberry.field(
        default=None, description="What the stream is called; the key when not given"
    )
    description: str | None = strawberry.field(
        default=None, description="What the stream carries"
    )
    sample_rate: int = strawberry.field(
        default=48_000, description="Samples a second, per channel"
    )
    channels: int = strawberry.field(default=1, description="The number of channels")


@strawberry.input(
    description="A data stream an agent offers: a spectrum, a trace, a small profile"
)
class DataStreamInput:
    key: str = strawberry.field(
        description="The agent's own name for the stream, the same on every start; its track is published under this name"
    )
    format: DataFormatInput = strawberry.field(description="What a frame holds")
    title: str | None = strawberry.field(
        default=None, description="What the stream is called; the key when not given"
    )
    description: str | None = strawberry.field(
        default=None, description="What the stream shows"
    )
    max_rate: float = strawberry.field(
        default=30.0,
        description="The most frames a second the publisher sends; a newer frame replaces a waiting one",
    )


@strawberry.input(
    one_of=True, description="One stream an agent offers: exactly one of its kinds"
)
class StreamDeclarationInput:
    video: VideoStreamInput | None = strawberry.UNSET
    audio: AudioStreamInput | None = strawberry.UNSET
    data: DataStreamInput | None = strawberry.UNSET

    @property
    def declared(self) -> "VideoStreamInput | AudioStreamInput | DataStreamInput":
        """The one kind given (the schema refuses none or several)."""
        return next(
            value
            for value in (self.video, self.audio, self.data)
            if value is not None and value is not strawberry.UNSET
        )

    @property
    def kind(self) -> enums.StreamKind:
        declared = self.declared
        if isinstance(declared, VideoStreamInput):
            return enums.StreamKind.VIDEO
        if isinstance(declared, AudioStreamInput):
            return enums.StreamKind.AUDIO
        return enums.StreamKind.DATA


@strawberry.input(description="Every stream an agent offers")
class DeclareStreamsInput:
    """The whole set: a stream the agent declared before and leaves out here is removed."""

    streams: list[StreamDeclarationInput]


@strawberry.input(description="The stream to watch")
class WatchStreamInput:
    stream: strawberry.ID


@strawberry.input(description="The agent whose streams to watch")
class WatchAgentInput:
    agent: strawberry.ID


@strawberry.input(description="A reference to an object on another service")
class StructureInput:
    identifier: str
    object: int


@strawberry.input(description="The call to find or start")
class EnsureCallInput:
    """What the call is about, and its title."""

    about: list[StructureInput]
    title: str | None = None


@strawberry.input(description="What a call is now also about")
class AddToCallInput:
    """The call, and the structures to add to what it is about."""

    call: strawberry.ID
    about: list[StructureInput]


@strawberry.input(description="The call to join")
class JoinCallInput:
    call: strawberry.ID


@strawberry.input(description="Who to ask into a call")
class InviteToCallInput:
    call: strawberry.ID
    users: list[strawberry.ID] = strawberry.field(
        description="The users to invite, by their lok id (the `sub` their token carries)"
    )


@strawberry.input(description="The invitation to put away")
class DismissCallInviteInput:
    id: strawberry.ID
