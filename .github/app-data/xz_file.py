"""The compressed file the app downloads: one xz stream holding one block, with a dictionary of at most 64 MB.

Apple's Compression framework stops after the first stream without saying so, and the app refuses anything else.
"""
import hashlib
import lzma

XZ_PRESET = 9  # 43 MB against 50 MB at 6. Apple's decoder reads it, using about 65 MB of memory
CHUNK = 1 << 20
DECODER_MEMORY = 66 << 20  # enough for a 64 MB dictionary, and for nothing larger


class XzError(Exception):
    """Not a file the app could unpack."""


def compress(source, target, preset=XZ_PRESET):
    """Returns (size, sha256) of the compressed file."""
    digest, size, encoder = hashlib.sha256(), 0, lzma.LZMACompressor(lzma.FORMAT_XZ, preset=preset)
    with open(source, 'rb') as src, open(target, 'wb') as dst:
        def write(data):
            nonlocal size
            dst.write(data)
            digest.update(data)
            size += len(data)
        while chunk := src.read(CHUNK):
            write(encoder.compress(chunk))
        write(encoder.flush())
    return size, digest.hexdigest()


def unpack(source, expected_size, target=None):
    """Unpacks, or only checks when there is no target. Returns the sha256 of what comes out."""
    check_one_block(source)
    digest, size = hashlib.sha256(), 0
    decoder = lzma.LZMADecompressor(lzma.FORMAT_XZ, memlimit=DECODER_MEMORY)
    try:
        with open(source, 'rb') as src, open(target or '/dev/null', 'wb') as dst:
            while not decoder.eof:
                data = src.read(CHUNK) if decoder.needs_input else b''
                if decoder.needs_input and not data:
                    raise XzError('the archive is cut short')
                piece = decoder.decompress(data, CHUNK)
                size += len(piece)
                if size > expected_size:
                    raise XzError(f'unpacks to more than {expected_size} bytes')
                digest.update(piece)
                dst.write(piece)
            if decoder.unused_data or src.read(1):
                raise XzError('data after the end of the archive')
    except lzma.LZMAError as error:
        raise XzError(f'cannot be unpacked: {error}') from None
    if size != expected_size:
        raise XzError(f'unpacks to {size} bytes, expected {expected_size}')
    return digest.hexdigest()


def check_one_block(path):
    """The last 12 bytes say how long the index before them is, and the index starts with the number of blocks."""
    with open(path, 'rb') as f:
        size = f.seek(0, 2)
        if size < 32:
            raise XzError('too short')
        f.seek(size - 12)
        footer = f.read(12)
        index = size - 12 - (int.from_bytes(footer[4:8], 'little') + 1) * 4
        if footer[10:] != b'YZ' or index < 12:
            raise XzError('data after the end, or cut short')
        f.seek(index)
        if f.read(2) != b'\0\1':
            raise XzError('not exactly one block')
