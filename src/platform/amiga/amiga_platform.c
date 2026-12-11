/* Platform services for the runtime on AmigaOS: the game's files through
 * dos.library (each call in an I/O window of the takeover, SWotL.cpp), the
 * PIT on a CIA-B timer (none in the frame bench, argument BENCH), the
 * diagnostic key script, the music skip (off; argument MUSIC keeps it off), and the
 * run of the translated program on its own native stack. Game files are read from the current directory (the game's
 * own data files, supplied by the user; from Workbench, the icon's drawer). */
#include <proto/exec.h>
#include <proto/dos.h>
#include <proto/cia.h>
#include <proto/icon.h>
#include <exec/memory.h>
#include <dos/dos.h>
#include <workbench/startup.h>
#include <hardware/cia.h>
#include <hardware/intbits.h>
#include <resources/cia.h>
#include "runtime.h"
#include "platform.h"
#include "amiga_platform.h"
#include "FileDate.h"
#include "file_buffer.h"
#ifdef SWOTL_REPLAY
#include "replay_clocks.h"
#endif

__attribute__((aligned(4))) struct DosLibrary *DOSBase = 0;
__attribute__((aligned(4))) struct Library *IconBase = 0;

#define MAX_FILES 16
#define PATH_BYTES 128
#define GUEST_STACK_BYTES 0x10000

__attribute__((aligned(4))) static BPTR files[MAX_FILES];
__attribute__((aligned(4))) static char file_paths[MAX_FILES][PATH_BYTES];
__attribute__((aligned(4))) static uint8_t file_stamped[MAX_FILES], file_modified[MAX_FILES];
__attribute__((aligned(4))) static struct DateStamp file_stamps[MAX_FILES];
__attribute__((aligned(4))) static struct file_buffer file_buffers[MAX_FILES];  /* read-ahead (file_buffer.h) */

int32_t file_buffer_raw_read(int32_t f, void *dst, uint32_t n)
{
    return Read((BPTR)f, dst, (LONG)n);
}

int32_t file_buffer_raw_seek(int32_t f, int32_t offset, int32_t whence)
{
    static const LONG mode[3] = {OFFSET_BEGINNING, OFFSET_CURRENT, OFFSET_END};
    if (whence < 0 || whence > 2 || Seek((BPTR)f, offset, mode[whence]) < 0) {
        return -1;
    }
    return Seek((BPTR)f, 0, OFFSET_CURRENT);    /* Seek returns the old position */
}

/* From the top of memory (Kickstart 3.0 and later; ignored before): a buffer
 * taken first-fit low in Fast, freed after a DOS handle opened above it, split
 * the large block the effect cache's image needs (EGA under WHDLoad). */
uint8_t *file_buffer_raw_alloc(void)
{
    return (uint8_t *)AllocMem(FILE_BUFFER_BYTES, MEMF_ANY | MEMF_REVERSE);
}

void file_buffer_raw_free(uint8_t *data)
{
    FreeMem(data, FILE_BUFFER_BYTES);
}

/* In a window: a file's contents may change (a write, a creation, a deletion, a
 * truncation), so no handle keeps bytes read before it. */
static void drop_buffers(void)
{
    for (int32_t k = 0; k < MAX_FILES; ++k) {
        if (files[k] && file_buffer_drop(&file_buffers[k], (int32_t)files[k]) < 0) {
            rt_stop("cannot seek a buffered file", k, file_buffers[k].pos);
        }
    }
}

int32_t amiga_guest_call(void *stack_top);
static void key_script_step(void);
__attribute__((aligned(4))) static uint8_t *guest_block = 0;
__attribute__((aligned(4))) static uint8_t *guest_stack = 0;

void *plat_alloc(uint32_t bytes)
{
    amiga_io_begin();
    void *p = AllocVec(bytes, MEMF_ANY);
    amiga_io_end();
    return p;
}

void plat_free(void *p)
{
    amiga_io_begin();
    FreeVec(p);
    amiga_io_end();
}

/* WHDLoad's kickfs has no ACTION_CHANGE_MODE or ACTION_SET_FILE_SIZE and
 * crashes on a packet it does not know (docs/whdload.md). A new or emptied
 * file is therefore made with MODE_NEWFILE, closed and opened again with
 * MODE_OLDFILE: DOS permits another open (including an attribute query)
 * while a created file is live, and MODE_NEWFILE starts exclusive. */
static BPTR open_new(const char *path)
{
    BPTR f = Open((CONST_STRPTR)path, MODE_NEWFILE);
    if (!f) {
        return 0;
    }
    Close(f);
    return Open((CONST_STRPTR)path, MODE_OLDFILE);
}

static int32_t open_as(const char *path, LONG mode)
{
    for (int32_t k = 0; k < MAX_FILES; ++k) {
        if (!files[k]) {
            int n = 0;
            while (path[n] && n < PATH_BYTES - 1) {
                file_paths[k][n] = path[n];
                ++n;
            }
            if (path[n]) {
                return -1;
            }
            file_paths[k][n] = 0;
            BPTR f = mode == MODE_NEWFILE ? open_new(path) : Open((CONST_STRPTR)path, mode);
            if (!f) {
                return -1;
            }
            files[k] = f;
            file_buffer_open(&file_buffers[k]);
            file_stamped[k] = 0;
            file_modified[k] = mode == MODE_NEWFILE;
            return k;
        }
    }
    return -1;
}

/* DOS write of 0 bytes: truncate at the position. The game's C library opens
 * for writing with O_TRUNC so (AX=3D01h, then 40h with CX=0 at position 0):
 * the file is made anew in place, no temporary file or rename. MODE_NEWFILE
 * fails while another handle holds the file on a disk filesystem, which has
 * SetFileSize; kickfs grants it always. Elsewhere only SetFileSize, which
 * kickfs lacks and no reference run needs. */
static int32_t truncate_at(int32_t handle)
{
    if (Seek(files[handle], 0, OFFSET_CURRENT) != 0) {
        return SetFileSize(files[handle], 0, OFFSET_CURRENT) < 0 ? -1 : 0;
    }
    Close(files[handle]);
    files[handle] = open_new(file_paths[handle]);
    if (files[handle]) {
        return 0;
    }
    files[handle] = Open((CONST_STRPTR)file_paths[handle], MODE_OLDFILE);
    return !files[handle] ? -1 : SetFileSize(files[handle], 0, OFFSET_CURRENT) < 0 ? -1 : 0;
}

/* MODE_OLDFILE reads and writes an existing file. */
int32_t plat_open(const char *path, int32_t mode)
{
    (void)mode;
    amiga_io_begin();
    int32_t handle = open_as(path, MODE_OLDFILE);
    amiga_io_end();
    return handle;
}

int32_t plat_create(const char *path)
{
    amiga_io_begin();
    drop_buffers();
    int32_t handle = open_as(path, MODE_NEWFILE);
    amiga_io_end();
    return handle;
}

int32_t plat_write(int32_t handle, const void *buffer, uint32_t length)
{
    amiga_io_begin();
    drop_buffers();
    int32_t n = length ? Write(files[handle], (APTR)buffer, (LONG)length) : truncate_at(handle);
    if (n >= 0) file_modified[handle] = 1;
    int moved = !files[handle] || file_buffer_moved(&file_buffers[handle], (int32_t)files[handle]) >= 0;
    amiga_io_end();
    if (!moved) rt_stop("cannot read a written file's position", handle, 0);
    if (!files[handle]) rt_stop("cannot reopen a truncated file", handle, 0);
    return n;
}

int32_t plat_delete(const char *path)
{
    amiga_io_begin();
    drop_buffers();
    int32_t result = DeleteFile((CONST_STRPTR)path) ? 0 : -1;
    amiga_io_end();
    return result;
}

/* Through the handle's read-ahead: an I/O window only when it must read. */
int32_t plat_read(int32_t handle, void *buffer, uint32_t length)
{
    struct file_buffer *b = &file_buffers[handle];
    uint32_t got = file_buffer_take(b, buffer, length);
    if (got == length || file_buffer_ended(b)) {
        return (int32_t)got;
    }
    amiga_io_begin();
    int32_t n = file_buffer_fill(b, (int32_t)files[handle], (uint8_t *)buffer, got, length);
    amiga_io_end();
    return n;
}

int32_t plat_seek(int32_t handle, int32_t offset, int32_t whence)
{
    struct file_buffer *b = &file_buffers[handle];
    int32_t position = file_buffer_seek_held(b, offset, whence);
    if (position >= 0) {
        return position;
    }
    amiga_io_begin();
    position = file_buffer_seek(b, (int32_t)files[handle], offset, whence);
    amiga_io_end();
    return position;
}

uint32_t plat_calendar_date(void)
{
#ifdef SWOTL_REPLAY
    if (REPLAY_CALENDAR_DATE) return REPLAY_CALENDAR_DATE;
#endif
    struct DateStamp stamp;
    uint16_t time, date;
    amiga_io_begin();
    DateStamp(&stamp);
    amiga_io_end();
    amiga_file_date(stamp.ds_Days, stamp.ds_Minute, stamp.ds_Tick, &time, &date);
    return (uint32_t)(1980 + (date >> 9)) << 16 |
           (uint32_t)((date >> 5) & 15) << 8 | (date & 31);
}

void plat_file_stamp(int32_t handle, uint32_t time, uint32_t date)
{
    amiga_date_stamp((uint16_t)time, (uint16_t)date,
                     &file_stamps[handle].ds_Days, &file_stamps[handle].ds_Minute,
                     &file_stamps[handle].ds_Tick);
    file_stamped[handle] = 1;
}

void plat_close(int32_t handle)
{
#ifdef SWOTL_REPLAY
    if (REPLAY_FILE_DATE && file_modified[handle] && !file_stamped[handle])
        plat_file_stamp(handle, REPLAY_FILE_TIME, REPLAY_FILE_DATE);
#endif
    amiga_io_begin();
    file_buffer_close(&file_buffers[handle]);
    /* After Close, so its filesystem stamp cannot overwrite the DOS timestamp.
     * By the opened path: NameFromFH needs ACTION_PARENT_FH, which kickfs
     * lacks; the current directory changes only around the run. kickfs
     * accepts SetFileDate without setting the date. */
    int closed = Close(files[handle]);
    int stamped = !file_stamped[handle] ||
                  (closed && SetFileDate((CONST_STRPTR)file_paths[handle], &file_stamps[handle]));
    amiga_io_end();
    files[handle] = 0;
    if (!stamped) rt_stop("cannot set file timestamp", handle, 0);
}

int32_t plat_dir_names(const char *dir, char *buffer, uint32_t size)
{
    int32_t bytes = 0;
    amiga_io_begin();
    BPTR lock = Lock((CONST_STRPTR)dir, ACCESS_READ);
    struct FileInfoBlock *fib = AllocDosObject(DOS_FIB, 0);
    if (lock && fib && Examine(lock, fib)) {
        while (ExNext(lock, fib)) {
            int k = 0;
            while (fib->fib_FileName[k] && k <= 12) {
                ++k;
            }
            if (fib->fib_DirEntryType >= 0 || k > 12) {  /* longer: not 8.3 */
                continue;
            }
            if ((uint32_t)bytes + k + 1 <= size) {
                for (int c = 0; c <= k; ++c) {
                    buffer[bytes + c] = fib->fib_FileName[c];
                }
            }
            bytes += k + 1;
        }
    }
    if (fib) {
        FreeDosObject(DOS_FIB, fib);
    }
    if (lock) {
        UnLock(lock);
    }
    amiga_io_end();
    return bytes;
}

int32_t plat_file_info(const char *path, struct plat_file_info *info)
{
    int32_t found = -1;
    amiga_io_begin();
    BPTR lock = Lock((CONST_STRPTR)path, ACCESS_READ);
    struct FileInfoBlock *fib = AllocDosObject(DOS_FIB, 0);
    if (lock && fib && Examine(lock, fib) && fib->fib_DirEntryType < 0) {
        info->size = (uint32_t)fib->fib_Size;
        amiga_file_date(fib->fib_Date.ds_Days, fib->fib_Date.ds_Minute,
                        fib->fib_Date.ds_Tick, &info->dos_time, &info->dos_date);
        found = 0;
    }
    if (fib) {
        FreeDosObject(DOS_FIB, fib);
    }
    if (lock) {
        UnLock(lock);
    }
    amiga_io_end();
    return found;
}

/* PIT channel 0 on a CIA-B timer (D8): one CIA period per PIT period, the
 * latch scaled from the PIT clock (1193182 Hz) to the E-clock: PAL 709379 Hz,
 * 35469/59659 within 1e-5; NTSC 715909 Hz, 3/5 (both colour clock / 5). The
 * interrupt runs the guest handler at once when the runtime allows it
 * (docs/irq-plan.md I6), with EXTER acknowledged and the mask lowered to 2 so
 * the vertical blank preempts a long tick (a nested tick is posted); else it
 * posts vector 08h for the next poll point. Replay builds post only
 * (deliveries at the recorded polls). */
#define CIAB ((volatile struct CIA *)0xbfd000)
__attribute__((aligned(4))) static struct Library *cia_base = 0;
__attribute__((aligned(4))) static struct Interrupt cia_interrupt;
static WORD cia_bit = -1;

/* CIA ticks; of them those run at once and those the effect capture held
 * (fixtures: amiga/display_audit.gdb). */
__attribute__((aligned(4))) volatile ULONG amiga_ticks = 0, amiga_ticks_async = 0, amiga_ticks_held = 0;

static ULONG cia_tick(void)
{
    ++amiga_ticks;
    if (amiga_audio_running) {
        amiga_audio_tick();     /* paula_out: the tick's time, its due starts and steps */
    }
    if (rt_sfx_capturing) {
        ++amiga_ticks_held;
        return 0;               /* the effect capture holds the tick: game time pauses */
    }
#ifndef SWOTL_SYNC
    /* Production has no poll checks (docs/irq-plan.md I8): ticks posted while
     * IRQ0 could not run go first, then this one. */
    int current = rt_irq0_ready();  /* else this tick waits behind posted ones */
    if (current || rt_irq0_take()) {
        UWORD sr;
        *(volatile UWORD *)0xdff09c = INTF_EXTER;
        __asm__ volatile("move.w %%sr,%0" : "=d"(sr) : : "memory");
        __asm__ volatile("move.w %0,%%sr" : : "d"((UWORD)((sr & ~0x0700) | 0x0200)) : "memory");
        for (;;) {
            rt_irq0_running = 1;
            ++amiga_ticks_async;
            rt_irq_interrupt();
            if (rt_irq0_take()) {
                continue;
            }
            if (!current && rt_irq0_ready()) {
                current = 1;
                continue;
            }
            break;
        }
        __asm__ volatile("move.w %0,%%sr" : : "d"(sr) : "memory");
        if (current) {
            return 0;
        }
    }
#endif
    rt_irq_ring[rt_irq_tail % RT_IRQ_RING] = 8;
    ++rt_irq_tail;
    RT_RAISE_IRQ();
    return 0;
}

/* Effect capture (runtime.h rt_sfx_*): the effects Audio prerenders
 * (docs/sound-plan.md R3). */
extern int amiga_audio_effect_wanted(uint8_t id);
extern void amiga_audio_effects(void);
__attribute__((aligned(4))) volatile uint32_t amiga_sfx_capture_fields;  /* the capture's fields (diagnostics) */
int plat_sfx_wanted(uint8_t id)
{
    if (!id) {
        amiga_sfx_capture_fields = amiga_frames;
    }
    return amiga_audio_effect_wanted(id);
}

void plat_sfx_captured(void)
{
    amiga_sfx_capture_fields = amiga_frames - amiga_sfx_capture_fields;
    /* No read-ahead memory held through the effects' large allocations: with EGA
     * under WHDLoad, the buffer of the file open at SPAZ's init (32 KiB of the
     * block the cache's image needs). The next fill allocates again. */
    amiga_io_begin();
    for (int32_t k = 0; k < MAX_FILES; ++k) {
        if (files[k] && file_buffer_release(&file_buffers[k], (int32_t)files[k]) < 0) {
            rt_stop("cannot seek a buffered file", k, file_buffers[k].pos);
        }
    }
    amiga_io_end();
    amiga_audio_effects();
}

static void cia_load(uint32_t divisor)
{
    uint32_t latch = amiga_ntsc ? (divisor * 3u + 2u) / 5u : (divisor * 35469u + 29829u) / 59659u;
    volatile UBYTE *cr = cia_bit == CIAICRB_TA ? &CIAB->ciacra : &CIAB->ciacrb;
    volatile UBYTE *lo = cia_bit == CIAICRB_TA ? &CIAB->ciatalo : &CIAB->ciatblo;
    volatile UBYTE *hi = cia_bit == CIAICRB_TA ? &CIAB->ciatahi : &CIAB->ciatbhi;
    *cr &= cia_bit == CIAICRB_TA ? 0xc0 : 0x80;    /* stop; keep TOD/serial bits */
    *lo = (UBYTE)latch;
    *hi = (UBYTE)(latch >> 8);
    *cr |= CIACRAF_LOAD | CIACRAF_START;          /* continuous */
}

static int timer_open(void)
{
    cia_base = (struct Library *)OpenResource((CONST_STRPTR)CIABNAME);
    if (!cia_base) {
        return 0;
    }
    cia_interrupt.is_Node.ln_Type = NT_INTERRUPT;
    cia_interrupt.is_Node.ln_Name = (char *)"SWOTL PIT";
    cia_interrupt.is_Code = (void (*)(void))cia_tick;
    for (WORD bit = CIAICRB_TA; bit <= CIAICRB_TB; ++bit) {
        if (!AddICRVector(cia_base, bit, &cia_interrupt)) {
            cia_bit = bit;
            cia_load(0x10000);
            return 1;
        }
    }
    return 0;
}

static void timer_close(void)
{
    if (cia_bit >= 0) {
        *(cia_bit == CIAICRB_TA ? &CIAB->ciacra : &CIAB->ciacrb) &= ~CIACRAF_START;
        RemICRVector(cia_base, cia_bit, &cia_interrupt);
        cia_bit = -1;
    }
}

void plat_timer_rate(uint32_t divisor)
{
    if (cia_bit >= 0) {
        Disable();
        cia_load(divisor);
        Enable();
    }
}

/* Diagnostic key script (argument KEYS=when:key,...; when is a frame from
 * the start, or pN: N guest mouse reads after the previous step, which waits
 * for a screen that is polling rather than for a time the host load moves;
 * keys a-z 0-9 enter esc space or $hex raw codes, mouse buttons lmb rmb,
 * mouse motion mx+N mx-N my+N my-N counts; shot and quit call
 * amiga_script_mark for a debugger fixture; stop raises a runtime stop
 * (rt_stop, code 47h: amiga/workbench_check.sh); unknown names are logged at the
 * start and skipped): fed from the field task at each vertical blank into
 * the keyboard and mouse paths of Input.cpp; a key
 * is released 5 frames after it is pressed, a button once the guest has
 * also read the mouse twice (buttons are polled levels, keys reach the BIOS
 * buffer). */
#define SCRIPT_LMB 0x100
#define SCRIPT_RMB 0x101
__attribute__((aligned(4))) static const char *key_script = 0;
__attribute__((aligned(4))) static ULONG key_up_frame = 0;
__attribute__((aligned(4))) static ULONG key_up_reads = 0;
__attribute__((aligned(4))) static ULONG step_reads = 0;    /* amiga_mouse_reads at the previous step */
__attribute__((aligned(4))) static int key_up = -1;         /* the held raw key or SCRIPT_LMB/RMB */

void __attribute__((noinline)) amiga_script_mark(int quit)
{
    __asm__ volatile("" : : "r"(quit) : "memory");
}

static void script_event(int code, int up)
{
    if (code == SCRIPT_LMB || code == SCRIPT_RMB) {
        amiga_mouse_script_buttons(up ? 0 : code == SCRIPT_LMB ? 1 : 2);
    } else {
        amiga_key(code, up);
    }
}

static int named(const char *name, int n, const char *word)
{
    int k = 0;
    while (k < n && word[k] == name[k]) {
        ++k;
    }
    return k == n && !word[k];
}

static int raw_of(const char *name, int n)
{
    static const char rows[4][11] = {"1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"};
    static const UBYTE base[4] = {0x01, 0x10, 0x20, 0x31};
    if (n == 1) {
        for (int r = 0; r < 4; ++r) {
            for (int k = 0; rows[r][k]; ++k) {
                if (rows[r][k] == name[0]) {
                    return base[r] + k;
                }
            }
        }
    }
    if (named(name, n, "enter")) return 0x44;
    if (named(name, n, "esc")) return 0x45;
    if (named(name, n, "space")) return 0x40;
    if (named(name, n, "lmb")) return SCRIPT_LMB;
    if (named(name, n, "rmb")) return SCRIPT_RMB;
    if (n == 3 && name[0] == '$') {
        int v = 0;
        for (int k = 1; k < 3; ++k) {
            char c = name[k];
            v = v * 16 + (c <= '9' ? c - '0' : (c | 0x20) - 'a' + 10);
        }
        return v;
    }
    return -1;
}

static int motion(const char *name, int n)
{
    return n > 3 && name[0] == 'm' && (name[1] == 'x' || name[1] == 'y') &&
           (name[2] == '+' || name[2] == '-');
}

static int known(const char *name, int n)
{
    return motion(name, n) || named(name, n, "shot") || named(name, n, "quit") ||
           named(name, n, "stop") || raw_of(name, n) >= 0;
}

/* At the start (main program): the field task cannot log. */
static void key_script_check(void)
{
    for (const char *p = key_script; p && *p > ' ';) {
        while (*p > ' ' && *p != ',' && *p != ':') {
            ++p;
        }
        const char *name = *p == ':' ? ++p : p;
        while (*p > ' ' && *p != ',') {
            ++p;
        }
        if (!known(name, (int)(p - name))) {
            plat_log("SWOTL KEYS: unknown key");
        }
        p += *p == ',';
    }
}

static void key_script_step(void)
{
    if (key_up >= 0 && amiga_frames >= key_up_frame && amiga_mouse_reads >= key_up_reads) {
        script_event(key_up, 1);
        key_up = -1;
    }
    if (!key_script || *key_script <= ' ' || key_up >= 0) {
        return;
    }
    ULONG when = 0;
    const char *p = key_script;
    int reads = *p == 'p';
    p += reads;
    while (*p >= '0' && *p <= '9') {
        when = when * 10 + (ULONG)(*p++ - '0');
    }
    if (reads ? amiga_mouse_reads - step_reads < when : amiga_frames < when) {
        return;
    }
    step_reads = amiga_mouse_reads;
    const char *name = *p == ':' ? ++p : p;
    while (*p > ' ' && *p != ',') {
        ++p;
    }
    int n = (int)(p - name);
    key_script = *p == ',' ? p + 1 : p;
    if (motion(name, n)) {
        WORD v = 0;
        for (int k = 3; k < n; ++k) {
            v = (WORD)(v * 10 + name[k] - '0');
        }
        v = name[2] == '-' ? (WORD)-v : v;
        amiga_mouse_move(name[1] == 'x' ? v : 0, name[1] == 'y' ? v : 0);
        return;
    }
    if (named(name, n, "shot") || named(name, n, "quit")) {
        amiga_script_mark(name[0] == 'q');
        return;
    }
    if (named(name, n, "stop")) {
        rt_stop("KEYS stop", 0x47, 0);
    }
    int code = raw_of(name, n);
    if (code < 0) {
        return;
    }
    script_event(code, 0);
    key_up = code;
    key_up_frame = amiga_frames + 5;
    key_up_reads = amiga_mouse_reads + (code >= SCRIPT_LMB ? 2 : 0);
}

void plat_service(void)
{
    key_script_step();
    amiga_audio_service();
}

/* Shell start: the Shell's output; Workbench start: none. */
void plat_console(const void *buffer, uint32_t length)
{
    amiga_io_begin();
    BPTR out = Output();
    if (out && length) {
        Write(out, (APTR)buffer, (LONG)length);
    }
    amiga_io_end();
}

void plat_log(const char *line)
{
    LONG n = 0;
    while (line[n]) {
        ++n;
    }
    amiga_io_begin();
    BPTR out = Output();
    if (out) {
        Write(out, (APTR)line, n);
        Write(out, (APTR)"\n", 1);
    }
    amiga_io_end();
}

/* Before takeover: the optional sample file is read into temporary public
 * memory; Audio owns only the parsed Chip samples after this returns. */
extern int amiga_audio_tfh(const uint8_t *rsc, uint32_t size);
static void load_tfh(void)
{
    BPTR f = Open((CONST_STRPTR)"sfx.rsc", MODE_OLDFILE);
    int ok = 0;
    if (f) {
        LONG size;
        Seek(f, 0, OFFSET_END);
        size = Seek(f, 0, OFFSET_BEGINNING);
        if (size > 0) {
            uint8_t *rsc = AllocMem((ULONG)size, MEMF_ANY);
            if (rsc) {
                if (Read(f, rsc, size) == size) ok = amiga_audio_tfh(rsc, (uint32_t)size);
                FreeMem(rsc, (ULONG)size);
            }
        }
        Close(f);
    }
    plat_log(ok ? "SWOTL sound TFH" : "SWOTL TFH unavailable; sound FM");
}

/* Workbench start (L84): the icon's drawer becomes the current directory
 * (a Shell's is its own) and the icon's tool types are the arguments, the
 * same keywords; KEYS= is copied, the icon is freed before the run. The
 * release image reads TFH, ANALOGJOYSTICK and OCS only. The installed SWotL.info
 * is a project icon whose default tool is data/SWotL (X-Wing 7b3ab9d, Wing
 * Commander 2 c520443): the tool's name may hold a path relative to its lock, so
 * the drawer is the tool file's parent, and the tool types are the project
 * icon's when Workbench passed one, else the tool's own. */
__attribute__((aligned(4))) static BPTR wb_old_dir = 0;
__attribute__((aligned(4))) static BPTR wb_dir = 0;
__attribute__((aligned(4))) static char *wb_keys = 0;
__attribute__((aligned(4))) static ULONG wb_keys_bytes = 0;

static int wb_options(int *tfh)
{
    struct WBArg *tool = amiga_wb_startup->sm_ArgList;
    wb_old_dir = CurrentDir(tool->wa_Lock);
    BPTR file = Lock((CONST_STRPTR)tool->wa_Name, ACCESS_READ);
    if (file) {
        wb_dir = ParentDir(file);
        UnLock(file);
    }
    if (!wb_dir) {
        plat_log("SWOTL cannot find its drawer");
        return 0;
    }
    IconBase = OpenLibrary((CONST_STRPTR)"icon.library", 37);
    if (!IconBase) {
        CurrentDir(wb_dir);
        return 1;
    }
    struct WBArg *named = &amiga_wb_startup->sm_ArgList[amiga_wb_startup->sm_NumArgs - 1];
    CurrentDir(named->wa_Lock);
    struct DiskObject *icon = GetDiskObject((STRPTR)named->wa_Name);
    int ok = 1;
    if (icon) {
        STRPTR *types = (STRPTR *)icon->do_ToolTypes;
        *tfh = FindToolType(types, (STRPTR)"TFH") != 0;
        if (FindToolType(types, (STRPTR)"ANALOGJOYSTICK")) rt_joystick = 1;
        if (FindToolType(types, (STRPTR)"OCS")) amiga_ocs_switch = 1;
#ifndef SWOTL_RELEASE
        if (FindToolType(types, (STRPTR)"BENCH")) rt_bench = 1;
        if (FindToolType(types, (STRPTR)"MUSIC")) rt_music_skip = 0;
        const char *keys = (const char *)FindToolType(types, (STRPTR)"KEYS");
        if (keys) {
            ULONG n = 0;
            while (keys[n]) {
                ++n;
            }
            wb_keys_bytes = n + 1;
            wb_keys = (char *)AllocMem(wb_keys_bytes, MEMF_ANY);
            if (wb_keys) {
                for (ULONG k = 0; k < wb_keys_bytes; ++k) {
                    wb_keys[k] = keys[k];
                }
                key_script = wb_keys;
            } else {
                plat_log("SWOTL not enough memory");
                ok = 0;
            }
        }
#endif
        FreeDiskObject(icon);
    }
    CloseLibrary(IconBase);
    IconBase = 0;
    CurrentDir(wb_dir);
    return ok;
}

/* Shell start: ReadArgs, so the keywords are case-insensitive, `?` prompts
 * with the template and a bad line fails with the DOS error. ReadArgs reads
 * the line from Input()'s buffer, where the Shell and the WHDLoad slave's
 * RunCommand put it. KEYS points into the RDArgs until the close. */
__attribute__((aligned(4))) static struct RDArgs *shell_args = 0;

#ifdef SWOTL_RELEASE
/* The release image (make amiga-release): the player's options only. */
#define SHELL_TEMPLATE "TFH/S,ANALOGJOYSTICK/S,OCS/S"
enum { ARG_TFH, ARG_ANALOGJOYSTICK, ARG_OCS, ARG_COUNT };
#else
#define SHELL_TEMPLATE "TFH/S,ANALOGJOYSTICK/S,OCS/S,MUSIC/S,BENCH/S,KEYS/K"
enum { ARG_TFH, ARG_ANALOGJOYSTICK, ARG_OCS, ARG_MUSIC, ARG_BENCH, ARG_KEYS, ARG_COUNT };
#endif

static int shell_options(int *tfh)
{
    LONG values[ARG_COUNT] = {0};
    shell_args = ReadArgs((CONST_STRPTR)SHELL_TEMPLATE, values, 0);
    if (!shell_args) {
        amiga_io_begin();
        PrintFault(IoErr(), (CONST_STRPTR)"SWotL");
        amiga_io_end();
        return 0;
    }
    *tfh = values[ARG_TFH] != 0;
    if (values[ARG_ANALOGJOYSTICK]) rt_joystick = 1;   /* proportional stick in port 2; joystick argument Y */
    if (values[ARG_OCS]) amiga_ocs_switch = 1;         /* the OCS/ECS version on AGA too (ecs-plan D3) */
#ifndef SWOTL_RELEASE
    if (values[ARG_MUSIC]) rt_music_skip = 0;   /* diagnostic: music records start their songs */
    if (values[ARG_BENCH]) rt_bench = 1;        /* frame bench: ticks from guest progress, no CIA timer */
    if (values[ARG_KEYS]) key_script = (const char *)values[ARG_KEYS];
#endif
    return 1;
}

uint8_t amiga_ocs_switch = 0;
__attribute__((aligned(4))) static int tfh = 0;

int amiga_options(void)
{
    DOSBase = (struct DosLibrary *)OpenLibrary((CONST_STRPTR)"dos.library", 39);
    if (!DOSBase) {
        return 0;
    }
    if (amiga_wb_startup && !wb_options(&tfh)) {
        return 0;
    }
    if (!amiga_wb_startup && !shell_options(&tfh)) {
        return 0;
    }
    return 1;
}

int amiga_guest_open(void)
{
    if (!DOSBase) {
        return 0;
    }
    key_script_check();
#ifndef SWOTL_SYNC
    if (rt_bench) {         /* production takes no tick at a poll point (irq-plan I8) */
        plat_log("SWOTL frame bench needs the sync image (make amiga-sync)");
        return 0;
    }
    rt_frame_cap = 1;       /* one game frame per field (runtime.h) */
    rt_mouse_scale = 1;     /* flight mouse at a fixed frame time (runtime.h) */
    rt_mickeys_y = 1;       /* vertical counts 1:1, as a real PC mouse (runtime.h) */
    rt_sfx_prerender_on = 1;  /* effects prerendered at SPAZ init (runtime.h) */
#endif
    if (tfh) load_tfh();
    else plat_log("SWOTL sound FM");
    /* Guest RAM, the state block below it and the EMS store after it; Fast RAM
     * when present (D15). */
    guest_block = (uint8_t *)AllocMem(RT_STATE_BYTES + RT_GUEST_BYTES + RT_EMS_BYTES, MEMF_ANY | MEMF_CLEAR);
    guest_stack = (uint8_t *)AllocMem(GUEST_STACK_BYTES, MEMF_ANY);
    if (!guest_block || !guest_stack) {
        plat_log("SWOTL not enough memory");
        return 0;
    }
    plat_log("SWOTL guest start");
    rt_start(guest_block);
#ifdef SWOTL_REPLAY
    (void)timer_open;
    plat_log("SWOTL diagnostic reference replay");
#else
    if (rt_bench) {
        plat_log("SWOTL frame bench");
    } else if (!timer_open()) {
        plat_log("SWOTL no CIA-B timer");
    }
#endif
    return 1;
}

long amiga_guest_run(void)
{
    return amiga_guest_call(guest_stack + GUEST_STACK_BYTES);
}

void amiga_guest_close(void)
{
    timer_close();
    rt_dos_close();
    for (int32_t k = 0; k < MAX_FILES; ++k) {
        if (files[k]) {
            plat_close(k);
        }
    }
    if (guest_stack) {
        FreeMem(guest_stack, GUEST_STACK_BYTES);
        guest_stack = 0;
    }
    if (guest_block) {
        FreeMem(guest_block, RT_STATE_BYTES + RT_GUEST_BYTES + RT_EMS_BYTES);
        guest_block = 0;
    }
    if (wb_keys) {
        FreeMem(wb_keys, wb_keys_bytes);
        wb_keys = 0;
    }
    if (shell_args) {
        FreeArgs(shell_args);
        shell_args = 0;
    }
    if (DOSBase && amiga_wb_startup) {
        CurrentDir(wb_old_dir);
        if (wb_dir) {
            UnLock(wb_dir);
            wb_dir = 0;
        }
    }
    if (DOSBase) {
        CloseLibrary((struct Library *)DOSBase);
        DOSBase = 0;
    }
}
