"""Read the first sound from a Unity clip for playback and export."""

from dataclasses import dataclass
import logging
import struct

from .fsb_vorbis import decode_first_vorbis_sound

log = logging.getLogger("ABVME")


@dataclass(frozen=True)
class AudioPreview:
    suffix: str
    payload: bytes


def read_audio_clip(clip) -> AudioPreview:
    from fmod_toolkit import sound_to_wav
    from fmod_toolkit.importer import import_pyfmodex
    from UnityPy.helpers.ResourceReader import get_resource_data

    if clip.m_AudioData:
        payload = bytes(clip.m_AudioData)
    elif clip.m_Resource and clip.m_Resource.m_Size:
        resource = clip.m_Resource
        payload = get_resource_data(
            resource.m_Source, clip.object_reader.assets_file,
            resource.m_Offset, resource.m_Size,
        )
    else:
        raise ValueError("This clip has no audio data.")

    if payload.startswith(b"RIFF"):
        return AudioPreview(".wav", payload)
    if payload.startswith(b"OggS"):
        return AudioPreview(".ogg", payload)
    if payload[4:8] == b"ftyp":
        return AudioPreview(".m4a", payload)
    if payload.startswith(b"FSB5") and len(payload) >= 28:
        (codec,) = struct.unpack_from("<I", payload, 24)
        if codec == 15:
            try:
                return AudioPreview(".wav", decode_first_vorbis_sound(payload))
            except Exception as exc:
                log.info("Trying FMOD for Vorbis clip %s: %s", clip.m_Name, exc)

    # Decoding never needs an audio device. Qt handles playback separately.
    fmod = import_pyfmodex()
    system = fmod.System()
    try:
        system.output = fmod.enums.OUTPUTTYPE.NOSOUND_NRT
        system.init(2, fmod.flags.INIT_FLAGS.NORMAL, None)
        sound = system.create_sound(
            payload, fmod.flags.MODE.OPENMEMORY,
            exinfo=fmod.structure_declarations.CREATESOUNDEXINFO(
                length=len(payload), numchannels=clip.m_Channels or 2,
                defaultfrequency=clip.m_Frequency or 44100,
            ),
        )
        try:
            samples = sound_to_wav(sound, clip.m_Name, True)
            if not samples:
                raise ValueError("This clip has no playable audio.")
            return AudioPreview(".wav", next(iter(samples.values())))
        finally:
            sound.release()
    finally:
        system.release()
