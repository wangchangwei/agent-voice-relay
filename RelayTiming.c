#include "RelayTiming.h"

int relay_next_action(int active, int has_text, int is_final, int incomplete,
                      int pending, double stable, double quiet, double elapsed)
{
    (void)is_final;
    if (!active) return 0;
    if (has_text) {
        /* Apple's final ends a recognition segment, not the speaker's turn. */
        if (incomplete) return 0;
        return stable >= 3.2 && quiet >= 3.2 ? 1 : 0;
    }
    if (pending && quiet >= 0.55) return 2;
    if (elapsed >= 25.0 && quiet >= 0.80) return 3;
    return 0;
}

int relay_reopen_delay_ms(void) { return 160; }
int relay_readback_budget_ms(void) { return 1200; }
