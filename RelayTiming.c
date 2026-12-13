#include "RelayTiming.h"

int relay_next_action(int active, int has_text, int is_final, int incomplete,
                      int pending, double stable, double quiet, double elapsed)
{
    if (!active) return 0;
    if (has_text) {
        /* A steady transcript is not enough if the microphone still hears speech. */
        const double pause = incomplete ? 1.55 : (is_final ? 0.45 : 0.80);
        return stable >= 0.25 && quiet >= pause ? 1 : 0;
    }
    if (pending && quiet >= 0.55) return 2;
    if (elapsed >= 25.0 && quiet >= 0.80) return 3;
    return 0;
}

int relay_reopen_delay_ms(void) { return 160; }
int relay_readback_budget_ms(void) { return 1200; }
