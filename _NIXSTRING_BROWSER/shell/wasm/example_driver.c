/* atlas-browser · Example WASM Driver
 *
 * Receives raw mouse/click/drag events and periodically clicks the center
 * of the browser surface. Demonstrates the host import API.
 *
 * Build:
 *   clang --target=wasm32 -O2 -nostdlib \
 *     -Wl,--no-entry \
 *     -Wl,--export=init \
 *     -Wl,--export=on_event \
 *     example_driver.c -o example_driver.wasm
 */

#include "driver_api.h"

static int frame = 0;
static int last_click_x = 0;
static int last_click_y = 0;
static int tick = 0;

// Export: called once after wasm load
__attribute__((export_name("init")))
void init() {
  atlas_log("[example_driver] init");
}

// Export: called for every raw event from the browser surface
__attribute__((export_name("on_event")))
void on_event(const char* json, int len) {
  (void)len;
  tick++;

  // Simple type detection by checking first field
  if (json[2] == 'm' && json[3] == 'o' && json[4] == 'u' && json[5] == 's') {
    // mouse / mousedown / mouseup
    int x_at = json_find(json, "x");
    int y_at = json_find(json, "y");
    if (x_at > 0 && y_at > 0) {
      int x = 0, y = 0;
      // naive parse: expect number after "x":
      const char* p = json + x_at;
      while (*p && (*p < '0' || *p > '9') && *p != '-') p++;
      while (*p >= '0' && *p <= '9') { x = x * 10 + (*p - '0'); p++; }
      p = json + y_at;
      while (*p && (*p < '0' || *p > '9') && *p != '-') p++;
      while (*p >= '0' && *p <= '9') { y = y * 10 + (*p - '0'); p++; }
      last_click_x = x;
      last_click_y = y;
    }
  }

  // Every ~120 events (~2s at 60fps), click wherever the mouse last was
  if (tick >= 120) {
    tick = 0;
    atlas_click(last_click_x, last_click_y);
    atlas_log("[example_driver] click");
  }
}
