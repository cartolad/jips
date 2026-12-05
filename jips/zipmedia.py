"""Fast random access to members of a large ZIP.

The dictionary ZIPs hold 60-100k members. Opening one with `zipfile` (or
running `unzip`) parses the whole central directory every time, which made
each audio request take ~14ms. Instead, read the directory once and keep each
member's offset, size and CRC; serving a member is then one positioned read
plus an in-memory inflate.
"""

import os
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

_LOCAL_HEADER = struct.Struct("<4s22xHH")  # signature ... name_len, extra_len
_LOCAL_HEADER_SIGNATURE = b"PK\x03\x04"


@dataclass(frozen=True, slots=True)
class _Member:
    header_offset: int
    compress_size: int
    compress_type: int
    crc: int


class ZipMedia:
    def __init__(self, zipfile_path: Path, prefix: str):
        """Index the members under ``prefix`` (e.g. "nhk16/media/"), keyed by
        the rest of their name."""
        self.zipfile_path = zipfile_path
        with ZipFile(zipfile_path) as zf:
            self._members = {
                info.filename.removeprefix(prefix): _Member(
                    info.header_offset, info.compress_size, info.compress_type, info.CRC
                )
                for info in zf.infolist()
                if info.filename.startswith(prefix)
            }
        # os.pread doesn't move a shared file position, so one descriptor is
        # safe across threads and forked workers.
        self._fd = os.open(zipfile_path, os.O_RDONLY)

    def __contains__(self, name: str) -> bool:
        return name in self._members

    def names(self) -> set[str]:
        return set(self._members)

    def read(self, name: str) -> bytes | None:
        """The member's contents, or None if there is no such member."""
        member = self._members.get(name)
        if member is None:
            return None
        header = os.pread(self._fd, _LOCAL_HEADER.size, member.header_offset)
        signature, name_len, extra_len = _LOCAL_HEADER.unpack(header)
        if signature != _LOCAL_HEADER_SIGNATURE:
            raise ValueError(f"bad local header for {name} in {self.zipfile_path}")
        data_offset = member.header_offset + _LOCAL_HEADER.size + name_len + extra_len
        data = os.pread(self._fd, member.compress_size, data_offset)
        if member.compress_type == ZIP_DEFLATED:
            data = zlib.decompress(data, -zlib.MAX_WBITS)
        elif member.compress_type != ZIP_STORED:
            raise ValueError(f"unsupported compression for {name} in {self.zipfile_path}")
        if zlib.crc32(data) != member.crc:
            raise ValueError(f"CRC mismatch for {name} in {self.zipfile_path}")
        return data
