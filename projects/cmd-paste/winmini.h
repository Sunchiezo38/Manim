/* Minimal Win32 declarations. No third-party runtime is linked. */
#ifndef WINMINI_H
#define WINMINI_H

typedef int BOOL;
typedef unsigned int UINT;
typedef unsigned long DWORD;
typedef long LONG;
typedef unsigned short WORD;
typedef unsigned short WCHAR;
typedef __UINTPTR_TYPE__ ULONG_PTR;
typedef __UINTPTR_TYPE__ SIZE_T;
typedef __UINTPTR_TYPE__ WPARAM;
typedef __INTPTR_TYPE__ LPARAM;
typedef __INTPTR_TYPE__ LRESULT;
typedef void *HANDLE;
typedef HANDLE HWND;
typedef HANDLE HINSTANCE;
typedef HANDLE HICON;
typedef HANDLE HCURSOR;
typedef HANDLE HBRUSH;
typedef HANDLE HMENU;
typedef HANDLE HGLOBAL;
typedef const WCHAR *LPCWSTR;
#define API __declspec(dllimport)
#define WINAPI __stdcall
#define CALLBACK __stdcall
#ifndef NULL
#define NULL ((void *)0)
#endif
#define TRUE 1
#define FALSE 0

typedef struct { LONG x, y; } POINT;
typedef struct {
    HWND hwnd; UINT message; WPARAM wParam; LPARAM lParam;
    DWORD time; POINT pt; DWORD lPrivate;
} MSG;
typedef LRESULT (CALLBACK *WNDPROC)(HWND, UINT, WPARAM, LPARAM);
typedef struct {
    UINT style; WNDPROC lpfnWndProc; int cbClsExtra, cbWndExtra;
    HINSTANCE hInstance; HICON hIcon; HCURSOR hCursor; HBRUSH hbrBackground;
    LPCWSTR lpszMenuName; LPCWSTR lpszClassName;
} WNDCLASSW;
typedef struct {
    WORD wVk, wScan; DWORD dwFlags, time; ULONG_PTR dwExtraInfo;
} KEYBDINPUT;
typedef struct {
    LONG dx, dy; DWORD mouseData, dwFlags, time; ULONG_PTR dwExtraInfo;
} MOUSEINPUT;
typedef struct { DWORD uMsg; WORD wParamL, wParamH; } HARDWAREINPUT;
typedef struct {
    DWORD type;
    union { MOUSEINPUT mi; KEYBDINPUT ki; HARDWAREINPUT hi; };
} INPUT;

API void WINAPI ExitProcess(UINT);
API HINSTANCE WINAPI GetModuleHandleW(LPCWSTR);
API HANDLE WINAPI CreateMutexW(void *, BOOL, LPCWSTR);
API DWORD WINAPI GetLastError(void);
API BOOL WINAPI CloseHandle(HANDLE);
API void WINAPI Sleep(DWORD);
API DWORD WINAPI GetTickCount(void);
API void *WINAPI GlobalLock(HGLOBAL);
API BOOL WINAPI GlobalUnlock(HGLOBAL);
API SIZE_T WINAPI GlobalSize(HGLOBAL);
API int WINAPI lstrcmpW(LPCWSTR, LPCWSTR);
API BOOL WINAPI RegisterHotKey(HWND, int, UINT, UINT);
API BOOL WINAPI UnregisterHotKey(HWND, int);
API BOOL WINAPI GetMessageW(MSG *, HWND, UINT, UINT);
API BOOL WINAPI TranslateMessage(const MSG *);
API LRESULT WINAPI DispatchMessageW(const MSG *);
API BOOL WINAPI IsDialogMessageW(HWND, MSG *);
API HWND WINAPI GetForegroundWindow(void);
API BOOL WINAPI SetForegroundWindow(HWND);
API int WINAPI GetClassNameW(HWND, WCHAR *, int);
API short WINAPI GetAsyncKeyState(int);
API BOOL WINAPI OpenClipboard(HWND);
API BOOL WINAPI CloseClipboard(void);
API HGLOBAL WINAPI GetClipboardData(UINT);
API DWORD WINAPI GetClipboardSequenceNumber(void);
API BOOL WINAPI IsClipboardFormatAvailable(UINT);
API UINT WINAPI SendInput(UINT, INPUT *, int);
API int WINAPI MessageBoxW(HWND, LPCWSTR, LPCWSTR, UINT);
API BOOL WINAPI MessageBeep(UINT);
API WORD WINAPI RegisterClassW(const WNDCLASSW *);
API HWND WINAPI CreateWindowExW(DWORD, LPCWSTR, LPCWSTR, DWORD, int, int, int, int,
                                HWND, HMENU, HINSTANCE, void *);
API LRESULT WINAPI DefWindowProcW(HWND, UINT, WPARAM, LPARAM);
API BOOL WINAPI ShowWindow(HWND, int);
API BOOL WINAPI UpdateWindow(HWND);
API BOOL WINAPI DestroyWindow(HWND);
API void WINAPI PostQuitMessage(int);
API BOOL WINAPI SetWindowTextW(HWND, LPCWSTR);
API HICON WINAPI LoadIconW(HINSTANCE, LPCWSTR);
API HCURSOR WINAPI LoadCursorW(HINSTANCE, LPCWSTR);
API LRESULT WINAPI SendMessageW(HWND, UINT, WPARAM, LPARAM);
API HANDLE WINAPI GetStockObject(int);

#endif
