#include "RelayTiming.h"
#include <string.h>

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

/* Input has already had its surrounding punctuation and spaces removed. */
int relay_complete_de_turn(const char *spoken)
{
    static const char *const wh[] = {
        "是谁", "是哪天", "是什么时候", "是几点", "是怎么", "是从哪"
    };
    static const char *const open_ends[] = {
        "里的", "内的", "上的", "下的", "中的", "那份的", "这个的", "那个的"
    };
    if (!spoken) return 0;
    const size_t length = strlen(spoken), ending = strlen("的");
    if (length <= ending || strcmp(spoken + length - ending, "的") != 0) return 0;
    for (size_t i = 0; i < sizeof open_ends / sizeof *open_ends; ++i) {
        const size_t count = strlen(open_ends[i]);
        if (length >= count && strcmp(spoken + length - count, open_ends[i]) == 0) return 0;
    }
    /* A selection verb with an explicit outcome supplies a complete object:
       列出失败的 = 列出失败的那些项. Keep arbitrary 的-fragments on hold. */
    static const char *const actions[] = {"列出", "只看", "筛出", "找出", "显示", "保留", "重跑"};
    static const char *const outcomes[] = {
        "失败的", "未通过的", "没通过的", "通过的", "成功的", "报错的", "已完成的", "没完成的", "未完成的"
    };
    const char *selection = spoken;
    static const char *const polite[] = {"请帮我", "帮我", "请"};
    for (size_t i = 0; i < sizeof polite / sizeof *polite; ++i) {
        const size_t size = strlen(polite[i]);
        if (strncmp(selection, polite[i], size) == 0) {
            selection += size;
            break;
        }
    }
    for (size_t i = 0; i < sizeof actions / sizeof *actions; ++i) {
        const size_t size = strlen(actions[i]);
        if (strncmp(selection, actions[i], size) != 0) continue;
        for (size_t j = 0; j < sizeof outcomes / sizeof *outcomes; ++j) {
            if (strcmp(selection + size, outcomes[j]) == 0) return 1;
        }
    }
    for (size_t i = 0; i < sizeof wh / sizeof *wh; ++i) {
        const char *hit = strstr(spoken, wh[i]);
        if (!hit) continue;
        const char *predicate = hit + strlen(wh[i]);
        const size_t count = (size_t)(spoken + length - ending - predicate);
        if (count > 0 && count <= 24 &&
            !strstr(predicate, "，") && !strstr(predicate, "。") &&
            !strstr(predicate, ",") && !strstr(predicate, "？")) return 1;
    }
    return 0;
}


int relay_capture_ready_action(int active, int has_frames, int has_text, int is_final,
                               int incomplete, int pending, double stable, double quiet, double elapsed)
{
    if (!has_frames) return 0;
    return relay_next_action(active, has_text, is_final, incomplete, pending, stable, quiet, elapsed);
}

int relay_capture_delay_ms(int playback_ended) { return playback_ended ? 0 : 160; }
int relay_reopen_delay_ms(void) { return relay_capture_delay_ms(0); }
int relay_readback_budget_ms(void) { return 1200; }

int relay_sound_activity(RelaySoundGate *gate, double level, double frame_seconds)
{
    if (!(level >= 0.0 && level <= 1.0 && frame_seconds > 0.0 && frame_seconds <= 0.1)) return 0;

    /* A louder steady envelope can still be background. Observe it
       longer, but keep extreme input activity out of calibration. */
    const double variation = level > gate->anchor ? level - gate->anchor : gate->anchor - level;
    const double tolerance = 0.002 + (gate->anchor >= 0.045 ? 0.06 : 0.12) * gate->anchor;
    if (variation > tolerance || level >= 0.25) {
        gate->anchor = level;
        gate->steady = 0.0;
    } else {
        const double calibration = gate->anchor >= 0.045 ? 1.20 : 0.45;
        if (gate->steady < calibration) gate->steady += frame_seconds;
        if (gate->steady >= calibration) gate->floor = gate->anchor;
    }

    const double threshold = 1.55 * gate->floor + 0.004;
    return level > (threshold > 0.006 ? threshold : 0.006);
}
