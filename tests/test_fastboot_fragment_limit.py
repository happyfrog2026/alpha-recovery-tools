"""The camera's DOWNLOAD_MAX includes the sparse image headers."""
import struct
import unittest

from recovery_tool.transport import FastbootTransport

DOWNLOAD_MAX = 512 * 1024


def _sparse_payload(images):
    out = bytearray()
    for image in images:
        fields = struct.unpack_from("<I4H4I", image, 0)
        assert fields[0] == 0xED26FF3A
        pos = 28
        for _ in range(fields[7]):
            kind, _reserved, blocks, size = struct.unpack_from("<HHII", image, pos)
            if kind == 0xCAC1:
                out.extend(image[pos + 12:pos + size])
            pos += size
    return bytes(out)


class _Backend:
    def __init__(self):
        self.blocks = []

    def write(self, data, timeout):
        self.blocks.append(bytes(data))
        return len(data)


class FastbootFragmentLimitTests(unittest.TestCase):
    def make_transport(self):
        transport = object.__new__(FastbootTransport)
        transport.camera_model = "ILCE-7M4"
        transport.region_size = lambda _region: 4 * 1024 * 1024
        transport.backend = _Backend()
        state = {"expected": None, "sizes": []}

        def send(command):
            if command.startswith("download:"):
                size = int(command.split(":", 1)[1], 16)
                state["sizes"].append(size)
                state["expected"] = f"{size:08x}".encode()

        def reply(allowed=(b"OKAY",), infos=None):
            if state["expected"] is not None:
                expected = state["expected"]
                state["expected"] = None
                return (b"DATA", expected)
            return (b"OKAY", b"")

        transport._send = send
        transport._reply = reply
        transport._test_download_sizes = state["sizes"]
        return transport

    def test_512k_data_plus_sparse_headers_is_split_under_download_max(self):
        for offset in (0, 512 * 1024):
            with self.subTest(offset=offset):
                transport = self.make_transport()
                data = bytes((i * 17) % 251 for i in range(512 * 1024))
                transport.write_raw_fragment("nflasha", offset, data)
                sizes = transport._test_download_sizes
                self.assertGreaterEqual(len(sizes), 2)
                self.assertTrue(all(size <= DOWNLOAD_MAX for size in sizes))
                blocks = transport.backend.blocks
                downloads = []
                block_index = 0
                for size in sizes:
                    image = bytearray()
                    while len(image) < size:
                        image.extend(blocks[block_index])
                        block_index += 1
                    self.assertEqual(len(image), size)
                    downloads.append(bytes(image))
                self.assertEqual(_sparse_payload(downloads), data)


if __name__ == '__main__':
    unittest.main()
