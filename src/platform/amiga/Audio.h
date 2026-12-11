#ifndef _AUDIO_H
#define _AUDIO_H

#include "Util.h"

// AdLib FM on Paula (docs/sound-plan.md): the FM re-hoster (fm_paula.c) turns
// the guest's OPL registers into four voice commands in the main program at
// each vertical blank; the vertical blank stages them on Paula. DMA stays on,
// silence is volume 0; the shared paula_out.c plays the commands a fixed
// delay after their field, a key-on from its CIA tick (Audio.cpp).
class Audio {
public:
    // The Chip loop pool and the re-hoster (before the takeover); false
    // without the Chip RAM.
    static bool begin();
    static bool loadTFH(const uint8_t *rsc, uint32_t size);
    // The captured effects prerendered into Chip (after loadTFH).
    static void loadEffects();
    static void end();

    // DMA on for the four channels on a silent loop; off again, volume 0.
    static void takeOver();
    static void handBack();

    // The field task after a vertical blank (plat_service; in I/O windows a
    // software interrupt, SWotL.cpp): the next commands.
    static void service();
    // Vertical blank (in I/O windows Exec's VERTB chain): the commands on Paula.
    static void verticalBlank();
};

#endif
