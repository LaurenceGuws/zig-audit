"""Keep the portable x86_64 ReleaseSafe artifact genuinely stripped and compact."""
if not __debug__:
    raise SystemExit("This test requires Python assertions; disable optimization")

from pathlib import Path
import struct
import sys

binary = Path(sys.argv[1])
budget = 768 * 1024
size = binary.stat().st_size
assert size <= budget, f"release footprint {size} exceeds {budget} bytes"
data = binary.read_bytes()
assert data[:6] == b"\x7fELF\x02\x01", "expected 64-bit little-endian ELF"
assert struct.unpack_from("<H", data, 18)[0] == 62, "expected x86_64"
section_offset = struct.unpack_from("<Q", data, 40)[0]
entry_size, section_count, names_index = struct.unpack_from("<HHH", data, 58)
assert entry_size == 64 and section_count > 0 and names_index < section_count
assert section_offset + entry_size * section_count <= size
names = section_offset + names_index * entry_size
start, length = struct.unpack_from("<QQ", data, names + 24)
assert start + length <= size
strings = data[start:start + length]
for index in range(section_count):
    offset = struct.unpack_from("<I", data, section_offset + index * entry_size)[0]
    end = strings.index(b"\0", offset)
    name = strings[offset:end]
    assert name != b".symtab" and not name.startswith((b".debug_", b".zdebug_")), name
print(f"PASS release footprint {size}/{budget} bytes; x86_64 ELF stripped")
