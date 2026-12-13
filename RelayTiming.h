#ifndef RELAY_TIMING_H
#define RELAY_TIMING_H

/* Decisions: 0 wait, 1 send turn, 2 read pending result, 3 refresh idle input. */
int relay_next_action(int active, int has_text, int is_final, int incomplete,
                      int pending, double stable, double quiet, double elapsed);
/* UTF-8 Mandarin endpoint exception for complete requests/questions ending in 的. */
int relay_complete_de_turn(const char *spoken);
int relay_reopen_delay_ms(void);
int relay_readback_budget_ms(void);

#endif
