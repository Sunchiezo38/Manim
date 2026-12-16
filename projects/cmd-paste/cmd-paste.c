/*
 * CMD Paste 1.0 -- keyboard-only, one-line-at-a-time clipboard helper.
 * Copyright (c) 2026. MIT license (see LICENSE.txt).
 * No network, files, registry modifications, startup entry, or key logging.
 * Clipboard is read only when the user presses a registered paste hotkey.
 * Native GUI executable; no AutoHotkey or .NET installation is needed.
 */
#include "winmini.h"

#define WM_DESTROY 0x0002
#define WM_CLOSE 0x0010
#define WM_COMMAND 0x0111
#define WM_HOTKEY 0x0312
#define WM_SETFONT 0x0030
#define MOD_ALT 0x0001
#define MOD_CONTROL 0x0002
#define MOD_NOREPEAT 0x4000
#define VK_SHIFT 0x10
#define VK_CONTROL 0x11
#define VK_MENU 0x12
#define VK_ESCAPE 0x1b
#define VK_LWIN 0x5b
#define VK_RWIN 0x5c
#define VK_F8 0x77
#define CF_UNICODETEXT 13
#define INPUT_KEYBOARD 1
#define KEYEVENTF_KEYUP 0x0002
#define KEYEVENTF_UNICODE 0x0004
#define CAPACITY 65536u
#define LINE_LIMIT 8191u
#define BATCH_CHARS 16u

static HWND main_window, status_window;
static HINSTANCE instance;
static WCHAR clipboard_text[CAPACITY];
static SIZE_T text_length, position;
static DWORD clipboard_sequence;
static BOOL have_clipboard, f8_registered, altv_registered, exit_registered;
static const WCHAR title[] = L"CMD Paste";

/* Freestanding builds must not require a separately installed C runtime. */
void *memset(void *destination, int value, SIZE_T count) {
    unsigned char *p = (unsigned char *)destination;
    while (count--) *p++ = (unsigned char)value;
    return destination;
}

static void status(LPCWSTR message) {
    if (status_window) SetWindowTextW(status_window, message);
}

static void info(LPCWSTR message) {
    MessageBoxW(NULL, message, title, 0x00010040); /* foreground + information */
}

static void warning(LPCWSTR message) {
    MessageBoxW(NULL, message, title, 0x00010030);
}

static BOOL is_console(HWND window) {
    WCHAR name[80];
    if (!window || !GetClassNameW(window, name, 80)) return FALSE;
    return lstrcmpW(name, L"ConsoleWindowClass") == 0;
}

static BOOL modifiers_down(void) {
    return (GetAsyncKeyState(VK_SHIFT) & 0x8000) ||
           (GetAsyncKeyState(VK_CONTROL) & 0x8000) ||
           (GetAsyncKeyState(VK_MENU) & 0x8000) ||
           (GetAsyncKeyState(VK_LWIN) & 0x8000) ||
           (GetAsyncKeyState(VK_RWIN) & 0x8000) ||
           (GetAsyncKeyState(VK_F8) & 0x8000) ||
           (GetAsyncKeyState('V') & 0x8000);
}

static BOOL wait_for_release(HWND target) {
    DWORD started = GetTickCount();
    while (modifiers_down()) {
        if (GetForegroundWindow() != target ||
            GetTickCount() - started > 3000u) return FALSE;
        Sleep(10);
    }
    return GetForegroundWindow() == target;
}

static BOOL read_clipboard(void) {
    HGLOBAL handle;
    const WCHAR *source;
    SIZE_T capacity, length;
    DWORD sequence;
    int attempt;

    /* Do not poll or read the clipboard outside a user-triggered paste. */
    for (attempt = 0; attempt < 12; ++attempt) {
        if (OpenClipboard(main_window)) break;
        Sleep(15);
    }
    if (attempt == 12) {
        warning(L"Буфер обмена занят. Подожди немного и нажми F8 ещё раз.");
        return FALSE;
    }
    sequence = GetClipboardSequenceNumber();
    if (have_clipboard && sequence == clipboard_sequence) {
        CloseClipboard();
        return TRUE;
    }
    if (!IsClipboardFormatAvailable(CF_UNICODETEXT) ||
        !(handle = GetClipboardData(CF_UNICODETEXT))) {
        CloseClipboard();
        warning(L"В буфере нет текста. Сначала скопируй команду.");
        return FALSE;
    }
    capacity = GlobalSize(handle) / sizeof(WCHAR);
    source = (const WCHAR *)GlobalLock(handle);
    if (!source || !capacity) {
        if (source) GlobalUnlock(handle);
        CloseClipboard();
        warning(L"Не удалось прочитать текст из буфера обмена.");
        return FALSE;
    }
    length = 0;
    while (length < capacity && source[length]) ++length;
    if (length >= capacity || length >= CAPACITY) {
        GlobalUnlock(handle);
        CloseClipboard();
        warning(L"Текст слишком большой. Копируй команды небольшими блоками.");
        return FALSE;
    }
    for (SIZE_T i = 0; i <= length; ++i) clipboard_text[i] = source[i];
    GlobalUnlock(handle);
    sequence = GetClipboardSequenceNumber(); /* include delayed rendering */
    CloseClipboard();
    text_length = length;
    position = 0;
    clipboard_sequence = sequence;
    have_clipboard = TRUE;
    return TRUE;
}

static void invalidate_queue(void) {
    /* Do not offer to retype a partially inserted line by accident. */
    position = text_length;
}

static void paste_next_line(void) {
    HWND target = GetForegroundWindow();
    SIZE_T start, end, next, count, i;
    INPUT events[BATCH_CHARS * 2];

    if (!is_console(target)) {
        status(L"Переключись в обычное окно CMD и нажми F8.");
        MessageBeep(0);
        return;
    }
    if (!wait_for_release(target)) return;
    if (!read_clipboard()) return;
    start = position;
    while (start < text_length &&
           (clipboard_text[start] == '\r' || clipboard_text[start] == '\n')) ++start;
    if (start >= text_length) {
        info(L"Все строки из этого буфера уже вставлены.\n\n"
             L"Скопируй новую команду. Для повтора того же текста скопируй его заново.");
        return;
    }
    end = start;
    while (end < text_length && clipboard_text[end] != '\r' &&
           clipboard_text[end] != '\n') ++end;
    if (end - start > LINE_LIMIT) {
        warning(L"Строка длиннее 8191 символа. Она не будет вставлена.");
        return;
    }
    for (i = start; i < end; ++i) {
        WCHAR ch = clipboard_text[i];
        if ((ch < 32 && ch != '\t') || ch == 127) {
            warning(L"В строке есть управляющие символы.\n"
                    L"Для безопасности вставка отменена.");
            return;
        }
    }
    if (GetForegroundWindow() != target) return;
    for (i = start; i < end;) {
        UINT sent;
        if (GetForegroundWindow() != target ||
            (GetAsyncKeyState(VK_ESCAPE) & 0x8000) || modifiers_down()) {
            invalidate_queue();
            warning(L"Вставка остановлена: сменилось окно или нажата клавиша.\n\n"
                    L"Часть строки могла уже вставиться. Проверь CMD; не нажимай Enter.\n"
                    L"Для повторной попытки очисти строку клавишей Esc и скопируй текст заново.");
            return;
        }
        count = end - i;
        if (count > BATCH_CHARS) count = BATCH_CHARS;
        memset(events, 0, sizeof(events));
        for (SIZE_T j = 0; j < count; ++j) {
            WCHAR ch = clipboard_text[i + j];
            if (ch == '\t') ch = ' '; /* never trigger shell completion */
            events[j * 2].type = INPUT_KEYBOARD;
            events[j * 2].ki.wScan = ch;
            events[j * 2].ki.dwFlags = KEYEVENTF_UNICODE;
            events[j * 2 + 1] = events[j * 2];
            events[j * 2 + 1].ki.dwFlags |= KEYEVENTF_KEYUP;
        }
        sent = SendInput((UINT)(count * 2), events, (int)sizeof(INPUT));
        if (sent != count * 2) {
            invalidate_queue();
            warning(L"Windows не приняла весь ввод. Проверь строку в CMD.\n\n"
                    L"Обычная утилита не может вводить в окно с повышенными правами.\n"
                    L"Используй обычный CMD, без запуска от администратора.\n"
                    L"После исправления скопируй команду заново.");
            return;
        }
        i += count;
        Sleep(8);
    }
    next = end;
    while (next < text_length &&
           (clipboard_text[next] == '\r' || clipboard_text[next] == '\n')) ++next;
    position = next;
    status(next < text_length
        ? L"Строка вставлена. Проверь её и нажми Enter. Затем F8 для следующей."
        : L"Последняя строка вставлена. Проверь её и нажми Enter.");
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    switch (message) {
        case WM_HOTKEY:
            if (wparam == 1 || wparam == 2) paste_next_line();
            else if (wparam == 3) DestroyWindow(window);
            return 0;
        case WM_COMMAND:
            if ((wparam & 0xffffu) == 101) ShowWindow(window, 6); /* minimize */
            else if ((wparam & 0xffffu) == 102) DestroyWindow(window);
            return 0;
        case WM_CLOSE:
            DestroyWindow(window);
            return 0;
        case WM_DESTROY:
            if (f8_registered) UnregisterHotKey(window, 1);
            if (altv_registered) UnregisterHotKey(window, 2);
            if (exit_registered) UnregisterHotKey(window, 3);
            PostQuitMessage(0);
            return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

static HWND label(LPCWSTR text, int x, int y, int width, int height) {
    HWND result = CreateWindowExW(0, L"STATIC", text, 0x50000000u,
                                  x, y, width, height, main_window, NULL, instance, NULL);
    if (result) SendMessageW(result, WM_SETFONT, (WPARAM)GetStockObject(17), TRUE);
    return result;
}

static HWND button(LPCWSTR text, int x, int y, int width, int id) {
    HWND result = CreateWindowExW(0, L"BUTTON", text, 0x50010000u,
                                  x, y, width, 32, main_window,
                                  (HMENU)(ULONG_PTR)id, instance, NULL);
    if (result) SendMessageW(result, WM_SETFONT, (WPARAM)GetStockObject(17), TRUE);
    return result;
}

void entry(void) {
    WNDCLASSW wc;
    MSG message;
    HANDLE mutex;
    BOOL result;

    mutex = CreateMutexW(NULL, FALSE, L"Local\\CmdPaste_10_OneInstance");
    if (mutex && GetLastError() == 183) {
        info(L"CMD Paste уже запущена.\n\nF8 — вставить строку в CMD.\nCtrl+Alt+Q — выйти.");
        CloseHandle(mutex);
        ExitProcess(0);
    }
    instance = GetModuleHandleW(NULL);
    memset(&wc, 0, sizeof(wc));
    wc.lpfnWndProc = window_proc;
    wc.hInstance = instance;
    wc.hIcon = LoadIconW(NULL, (LPCWSTR)(ULONG_PTR)32512);
    wc.hCursor = LoadCursorW(NULL, (LPCWSTR)(ULONG_PTR)32512);
    wc.hbrBackground = (HBRUSH)(ULONG_PTR)16;
    wc.lpszClassName = L"CmdPasteNativeWindow10";
    if (!RegisterClassW(&wc)) ExitProcess(1);
    main_window = CreateWindowExW(0, wc.lpszClassName, L"CMD Paste — F8: вставить",
                                 0x00CA0000u, (int)0x80000000u, (int)0x80000000u,
                                 590, 310, NULL, NULL, instance, NULL);
    if (!main_window) ExitProcess(2);

    label(L"Вставка в CMD без Ctrl+V", 20, 18, 540, 25);
    label(L"1. Скопируй команду в браузере или Блокноте.\r\n"
          L"2. Alt+Tab: переключись в обычное окно CMD.\r\n"
          L"3. Нажми F8. Проверь вставленный текст и нажми Enter.\r\n"
          L"Несколько строк: повторяй F8 → Enter для каждой строки.",
          20, 52, 540, 82);
    label(L"Другой хоткей: Ctrl+Alt+V. Выход: Ctrl+Alt+Q.\r\n"
          L"Утилита не нажимает Enter. F8 занята, пока программа открыта.",
          20, 143, 540, 38);
    status_window = label(L"Готово. Переключись в CMD через Alt+Tab.", 20, 188, 540, 30);
    button(L"&Свернуть", 20, 227, 160, 101);
    button(L"&Выход", 390, 227, 160, 102);

    f8_registered = RegisterHotKey(main_window, 1, MOD_NOREPEAT, VK_F8);
    altv_registered = RegisterHotKey(main_window, 2, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 'V');
    exit_registered = RegisterHotKey(main_window, 3, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 'Q');
    if (!f8_registered && !altv_registered) {
        warning(L"Не удалось назначить клавиши: они заняты другой программой.");
        DestroyWindow(main_window);
    } else {
        if (!f8_registered) status(L"F8 занята другой программой. Используй Ctrl+Alt+V.");
        else if (!altv_registered) status(L"Ctrl+Alt+V занята другой программой. Используй F8.");
        ShowWindow(main_window, 5);
        UpdateWindow(main_window);
    }
    while ((result = GetMessageW(&message, NULL, 0, 0)) > 0) {
        if (!IsDialogMessageW(main_window, &message)) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
    memset(clipboard_text, 0, sizeof(clipboard_text));
    if (mutex) CloseHandle(mutex);
    ExitProcess(result == -1 ? 3 : 0);
}
