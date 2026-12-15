/* The log callback the host gives cores (RETRO_ENVIRONMENT_GET_LOG_INTERFACE). It is C because
 * it is variadic, and stable Rust can call such a function but not define one. See
 * docs/libretro.md, "Core logs". */

#include <stdarg.h>
#include <stdio.h>

/* libretro.h's `enum retro_log_level`, whose order is also its severity. */
enum { LOG_DEBUG = 0, LOG_INFO = 1, LOG_WARN = 2, LOG_ERROR = 3 };

/* Warnings and errors go to stderr; the rest is dropped. */
void gth_core_log(int level, const char *format, ...) {
    va_list args;
    if (level < LOG_WARN || format == NULL)
        return;
    va_start(args, format);
    vfprintf(stderr, format, args);
    va_end(args);
}
