"""Smooth automatic volume ducking for other Windows applications while Nova is listening or speaking.

Compatibility facade re-exporting the single shared MediaDucker instance from nova.audio.media_ducking.
"""
from nova.audio.media_ducking import DUCK_FACTOR, LISTEN_FACTOR, MediaDucker, ducker

__all__ = ["MediaDucker", "ducker", "LISTEN_FACTOR", "DUCK_FACTOR"]
