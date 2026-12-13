/* gth_line_log.h: what a game changed partway down a frame, for game-transformer-harness.
 *
 * The master copy is in the harness (crates/gth-libretro-sys/include/); each core fork that
 * keeps a log has a copy. Change it there first, raise GTH_LINE_LOG_VERSION when the layout or
 * a field's meaning changes, and copy it again: the harness refuses another version.
 *
 * A core keeps one log in static storage, outside its savestates, and returns it for
 * retro_get_memory_data(GTH_MEMORY_LINE_LOG). It starts with a gth_log_header; every offset is
 * in bytes from the header's start, so each core sizes its own log. All values are host-order.
 *
 * The core calls gth_log_init() and, per memory it has, gth_log_init_memory() once. Then each
 * retro_run:
 *   1. gth_log_reset() before anything runs.
 *   2. gth_log_start() at the start of the first displayed line, which copies each memory. A
 *      core that reads that line's sprites earlier, from a table the game then changes, starts
 *      there instead, so that the sprites too come from the copy and a count of writes.
 *   3. gth_log_write() for every write after that which changes a memory's value.
 *   4. gth_log_line() each time a line is drawn (again, if the core redraws it), which says how
 *      many of the writes it was drawn with. The core fills the line's register row itself.
 * So a line's picture comes from its register row, and from each memory's copy with the first
 * drawn[memory] writes applied. */
#ifndef GTH_LINE_LOG_H
#define GTH_LINE_LOG_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define GTH_MEMORY_LINE_LOG   0x47540001u
#define GTH_LINE_LOG_MAGIC    0x4C4C5447u /* "GTLL" */
#define GTH_LINE_LOG_VERSION  1

/* The memories a log can hold. One the system doesn't have keeps bytes = 0. */
#define GTH_LOG_PALETTE   0
#define GTH_LOG_VRAM      1
#define GTH_LOG_SCROLL    2 /* scroll RAM of its own (Genesis VSRAM) */
#define GTH_LOG_SPRITES   3 /* a sprite table of its own (SNES OAM) */
#define GTH_LOG_MEMORIES  4

/* gth_log_line.state */
#define GTH_LOG_LINE_DRAWN 1 /* the line was drawn this frame: its row and counts are set */
#define GTH_LOG_LINE_SPLIT 2 /* it was drawn in parts, with different registers */
#define GTH_LOG_LINE_UNKNOWN_SPRITES 4 /* the log doesn't say which sprites it was drawn with: the
                                        * core used a list that wasn't built for this line this
                                        * frame, say, or left some out for a reason not logged */

typedef struct
{
   uint16_t line;  /* the line the write happened on, numbered as first_line is */
   uint16_t dot;   /* where on it: pixels of the current dot clock from the line's start */
   uint16_t index; /* which 16-bit word of the memory */
   uint16_t value; /* the whole word after the write */
} gth_log_entry;

typedef struct
{
   uint32_t bytes;    /* the memory's size; 0 when the system doesn't have it */
   uint32_t copy;     /* offset of its copy, as it was at gth_log_start() */
   uint32_t entries;  /* offset of its gth_log_entry array, in the order they happened */
   uint32_t capacity; /* how many entries fit: at most 65535, so counts fit a uint16_t */
   uint32_t count;    /* how many there are */
   uint32_t dropped;  /* writes that came after the array was full */
} gth_log_memory;

typedef struct
{
   /* How many of each memory's writes the line was drawn with. Where the sprite table is in
    * VRAM and is read before the line is drawn (Genesis: one line earlier),
    * drawn[GTH_LOG_SPRITES] is the number of VRAM writes by then. */
   uint16_t drawn[GTH_LOG_MEMORIES];
   uint16_t state;
   uint16_t zero[3];
} gth_log_line_info;

typedef struct
{
   uint32_t magic;
   uint32_t version;
   uint32_t size;       /* of the whole log, as retro_get_memory_size returns */
   uint32_t started;    /* 1 once gth_log_start() has run this frame */
   uint32_t first_line; /* the line of row 0 */
   uint32_t rows;       /* how many lines have a row */
   uint32_t row_bytes;  /* a register row's size; its uint16_t fields are per system */
   uint32_t registers;  /* offset of the register rows */
   uint32_t lines;      /* offset of the gth_log_line_info array, one per row */
   uint32_t zero[3];
   gth_log_memory memories[GTH_LOG_MEMORIES];
} gth_log_header;

/* Sets up a log of `size` bytes with `rows` register rows of `fields` values each; `registers`
 * and `lines` are its arrays. */
static inline void gth_log_init(gth_log_header *log, size_t size, unsigned first_line,
                                unsigned rows, unsigned fields, const uint16_t *registers,
                                const gth_log_line_info *lines)
{
   memset(log, 0, sizeof(*log));
   log->magic = GTH_LINE_LOG_MAGIC;
   log->version = GTH_LINE_LOG_VERSION;
   log->size = (uint32_t)size;
   log->first_line = first_line;
   log->rows = rows;
   log->row_bytes = fields * 2;
   log->registers = (uint32_t)((const uint8_t *)registers - (const uint8_t *)log);
   log->lines = (uint32_t)((const uint8_t *)lines - (const uint8_t *)log);
}

/* Adds a memory of `bytes` bytes, with the log's arrays for its copy and its writes. */
static inline void gth_log_init_memory(gth_log_header *log, int memory, size_t bytes,
                                       const void *copy, const gth_log_entry *entries,
                                       unsigned capacity)
{
   gth_log_memory *m = &log->memories[memory];
   m->bytes = (uint32_t)bytes;
   m->copy = (uint32_t)((const uint8_t *)copy - (const uint8_t *)log);
   m->entries = (uint32_t)((const uint8_t *)entries - (const uint8_t *)log);
   m->capacity = capacity;
}

/* Empties the log. The copies stay, but mean nothing until gth_log_start(). */
static inline void gth_log_reset(gth_log_header *log)
{
   int i;
   log->started = 0;
   for (i = 0; i < GTH_LOG_MEMORIES; i++)
      log->memories[i].count = log->memories[i].dropped = 0;
   memset((uint8_t *)log + log->registers, 0, log->rows * log->row_bytes);
   memset((uint8_t *)log + log->lines, 0, log->rows * sizeof(gth_log_line_info));
}

/* Copies each memory from memories[] (NULL where bytes is 0) and starts logging writes. Later
 * calls in the same frame do nothing, unless gth_log_reset() came between. */
static inline void gth_log_start(gth_log_header *log, const void *const memories[GTH_LOG_MEMORIES])
{
   int i;
   if (log->started)
      return;
   for (i = 0; i < GTH_LOG_MEMORIES; i++)
      if (log->memories[i].bytes)
         memcpy((uint8_t *)log + log->memories[i].copy, memories[i], log->memories[i].bytes);
   log->started = 1;
}

/* Logs a write that changed a word. Does nothing before gth_log_start(). */
static inline void gth_log_write(gth_log_header *log, int memory, unsigned line, unsigned dot,
                                 unsigned index, unsigned value)
{
   gth_log_memory *m = &log->memories[memory];
   gth_log_entry *entry;
   if (!log->started)
      return;
   if (m->count >= m->capacity)
   {
      m->dropped++;
      return;
   }
   entry = (gth_log_entry *)((uint8_t *)log + m->entries) + m->count++;
   entry->line = (uint16_t)line;
   entry->dot = (uint16_t)dot;
   entry->index = (uint16_t)index;
   entry->value = (uint16_t)value;
}

/* The info of row `row`, or NULL when it has none. */
static inline gth_log_line_info *gth_log_row(gth_log_header *log, int row)
{
   if (row < 0 || (uint32_t)row >= log->rows)
      return NULL;
   return (gth_log_line_info *)((uint8_t *)log + log->lines) + row;
}

/* Row `row` was just drawn with every write so far. Returns its register row to fill, or NULL
 * when it has none. This replaces the line's state, and sets drawn[GTH_LOG_SPRITES] when the log
 * has that memory: a core that reads it early sets its own count after this call. */
static inline uint16_t *gth_log_line(gth_log_header *log, int row)
{
   gth_log_line_info *info = gth_log_row(log, row);
   int i;
   if (!info)
      return NULL;
   for (i = 0; i < GTH_LOG_SPRITES; i++)
      info->drawn[i] = (uint16_t)log->memories[i].count;
   if (log->memories[GTH_LOG_SPRITES].bytes)
      info->drawn[GTH_LOG_SPRITES] = (uint16_t)log->memories[GTH_LOG_SPRITES].count;
   info->state = GTH_LOG_LINE_DRAWN;
   return (uint16_t *)((uint8_t *)log + log->registers + row * log->row_bytes);
}

#endif
