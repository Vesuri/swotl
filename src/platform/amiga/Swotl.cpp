#include <proto/exec.h>
#include <proto/graphics.h>
#include <exec/execbase.h>
#include <exec/interrupts.h>
#include <exec/memory.h>
#include <graphics/gfx.h>
#include <graphics/gfxbase.h>
#include <hardware/cia.h>
#include <hardware/dmabits.h>
#include <hardware/intbits.h>
extern "C" {
#include "runtime.h"
#include "platform.h"
#include "amiga_platform.h"
#include "fm_paula.h"
}
#include "Swotl.h"
#include "DisplayQueue.h"
#include "Input.h"
#include "Audio.h"
#include "Pointer.h"
#include "AmigaHardware.h"
#include "Bitmap.h"
#include "CopperList.h"
#include "Palette24Bit.h"

extern struct ExecBase* SysBase;
extern struct GfxBase* GfxBase;

// VGA (mode 13h): 320x200 lowres, 8 planes by c2p, AGA. EGA (mode 0Eh,
// docs/ecs-plan.md E5): 640x200 hires, 4 planes, the guest's plane bytes as
// they are, OCS/ECS (or AGA with the OCS switch). Either way 64,000 bytes.
#define SCREEN_WIDTH 320
#define SCREEN_HEIGHT 200
#define SCREEN_PLANES 8
#define PLANE_BYTES (SCREEN_WIDTH / 8 * SCREEN_HEIGHT)
#define SCREEN_BYTES (PLANE_BYTES * SCREEN_PLANES)
#define EGA_WIDTH 640
#define EGA_PLANES 4
#define EGA_ROW 80
#define EGA_PLANE_BYTES (EGA_ROW * SCREEN_HEIGHT)
// EGA colour registers: 0-15 the playfield; sprites 4 and 6 (Pointer.h)
// show colour 1 in 25 and colour 2 in 30 (BPLCON4 bank 1 on AGA).
#define EGA_COLOURS 32
#define EGA_SPRITE_OTHER 25
#define EGA_SPRITE_FILL 30
#define EGA_FILL_COLOUR 0x0e        // the shape's FEh: low nibble (pointer.c)
#define COPPER_LONGS 600
// The view c2p's pass-1 buffer (c2p_view.s): half a screen, then 4 bytes for
// its final prefetch; VGA only (the EGA version's Fast is short, whdload.md).
#define C2P_PASS1_BYTES (SCREEN_WIDTH * SCREEN_HEIGHT / 2 + 4)
extern "C" uint8_t* c2p030n_fastbuf;

#define DMA_ALL (DMAF_ALL | DMAF_MASTER | DMAF_BLITHOG)

// The interrupts the takeover runs on: our VERTB and SOFTINT vectors (the field
// task; the keyboard is read at the vertical blank, docs/irq-plan.md I7), Exec's
// PORTS chain (ciaa.resource for the OS's CIA-A sources, L13) and EXTER (the PIT
// on a CIA-B timer).
#define TAKEOVER_INTERRUPTS (INTF_INTEN | INTF_VERTB | INTF_SOFTINT | INTF_PORTS | INTF_EXTER)

// The frame as shown (tests/host_run.py --amiga and amiga/display_audit.gdb
// read them back through the GDB fixture): the bitplanes, and the colour
// table in LoadRGB32 layout from which the copper palette is built.
extern "C" {
__attribute__((aligned(4))) struct BitMap amiga_bitmap;
__attribute__((aligned(4))) uint32_t amiga_colours[1 + 256 * 3 + 1];
// Restore bits: inactive, ActiView, VERTB and SOFTINT triples, DMA, INTENA, LED
// filter off at the hand-back, LED filter restored; all set = 127.
volatile uint16_t amiga_restore_status = 0;
__attribute__((aligned(4))) uint32_t amiga_chip_free = 0, amiga_chip_largest = 0;
volatile uint32_t amiga_frames = 0;    // vertical blanks since the takeover (debug fixtures)
__attribute__((aligned(4))) volatile uint32_t amiga_io_frames = 0; // of those, inside I/O windows (host-timed disk I/O)
// The EGA model for the display checks (0 in VGA): &rt_ega_planes and
// rt_ega_regs (gdb resolves rt_ega_regs to the struct type in C++ frames).
__attribute__((aligned(4))) volatile void* amiga_ega_planes = 0;
__attribute__((aligned(4))) volatile void* amiga_ega_regs = 0;
__attribute__((aligned(4))) volatile uint32_t amiga_ega_regs_bytes = 0;
}


// Heap storage: a default Shell stack is only 4 KiB. All allocations precede
// takeover; DMA reads only the two Chip bitmaps and their complete lists.
struct DisplayState {
    uint8_t* screen[2];
    uint32_t* copper[2];
    Bitmap* bitmap[2];
    CopperList* list[2];
    struct BitMap bm[2];
    DisplayQueue queue;
    uint32_t paletteIndex;
    uint32_t colours[2][1 + 256 * 3 + 1];
    uint32_t rgb[256], currentRGB[256];
    uint8_t dac[768];
    uint8_t ega[16 * 3];        // mode 0Eh: 16 colours, 6-bit R, G, B
    const uint8_t* frame;       // EGA: the planes; VGA: the view, only in present()
    const struct plat_patch* patch;     // VGA, in present(): the pointer's (or 0)
    uint32_t serial;
    volatile uint32_t queuedSerial;
    // Main-thread validity belongs to each physical copper list/colour table.
    bool paletteValid[2];
    int16_t paletteStolen[2];   // the colour in entry F9h when built (Pointer::stolen)
};

extern "C" {
__attribute__((aligned(4))) volatile uint32_t amiga_display_count = 0;
__attribute__((aligned(4))) volatile uint32_t amiga_display_late = 0;
__attribute__((aligned(4))) volatile uint32_t amiga_display_deferred = 0;
volatile uint16_t amiga_display_line = 0;
// Audit seams: queue snapshot before re-enabling interrupts, and actual
// handoff after updating the shown-frame metadata. Neither runs guest code.
void __attribute__((noinline)) amiga_display_queued(uint32_t serial) {
    __asm__ volatile("" : : "r"(serial) : "memory");
}
void __attribute__((noinline)) amiga_display_shown(uint32_t serial) {
    __asm__ volatile("" : : "r"(serial) : "memory");
}
}

static uint16_t beamLine() {
    return (uint16_t)((*(volatile uint32_t*)vposrPointer >> 8) & 511);
}

uint8_t amiga_ntsc = 0;

__attribute__((aligned(4))) Swotl* Swotl::application = 0;
__attribute__((aligned(4))) Swotl* Swotl::active = 0;

__attribute__((aligned(4))) static struct Interrupt vbiInterrupt, fieldInterrupt, ioKeyboardInterrupt, ioAudioInterrupt;

// Owns the level-3 VERTB vector, so it acknowledges INTREQ itself (L11).
static uint32_t vbiHandler()
{
    AmigaHardware::clearInterruptRequests(INTF_VERTB);
    if (Swotl::active) {
        Swotl::active->verticalBlank();
    }
    return 0;
}

// The field task (docs/irq-plan.md I5): our level-1 SOFTINT vector, requested by
// each vertical blank. The platform's per-field work and the due present run
// here, off the guest's poll path, below every hardware interrupt. Owns the
// vector, so it acknowledges INTREQ itself (L11).
static uint32_t fieldHandler()
{
    AmigaHardware::clearInterruptRequests(INTF_SOFTINT);
    if (Swotl::active) {
        Swotl::active->field();
    }
    return 0;
}

// The sound's field work in I/O windows, at the field task's level: a software
// interrupt Exec dispatches, caused by the window's vertical blank server.
static uint32_t ioAudioHandler()
{
    Audio::service();
    return 0;
}

// The keyboard and the sound in I/O windows, where Exec owns the VERTB vector: a
// server on its chain (Z set: the rest of the chain runs). Paula keeps playing
// what the field task gives it, as outside a window: a window without it would
// repeat each latched loop (a note's attack, an effect) until it ends.
static uint32_t ioKeyboardServer()
{
    Input::keyboard();
    Audio::verticalBlank();
    Cause(&ioAudioInterrupt);
    return 0;
}

void Swotl::field()
{
    rt_video_refresh();
}

static bool sameVector(const struct IntVector& a, const struct IntVector& b)
{
    return a.iv_Data == b.iv_Data && a.iv_Code == b.iv_Code && a.iv_Node == b.iv_Node;
}

// Our VERTB and SOFTINT vectors (call under Disable).
void Swotl::takeVectors()
{
    struct IntVector* vector = &SysBase->IntVects[INTB_VERTB];
    vector->iv_Data = 0;
    vector->iv_Code = (void (*)())vbiHandler;
    vector->iv_Node = &vbiInterrupt.is_Node;
    vector = &SysBase->IntVects[INTB_SOFTINT];
    vector->iv_Data = 0;
    vector->iv_Code = (void (*)())fieldHandler;
    vector->iv_Node = &fieldInterrupt.is_Node;
}

// Exec's (call under Disable). The callers then request SOFTINT once: a cause
// queued while the vector was ours still reaches Exec's dispatch.
void Swotl::restoreVectors()
{
    SysBase->IntVects[INTB_VERTB] = oldVerticalBlankVector;
    SysBase->IntVects[INTB_SOFTINT] = oldSoftwareVector;
}

Swotl::Swotl() :
    display(0),
    oldActiView(0),
    oldCopperList(0),
    oldEnabledDMAChannels(0),
    oldEnabledInterrupts(0),
    oldLedFilter(0),
    filterWasOff(false),
    ioFrames(0),
    ioDepth(0),
    guestOpen(false),
    vectorTaken(false),
    runnable(false)
{
    GfxBase = (struct GfxBase*)OpenLibrary("graphics.library", 39);
    if (!GfxBase) {
        return;
    }
    bool aga = (GfxBase->ChipRevBits0 & GFXF_AA_LISA) != 0;
    AmigaHardware::hasAGAChipSet = aga;
    amiga_ntsc = (GfxBase->DisplayFlags & NTSC) != 0;
    fm_ntsc = amiga_ntsc;
    // close() unwinds the options and a partially failed guest open.
    guestOpen = true;
    if (!amiga_options()) {
        return;
    }
    // No AGA, or the OCS switch: the EGA version; else VGA (ecs-plan D3).
    rt_ega = !aga || amiga_ocs_switch;
    if (rt_ega) {
        amiga_ega_planes = &rt_ega_planes;
        amiga_ega_regs = &rt_ega_regs;
        amiga_ega_regs_bytes = sizeof(rt_ega_regs);
    }
    const uint16_t width = rt_ega ? EGA_WIDTH : SCREEN_WIDTH;
    const uint16_t planes = rt_ega ? EGA_PLANES : SCREEN_PLANES;
    const uint32_t planeBytes = rt_ega ? EGA_PLANE_BYTES : PLANE_BYTES;

    display = new DisplayState{};
    if (!display) return;
    display->queue.pending = -1;
    if (!Pointer::begin()) {
        plat_log("SWOTL no Chip RAM for the pointer sprites");
    }
    // Largest DMA allocations first; Exec AllocMem provides 8-byte alignment.
    for (uint16_t b = 0; b < 2; ++b) {
        display->screen[b] = (uint8_t*)AllocMem(SCREEN_BYTES, MEMF_CHIP | MEMF_CLEAR);
        if (!display->screen[b]) return;
    }
    for (uint16_t b = 0; b < 2; ++b) {
        display->copper[b] = (uint32_t*)AllocMem(COPPER_LONGS * 4, MEMF_CHIP | MEMF_CLEAR);
        if (!display->copper[b]) return;
        display->bitmap[b] = new Bitmap(display->screen[b], width, SCREEN_HEIGHT, planes, false);
        display->list[b] = new CopperList(display->copper[b], COPPER_LONGS);
        if (!display->bitmap[b] || !display->list[b]) return;
        InitBitMap(&display->bm[b], planes, width, SCREEN_HEIGHT);
        for (uint16_t plane = 0; plane < planes; ++plane) {
            display->bm[b].Planes[plane] = display->screen[b] + plane * planeBytes;
        }
        uint32_t at = display->list[b]->setPlayfield(1, width, SCREEN_HEIGHT,
            planes, false, rt_ega, false, false, false, !rt_ega, AMIGA_TOP_LINE + SCREEN_HEIGHT / 2);
        if (rt_ega) {
            // The standard hires fetch ($3C-$D4, FMODE 0) for the window at
            // $81: clear of the sprites' DMA slots on every chipset; sprite
            // colours 16-31 (BPLCON4 bank 1, AGA only).
            display->copper[b][at++] = copperMove(fmode, 0);
            display->copper[b][at++] = copperMove(bplcon1, 0);
            display->copper[b][at++] = copperMove(ddfstrt, 0x3c);
            display->copper[b][at++] = copperMove(ddfstop, 0xd4);
            display->copper[b][at++] = copperMove(bplcon4, 0x0011);
        } else {
            // The framework's AGA fetch ($20-$98) takes the DMA slots of sprites
            // 3-7; FMODE 3 fetches the same 320 pixels at the same place from $38.
#ifndef SWOTL_PLANT_FETCH_WINDOW  // replay plant (tests/amiga_replay.py)
            display->copper[b][at++] = copperMove(ddfstrt, 0x38);
            display->copper[b][at++] = copperMove(ddfstop, 0xb0);
#endif
            // Sprite colours from bank F (Pointer.h).
            display->copper[b][at++] = copperMove(bplcon4, 0x00ff);
        }
        // The pointers before the palette, final before sprite DMA starts.
        at = Pointer::copper(display->copper[b], at, b);
        display->list[b]->showBitmap(at, *display->bitmap[b]);
        display->paletteIndex = at + planes * 2;
        at = buildPalette(b);
        if (at >= COPPER_LONGS) return;
        display->copper[b][at] = 0xfffffffe;
    }
    if (!rt_ega) {
        c2p030n_fastbuf = (uint8_t*)AllocMem(C2P_PASS1_BYTES, MEMF_ANY);
        if (!c2p030n_fastbuf) return;
    }
    if (!Audio::begin()) {
        plat_log("SWOTL no Chip RAM for sound");
    }
    amiga_bitmap = display->bm[0];
    for (unsigned k = 0; k < 1 + 256 * 3 + 1; ++k) {
        amiga_colours[k] = display->colours[0][k];
    }

    application = this;
    runnable = amiga_guest_open();
    amiga_chip_free = AvailMem(MEMF_CHIP);
    amiga_chip_largest = AvailMem(MEMF_CHIP | MEMF_LARGEST);
}

Swotl::~Swotl()
{
    if (guestOpen) {
        amiga_guest_close();
    }
    application = 0;
    if (display) {
        for (uint16_t b = 0; b < 2; ++b) {
            delete display->list[b];
            delete display->bitmap[b];
            if (display->copper[b]) FreeMem(display->copper[b], COPPER_LONGS * 4);
            if (display->screen[b]) FreeMem(display->screen[b], SCREEN_BYTES);
        }
        delete display;
    }
    if (c2p030n_fastbuf) {
        FreeMem(c2p030n_fastbuf, C2P_PASS1_BYTES);
        c2p030n_fastbuf = 0;
    }
    Audio::end();
    Pointer::end();
    AmigaHardware::releaseBlitterQueue();
    if (GfxBase) {
        CloseLibrary((struct Library*)GfxBase);
        GfxBase = 0;
    }
}

long Swotl::run()
{
    takeOver();
    long code = amiga_guest_run();
    handBack();
    return code;
}

// Takeover order and its mirror in handBack: docs/amiga-lessons.md L2, L4;
// the template's ProductionRunner sequence, with Exec's VERTB vector in place
// of the level-3 autovector (L10, L13: PORTS and EXTER stay on Exec).
void Swotl::takeOver()
{
    oldActiView = GfxBase->ActiView;
    oldCopperList = (uint32_t*)GfxBase->copinit;
    oldEnabledDMAChannels = AmigaHardware::enabledDMAChannels();
    oldEnabledInterrupts = AmigaHardware::enabledInterrupts();
    LoadView(0);
    WaitTOF();
    WaitTOF();

    AmigaHardware::setInterrupts(INTF_ALL, false);
    AmigaHardware::clearInterruptRequests(INTF_ALL);
    AmigaHardware::setDMAChannels(DMA_ALL, false);

    // The LED filter (CIA-A PRA bit 1, set = off) as found: AdLib output has no
    // ~5 kHz low-pass (L69). No interrupt runs here to race the read-modify-write.
    oldLedFilter = *ciaapraPointer & CIAF_LED;
    *ciaapraPointer |= CIAF_LED;

    // Clear sprites
    uint32_t* spriteData = (uint32_t*)spr1dataPointer;
    for (uint16_t i = 0; i < 8; i++) {
        *spriteData++ = 0;
    }

    // Own the VERTB and SOFTINT vectors rather than joining exec's server chain
    // or soft-interrupt queue (L10).
    vbiInterrupt.is_Node.ln_Type = NT_INTERRUPT;
    vbiInterrupt.is_Node.ln_Pri = 127;
    vbiInterrupt.is_Node.ln_Name = (char*)"SWOTL VBI";
    vbiInterrupt.is_Data = 0;
    vbiInterrupt.is_Code = (void (*)())vbiHandler;
    fieldInterrupt.is_Node.ln_Type = NT_INTERRUPT;
    fieldInterrupt.is_Node.ln_Pri = 0;
    fieldInterrupt.is_Node.ln_Name = (char*)"SWOTL field";
    fieldInterrupt.is_Data = 0;
    fieldInterrupt.is_Code = (void (*)())fieldHandler;
    Disable();
    oldVerticalBlankVector = SysBase->IntVects[INTB_VERTB];
    oldSoftwareVector = SysBase->IntVects[INTB_SOFTINT];
    takeVectors();
    Enable();
    vectorTaken = true;
    active = this;

    AmigaHardware::setCopperList(*display->list[display->queue.shown], true);
    AmigaHardware::setDMAChannels(DMAF_MASTER | DMAF_COPPER | DMAF_RASTER |
                                  (rt_pointer_sprite ? DMAF_SPRITE : 0), true);
    Audio::takeOver();
    AmigaHardware::setInterrupts(TAKEOVER_INTERRUPTS, true);
    if (!Input::begin()) {
        plat_log("SWOTL no ciaa.resource");
    }
    // Nothing inside Wait()s except DOS calls, which run in I/O windows (L6, L7).
    Forbid();
}

void Swotl::handBack()
{
    Input::end();
    Audio::handBack();
    AmigaHardware::setInterrupts(INTF_ALL, false);
    AmigaHardware::clearInterruptRequests(INTF_ALL);
    filterWasOff = (*ciaapraPointer & CIAF_LED) != 0;
    *ciaapraPointer = (uint8_t)((*ciaapraPointer & ~CIAF_LED) | oldLedFilter);
    AmigaHardware::setDMAChannels(DMAF_COPPER | DMAF_RASTER | DMAF_SPRITE, false);
    // LoadView restores neither COP1LC nor the ECS border blanking (L4).
    AmigaHardware::setCopperList(CopperList(oldCopperList), true);
    *bplcon3Pointer = 0x0c00;
    AmigaHardware::setDMAChannels(DMAF_MASTER | DMAF_COPPER, true);
    if (vectorTaken) {
        Disable();
        restoreVectors();
        Enable();
        vectorTaken = false;
    }
    active = 0;
    AmigaHardware::setDMAChannels(DMA_ALL, false);
    AmigaHardware::setDMAChannels(oldEnabledDMAChannels & DMA_ALL, true);
    AmigaHardware::clearInterruptRequests(INTF_ALL);
    *intreqPointer = INTF_SETCLR | INTF_SOFTINT;    // Exec's queue (restoreVectors)
    AmigaHardware::setInterrupts(INTF_ALL, false);
    AmigaHardware::setInterrupts(oldEnabledInterrupts & INTF_ALL, true);
    Permit();
    LoadView(oldActiView);
    WaitTOF();
    WaitTOF();
    amiga_restore_status = restoreStatus();
}

// Only readable state: COP1LC and BPLCON3 are write-only. Check after the
// OS has processed the restored view, while our saved state still exists.
uint16_t Swotl::restoreStatus() const
{
    uint16_t status = 0;
    if (!active && !vectorTaken) {
        status |= 1;
    }
    if (GfxBase->ActiView == oldActiView) {
        status |= 2;
    }
    if (sameVector(SysBase->IntVects[INTB_VERTB], oldVerticalBlankVector) &&
        sameVector(SysBase->IntVects[INTB_SOFTINT], oldSoftwareVector)) {
        status |= 4;
    }
    if ((AmigaHardware::enabledDMAChannels() & DMA_ALL) ==
        (oldEnabledDMAChannels & DMA_ALL)) {
        status |= 8;
    }
    if ((AmigaHardware::enabledInterrupts() & INTF_ALL) ==
        (oldEnabledInterrupts & INTF_ALL)) {
        status |= 16;
    }
    if (filterWasOff) {
        status |= 32;
    }
    if ((*ciaapraPointer & CIAF_LED) == oldLedFilter) {
        status |= 64;
    }
    return status;
}

// Each vertical blank: the mouse and typematic repeat, then the field task
// (a published frame is due, D9).
void Swotl::verticalBlank()
{
    // Publish first. A delayed VBI must leave the completed buffer queued,
    // never restart the copper in the visible window. Exclude higher-level
    // IRQs across the beam check, the copper handoff and the pointer sprites:
    // a CIA tick (the guest's IRQ0 handler) or the colour copy in between
    // would push the sprite words past their line-25 deadline.
    Disable();
    int16_t next = display->queue.pending;
    bool shown = next >= 0 && beamLine() < 8;
    if (shown) {
        display->queue.flip();
        AmigaHardware::setCopperList(*display->list[next], true);
        amiga_display_line = beamLine();
        if (amiga_display_line >= 16) ++amiga_display_late;
        amiga_bitmap = display->bm[next];
        ++amiga_display_count;  // before amiga_sprite_placed (milestone.gdb.in)
    } else if (next >= 0) {
        ++amiga_display_deferred;
    }
    // The pointer sprites with the newest mouse counts, before sprite DMA
    // reads their control words; the handoff seam then sees them.
#ifndef SWOTL_REPLAY
    Input::sample();
#endif
    int32_t dx, dy;
    Input::pendingMotion(&dx, &dy);
    Pointer::verticalBlank(display->queue.shown, dx, dy);
    Enable();
    if (shown) {
        for (unsigned k = 0; k < 1 + 256 * 3 + 1; ++k) {
            amiga_colours[k] = display->colours[next][k];
        }
    }
    ++amiga_frames;
    ++rt_fields;
    Input::verticalBlank();
    if (shown) {
        amiga_display_shown(display->queuedSerial);
    }
    Audio::verticalBlank();
    *intreqPointer = INTF_SETCLR | INTF_SOFTINT;
}

// Hand back interrupts and multitasking, not the display (L7): Exec's VERTB and SOFTINT
// vectors, the saved INTENA and DISK|BLITTER DMA; our copper list and
// LoadView(NULL) stay, and the keyboard is read from a VERTB server (keys typed
// during the window still reach the game). The vertical blanks the OS serves are
// counted from graphics.library's own counter.
void Swotl::beginIO()
{
    if (!vectorTaken || ioDepth++) {
        return;
    }
    Disable();
    AmigaHardware::setInterrupts(INTF_ALL, false);
    restoreVectors();
    *intreqPointer = INTF_SETCLR | INTF_SOFTINT;    // Exec's queue; no field work in the window
    ioFrames = GfxBase->VBCounter;
    AmigaHardware::setDMAChannels(oldEnabledDMAChannels & (DMAF_DISK | DMAF_BLITTER), true);
    AmigaHardware::setInterrupts(oldEnabledInterrupts & INTF_ALL, true);
    ioKeyboardInterrupt.is_Node.ln_Type = NT_INTERRUPT;
    ioKeyboardInterrupt.is_Node.ln_Pri = 0;
    ioKeyboardInterrupt.is_Node.ln_Name = (char*)"SWOTL keyboard";
    ioKeyboardInterrupt.is_Data = 0;
    ioKeyboardInterrupt.is_Code = (void (*)())ioKeyboardServer;
    ioAudioInterrupt.is_Node.ln_Type = NT_INTERRUPT;
    ioAudioInterrupt.is_Node.ln_Pri = 0;
    ioAudioInterrupt.is_Node.ln_Name = (char*)"SWOTL sound";
    ioAudioInterrupt.is_Data = 0;
    ioAudioInterrupt.is_Code = (void (*)())ioAudioHandler;
    AddIntServer(INTB_VERTB, &ioKeyboardInterrupt);
    Enable();
    Permit();
}

void Swotl::endIO()
{
    if (!vectorTaken || --ioDepth) {
        return;
    }
    Forbid();
    RemIntServer(INTB_VERTB, &ioKeyboardInterrupt);
    Disable();
    // A sound interrupt still in Exec's queue (caused, not yet dispatched) leaves
    // it: our SOFTINT vector would never dispatch it, and the next window's Cause
    // would queue the node twice. The field task does that field's work.
    if (ioAudioInterrupt.is_Node.ln_Type == NT_SOFTINT) {
        Remove(&ioAudioInterrupt.is_Node);
        ioAudioInterrupt.is_Node.ln_Type = NT_INTERRUPT;
    }
    AmigaHardware::setInterrupts(INTF_ALL, false);
    takeVectors();
    uint32_t fields = GfxBase->VBCounter - ioFrames;
    amiga_frames += fields;
    rt_fields += fields;
    amiga_io_frames += fields;
    AmigaHardware::setDMAChannels(DMAF_DISK | DMAF_BLITTER, false);
    AmigaHardware::setInterrupts(TAKEOVER_INTERRUPTS, true);
    Enable();
}

// A complete palette is built only in the withdrawn back list. Palette-only
// updates also bring that bitmap up to date before queuing its handoff.
uint32_t Swotl::buildPalette(uint16_t back)
{
    if (rt_ega) {
        return buildPaletteEGA(back);
    }
    uint32_t* table = display->colours[back];
    table[0] = 256u << 16;
    for (uint16_t k = 0; k < 256 * 3; ++k) {
        table[1 + k] = (display->dac[k] & 0x3f) * 0x04104104u;
    }
    table[1 + 256 * 3] = 0;
    int16_t stolen = Pointer::stolen(back);
    if (stolen >= 0) {
        for (uint16_t k = 1; k <= 3; ++k) {
            table[0xf9 * 3 + k] = table[stolen * 3 + k];
        }
    }
    display->paletteStolen[back] = stolen;
    for (uint16_t k = 0; k < 256; ++k) {
        display->rgb[k] = ((table[1 + k * 3] >> 24) << 16) |
                         ((table[2 + k * 3] >> 24) << 8) | (table[3 + k * 3] >> 24);
    }
    Palette24Bit palette(display->rgb, display->currentRGB, 256);
    uint32_t end = display->list[back]->setPalette24Bit(display->paletteIndex, palette, 0, 0, 255, true);
    display->paletteValid[back] = true;
    return end;
}

// EGA: 32 colour registers of 12 bits, each 6-bit gun's top 4 bits (the EGA
// levels 0, 15h, 2Ah, 3Fh are 0, 5, A, F exactly); the table records them in
// LoadRGB32 layout (count 32, each gun the nibble repeated) for the checks.
uint32_t Swotl::buildPaletteEGA(uint16_t back)
{
    static const uint8_t black[3] = {0, 0, 0};
    uint32_t* table = display->colours[back];
    uint32_t* list = display->copper[back];
    uint32_t at = display->paletteIndex;
    int16_t stolen = Pointer::stolen(back);
    table[0] = (uint32_t)EGA_COLOURS << 16;
    for (uint16_t k = 0; k < EGA_COLOURS; ++k) {
        const uint8_t* c = black;
        if (k < 16) c = &display->ega[k * 3];
        else if (k == EGA_SPRITE_OTHER && stolen >= 0) c = &display->ega[(stolen & 0x0f) * 3];
        else if (k == EGA_SPRITE_FILL) c = &display->ega[EGA_FILL_COLOUR * 3];
        uint16_t rgb = 0;
        for (uint16_t g = 0; g < 3; ++g) {
            uint16_t n = (uint16_t)((c[g] & 0x3f) >> 2);
            rgb = (uint16_t)(rgb << 4 | n);
            table[1 + k * 3 + g] = n * 0x11111111u;
        }
#ifdef SWOTL_PLANT_SPRITE_COLOUR    // replay plant (tests/amiga_replay.py): only the real video shows it
        if (k == EGA_SPRITE_FILL) rgb = 0;
#endif
        list[at++] = copperMove(color00 + 2 * k, rgb);
    }
    table[1 + EGA_COLOURS * 3] = 0;
    display->paletteStolen[back] = stolen;
    display->paletteValid[back] = true;
    return at;
}

void Swotl::setPaletteEGA(const uint8_t* colours)
{
    uint16_t back = beginDisplayUpdate();
    for (unsigned k = 0; k < 16 * 3; ++k) display->ega[k] = colours[k];
    display->paletteValid[0] = false;
    display->paletteValid[1] = false;
    finishDisplayUpdate(back, false);
}

// Even destination and source, even length: words at the ends, longs between.
typedef uint16_t __attribute__((may_alias)) Word;
typedef uint32_t __attribute__((may_alias)) Long;
static void copySpan(uint8_t* d, const uint8_t* s, uint16_t n)
{
    if (n && ((uint32_t)d & 2)) {
        *(Word*)d = *(const Word*)s;
        d += 2, s += 2, n -= 2;
    }
    for (; n >= 4; n -= 4, d += 4, s += 4) {
        *(Long*)d = *(const Long*)s;
    }
    if (n) {
        *(Word*)d = *(const Word*)s;
    }
}

uint16_t Swotl::beginDisplayUpdate()
{
    Disable();
    uint16_t back = display->queue.begin();
    Enable();
    return back;
}

void Swotl::setPalette(const uint8_t* dac)
{
    uint16_t back = beginDisplayUpdate();
    for (unsigned k = 0; k < 768; ++k) display->dac[k] = dac[k];
    display->paletteValid[0] = false;
    display->paletteValid[1] = false;
    finishDisplayUpdate(back, false);
}

// Kalms c2p (c2p1x1_8_c5_bm.s), for the pointer's patch: d0/d1 chunky width
// (a multiple of 32) and height, d2/d3 screen offset (x a multiple of 8), a0
// contiguous chunky pixels, a1 BitMap; saves d2-d7/a2-a6.
static void c2p(const void* chunky, int32_t w, int32_t h, int32_t x, int32_t y, struct BitMap* bitmap)
{
    register int32_t d0 __asm("d0") = w;
    register int32_t d1 __asm("d1") = h;
    register int32_t d2 __asm("d2") = x;
    register int32_t d3 __asm("d3") = y;
    register const void* a0 __asm("a0") = chunky;
    register struct BitMap* a1 __asm("a1") = bitmap;
    __asm volatile("jsr c2p1x1_8_c5_bm" : "+r"(d0), "+r"(d1), "+r"(a0), "+r"(a1)
                   : "r"(d2), "r"(d3) : "cc", "memory");
}

// The view's c2p (c2p_view.s; tools/c2p_reversed.py from Kalms'
// c2p1x1_8_c5_030_2): w x rows pixels, contiguous in the view, from pixel o
// (a0 = view - o, the host byte after it) to plane 0's byte for it (planes
// PLANE_BYTES apart); init d0 width, d1 rows, d3 0; both save d2-d7/a2-a6.
static void c2pView(const uint8_t* view, uint32_t o, int32_t w, int32_t rows, uint8_t* plane0)
{
    {
        register int32_t d0 __asm("d0") = w;
        register int32_t d1 __asm("d1") = rows;
        register int32_t d3 __asm("d3") = 0;
        __asm volatile("jsr c2p030n_init" : "+r"(d0), "+r"(d1), "+r"(d3) : : "cc", "memory");
    }
    register const void* a0 __asm("a0") = view - o;
    register uint8_t* a1 __asm("a1") = plane0;
    __asm volatile("jsr c2p030n" : "+r"(a0), "+r"(a1) : : "d0", "d1", "cc", "memory");
}

// The patch's pixels over rows y..end, columns lo..hi just converted.
static void patchOver(const struct plat_patch* p, uint16_t lo, uint16_t hi, uint16_t y, uint16_t end,
                      struct BitMap* bitmap)
{
    uint16_t x0 = lo > p->x0 ? lo : p->x0, x1 = hi < p->x1 ? hi : p->x1;
    uint16_t y0 = y > p->y0 ? y : p->y0, y1 = end < p->y1 ? end : p->y1;
    if (x0 >= x1 || y0 >= y1) return;
    uint16_t stride = p->x1 - p->x0;
    const uint8_t* chunky = p->pixels + (y0 - p->y0) * stride + (x0 - p->x0);
    if (x1 - x0 == stride) {
        c2p(chunky, stride, y1 - y0, x0, y0, bitmap);
        return;
    }
    for (; y0 < y1; ++y0, chunky += stride) c2p(chunky, x1 - x0, 1, x0, y0, bitmap);
}

void Swotl::finishDisplayUpdate(uint16_t back, bool presenting)
{
    // Each bitmap remembers changes since its own last conversion, including
    // updates that were replaced before a VBI. Bounds originate in guest
    // painter stores; no framebuffer comparison discovers dirty pixels.
    // EGA: rows in bytes; the guest's planes (plat_present_ega) copied as
    // they are.
    for (uint16_t y = 0; rt_ega && y < SCREEN_HEIGHT; ++y) {
        DisplayQueue::Row r = display->queue.rows[back][y];
        if (!r.hi) continue;
        uint32_t o = (uint32_t)y * EGA_ROW + r.lo;
        for (uint16_t p = 0; p < EGA_PLANES; ++p) {
            copySpan(display->bm[back].Planes[p] + o, display->frame + p * EGA_PLANE_BYTES + o,
                     (uint16_t)(r.hi - r.lo));
        }
        display->queue.clear(back, y);
    }
    // VGA, at a present: from the view, full-width runs in one call, other
    // rows one by one, then the patch over them. Otherwise (a palette change)
    // the view may have run on: the rows from the other bitmap, which DMA
    // shows or is about to and which holds the last published frame (a row
    // still marked here was converted there at every update since this
    // bitmap's last).
    for (uint16_t y = 0; !rt_ega && y < SCREEN_HEIGHT;) {
        DisplayQueue::Row r = display->queue.rows[back][y];
        if (!r.hi) { ++y; continue; }
        uint16_t w = r.hi - r.lo, end = y + 1;
        uint32_t o = (uint32_t)y * (SCREEN_WIDTH / 8) + r.lo / 8;
        if (!presenting) {
            for (uint16_t p = 0; p < SCREEN_PLANES; ++p) {
                copySpan(display->bm[back].Planes[p] + o, display->bm[back ^ 1].Planes[p] + o, w / 8);
            }
            display->queue.clear(back, y++);
            continue;
        }
        if (w == SCREEN_WIDTH) {
            while (end < SCREEN_HEIGHT && display->queue.rows[back][end].lo == 0 &&
                   display->queue.rows[back][end].hi == SCREEN_WIDTH) ++end;
        }
        c2pView(display->frame, (uint32_t)y * SCREEN_WIDTH + r.lo, w, end - y, display->bm[back].Planes[0] + o);
        if (display->patch) patchOver(display->patch, r.lo, r.hi, y, end, &display->bm[back]);
        for (; y < end; ++y) display->queue.clear(back, y);
    }
    Pointer::present(back);
    if (!display->paletteValid[back] || display->paletteStolen[back] != Pointer::stolen(back)) {
        buildPalette(back);
    }
    Disable();
    display->queuedSerial = ++display->serial;
    display->queue.queue(back);
    amiga_display_queued(display->queuedSerial);
    Enable();
}

void Swotl::present(const uint8_t* frame, const struct plat_rect* rects, int32_t n, const struct plat_patch* patch)
{
    uint16_t back = beginDisplayUpdate();
    display->frame = frame;
    display->patch = patch;
    for (int32_t k = 0; k < n; ++k) {
        const struct plat_rect* r = &rects[k];
        display->queue.mark(r->x0, r->y0, r->x1, r->y1);
    }
    finishDisplayUpdate(back, true);
    display->patch = 0;
}

extern "C" void plat_present(const uint8_t* view, const struct plat_rect* rects, int32_t n,
                             const struct plat_patch* patch)
{
    if (Swotl::application) Swotl::application->present(view, rects, n, patch);
}

extern "C" void plat_palette(const uint8_t* dac)
{
    if (Swotl::application) {
        Swotl::application->setPalette(dac);
    }
}

extern "C" void plat_present_ega(const uint8_t* planes, const struct plat_rect* rects, int32_t n)
{
    if (Swotl::application) Swotl::application->present(planes, rects, n, 0);
}

extern "C" void plat_palette_ega(const uint8_t* colours)
{
    if (Swotl::application) Swotl::application->setPaletteEGA(colours);
}

extern "C" void amiga_io_begin(void)
{
    if (Swotl::application) {
        Swotl::application->beginIO();
    }
}

extern "C" void amiga_io_end(void)
{
    if (Swotl::application) {
        Swotl::application->endIO();
    }
}
