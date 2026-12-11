/* Read-ahead for the game's files (file_buffer.h). */
#include "file_buffer.h"

/* The buffered bytes and the end mark dropped (one chained store with FILE_BUFFER_EOF_STOP,
 * the order its port's objects have). */
#if FILE_BUFFER_EOF_STOP
#define FILL_DROP(b) ((b)->fill = (b)->ended = 0)
#else
#define FILL_DROP(b) ((b)->fill = 0, (b)->ended = 0)
#endif

static void copy(uint8_t *d, const uint8_t *s, uint32_t n)
{
    while (n--) *d++ = *s++;
}

void file_buffer_open(struct file_buffer *b)
{
    b->start = b->fill = b->pos = b->ended = 0;
}

void file_buffer_close(struct file_buffer *b)
{
    if (b->data) file_buffer_raw_free(b->data);
    b->data = 0;
    b->start = b->fill = b->pos = b->ended = 0;
}

int file_buffer_ended(const struct file_buffer *b)
{
    return b->ended && b->pos == b->start + b->fill;
}

uint32_t file_buffer_take(struct file_buffer *b, void *dst, uint32_t n)
{
    uint32_t end = b->start + b->fill, held = end - b->pos;
    if (b->pos < b->start || b->pos >= end) return 0;
    if (held > n) held = n;
    copy((uint8_t *)dst, b->data + (b->pos - b->start), held);
    b->pos += held;
    return held;
}

/* Called with pos == start + fill (take consumed what the buffer held), which is
 * the real position. */
int32_t file_buffer_fill(struct file_buffer *b, int32_t f, uint8_t *dst, uint32_t got, uint32_t n)
{
    while (got < n) {
        uint32_t want = n - got;
        int32_t r;
        if (!b->data && want < FILE_BUFFER_BYTES) b->data = file_buffer_raw_alloc();
        if (want >= FILE_BUFFER_BYTES || !b->data) {
            r = file_buffer_raw_read(f, dst + got, want);
#if FILE_BUFFER_EOF_STOP
            b->ended = 0;                       /* a failed read marks no end */
#endif
            if (r < 0) return -1;
            b->pos += (uint32_t)r;
            b->start = b->pos;
            b->fill = 0;
            b->ended = (uint32_t)r < want;
            return (int32_t)(got + (uint32_t)r);
        }
        r = file_buffer_raw_read(f, b->data, FILE_BUFFER_BYTES);
        b->start = b->pos;
        b->fill = 0;
        b->ended = 0;
        if (r < 0) return -1;
        b->ended = (uint32_t)r < FILE_BUFFER_BYTES;
        if (r == 0) break;
        b->fill = (uint32_t)r;
        got += file_buffer_take(b, dst + got, want);
#if FILE_BUFFER_EOF_STOP
        if (b->ended) break;                    /* no raw read past the end found */
#endif
    }
    return (int32_t)got;
}

int32_t file_buffer_seek_held(struct file_buffer *b, int32_t offset, int32_t whence)
{
    int64_t to;
    if (whence == 0) to = offset;
    else if (whence == 1) to = (int64_t)b->pos + offset;
    else return -1;
    if (!b->fill || to < (int64_t)b->start || to > (int64_t)(b->start + b->fill)) return -1;
    b->pos = (uint32_t)to;
    return (int32_t)b->pos;
}

int32_t file_buffer_seek(struct file_buffer *b, int32_t f, int32_t offset, int32_t whence)
{
    int32_t at;
    if (whence == 1) {
        /* from the game's position, which the real one is ahead of by what is held */
        int64_t to = (int64_t)b->pos + offset;
        if (to < 0 || to > 0x7fffffff) return -1;
        at = file_buffer_raw_seek(f, (int32_t)to, 0);
    } else {
        at = file_buffer_raw_seek(f, offset, whence);
    }
    if (at < 0) return -1;
    b->pos = b->start = (uint32_t)at;
    FILL_DROP(b);
    return at;
}

int32_t file_buffer_sync(struct file_buffer *b, int32_t f)
{
    if (b->fill && b->pos != b->start + b->fill &&
        file_buffer_raw_seek(f, (int32_t)b->pos, 0) < 0) {
        return -1;
    }
    b->start = b->pos;
    FILL_DROP(b);
    return 0;
}

#if FILE_BUFFER_RELEASE
int32_t file_buffer_release(struct file_buffer *b, int32_t f)
{
    if (file_buffer_sync(b, f) < 0) return -1;
    if (b->data) file_buffer_raw_free(b->data);
    b->data = 0;
    return 0;
}
#endif

int32_t file_buffer_moved(struct file_buffer *b, int32_t f)
{
    int32_t at = file_buffer_raw_seek(f, 0, 1);
    b->fill = 0;                    /* ended: cleared by the sync before the write */
    if (at < 0) return -1;
    b->pos = b->start = (uint32_t)at;
    return 0;
}
