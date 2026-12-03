#!/usr/bin/env python3
"""The read-ahead for the game's files (src/platform/amiga/file_buffer.c) against a
memory file with dos.library's semantics, synthetic bytes, no game files.

  python3 tests/test_file_buffer.py [--sabotage]

The raw hooks are a memory file: Read returns what is left up to the count, Seek
fails (position unchanged) before the start or past the end, Write overwrites and
extends at the real position. Every call through the buffer must give what the
unbuffered call gives on a second memory file: the bytes, the counts, the
positions, the failed seeks. Cases: the game's 512-byte stream over a 100,000-byte
file (positive signal: 4 raw reads, not 196); a seek back inside the buffer and to
its end (no raw call); a seek past either end; a read of at least the buffer's size
(straight into the caller's memory); a write after buffered reads (at the game's
position); a file grown by another handle seen after the drop; a failed refill;
reads past the end (no raw call; a seek or a drop reads again); a release
mid-buffer; and 20,000 random reads, seeks and writes over three files and four handles.
"""
import ctypes as C
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src/platform/amiga'
BYTES = 32768

HOOKS = r'''
#include <stdlib.h>
#include <string.h>
#include "file_buffer.h"
#define FILES 8
#define CAP (1 << 20)
static uint8_t data[FILES][CAP];
static uint32_t size[FILES];
static int32_t at[8 * FILES];       /* token: file * 8 + handle slot */
int32_t raw_reads, raw_seeks, raw_fail_read;
uint8_t *fb_data(int32_t file) { return data[file]; }
uint32_t *fb_size(int32_t file) { return &size[file]; }
int32_t *fb_at(int32_t f) { return &at[f]; }
int32_t file_buffer_raw_read(int32_t f, void *dst, uint32_t n)
{
    int32_t file = f / 8;
    ++raw_reads;
    if (raw_fail_read) return -1;
    uint32_t left = size[file] - (uint32_t)at[f];
    if (n > left) n = left;
    memcpy(dst, data[file] + at[f], n);
    at[f] += (int32_t)n;
    return (int32_t)n;
}
int32_t file_buffer_raw_seek(int32_t f, int32_t offset, int32_t whence)
{
    int64_t to = whence == 0 ? offset : whence == 1 ? (int64_t)at[f] + offset : (int64_t)size[f / 8] + offset;
    ++raw_seeks;
    if (to < 0 || to > size[f / 8]) return -1;
    at[f] = (int32_t)to;
    return at[f];
}
uint8_t *file_buffer_raw_alloc(void) { return malloc(FILE_BUFFER_BYTES); }
void file_buffer_raw_free(uint8_t *p) { free(p); }
int32_t raw_write(int32_t f, const uint8_t *src, uint32_t n)
{
    int32_t file = f / 8;
    memcpy(data[file] + at[f], src, n);
    at[f] += (int32_t)n;
    if ((uint32_t)at[f] > size[file]) size[file] = (uint32_t)at[f];
    return (int32_t)n;
}
'''


class Lib:
    def __init__(self, lib):
        self.lib = lib
        lib.file_buffer_take.restype = C.c_uint32
        lib.file_buffer_ended.argtypes = [C.c_void_p]
        lib.file_buffer_take.argtypes = [C.c_void_p, C.c_void_p, C.c_uint32]
        lib.file_buffer_fill.argtypes = [C.c_void_p, C.c_int32, C.c_void_p, C.c_uint32, C.c_uint32]
        lib.file_buffer_seek_held.argtypes = [C.c_void_p, C.c_int32, C.c_int32]
        lib.file_buffer_seek.argtypes = [C.c_void_p, C.c_int32, C.c_int32, C.c_int32]
        lib.file_buffer_sync.argtypes = [C.c_void_p, C.c_int32]
        lib.file_buffer_moved.argtypes = [C.c_void_p, C.c_int32]
        lib.file_buffer_release.argtypes = [C.c_void_p, C.c_int32]
        lib.fb_data.restype = C.POINTER(C.c_uint8)
        lib.fb_size.restype = C.POINTER(C.c_uint32)
        lib.fb_at.restype = C.POINTER(C.c_int32)
        lib.raw_write.argtypes = [C.c_int32, C.c_char_p, C.c_uint32]
        self.raw_reads = C.c_int32.in_dll(lib, 'raw_reads')
        self.raw_seeks = C.c_int32.in_dll(lib, 'raw_seeks')
        self.fail = C.c_int32.in_dll(lib, 'raw_fail_read')

    def load(self, file, content):
        d = self.lib.fb_data(file)
        C.memmove(d, content, len(content))
        self.lib.fb_size(file)[0] = len(content)

    def size(self, file):
        return self.lib.fb_size(file)[0]

    def calls(self):
        return self.raw_reads.value + self.raw_seeks.value


class FB(C.Structure):
    _fields_ = [('data', C.c_void_p), ('start', C.c_uint32), ('fill', C.c_uint32), ('pos', C.c_uint32), ('ended', C.c_uint32)]


class Handle:
    """amiga_platform.c's plat_read, plat_seek, plat_write and plat_close over the hooks,
    beside the same calls made unbuffered on the raw position of a twin token."""

    def __init__(self, lib, file, slot):
        self.lib, self.file = lib, file
        self.f = file * 8 + slot           # buffered token
        self.u = file * 8 + slot + 4       # unbuffered twin
        self.b = FB()
        lib.lib.fb_at(self.f)[0] = lib.lib.fb_at(self.u)[0] = 0
        lib.lib.file_buffer_open(C.byref(self.b))

    def read(self, n):
        out = (C.c_uint8 * max(n, 1))()
        got = self.lib.lib.file_buffer_take(C.byref(self.b), out, n)
        r = got
        if got != n and not self.lib.lib.file_buffer_ended(C.byref(self.b)):
            r = self.lib.lib.file_buffer_fill(C.byref(self.b), self.f, out, got, n)
        return r, bytes(out[:max(r, 0)])

    def read_raw(self, n):
        buf = C.create_string_buffer(max(n, 1))
        r = self.lib.lib.file_buffer_raw_read(self.u, buf, n)
        return r, buf.raw[:max(r, 0)]

    def seek(self, offset, whence):
        r = self.lib.lib.file_buffer_seek_held(C.byref(self.b), offset, whence)
        if r < 0:
            r = self.lib.lib.file_buffer_seek(C.byref(self.b), self.f, offset, whence)
        return r

    def seek_raw(self, offset, whence):
        return self.lib.lib.file_buffer_raw_seek(self.u, offset, whence)

    def drop(self):
        assert self.lib.lib.file_buffer_sync(C.byref(self.b), self.f) == 0, 'drop failed'

    def write(self, data):
        self.drop()
        self.lib.lib.raw_write(self.f, data, len(data))
        assert self.lib.lib.file_buffer_moved(C.byref(self.b), self.f) == 0, 'moved failed'

    def write_raw(self, data):
        self.lib.lib.raw_write(self.u, data, len(data))

    def close(self):
        self.lib.lib.file_buffer_close(C.byref(self.b))


def same(h, n=None, seek=None):
    if n is not None:
        a, b = h.read(n), h.read_raw(n)
        assert a == b, f'read {n}: {a[0]} vs {b[0]} bytes, contents equal {a[1] == b[1]}'
    if seek is not None:
        a, b = h.seek(*seek), h.seek_raw(*seek)
        assert a == b, f'seek {seek}: {a} vs {b}'


def checks(lib):
    rng = random.Random(29)
    L = Lib(lib)
    content = bytes(rng.randrange(256) for _ in range(100000))
    # the game's 512-byte stream: same bytes, four raw reads (three full, the short
    # rest marking the end), the reads past the end with none
    L.load(0, content)
    h = Handle(L, 0, 0)
    before = L.raw_reads.value
    got = b''
    for _ in range(196):
        r, d = h.read(512)
        got += d
    reads = L.raw_reads.value - before
    assert got == content, 'the 512-byte stream'
    assert reads == 4, f'the 512-byte stream took {reads} raw reads, not 4'
    h.close()
    # seeks inside the buffer: no raw call; past either end: fail, position kept
    h = Handle(L, 0, 0)
    same(h, n=1000)
    before = L.calls()
    for s in ((10, 0), (-5, 1), (BYTES, 0), (0, 1)):
        h.seek(*s)
        L.lib.file_buffer_raw_seek(h.u, *s)
    assert L.calls() - before == 4, 'a seek inside the buffer reached the file'
    same(h, n=700)
    # one past the buffer's end, and one before its start once it starts later
    assert h.b.fill == BYTES, 'the buffer not full'
    same(h, seek=(h.b.start + h.b.fill + 1, 0))
    same(h, n=50)
    assert h.b.start > 0, 'the buffer starts at 0'
    same(h, seek=(h.b.start - 1, 0))
    same(h, n=50)
    same(h, seek=(-1, 0))
    same(h, seek=(len(content) + 1, 0))
    same(h, seek=(1, 2))
    same(h, n=10)
    same(h, seek=(-200, 2))
    same(h, n=300)
    same(h, seek=(0, 0))
    # at least the buffer's size: straight into the caller's memory, one raw read
    before = L.raw_reads.value
    same(h, n=BYTES + 3)
    assert L.raw_reads.value - before == 2, 'a large read went through the buffer'
    same(h, n=100)
    # a write after buffered reads lands at the game's position
    h.write(b'XYZ' * 50)
    h.write_raw(b'XYZ' * 50)
    same(h, n=500)
    same(h, seek=(0, 0))
    same(h, n=len(content) + 10)
    h.close()
    # a file grown through another handle: seen after the drop
    L.load(1, content[:5000])
    a, w = Handle(L, 1, 0), Handle(L, 1, 1)
    same(a, n=4000)
    same(w, seek=(0, 2))
    w.write(b'g' * 3000)
    w.write_raw(b'g' * 3000)
    a.drop()
    same(a, n=5000)
    a.close()
    w.close()
    # a failed refill: -1, as the unbuffered read
    L.load(2, content[:70000])
    h = Handle(L, 2, 0)
    same(h, n=200)
    h.read(BYTES - 200)
    h.read_raw(BYTES - 200)
    L.fail.value = 1
    r, _ = h.read(512)
    L.fail.value = 0
    assert r == -1, f'a failed refill returned {r}'
    h.close()
    # reads past the end: 0 bytes with no raw call, after a buffered read and after
    # a direct one; a seek, or a sync (a write's drop), reads the file again
    def buffered_calls(h, n):
        """A read through the buffer alone (then the twin's): its raw calls."""
        before = L.calls()
        a = h.read(n)
        calls = L.calls() - before
        b = h.read_raw(n)
        assert a == b, f'read {n}: {a[0]} vs {b[0]} bytes, contents equal {a[1] == b[1]}'
        return calls
    L.load(3, content[:5000])
    h = Handle(L, 3, 0)
    same(h, n=4000)
    same(h, n=2000)
    assert buffered_calls(h, 512) == 0 and buffered_calls(h, 1) == 0, 'a read past the end reached the file'
    same(h, seek=(4990, 0))
    assert buffered_calls(h, 512) == 0, 'a read to the end reached the file'
    assert L.lib.file_buffer_sync(C.byref(h.b), h.f) == 0
    assert buffered_calls(h, 512) == 1, 'a read after a sync did not reach the file'
    h.close()
    L.load(3, content[:BYTES + 1000])
    h = Handle(L, 3, 0)
    same(h, n=BYTES + 4000)
    assert buffered_calls(h, 512) == 0, 'a read past the end after a direct read reached the file'
    same(h, seek=(0, 0))
    same(h, n=BYTES)
    same(h, n=100)
    same(h, seek=(0, 2))          # from the end: always the file's, the mark cleared
    assert buffered_calls(h, 512) == 1, 'a read after a seek did not reach the file'
    h.close()
    # released mid-buffer (before the effects' allocations): memory freed, the
    # position kept, the next small read buffered again
    h = Handle(L, 2, 0)
    same(h, n=700)
    assert L.lib.file_buffer_release(C.byref(h.b), h.f) == 0, 'release failed'
    assert not h.b.data and not h.b.fill, 'a released buffer kept its memory'
    same(h, n=512)
    assert h.b.data and h.b.fill, 'no buffer after the release'
    same(h, n=40000)
    h.close()
    # random reads, seeks and writes over three files and four handles
    for file in range(3):
        L.load(file, bytes(rng.randrange(256) for _ in range(rng.choice((0, 1, 511, 40000, 150000)))))
    handles = [Handle(L, rng.randrange(3), slot) for slot in range(4)]
    for step in range(20000):
        h = rng.choice(handles)
        op = rng.random()
        if op < 0.55:
            same(h, n=rng.choice((0, 1, 2, 511, 512, 512, 512, 4096, BYTES - 1, BYTES, 70000, rng.randrange(1, 9000))))
        elif op < 0.85:
            whence = rng.randrange(3)
            size = L.size(h.file)
            offset = {0: rng.randrange(-10, size + 10), 1: rng.randrange(-2000, 2000),
                      2: rng.randrange(-size - 10, 10)}[whence]
            same(h, seek=(offset, whence))
        elif op < 0.97:
            data = bytes(rng.randrange(256) for _ in range(rng.choice((1, 100, 3000))))
            # as amiga_platform.c's drop_buffers: every handle, then the write
            for o in handles:
                o.drop()
            # the twin writes on its own position, which must equal the game's
            assert L.lib.fb_at(h.f)[0] == L.lib.fb_at(h.u)[0], f'step {step}: write position'
            L.lib.raw_write(h.f, data, len(data))
            assert L.lib.file_buffer_moved(C.byref(h.b), h.f) == 0, 'moved failed'
            L.lib.fb_at(h.u)[0] = L.lib.fb_at(h.f)[0]
        else:
            h.close()
            i = handles.index(h)
            handles[i] = Handle(L, rng.randrange(3), i)
    for h in handles:
        h.close()


def main():
    plants = {'held-past-end': ('to > (int64_t)(b->start + b->fill)) return -1;',
                                'to > (int64_t)(b->start + b->fill) + 1) return -1;'),
              'held-before-start': ('to < (int64_t)b->start ||', 'to < (int64_t)b->start - 1 ||'),
              'current-raw': ('at = file_buffer_raw_seek(f, (int32_t)to, 0);',
                              'at = file_buffer_raw_seek(f, offset, 1);'),
              'sync-no-seek': ('        file_buffer_raw_seek(f, (int32_t)b->pos, 0) < 0) {', '        ((void)f, 0)) {'),
              'fill-start': ('        r = file_buffer_raw_read(f, b->data, FILE_BUFFER_BYTES);\n        b->start = b->pos;',
                             '        r = file_buffer_raw_read(f, b->data, FILE_BUFFER_BYTES);\n        b->start = 0;'),
              'large-direct': ('want >= FILE_BUFFER_BYTES || !b->data', '!b->data'),
              'small-direct': ('want >= FILE_BUFFER_BYTES || !b->data', 'want >= 512 || !b->data'),
              'take-offset': ('b->data + (b->pos - b->start)', 'b->data'),
              'error-count': ('        if (r < 0) return -1;\n        b->ended = (uint32_t)r < FILE_BUFFER_BYTES;',
                              '        if (r < 0) break;\n        b->ended = (uint32_t)r < FILE_BUFFER_BYTES;'),
              'moved': ('    b->pos = b->start = (uint32_t)at;\n    return 0;', '    return 0;'),
              'ended-full-refill': ('b->ended = (uint32_t)r < FILE_BUFFER_BYTES;', 'b->ended = (uint32_t)r <= FILE_BUFFER_BYTES;'),
              'ended-never': ('b->ended = (uint32_t)r < FILE_BUFFER_BYTES;', 'b->ended = 0;'),
              'ended-full-direct': ('b->ended = (uint32_t)r < want;', 'b->ended = (uint32_t)r <= want;'),
              'ended-sync-keeps': ('    b->start = b->pos;\n    b->fill = b->ended = 0;\n    return 0;',
                                   '    b->start = b->pos;\n    b->fill = 0;\n    return 0;'),
              'ended-seek-keeps': ('    b->pos = b->start = (uint32_t)at;\n    b->fill = b->ended = 0;\n    return at;',
                                   '    b->pos = b->start = (uint32_t)at;\n    b->fill = 0;\n    return at;'),
              'release-no-sync': ('    if (file_buffer_sync(b, f) < 0) return -1;\n    if (b->data)',
                                  '    (void)f;\n    if (b->data)'),
              'release-keeps': ('    if (b->data) file_buffer_raw_free(b->data);\n    b->data = 0;\n    return 0;',
                                '    return 0;'),
              'end-keeps': ('    b->pos = b->start = (uint32_t)at;\n    b->fill = b->ended = 0;',
                            '    b->pos = (uint32_t)at;')}
    cases = plants.items() if '--sabotage' in sys.argv else [('normal', None)]
    missed = []
    (ROOT / 'tmp').mkdir(exist_ok=True)
    for name, plant in cases:
        with tempfile.TemporaryDirectory(prefix='file-buffer-', dir=ROOT / 'tmp') as tmp:
            text = (SRC / 'file_buffer.c').read_text()
            if plant:
                assert text.count(plant[0]) == 1, name
                text = text.replace(plant[0], plant[1])
            path = Path(tmp) / 'file_buffer.c'
            path.write_text(text)
            hooks = Path(tmp) / 'hooks.c'
            hooks.write_text(HOOKS)
            dll = Path(tmp) / 'fb.so'
            subprocess.run(['cc', '-shared', '-fPIC', '-O2', '-std=c99', '-Wall', '-Wextra', '-Werror',
                            '-I', str(SRC), str(path), str(hooks), '-o', str(dll)], check=True)
            try:
                checks(C.CDLL(str(dll)))
            except AssertionError as e:
                if not plant:
                    raise
                print(f'plant {name}: caught ({e})')
            else:
                if plant:
                    print(f'plant {name}: MISSED')
                    missed.append(name)
    if missed:
        print('FAIL: plants missed:', ', '.join(missed))
        return 1
    print('PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())
