"""A small MP4 writer for Smara's video maker: one H.264 video track and an optional AAC audio track.

The PC's browser encodes the pictures and sound (WebCodecs); this file only packs the encoded samples into an MP4 that
phones, WhatsApp and Instagram play. The index (moov) goes before the data, so the file starts playing before it has
fully downloaded. Pure Python, no ffmpeg.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

VIDEO_TIMESCALE = 90_000
MOVIE_TIMESCALE = 1_000


@dataclass
class Track:
    kind: str                      # "video" or "audio"
    timescale: int
    config: bytes                  # avcC record (video) or AudioSpecificConfig (audio)
    samples: list = field(default_factory=list)     # [(data, duration, composition_offset, keyframe)]
    width: int = 0
    height: int = 0
    sample_rate: int = 48_000
    channels: int = 2

    def add(self, data: bytes, duration: int, keyframe: bool = True, offset: int = 0) -> None:
        if not data:
            raise ValueError("empty sample")
        self.samples.append((bytes(data), max(1, int(duration)), int(offset), bool(keyframe)))

    @property
    def duration(self) -> int:
        return sum(s[1] for s in self.samples)


def _box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I", 8 + len(body)) + kind + body


def _full(kind: bytes, version: int, flags: int, *parts: bytes) -> bytes:
    return _box(kind, struct.pack(">I", (version << 24) | flags), *parts)


_MATRIX = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


def _descriptor(tag: int, body: bytes) -> bytes:
    size = len(body)
    length = bytes([0x80 | ((size >> 21) & 0x7F), 0x80 | ((size >> 14) & 0x7F), 0x80 | ((size >> 7) & 0x7F), size & 0x7F])
    return bytes([tag]) + length + body


def _esds(config: bytes, bitrate: int = 192_000) -> bytes:
    decoder_specific = _descriptor(0x05, config)
    decoder_config = _descriptor(0x04, bytes([0x40, 0x15]) + b"\x00\x00\x00" + struct.pack(">II", bitrate, bitrate) + decoder_specific)
    sl = _descriptor(0x06, b"\x02")
    return _full(b"esds", 0, 0, _descriptor(0x03, struct.pack(">HB", 1, 0) + decoder_config + sl))


def _sample_entry(track: Track) -> bytes:
    if track.kind == "video":
        body = (b"\x00" * 6 + struct.pack(">H", 1) + b"\x00" * 16 + struct.pack(">HH", track.width, track.height)
                + struct.pack(">II", 0x00480000, 0x00480000) + b"\x00" * 4 + struct.pack(">H", 1) + b"\x00" * 32
                + struct.pack(">Hh", 0x18, -1) + _box(b"avcC", track.config))
        return _box(b"avc1", body)
    body = (b"\x00" * 6 + struct.pack(">H", 1) + b"\x00" * 8 + struct.pack(">HHHH", track.channels, 16, 0, 0)
            + struct.pack(">I", track.sample_rate << 16) + _esds(track.config))
    return _box(b"mp4a", body)


def _runs(values):
    out = []
    for value in values:
        if out and out[-1][1] == value:
            out[-1][0] += 1
        else:
            out.append([1, value])
    return out


def _stbl(track: Track, offsets: list[int]) -> bytes:
    stsd = _full(b"stsd", 0, 0, struct.pack(">I", 1), _sample_entry(track))
    durations = _runs([s[1] for s in track.samples])
    stts = _full(b"stts", 0, 0, struct.pack(">I", len(durations)), b"".join(struct.pack(">II", n, d) for n, d in durations))
    parts = [stsd, stts]
    if any(s[2] for s in track.samples):
        shifts = _runs([s[2] for s in track.samples])
        parts.append(_full(b"ctts", 1, 0, struct.pack(">I", len(shifts)), b"".join(struct.pack(">Ii", n, d) for n, d in shifts)))
    if track.kind == "video" and not all(s[3] for s in track.samples):
        sync = [i + 1 for i, s in enumerate(track.samples) if s[3]]
        parts.append(_full(b"stss", 0, 0, struct.pack(">I", len(sync)), b"".join(struct.pack(">I", n) for n in sync)))
    parts.append(_full(b"stsc", 0, 0, struct.pack(">I", 1), struct.pack(">III", 1, 1, 1)))
    parts.append(_full(b"stsz", 0, 0, struct.pack(">II", 0, len(track.samples)), b"".join(struct.pack(">I", len(s[0])) for s in track.samples)))
    if offsets and max(offsets) > 0xFFFFFFFF:
        parts.append(_full(b"co64", 0, 0, struct.pack(">I", len(offsets)), b"".join(struct.pack(">Q", o) for o in offsets)))
    else:
        parts.append(_full(b"stco", 0, 0, struct.pack(">I", len(offsets)), b"".join(struct.pack(">I", o) for o in offsets)))
    return _box(b"stbl", *parts)


def _trak(track: Track, number: int, offsets: list[int]) -> bytes:
    movie_duration = track.duration * MOVIE_TIMESCALE // track.timescale
    video = track.kind == "video"
    tkhd = _full(b"tkhd", 0, 3, struct.pack(">IIIII", 0, 0, number, 0, movie_duration), b"\x00" * 8,
                 struct.pack(">hhhH", 0, 0, 0 if video else 0x0100, 0), _MATRIX,
                 struct.pack(">II", (track.width << 16) if video else 0, (track.height << 16) if video else 0))
    first_shift = track.samples[0][2] if track.samples else 0
    parts = [tkhd]
    if first_shift > 0:      # B-frames: start the picture at the first shown frame, not before it
        elst = _full(b"elst", 0, 0, struct.pack(">I", 1), struct.pack(">IiHH", movie_duration, first_shift, 1, 0))
        parts.append(_box(b"edts", elst))
    mdhd = _full(b"mdhd", 0, 0, struct.pack(">IIII", 0, 0, track.timescale, track.duration), struct.pack(">HH", 0x55C4, 0))
    handler = b"vide" if video else b"soun"
    hdlr = _full(b"hdlr", 0, 0, b"\x00" * 4, handler, b"\x00" * 12, (b"Smara video\x00" if video else b"Smara sound\x00"))
    header = _full(b"vmhd", 0, 1, b"\x00" * 8) if video else _full(b"smhd", 0, 0, b"\x00" * 4)
    dinf = _box(b"dinf", _full(b"dref", 0, 0, struct.pack(">I", 1), _full(b"url ", 0, 1)))
    minf = _box(b"minf", header, dinf, _stbl(track, offsets))
    parts.append(_box(b"mdia", mdhd, hdlr, minf))
    return _box(b"trak", *parts)


def _moov(tracks: list[Track], offsets: list[list[int]]) -> bytes:
    duration = max((t.duration * MOVIE_TIMESCALE // t.timescale for t in tracks), default=0)
    mvhd = _full(b"mvhd", 0, 0, struct.pack(">IIII", 0, 0, MOVIE_TIMESCALE, duration), struct.pack(">IH", 0x10000, 0x0100),
                 b"\x00" * 10, _MATRIX, b"\x00" * 24, struct.pack(">I", len(tracks) + 1))
    return _box(b"moov", mvhd, *(_trak(t, i + 1, offsets[i]) for i, t in enumerate(tracks)))


def write(path, tracks: list[Track]) -> int:
    """Write the MP4. Samples are interleaved by time so a player never has to seek far. Returns the file size."""
    tracks = [t for t in tracks if t.samples]
    if not tracks or tracks[0].kind != "video":
        raise ValueError("a video track with samples comes first")
    order = []                       # (time in seconds, track index, sample index)
    for index, track in enumerate(tracks):
        clock = 0
        for number, sample in enumerate(track.samples):
            order.append((clock / track.timescale, index, number))
            clock += sample[1]
    order.sort()
    ftyp = _box(b"ftyp", b"isom", struct.pack(">I", 0x200), b"isom", b"iso2", b"avc1", b"mp41")
    sizes = sum(len(tracks[i].samples[n][0]) for _, i, n in order)
    large = sizes + 16 > 0xFFFFFFFF
    mdat_header = (struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", sizes + 16)) if large else (struct.pack(">I", sizes + 8) + b"mdat")

    def place(moov_size: int) -> list[list[int]]:
        offsets = [[0] * len(t.samples) for t in tracks]
        cursor = len(ftyp) + moov_size + len(mdat_header)
        for _, i, n in order:
            offsets[i][n] = cursor
            cursor += len(tracks[i].samples[n][0])
        return offsets

    moov = _moov(tracks, place(0))
    for _ in range(3):              # the index size can change once offsets need 64 bits; settle it
        offsets = place(len(moov))
        again = _moov(tracks, offsets)
        if len(again) == len(moov):
            moov = again
            break
        moov = again
    with open(path, "wb") as out:
        out.write(ftyp)
        out.write(moov)
        out.write(mdat_header)
        for _, i, n in order:
            out.write(tracks[i].samples[n][0])
    return len(ftyp) + len(moov) + len(mdat_header) + sizes


def boxes(data: bytes, start: int = 0, end: int | None = None) -> list[tuple[bytes, int, int]]:
    """(type, body start, body end) for each top-level box in data[start:end]. Used by checks and tests."""
    end = len(data) if end is None else end
    out = []
    while start + 8 <= end:
        size, kind = struct.unpack(">I4s", data[start:start + 8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", data[start + 8:start + 16])[0]
            header = 16
        if size < header or start + size > end:
            raise ValueError("broken box")
        out.append((kind, start + header, start + size))
        start += size
    return out
