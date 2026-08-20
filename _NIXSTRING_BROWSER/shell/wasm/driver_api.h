/* atlas-browser · WASM Driver API
 *
 * Include this header when writing a C/C++ driver for the ATLAS browser.
 * Compile with: clang --target=wasm32 -O2 -nostdlib -Wl,--no-entry -Wl,--export=init -Wl,--export=on_event driver.c -o driver.wasm
 *
 * The host provides:
 *   - memory (imported WebAssembly.Memory)
 *   - host_log(ptr, len)
 *   - host_navigate(url_ptr, url_len)
 *   - host_click(x, y, button)
 *   - host_type(text_ptr, text_len)
 *   - host_eval(js_ptr, js_len)
 *   - host_screenshot() → ptr (caller must free)
 *   - host_get_dom() → ptr (caller must free)
 *   - host_key_event(type_ptr, type_len, key_ptr, key_len, code_ptr, code_len)
 *   - malloc(size) / free(ptr) / realloc(ptr, size)
 *
 * The wasm module must export:
 *   - init()
 *   - on_event(json_ptr, json_len)
 */

#ifndef ATLAS_DRIVER_API_H
#define ATLAS_DRIVER_API_H

// Host imports
__attribute__((import_module("env"), import_name("host_log")))
extern void host_log(const char* ptr, int len);

__attribute__((import_module("env"), import_name("host_navigate")))
extern void host_navigate(const char* url, int len);

__attribute__((import_module("env"), import_name("host_click")))
extern void host_click(int x, int y, int button);

__attribute__((import_module("env"), import_name("host_type")))
extern void host_type(const char* text, int len);

__attribute__((import_module("env"), import_name("host_eval")))
extern void host_eval(const char* js, int len);

__attribute__((import_module("env"), import_name("host_screenshot")))
extern int host_screenshot(void);

__attribute__((import_module("env"), import_name("host_get_dom")))
extern int host_get_dom(void);

__attribute__((import_module("env"), import_name("host_key_event")))
extern void host_key_event(const char* type, int type_len, const char* key, int key_len, const char* code, int code_len);

__attribute__((import_module("env"), import_name("malloc")))
extern void* malloc(int size);

__attribute__((import_module("env"), import_name("free")))
extern void free(void* ptr);

__attribute__((import_module("env"), import_name("realloc")))
extern void* realloc(void* ptr, int size);

// Helpers
static inline int strlen_(const char* s) {
  int n = 0; while (s[n]) n++; return n;
}

static inline void atlas_log(const char* msg) {
  host_log(msg, strlen_(msg));
}

static inline void atlas_navigate(const char* url) {
  host_navigate(url, strlen_(url));
}

static inline void atlas_type(const char* text) {
  host_type(text, strlen_(text));
}

static inline void atlas_eval(const char* js) {
  host_eval(js, strlen_(js));
}

static inline void atlas_click(int x, int y) {
  host_click(x, y, 1); // left button
}

static inline void atlas_key(const char* type, const char* key, const char* code) {
  host_key_event(type, strlen_(type), key, strlen_(key), code, strlen_(code));
}

// Simple JSON field extractor (no stdlib)
static inline int json_find(const char* json, const char* key) {
  const char* p = json;
  while (*p) {
    if (*p == '"') {
      p++;
      const char* start = p;
      while (*p && *p != '"') p++;
      int len = p - start;
      int klen = strlen_(key);
      if (len == klen) {
        int match = 1;
        for (int i = 0; i < klen; i++) if (start[i] != key[i]) { match = 0; break; }
        if (match) {
          p++;
          while (*p && (*p == ' ' || *p == ':' || *p == '\t' || *p == '\n')) p++;
          return (int)(p - json);
        }
      }
    }
    p++;
  }
  return -1;
}

#endif
