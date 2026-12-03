/* Read-ahead for the game's files (amiga_platform.c plat_read, plat_seek). The game's
 * C library reads its files 512 bytes at a time, and the runtime (dos.c read_file)
 * passes a larger read on 4 KiB at a time (MEASURED: 650 of the 878 reads to
 * m3-demo-flight on the host model are 512 bytes, 86 are 4,096), and every
 * dos.library call runs in an I/O window of the takeover (Swotl.cpp beginIO), which
 * hands the vectors back to Exec. A handle's reads therefore go through a buffer of
 * FILE_BUFFER_BYTES filled in one Read: a read or a seek the buffer holds runs
 * without a window. A read the buffer cannot finish runs in one window, the rest
 * read straight into the caller's memory when it is at least the buffer's size.
 *
 * The file position the game sees is `pos`; the real one is start + fill, always.
 * A seek outside the buffered span, any seek from the end, a write, a truncation
 * and anything that changes a file's contents through another handle drop the
 * buffer (file_buffer_sync, file_buffer_drop, file_buffer_moved), so DOS's own results
 * (a seek past either end failing, a write's position, a file grown elsewhere) stay
 * those of the unbuffered calls. A short raw Read marks the end of the file
 * (`ended`): a read there returns 0 with no window, until a seek or a drop
 * (writes, creations, deletions and truncations drop every handle's buffer). Plain C, no Amiga headers: the raw calls are the
 * platform's hooks below, each called inside its I/O window. From X-Wing's port. */
#ifndef SWOTL_FILE_BUFFER_H
#define SWOTL_FILE_BUFFER_H

#include <stdint.h>

#define FILE_BUFFER_BYTES 32768u

struct file_buffer {
    uint8_t *data;                  /* FILE_BUFFER_BYTES, allocated at the first fill */
    uint32_t start, fill, pos;
    uint32_t ended;                 /* the last raw Read was short: EOF at start + fill */
};

/* The platform's raw calls on its file token `f`: read up to n bytes (the count,
 * 0 at the end, -1 on an error); seek (whence 0 beginning, 1 current, 2 end),
 * the new position or -1 with the position unchanged; the buffer's memory. */
int32_t file_buffer_raw_read(int32_t f, void *dst, uint32_t n);
int32_t file_buffer_raw_seek(int32_t f, int32_t offset, int32_t whence);
uint8_t *file_buffer_raw_alloc(void);
void file_buffer_raw_free(uint8_t *data);

/* A newly opened file, at position 0. */
void file_buffer_open(struct file_buffer *b);
/* The memory freed (in an I/O window). */
void file_buffer_close(struct file_buffer *b);
/* No window: pos at the end of the file a short raw Read found (a read returns 0). */
int file_buffer_ended(const struct file_buffer *b);
/* No window: what the buffer holds of the read, from pos (0 to n). */
uint32_t file_buffer_take(struct file_buffer *b, void *dst, uint32_t n);
/* In a window, after file_buffer_take returned got < n: the rest of the read. The
 * bytes read in all, or -1 on an error. */
int32_t file_buffer_fill(struct file_buffer *b, int32_t f, uint8_t *dst, uint32_t got, uint32_t n);
/* No window: a seek inside the buffered span (whence 0 or 1); the new position,
 * or -1 when it needs the file (file_buffer_seek). */
int32_t file_buffer_seek_held(struct file_buffer *b, int32_t offset, int32_t whence);
/* In a window: any other seek, as dos.library's; the buffer dropped when it moves. */
int32_t file_buffer_seek(struct file_buffer *b, int32_t f, int32_t offset, int32_t whence);
/* In a window, before a write or a truncation through this handle: the real
 * position moved to pos and the buffer dropped. 0, or -1 if the seek failed. */
int32_t file_buffer_sync(struct file_buffer *b, int32_t f);
/* In a window, when another handle may have changed the file: as sync. */
#define file_buffer_drop file_buffer_sync
/* In a window, before a large allocation: as sync, and the memory freed (the next
 * fill allocates it again). 0, or -1 if the seek failed (the memory kept). */
int32_t file_buffer_release(struct file_buffer *b, int32_t f);
/* In a window, after a write or a truncation through this handle: pos from the
 * real position. 0, or -1 if it cannot be read. */
int32_t file_buffer_moved(struct file_buffer *b, int32_t f);

#endif
