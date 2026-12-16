/* Host-side tests with fake Win32 APIs; NOT a Windows runtime test. */
#include <stdio.h>
#include <stdlib.h>
#define entry app_entry_not_run
#include "cmd-paste.c"
#undef entry

static const WCHAR *test_clip;
static WCHAR emitted[70000];
static SIZE_T emitted_len;
static DWORD seq = 1;
static int boxes;
static int checks;
static BOOL inject_failure;
static HWND active = (HWND)(ULONG_PTR)42;

int WINAPI lstrcmpW(LPCWSTR a, LPCWSTR b) {
    while (*a && *a == *b) { ++a; ++b; }
    return (int)*a - (int)*b;
}
HWND WINAPI GetForegroundWindow(void) { return active; }
int WINAPI GetClassNameW(HWND window, WCHAR *out, int cap) {
    const WCHAR *name = L"ConsoleWindowClass";
    int i = 0;
    (void)window;
    while (name[i] && i + 1 < cap) { out[i] = name[i]; ++i; }
    out[i] = 0;
    return i;
}
short WINAPI GetAsyncKeyState(int key) { (void)key; return 0; }
void WINAPI Sleep(DWORD ms) { (void)ms; }
DWORD WINAPI GetTickCount(void) { return 0; }
BOOL WINAPI OpenClipboard(HWND window) { (void)window; return TRUE; }
BOOL WINAPI CloseClipboard(void) { return TRUE; }
DWORD WINAPI GetClipboardSequenceNumber(void) { return seq; }
BOOL WINAPI IsClipboardFormatAvailable(UINT format) { return format == 13 && test_clip != NULL; }
HGLOBAL WINAPI GetClipboardData(UINT format) { (void)format; return (HGLOBAL)test_clip; }
SIZE_T WINAPI GlobalSize(HGLOBAL handle) {
    const WCHAR *p = (const WCHAR *)handle;
    SIZE_T n = 0;
    while (p[n]) ++n;
    return (n + 1) * sizeof(WCHAR);
}
void *WINAPI GlobalLock(HGLOBAL handle) { return handle; }
BOOL WINAPI GlobalUnlock(HGLOBAL handle) { (void)handle; return TRUE; }
BOOL WINAPI SetWindowTextW(HWND window, LPCWSTR text) { (void)window; (void)text; return TRUE; }
BOOL WINAPI MessageBeep(UINT kind) { (void)kind; return TRUE; }
int WINAPI MessageBoxW(HWND window, LPCWSTR text, LPCWSTR heading, UINT flags) {
    (void)window; (void)text; (void)heading; (void)flags; ++boxes; return 1;
}
UINT WINAPI SendInput(UINT count, INPUT *events, int size) {
    if (inject_failure) return 0;
    if (size != sizeof(INPUT) || count % 2) abort();
    for (UINT i = 0; i < count; i += 2) {
        if (events[i].type != INPUT_KEYBOARD || events[i].ki.wVk != 0 ||
            events[i].ki.dwFlags != KEYEVENTF_UNICODE ||
            events[i + 1].ki.dwFlags != (KEYEVENTF_UNICODE | KEYEVENTF_KEYUP) ||
            events[i].ki.wScan == '\r' || events[i].ki.wScan == '\n' ||
            events[i + 1].ki.wScan != events[i].ki.wScan) abort();
        emitted[emitted_len++] = events[i].ki.wScan;
    }
    emitted[emitted_len] = 0;
    return count;
}
static void load(LPCWSTR text) {
    test_clip = text; ++seq; emitted_len = 0; emitted[0] = 0; boxes = 0; inject_failure = FALSE;
}
static void check(BOOL condition, const char *description) {
    ++checks;
    if (!condition) { fprintf(stderr, "FAIL: %s\n", description); exit(1); }
}
int main(void) {
    const WCHAR *one = L"set \"HTTP_PROXY=http://127.0.0.1:10809\"";
    load(one); paste_next_line();
    check(lstrcmpW(emitted, one) == 0, "literal one-line proxy command");
    SIZE_T prev = emitted_len;
    paste_next_line();
    check(emitted_len == prev && boxes == 1, "no accidental duplicate paste");
    load(L"a\r\nb\n\nc\r\n");
    paste_next_line(); check(lstrcmpW(emitted, L"a") == 0, "first line only");
    paste_next_line(); check(lstrcmpW(emitted, L"ab") == 0, "second line only");
    paste_next_line(); check(lstrcmpW(emitted, L"abc") == 0, "third line skips blank separators");
    load(L"Привет +^{}%!"); paste_next_line();
    check(lstrcmpW(emitted, L"Привет +^{}%!") == 0, "Unicode and literal punctuation");
    load(L"a\tb"); paste_next_line();
    check(lstrcmpW(emitted, L"a b") == 0, "tabs do not trigger shell completion");
    load(L"echo a\bb"); paste_next_line();
    check(emitted_len == 0 && boxes == 1, "embedded control character rejected");
    static WCHAR long_line[8193];
    for (int i = 0; i < 8192; ++i) long_line[i] = 'x';
    long_line[8192] = 0;
    load(long_line); paste_next_line();
    check(emitted_len == 0 && boxes == 1, "oversized line rejected");
    long_line[8191] = 0;
    load(long_line); paste_next_line();
    check(emitted_len == 8191, "max-length line accepted");
    load(L"must not insert"); inject_failure = TRUE; paste_next_line();
    check(emitted_len == 0 && boxes == 1 && position == text_length, "blocked input stops queue");
    load(NULL); paste_next_line();
    check(emitted_len == 0 && boxes == 1, "non-text clipboard rejected");
    load(L"test"); active = NULL; paste_next_line();
    check(emitted_len == 0, "no injection outside classic console");
    printf("PASS: %d host-side logic checks; no Windows runtime test performed.\n", checks);
    return 0;
}
