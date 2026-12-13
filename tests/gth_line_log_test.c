/* Runs gth_line_log.h's functions at their limits (test_line_log_header.py compiles it). Every
 * core fork relies on them for the log's bounds. */
#include <stdio.h>

#include "gth_line_log.h"

#define CHECK(x) \
   do { if (!(x)) { printf("line %d: %s\n", __LINE__, #x); return 1; } } while (0)

static struct
{
   gth_log_header header;
   uint16_t registers[2][3];
   gth_log_line_info lines[2];
   uint16_t palette_copy[4];
   uint16_t vram_copy[4];
   gth_log_entry palette_writes[2];
   uint32_t guard;
   gth_log_entry vram_writes[2];
} t;

int main(void)
{
   gth_log_header *const log = &t.header;
   uint16_t palette[4] = {1, 2, 3, 4}, vram[4] = {5, 6, 7, 8};
   const void *const memories[GTH_LOG_MEMORIES] = {palette, vram, NULL, NULL};
   uint16_t *row;
   unsigned i;

   /* The layout the reader in Python unpacks */
   CHECK(sizeof(gth_log_header) == 144 && offsetof(gth_log_header, memories) == 48);
   CHECK(sizeof(gth_log_memory) == 24 && sizeof(gth_log_line_info) == 16);
   CHECK(sizeof(gth_log_entry) == 8 && offsetof(gth_log_line_info, state) == 8);

   t.guard = 0xA5A5A5A5u;
   gth_log_init(log, sizeof(t), 14, 2, 3, t.registers[0], t.lines);
   gth_log_init_memory(log, GTH_LOG_PALETTE, sizeof(palette), t.palette_copy, t.palette_writes, 2);
   gth_log_init_memory(log, GTH_LOG_VRAM, sizeof(vram), t.vram_copy, t.vram_writes, 2);
   CHECK(log->magic == GTH_LINE_LOG_MAGIC && log->version == GTH_LINE_LOG_VERSION);
   CHECK(log->size == sizeof(t) && log->row_bytes == 6 && log->first_line == 14);

   /* Nothing is logged before the start, which copies the memories once */
   gth_log_write(log, GTH_LOG_PALETTE, 1, 2, 3, 4);
   CHECK(log->memories[GTH_LOG_PALETTE].count == 0 && !log->started);
   gth_log_start(log, memories);
   palette[0] = 99;
   gth_log_start(log, memories);
   CHECK(log->started && t.palette_copy[0] == 1 && t.vram_copy[3] == 8);

   /* A full array drops the rest and counts them */
   for (i = 0; i < 5; i++)
      gth_log_write(log, GTH_LOG_PALETTE, 20 + i, i, i, 100 + i);
   CHECK(log->memories[GTH_LOG_PALETTE].count == 2 && log->memories[GTH_LOG_PALETTE].dropped == 3);
   CHECK(t.palette_writes[1].line == 21 && t.palette_writes[1].value == 101);
   CHECK(t.guard == 0xA5A5A5A5u && log->memories[GTH_LOG_VRAM].count == 0);

   /* Only lines with a row are recorded */
   CHECK(!gth_log_line(log, -1) && !gth_log_line(log, 2) && !gth_log_row(log, 2));
   row = gth_log_line(log, 1);
   CHECK(row == t.registers[1] && t.lines[1].state == GTH_LOG_LINE_DRAWN && !t.lines[0].state);
   CHECK(t.lines[1].drawn[GTH_LOG_PALETTE] == 2 && t.lines[1].drawn[GTH_LOG_VRAM] == 0);
   row[2] = 7;

   /* A reset empties it, and the next start copies again */
   gth_log_reset(log);
   CHECK(!log->started && !t.registers[1][2] && !t.lines[1].state && !t.lines[1].drawn[0]);
   CHECK(!log->memories[GTH_LOG_PALETTE].count && !log->memories[GTH_LOG_PALETTE].dropped);
   gth_log_start(log, memories);
   CHECK(t.palette_copy[0] == 99);
   return 0;
}
