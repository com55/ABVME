"""Rebuild the first Vorbis stream in an FSB5 bank for a portable decoder."""

from functools import cache
from io import BytesIO
import struct
import wave
import zlib

from utilities.resource_path import get_resource_path


class FsbVorbisError(ValueError):
    pass


@cache
def _setup_packets() -> dict[int, bytes]:
    records = zlib.decompress(get_resource_path("assets/audio/fsb_vorbis_setups.bin").read_bytes())
    packets = {}
    position = 0
    while position < len(records):
        checksum, size = struct.unpack_from("<II", records, position)
        position += 8
        packets[checksum] = records[position : position + size]
        position += size
    return packets


def _first_sound(bank: bytes) -> tuple[int, int, int, bytes, bytes]:
    version, count, headers_size, names_size, data_size, _ = struct.unpack_from("<6I", bank, 4)
    if version not in (0, 1) or not count:
        raise FsbVorbisError("Unsupported or empty FSB5 bank.")
    start = 64 if version == 0 else 60
    headers_end = start + headers_size
    data_start = headers_end + names_size
    if headers_size < 8 or data_start + data_size > len(bank):
        raise FsbVorbisError("Invalid FSB5 bank size.")

    (flags,) = struct.unpack_from("<Q", bank, start)
    rates = (4000, 8000, 11000, 11025, 16000, 22050, 24000, 32000, 44100, 48000, 96000)
    rate_index = (flags >> 1) & 15
    rate = rates[rate_index] if rate_index < len(rates) else 0
    channels = (1, 2, 6, 8)[(flags >> 5) & 3]
    samples = flags >> 34
    offset = ((flags >> 7) & 0x7ffffff) * 32

    more = flags & 1
    position = start + 8
    setup_id = None
    while more:
        if position + 4 > headers_end:
            raise FsbVorbisError("Truncated FSB5 sample header.")
        (chunk,) = struct.unpack_from("<I", bank, position)
        more, size, kind = chunk & 1, (chunk >> 1) & 0xffffff, chunk >> 25
        position += 4
        if position + size > headers_end:
            raise FsbVorbisError("Truncated FSB5 sample metadata.")
        if kind == 1 and size >= 1:
            channels = bank[position]
        elif kind == 2 and size >= 4:
            (rate,) = struct.unpack_from("<I", bank, position)
        elif kind == 11 and size >= 4:
            (setup_id,) = struct.unpack_from("<I", bank, position)
        position += size

    end = data_size
    if count > 1:
        if position + 8 > headers_end:
            raise FsbVorbisError("Missing next FSB5 sample header.")
        (next_flags,) = struct.unpack_from("<Q", bank, position)
        end = ((next_flags >> 7) & 0x7ffffff) * 32
    setup = _setup_packets().get(setup_id)
    if not setup or not rate or not 0 < channels <= 8 or not offset < end <= data_size:
        raise FsbVorbisError("Unsupported FSB5 Vorbis setup or sample metadata.")
    return channels, rate, samples, setup, bank[data_start + offset : data_start + end]


def _vorbis_block_sizes(setup: bytes) -> tuple[int, ...]:
    # Modes are the final setup records, just before the framing bit. Each has
    # one block flag, two reserved 16-bit zero fields and an 8-bit mapping.
    tail = int.from_bytes(setup[-330:], "little")
    framing = tail.bit_length() - 1
    for count in range(min(64, (framing - 6) // 41), 0, -1):
        start = framing - count * 41
        if (tail >> (start - 6)) & 63 != count - 1:
            continue
        modes = [(tail >> (start + 41 * i)) & ((1 << 41) - 1) for i in range(count)]
        if all(not mode & 0x1fffffffe for mode in modes):
            return tuple(2048 if mode & 1 else 256 for mode in modes)
    raise FsbVorbisError("Invalid Vorbis mode table.")


@cache
def _ogg_crc_table() -> tuple[int, ...]:
    table = []
    for value in range(256):
        remainder = value << 24
        for _ in range(8):
            high_bit = remainder & 0x80000000
            remainder = (remainder << 1) & 0xffffffff
            if high_bit:
                remainder ^= 0x04c11db7
        table.append(remainder)
    return tuple(table)


def _ogg_page(
    sequence: int, flags: int, granule: int, segments: bytes, body: memoryview
) -> bytes:
    header = struct.pack("<4sBBqIIIB", b"OggS", 0, flags, granule, 1, sequence, 0, len(segments))
    page = bytearray(header + segments)
    page.extend(body)
    crc = 0
    table = _ogg_crc_table()
    for value in page:
        crc = ((crc << 8) & 0xffffffff) ^ table[(crc >> 24) ^ value]
    struct.pack_into("<I", page, 22, crc)
    return bytes(page)


def _ogg_stream(channels: int, rate: int, samples: int, setup: bytes, data: bytes) -> bytes:
    identification = b"\x01vorbis" + struct.pack("<IBIiiiBB", 0, channels, rate, 0, 0, 0, 0xb8, 1)
    comment = b"\x03vorbis" + struct.pack("<II", 0, 0) + b"\x01"
    stream = BytesIO()
    sequence = 0

    def write_packet(packet: memoryview, granule: int, *, first=False, last=False) -> None:
        nonlocal sequence
        whole_segments, remainder = divmod(len(packet), 255)
        lacing = b"\xff" * whole_segments + bytes([remainder])
        offset = 0
        for index in range(0, len(lacing), 255):
            segments = lacing[index : index + 255]
            end = offset + sum(segments)
            completes = index + 255 >= len(lacing)
            flags = int(index > 0) | (2 if first else 0) | (4 if last and completes else 0)
            stream.write(_ogg_page(
                sequence, flags, granule if completes else -1, segments, packet[offset:end]
            ))
            sequence += 1
            offset = end

    for index, header in enumerate((identification, comment, setup)):
        write_packet(memoryview(header), 0, first=index == 0)

    blocks = _vorbis_block_sizes(setup)
    mode_mask = (1 << (len(blocks) - 1).bit_length()) - 1
    payload = memoryview(data)
    position = granule = previous = 0
    while position + 2 <= len(payload):
        (size,) = struct.unpack_from("<H", payload, position)
        if size in (0, 0xffff) or position + 2 + size > len(payload):
            break
        packet = payload[position + 2 : position + 2 + size]
        position += 2 + size
        mode = (packet[0] >> 1) & mode_mask
        if packet[0] & 1 or mode >= len(blocks):
            raise FsbVorbisError("Invalid Vorbis audio packet.")
        block = blocks[mode]
        if previous:
            granule += (previous + block) // 4
        previous = block
        last = position + 2 > len(payload)
        if not last:
            (next_size,) = struct.unpack_from("<H", payload, position)
            last = next_size in (0, 0xffff) or position + 2 + next_size > len(payload)
        write_packet(packet, min(granule, samples) if samples else granule, last=last)
        if last:
            return stream.getvalue()
    raise FsbVorbisError("The FSB5 bank has no Vorbis packets.")


def decode_first_vorbis_sound(bank: bytes) -> bytes:
    import miniaudio

    channels, rate, samples, setup, payload = _first_sound(bank)
    decoded = miniaudio.vorbis_read(_ogg_stream(channels, rate, samples, setup, payload))
    pcm = decoded.samples[: samples * channels] if samples else decoded.samples
    if not pcm:
        raise FsbVorbisError("No Vorbis audio decoded.")
    wav = BytesIO()
    with wave.open(wav, "wb") as writer:
        writer.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        writer.writeframes(pcm.tobytes())
    return wav.getvalue()
