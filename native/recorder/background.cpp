// background.cpp - background mode of TS3Rec.asi, for test runs on a PC someone is using. It is on when the output
// folder holds background.txt as the game starts (the file is then deleted).
//
// - The game's windows are never activated and stay behind the others: SetForegroundWindow, SetActiveWindow,
//   BringWindowToTop and SetFocus on them do nothing, ShowWindow and SetWindowPos never activate nor raise them, new
//   top-level windows get WS_EX_NOACTIVATE. The game window gets "active" once (WM_ACTIVATEAPP, WM_ACTIVATE,
//   WM_SETFOCUS) and never "inactive"; GetForegroundWindow, GetActiveWindow, GetFocus, GetTopWindow and
//   WindowFromPoint (over the window) answer it, IsIconic says no.
// - The person's mouse and keyboard never reach the game: ClipCursor, SetCursorPos and SetCapture do nothing,
//   GetCursorPos answers a cursor of ours, GetCapture the capture the game asked for, GetAsyncKeyState, GetKeyState
//   and GetKeyboardState our keys, and the mouse messages the window gets from the real pointer are dropped in
//   PeekMessage. The first call of each of these is logged with the module that made it.
// - The test's input comes from input.txt in the output folder, one command a line, run in order on a thread of ours
//   and handed to the game thread through PeekMessage (coordinates in back buffer pixels, as in the shots: the
//   window's client area may be smaller, e.g. 3440x1392 for a 3440x1440 back buffer):
//     move x y | click x y [hold ms] | rclick x y | down vk | up vk | key vk | text <characters> | wait ms
//     activate      the window gets "active" again (WM_ACTIVATEAPP, WM_ACTIVATE, WM_SETFOCUS)
//     shot <name>   the next frame's back buffer as <name>.bmp in the output folder (IDirect3DDevice9::Present)
//     quit          ends the game at once (exit code 2021), without saving
// - Guard: should a game window still become the foreground window, the person's window gets the foreground back
//   and the game is ended.
// Every action is logged with "[bg]" in TS3Rec.log.
#include <windows.h>
#include <d3d9.h>
#include <intrin.h>
#include <stdio.h>
#include <limits.h>
#include <string.h>
#include <deque>
#include <string>
#include "MinHook.h"
#include "Background.h"

namespace ts3bg {
namespace {

LogFn Log;
char gDir[MAX_PATH];
bool gOn = false;
HWND gWnd = NULL;            // the game's main window, once shown
DWORD gWndThread = 0;
WNDPROC gPrevProc = NULL;
bool gUnicode = false;
HWND gUserWnd = NULL;        // the last foreground window that is not ours
POINT gCursor = {};          // our cursor, client coordinates
UINT gBackW = 0, gBackH = 0; // the back buffer's size, for the test's coordinates
bool gCaptured = false;      // the game asked for the capture
BYTE gKeys[256];             // our key states (0x80 = down)
CRITICAL_SECTION gLock;
std::deque<MSG> gQueue;      // messages for the game thread
std::deque<std::string> gCommands;
HANDLE gCommandEvent = NULL;
volatile LONG gShot = 0;     // 1: the next Present writes gShotName
char gShotName[MAX_PATH];
HANDLE gShotDone = NULL;

decltype(&SetForegroundWindow) oSetForegroundWindow;
decltype(&SetActiveWindow) oSetActiveWindow;
decltype(&BringWindowToTop) oBringWindowToTop;
decltype(&SetFocus) oSetFocus;
decltype(&ShowWindow) oShowWindow;
decltype(&SetWindowPos) oSetWindowPos;
decltype(&CreateWindowExA) oCreateWindowExA;
decltype(&CreateWindowExW) oCreateWindowExW;
decltype(&ClipCursor) oClipCursor;
decltype(&SetCursorPos) oSetCursorPos;
decltype(&GetCursorPos) oGetCursorPos;
decltype(&SetCapture) oSetCapture;
decltype(&GetForegroundWindow) oGetForegroundWindow;
decltype(&GetActiveWindow) oGetActiveWindow;
decltype(&GetFocus) oGetFocus;
decltype(&GetAsyncKeyState) oGetAsyncKeyState;
decltype(&GetKeyState) oGetKeyState;
decltype(&GetKeyboardState) oGetKeyboardState;
decltype(&PeekMessageA) oPeekMessageA;
decltype(&PeekMessageW) oPeekMessageW;
decltype(&WindowFromPoint) oWindowFromPoint;
decltype(&GetTopWindow) oGetTopWindow;
decltype(&GetCapture) oGetCapture;
decltype(&ReleaseCapture) oReleaseCapture;
decltype(&IsIconic) oIsIconic;
typedef IDirect3D9*(WINAPI* Create9Fn)(UINT);
typedef HRESULT(STDMETHODCALLTYPE* CreateDeviceFn)(IDirect3D9*, UINT, D3DDEVTYPE, HWND, DWORD,
                                                    D3DPRESENT_PARAMETERS*, IDirect3DDevice9**);
CreateDeviceFn oCreateDevice;
typedef HRESULT(STDMETHODCALLTYPE* PresentFn)(IDirect3DDevice9*, const RECT*, const RECT*, HWND, const RGNDATA*);
PresentFn oPresent;
typedef HRESULT(STDMETHODCALLTYPE* ChainPresentFn)(IDirect3DSwapChain9*, const RECT*, const RECT*, HWND,
                                                    const RGNDATA*, DWORD);
ChainPresentFn oChainPresent;
volatile LONG gPresents = 0, gChainPresents = 0;

// A console window answers the pid of the program attached to it: it is not the game's.
bool Ours(HWND h) {
    DWORD pid = 0;
    if (!h || !GetWindowThreadProcessId(h, &pid) || pid != GetCurrentProcessId()) return false;
    char cls[32] = {};
    GetClassNameA(h, cls, sizeof(cls));
    return strcmp(cls, "ConsoleWindowClass") != 0;
}

bool OurTopLevel(HWND h) { return Ours(h) && !(GetWindowLongA(h, GWL_STYLE) & WS_CHILD); }

void LogOnce(volatile LONG* flag, const char* what) {
    if (!InterlockedExchange(flag, 1)) Log("[bg] %s (ignored; logged once)", what);
}

// The first call of a query, with the module it came from: what the game asks about its window and input.
void FirstCall(volatile LONG* flag, const char* what, void* from) {
    if (InterlockedExchange(flag, 1)) return;
    HMODULE m = NULL;
    char name[MAX_PATH] = "?";
    if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           (LPCSTR)from, &m))
        GetModuleFileNameA(m, name, sizeof(name));
    const char* base = strrchr(name, '\\');
    Log("[bg] first %s from %s+0x%X", what, base ? base + 1 : name, (unsigned)((BYTE*)from - (BYTE*)m));
}
#define FIRST(what) do { static volatile LONG seen_; FirstCall(&seen_, what, _ReturnAddress()); } while (0)

// ---- activation and z-order ----

volatile LONG gSaidForeground, gSaidActive, gSaidTop, gSaidFocus, gSaidClip, gSaidCursor, gSaidCapture;

BOOL WINAPI HookSetForegroundWindow(HWND h) {
    if (!Ours(h)) return oSetForegroundWindow(h);
    LogOnce(&gSaidForeground, "SetForegroundWindow on a game window");
    return TRUE;
}

HWND WINAPI HookSetActiveWindow(HWND h) {
    if (!Ours(h)) return oSetActiveWindow(h);
    LogOnce(&gSaidActive, "SetActiveWindow on a game window");
    return gWnd ? gWnd : h;
}

BOOL WINAPI HookBringWindowToTop(HWND h) {
    if (!Ours(h)) return oBringWindowToTop(h);
    LogOnce(&gSaidTop, "BringWindowToTop on a game window");
    return TRUE;
}

HWND WINAPI HookSetFocus(HWND h) {
    if (!Ours(h)) return oSetFocus(h);
    LogOnce(&gSaidFocus, "SetFocus on a game window");
    return gWnd ? gWnd : h;
}

void SendBack(HWND h) {
    oSetWindowPos(h, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
}

BOOL WINAPI HookShowWindow(HWND h, int cmd) {
    if (!OurTopLevel(h)) return oShowWindow(h, cmd);
    int to = cmd;
    switch (cmd) {
        case SW_SHOWNORMAL: case SW_SHOW: case SW_RESTORE: case SW_SHOWDEFAULT: case SW_SHOWMAXIMIZED:
            to = SW_SHOWNOACTIVATE; break;
        case SW_SHOWMINIMIZED: case SW_MINIMIZE: case SW_FORCEMINIMIZE: to = SW_SHOWMINNOACTIVE; break;
        default: break;
    }
    BOOL r = oShowWindow(h, to);
    if (to != SW_HIDE) SendBack(h);
    return r;
}

BOOL WINAPI HookSetWindowPos(HWND h, HWND after, int x, int y, int cx, int cy, UINT flags) {
    if (OurTopLevel(h)) {
        flags |= SWP_NOACTIVATE;
        if (!(flags & SWP_NOZORDER)) after = HWND_BOTTOM;
    }
    return oSetWindowPos(h, after, x, y, cx, cy, flags);
}

DWORD Style(DWORD ex, DWORD style, HWND parent) {
    if (parent == HWND_MESSAGE || (style & WS_CHILD)) return ex;
    return (ex & ~(DWORD)WS_EX_TOPMOST) | WS_EX_NOACTIVATE;
}

HWND WINAPI HookCreateWindowExA(DWORD ex, LPCSTR cls, LPCSTR name, DWORD style, int x, int y, int w, int h,
                                HWND parent, HMENU menu, HINSTANCE inst, LPVOID param) {
    return oCreateWindowExA(Style(ex, style, parent), cls, name, style, x, y, w, h, parent, menu, inst, param);
}

HWND WINAPI HookCreateWindowExW(DWORD ex, LPCWSTR cls, LPCWSTR name, DWORD style, int x, int y, int w, int h,
                                HWND parent, HMENU menu, HINSTANCE inst, LPVOID param) {
    return oCreateWindowExW(Style(ex, style, parent), cls, name, style, x, y, w, h, parent, menu, inst, param);
}

HWND WINAPI HookGetForegroundWindow() {
    FIRST("GetForegroundWindow");
    return gWnd ? gWnd : oGetForegroundWindow();
}

HWND WINAPI HookGetActiveWindow() {
    FIRST("GetActiveWindow");
    return gWnd && GetCurrentThreadId() == gWndThread ? gWnd : oGetActiveWindow();
}

HWND WINAPI HookGetFocus() {
    FIRST("GetFocus");
    if (!gWnd || GetCurrentThreadId() != gWndThread) return oGetFocus();
    HWND f = oGetFocus();
    return f ? f : gWnd;
}

HWND WINAPI HookGetTopWindow(HWND h) {
    FIRST("GetTopWindow");
    return gWnd && !h ? gWnd : oGetTopWindow(h);
}

HWND WINAPI HookWindowFromPoint(POINT p) {
    FIRST("WindowFromPoint");
    RECT r;
    if (gWnd && GetWindowRect(gWnd, &r) && PtInRect(&r, p)) {
        HWND child = ChildWindowFromPointEx(gWnd, POINT{ p.x - r.left, p.y - r.top }, CWP_SKIPINVISIBLE);
        return child ? child : gWnd;
    }
    return oWindowFromPoint(p);
}

BOOL WINAPI HookIsIconic(HWND h) {
    FIRST("IsIconic");
    return Ours(h) ? FALSE : oIsIconic(h);
}

// ---- pointer and keys ----

BOOL WINAPI HookClipCursor(const RECT*) {
    LogOnce(&gSaidClip, "ClipCursor");
    return TRUE;
}

BOOL WINAPI HookSetCursorPos(int x, int y) {
    LogOnce(&gSaidCursor, "SetCursorPos");
    POINT p = { x, y };
    if (gWnd) ScreenToClient(gWnd, &p);
    gCursor = p;
    return TRUE;
}

BOOL WINAPI HookGetCursorPos(LPPOINT p) {
    FIRST("GetCursorPos");
    if (!gWnd || !p) return oGetCursorPos(p);
    *p = gCursor;
    ClientToScreen(gWnd, p);
    return TRUE;
}

HWND WINAPI HookSetCapture(HWND h) {
    if (!Ours(h)) return oSetCapture(h);
    LogOnce(&gSaidCapture, "SetCapture on a game window");
    HWND was = gCaptured ? gWnd : NULL;
    gCaptured = true;
    return was;
}

BOOL WINAPI HookReleaseCapture() {
    if (!gCaptured) return oReleaseCapture();
    gCaptured = false;
    return TRUE;
}

HWND WINAPI HookGetCapture() {
    FIRST("GetCapture");
    return gCaptured ? gWnd : oGetCapture();
}

SHORT WINAPI HookGetAsyncKeyState(int vk) {
    FIRST("GetAsyncKeyState");
    return (gKeys[vk & 0xFF] & 0x80) ? SHRT_MIN : 0;   // 0x8000
}

SHORT WINAPI HookGetKeyState(int vk) {
    FIRST("GetKeyState");
    return (gKeys[vk & 0xFF] & 0x80) ? (SHORT)-128 : 0;   // 0xFF80
}

BOOL WINAPI HookGetKeyboardState(PBYTE keys) {
    FIRST("GetKeyboardState");
    if (!keys) return FALSE;
    memcpy(keys, gKeys, 256);
    return TRUE;
}

// ---- messages ----

bool IsMouse(UINT m) {
    return (m >= WM_MOUSEFIRST && m <= WM_MOUSELAST) || (m >= WM_NCMOUSEMOVE && m <= WM_NCXBUTTONDBLCLK) ||
           (m >= WM_NCMOUSEHOVER && m <= WM_MOUSELEAVE) || m == WM_INPUT;
}

bool InRange(UINT m, UINT lo, UINT hi) { return (lo == 0 && hi == 0) || (m >= lo && m <= hi); }

template <class Fn>
BOOL Peek(Fn fn, LPMSG msg, HWND h, UINT lo, UINT hi, UINT remove) {
    if (gWnd && msg && GetCurrentThreadId() == gWndThread && (h == NULL || h == gWnd)) {
        EnterCriticalSection(&gLock);
        if (!gQueue.empty() && InRange(gQueue.front().message, lo, hi)) {
            *msg = gQueue.front();
            if (remove & PM_REMOVE) gQueue.pop_front();
            LeaveCriticalSection(&gLock);
            // TranslateMessage reads the thread's own key states: make them ours (Ctrl+C gives 0x03, as typed).
            if (msg->message >= WM_KEYFIRST && msg->message <= WM_KEYLAST) SetKeyboardState(gKeys);
            return TRUE;
        }
        LeaveCriticalSection(&gLock);
    }
    for (;;) {
        BOOL r = fn(msg, h, lo, hi, remove);
        if (!r || !gWnd || !msg || !IsMouse(msg->message)) return r;
        if (!(remove & PM_REMOVE)) { MSG drop; fn(&drop, msg->hwnd, msg->message, msg->message, PM_REMOVE); }
    }
}

BOOL WINAPI HookPeekMessageA(LPMSG m, HWND h, UINT lo, UINT hi, UINT r) { return Peek(oPeekMessageA, m, h, lo, hi, r); }
BOOL WINAPI HookPeekMessageW(LPMSG m, HWND h, UINT lo, UINT hi, UINT r) { return Peek(oPeekMessageW, m, h, lo, hi, r); }

LRESULT CALLBACK WindowProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    if (m == WM_MOUSEACTIVATE) return MA_NOACTIVATE;
    if ((m == WM_ACTIVATEAPP && !wp) || (m == WM_ACTIVATE && LOWORD(wp) == WA_INACTIVE) || m == WM_KILLFOCUS)
        return 0;
    return gUnicode ? CallWindowProcW(gPrevProc, h, m, wp, lp) : CallWindowProcA(gPrevProc, h, m, wp, lp);
}

void Post(UINT m, WPARAM wp, LPARAM lp) {
    MSG msg = {};
    msg.hwnd = gWnd; msg.message = m; msg.wParam = wp; msg.lParam = lp; msg.time = GetTickCount();
    msg.pt = gCursor;
    ClientToScreen(gWnd, &msg.pt);
    EnterCriticalSection(&gLock);
    gQueue.push_back(msg);
    LeaveCriticalSection(&gLock);
    PostMessageA(gWnd, WM_NULL, 0, 0);   // wakes a thread waiting for messages
}

WPARAM Buttons() {
    WPARAM b = 0;
    if (gKeys[VK_LBUTTON] & 0x80) b |= MK_LBUTTON;
    if (gKeys[VK_RBUTTON] & 0x80) b |= MK_RBUTTON;
    if (gKeys[VK_SHIFT] & 0x80) b |= MK_SHIFT;
    if (gKeys[VK_CONTROL] & 0x80) b |= MK_CONTROL;
    return b;
}

// Back buffer pixels to client coordinates.
POINT Client(int x, int y) {
    RECT r;
    GetClientRect(gWnd, &r);
    POINT p = { x, y };
    if (gBackW && gBackH && r.right > 0 && r.bottom > 0) {
        p.x = MulDiv(x, r.right, (int)gBackW);
        p.y = MulDiv(y, r.bottom, (int)gBackH);
    }
    return p;
}

void Move(int bx, int by) {
    POINT p = Client(bx, by);
    gCursor = p;
    Post(WM_MOUSEMOVE, Buttons(), MAKELPARAM(p.x, p.y));
}

void Button(int vk, UINT down, UINT up, int bx, int by, int hold) {
    Move(bx, by);
    int x = gCursor.x, y = gCursor.y;
    Sleep(50);
    gKeys[vk] = 0x80;
    Post(down, Buttons(), MAKELPARAM(x, y));
    Sleep(hold);
    gKeys[vk] = 0;
    Post(up, Buttons(), MAKELPARAM(x, y));
}

void Key(int vk, bool down) {
    vk &= 0xFF;
    UINT scan = MapVirtualKeyA((UINT)vk, MAPVK_VK_TO_VSC);
    LPARAM lp = 1 | ((LPARAM)scan << 16);
    if (!down) lp |= (LPARAM)0xC0000000;
    // the generic modifiers also set their left variants, as the keyboard does
    static const int kLeft[][2] = { { VK_SHIFT, VK_LSHIFT }, { VK_CONTROL, VK_LCONTROL }, { VK_MENU, VK_LMENU } };
    gKeys[vk] = down ? 0x80 : 0;
    for (const auto& k : kLeft)
        if (k[0] == vk) gKeys[k[1]] = gKeys[vk];
    Post(down ? WM_KEYDOWN : WM_KEYUP, (WPARAM)vk, lp);
}

void Activate(HWND h);

// One command of input.txt.
void Run(const std::string& line) {
    char cmd[16] = {};
    int a = 0, b = 0, c = 0;
    int got = sscanf_s(line.c_str(), "%15s %d %d %d", cmd, (unsigned)sizeof(cmd), &a, &b, &c);
    if (got < 1 || cmd[0] == '#') return;
    Log("[bg] input: %s", line.c_str());
    if (!strcmp(cmd, "quit")) {
        Log("[bg] quit: ending the game");
        TerminateProcess(GetCurrentProcess(), 2021);
    }
    if (!gWnd) { Log("[bg] no game window yet: ignored"); return; }
    if (!strcmp(cmd, "move") && got >= 3) Move(a, b);
    else if (!strcmp(cmd, "click") && got >= 3) Button(VK_LBUTTON, WM_LBUTTONDOWN, WM_LBUTTONUP, a, b, got >= 4 ? c : 120);
    else if (!strcmp(cmd, "rclick") && got >= 3) Button(VK_RBUTTON, WM_RBUTTONDOWN, WM_RBUTTONUP, a, b, got >= 4 ? c : 120);
    else if (!strcmp(cmd, "down") && got >= 2) Key(a, true);
    else if (!strcmp(cmd, "up") && got >= 2) Key(a, false);
    else if (!strcmp(cmd, "key") && got >= 2) { Key(a, true); Sleep(60); Key(a, false); }
    else if (!strcmp(cmd, "wait") && got >= 2) Sleep((DWORD)a);
    else if (!strcmp(cmd, "activate")) Activate(gWnd);
    else if (!strcmp(cmd, "text")) {
        size_t at = line.find("text") + 5;
        std::string text = at <= line.size() ? line.substr(at) : std::string();
        wchar_t wide[1024];
        int n = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), (int)text.size(), wide, 1024);
        for (int i = 0; i < n; ++i) { Post(WM_CHAR, (WPARAM)wide[i], 1); Sleep(20); }
    } else if (!strcmp(cmd, "shot") && got >= 1) {
        char name[MAX_PATH] = {};
        if (sscanf_s(line.c_str(), "%*s %259s", name, (unsigned)sizeof(name)) != 1) strcpy_s(name, "shot");
        _snprintf_s(gShotName, sizeof(gShotName), _TRUNCATE, "%s\\%s.bmp", gDir, name);
        ResetEvent(gShotDone);
        InterlockedExchange(&gShot, 1);
        if (WaitForSingleObject(gShotDone, 5000) != WAIT_OBJECT_0) {
            InterlockedExchange(&gShot, 0);
            Log("[bg] shot %s: no frame in 5 s", name);
        }
    } else {
        Log("[bg] unknown input: %s", line.c_str());
    }
}

DWORD WINAPI InputThread(LPVOID) {
    for (;;) {
        WaitForSingleObject(gCommandEvent, INFINITE);
        for (;;) {
            EnterCriticalSection(&gLock);
            if (gCommands.empty()) { LeaveCriticalSection(&gLock); break; }
            std::string line = gCommands.front();
            gCommands.pop_front();
            LeaveCriticalSection(&gLock);
            Run(line);
        }
    }
}

// ---- back buffer ----

void WriteShot(IDirect3DDevice9* dev) {
    IDirect3DSurface9 *back = NULL, *flat = NULL, *sys = NULL;
    D3DSURFACE_DESC d = {};
    HRESULT hr = dev->GetBackBuffer(0, 0, D3DBACKBUFFER_TYPE_MONO, &back);
    if (SUCCEEDED(hr)) hr = back->GetDesc(&d);
    if (SUCCEEDED(hr) && d.Format != D3DFMT_X8R8G8B8 && d.Format != D3DFMT_A8R8G8B8) hr = E_NOTIMPL;
    IDirect3DSurface9* src = back;
    if (SUCCEEDED(hr) && d.MultiSampleType != D3DMULTISAMPLE_NONE) {
        hr = dev->CreateRenderTarget(d.Width, d.Height, d.Format, D3DMULTISAMPLE_NONE, 0, FALSE, &flat, NULL);
        if (SUCCEEDED(hr)) hr = dev->StretchRect(back, NULL, flat, NULL, D3DTEXF_NONE);
        src = flat;
    }
    if (SUCCEEDED(hr)) hr = dev->CreateOffscreenPlainSurface(d.Width, d.Height, d.Format, D3DPOOL_SYSTEMMEM, &sys, NULL);
    if (SUCCEEDED(hr)) hr = dev->GetRenderTargetData(src, sys);
    D3DLOCKED_RECT lr = {};
    if (SUCCEEDED(hr)) hr = sys->LockRect(&lr, NULL, D3DLOCK_READONLY);
    if (SUCCEEDED(hr)) {
        char tmp[MAX_PATH]; _snprintf_s(tmp, sizeof(tmp), _TRUNCATE, "%s.tmp", gShotName);
        HANDLE f = CreateFileA(tmp, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        if (f != INVALID_HANDLE_VALUE) {
            DWORD row = d.Width * 4, n;
            BITMAPFILEHEADER fh = {};
            BITMAPINFOHEADER ih = {};
            fh.bfType = 0x4D42; fh.bfOffBits = sizeof(fh) + sizeof(ih); fh.bfSize = fh.bfOffBits + row * d.Height;
            ih.biSize = sizeof(ih); ih.biWidth = (LONG)d.Width; ih.biHeight = -(LONG)d.Height; ih.biPlanes = 1;
            ih.biBitCount = 32; ih.biCompression = BI_RGB;
            WriteFile(f, &fh, sizeof(fh), &n, NULL);
            WriteFile(f, &ih, sizeof(ih), &n, NULL);
            for (UINT y = 0; y < d.Height; ++y) WriteFile(f, (BYTE*)lr.pBits + y * lr.Pitch, row, &n, NULL);
            CloseHandle(f);
            MoveFileExA(tmp, gShotName, MOVEFILE_REPLACE_EXISTING);
            Log("[bg] shot %s (%ux%u)", gShotName, d.Width, d.Height);
        }
        sys->UnlockRect();
    } else {
        Log("[bg] shot failed: hr=0x%08X format %u samples %u", (unsigned)hr, (unsigned)d.Format,
            (unsigned)d.MultiSampleType);
    }
    if (sys) sys->Release();
    if (flat) flat->Release();
    if (back) back->Release();
}

HRESULT STDMETHODCALLTYPE HookPresent(IDirect3DDevice9* dev, const RECT* a, const RECT* b, HWND w, const RGNDATA* r) {
    FIRST("IDirect3DDevice9::Present");
    InterlockedIncrement(&gPresents);
    if (InterlockedExchange(&gShot, 0)) {
        WriteShot(dev);
        SetEvent(gShotDone);
    }
    return oPresent(dev, a, b, w, r);
}

HRESULT STDMETHODCALLTYPE HookChainPresent(IDirect3DSwapChain9* sc, const RECT* a, const RECT* b, HWND w,
                                           const RGNDATA* r, DWORD flags) {
    FIRST("IDirect3DSwapChain9::Present");
    InterlockedIncrement(&gChainPresents);
    if (InterlockedExchange(&gShot, 0)) {
        IDirect3DDevice9* dev = NULL;
        if (SUCCEEDED(sc->GetDevice(&dev))) { WriteShot(dev); dev->Release(); }
        SetEvent(gShotDone);
    }
    return oChainPresent(sc, a, b, w, r, flags);
}

HRESULT STDMETHODCALLTYPE HookCreateDevice(IDirect3D9* d3d, UINT adapter, D3DDEVTYPE type, HWND focus, DWORD flags,
                                           D3DPRESENT_PARAMETERS* pp, IDirect3DDevice9** out) {
    HRESULT hr = oCreateDevice(d3d, adapter, type, focus, flags, pp, out);
    if (SUCCEEDED(hr) && pp) {
        gBackW = pp->BackBufferWidth;
        gBackH = pp->BackBufferHeight;
        Log("[bg] device %ux%u%s", gBackW, gBackH, pp->Windowed ? " windowed" : " fullscreen");
    }
    if (SUCCEEDED(hr) && out && *out && !oPresent) {
        void* present = (*(void***)*out)[17];
        if (MH_CreateHook(present, (void*)HookPresent, (void**)&oPresent) == MH_OK && MH_EnableHook(present) == MH_OK)
            Log("[bg] Present hooked (device %p)", (void*)*out);
        else
            Log("[bg] Present hook failed: no shots");
        IDirect3DSwapChain9* sc = NULL;
        if (SUCCEEDED((*out)->GetSwapChain(0, &sc))) {
            void* chain = (*(void***)sc)[3];
            if (chain != present && MH_CreateHook(chain, (void*)HookChainPresent, (void**)&oChainPresent) == MH_OK &&
                MH_EnableHook(chain) == MH_OK)
                Log("[bg] swap chain Present hooked");
            sc->Release();
        }
    }
    return hr;
}

// IDirect3D9::CreateDevice is the same function for every IDirect3D9 of d3d9.dll: hooked through one of ours, as the
// game may hold its own from before the recorder started.
void HookCreateDeviceOf(IDirect3D9* d3d) {
    void* create = (*(void***)d3d)[16];
    if (MH_CreateHook(create, (void*)HookCreateDevice, (void**)&oCreateDevice) == MH_OK &&
        MH_EnableHook(create) == MH_OK)
        Log("[bg] CreateDevice hooked");
    else
        Log("[bg] CreateDevice hook failed: no shots");
}

// ---- the game window and the guard ----

BOOL CALLBACK FindMain(HWND h, LPARAM lp) {
    if (!OurTopLevel(h) || !IsWindowVisible(h)) return TRUE;
    RECT r;
    GetClientRect(h, &r);
    HWND* best = (HWND*)lp;
    RECT b = {};
    if (*best) GetClientRect(*best, &b);
    if (r.right >= 200 && r.bottom >= 200 && r.right * r.bottom > b.right * b.bottom) *best = h;
    return TRUE;
}

void Activate(HWND h) {
    DWORD_PTR res;
    SendMessageTimeoutA(h, WM_ACTIVATEAPP, TRUE, 0, SMTO_ABORTIFHUNG, 2000, &res);
    SendMessageTimeoutA(h, WM_ACTIVATE, WA_ACTIVE, 0, SMTO_ABORTIFHUNG, 2000, &res);
    SendMessageTimeoutA(h, WM_SETFOCUS, 0, 0, SMTO_ABORTIFHUNG, 2000, &res);
}

void TakeWindow(HWND h) {
    char cls[128] = {};
    GetClassNameA(h, cls, sizeof(cls));
    RECT r;
    GetClientRect(h, &r);
    gUnicode = IsWindowUnicode(h) != 0;
    gCursor.x = r.right / 2; gCursor.y = r.bottom / 2;
    gWndThread = GetWindowThreadProcessId(h, NULL);
    gPrevProc = gUnicode ? (WNDPROC)SetWindowLongPtrW(h, GWLP_WNDPROC, (LONG_PTR)WindowProc)
                         : (WNDPROC)SetWindowLongPtrA(h, GWLP_WNDPROC, (LONG_PTR)WindowProc);
    gWnd = h;
    SendBack(h);
    Activate(h);
    Log("[bg] game window %p class %s %ldx%ld%s", (void*)h, cls, r.right, r.bottom, gUnicode ? " unicode" : "");
}

void TakeInput() {
    char path[MAX_PATH]; _snprintf_s(path, sizeof(path), _TRUNCATE, "%s\\input.txt", gDir);
    HANDLE h = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL,
                           OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return;
    static char text[64 * 1024];
    DWORD n = 0;
    BOOL ok = ReadFile(h, text, sizeof(text) - 1, &n, NULL);
    CloseHandle(h);
    DeleteFileA(path);
    text[ok ? n : 0] = 0;
    EnterCriticalSection(&gLock);
    for (char* line = strtok(text, "\r\n"); line; line = strtok(NULL, "\r\n")) gCommands.push_back(line);
    LeaveCriticalSection(&gLock);
    SetEvent(gCommandEvent);
}

template <class T>
bool Hook(const char* module, const char* name, void* detour, T* original) {
    void* target = (void*)GetProcAddress(GetModuleHandleA(module), name);
    MH_STATUS s = target ? MH_CreateHook(target, detour, (void**)original) : MH_ERROR_FUNCTION_NOT_FOUND;
    if (s == MH_OK) s = MH_EnableHook(target);
    if (s != MH_OK) Log("[bg] hook %s!%s failed: %s", module, name, MH_StatusToString(s));
    return s == MH_OK;
}

}  // namespace

bool Start(const char* dir, LogFn log) {
    Log = log;
    _snprintf_s(gDir, sizeof(gDir), _TRUNCATE, "%s", dir);
    char path[MAX_PATH]; _snprintf_s(path, sizeof(path), _TRUNCATE, "%s\\background.txt", dir);
    if (!DeleteFileA(path)) return false;
    InitializeCriticalSection(&gLock);
    gCommandEvent = CreateEventA(NULL, FALSE, FALSE, NULL);
    gShotDone = CreateEventA(NULL, TRUE, FALSE, NULL);
    LoadLibraryA("user32.dll");
    bool ok = Hook("user32.dll", "SetForegroundWindow", (void*)HookSetForegroundWindow, &oSetForegroundWindow) &&
              Hook("user32.dll", "SetActiveWindow", (void*)HookSetActiveWindow, &oSetActiveWindow) &&
              Hook("user32.dll", "BringWindowToTop", (void*)HookBringWindowToTop, &oBringWindowToTop) &&
              Hook("user32.dll", "SetFocus", (void*)HookSetFocus, &oSetFocus) &&
              Hook("user32.dll", "ShowWindow", (void*)HookShowWindow, &oShowWindow) &&
              Hook("user32.dll", "SetWindowPos", (void*)HookSetWindowPos, &oSetWindowPos) &&
              Hook("user32.dll", "CreateWindowExA", (void*)HookCreateWindowExA, &oCreateWindowExA) &&
              Hook("user32.dll", "CreateWindowExW", (void*)HookCreateWindowExW, &oCreateWindowExW) &&
              Hook("user32.dll", "ClipCursor", (void*)HookClipCursor, &oClipCursor) &&
              Hook("user32.dll", "SetCursorPos", (void*)HookSetCursorPos, &oSetCursorPos) &&
              Hook("user32.dll", "GetCursorPos", (void*)HookGetCursorPos, &oGetCursorPos) &&
              Hook("user32.dll", "SetCapture", (void*)HookSetCapture, &oSetCapture) &&
              Hook("user32.dll", "GetForegroundWindow", (void*)HookGetForegroundWindow, &oGetForegroundWindow) &&
              Hook("user32.dll", "GetActiveWindow", (void*)HookGetActiveWindow, &oGetActiveWindow) &&
              Hook("user32.dll", "GetFocus", (void*)HookGetFocus, &oGetFocus) &&
              Hook("user32.dll", "GetAsyncKeyState", (void*)HookGetAsyncKeyState, &oGetAsyncKeyState) &&
              Hook("user32.dll", "GetKeyState", (void*)HookGetKeyState, &oGetKeyState) &&
              Hook("user32.dll", "GetKeyboardState", (void*)HookGetKeyboardState, &oGetKeyboardState) &&
              Hook("user32.dll", "PeekMessageA", (void*)HookPeekMessageA, &oPeekMessageA) &&
              Hook("user32.dll", "PeekMessageW", (void*)HookPeekMessageW, &oPeekMessageW) &&
              Hook("user32.dll", "WindowFromPoint", (void*)HookWindowFromPoint, &oWindowFromPoint) &&
              Hook("user32.dll", "GetTopWindow", (void*)HookGetTopWindow, &oGetTopWindow) &&
              Hook("user32.dll", "GetCapture", (void*)HookGetCapture, &oGetCapture) &&
              Hook("user32.dll", "ReleaseCapture", (void*)HookReleaseCapture, &oReleaseCapture) &&
              Hook("user32.dll", "IsIconic", (void*)HookIsIconic, &oIsIconic);
    if (!ok) {
        // half a background mode would fight the person at the PC: end the game before it shows a window
        Log("[bg] background mode incomplete: ending the game");
        TerminateProcess(GetCurrentProcess(), 2022);
    }
    Create9Fn create9 = GetModuleHandleA("d3d9.dll")
                            ? (Create9Fn)GetProcAddress(GetModuleHandleA("d3d9.dll"), "Direct3DCreate9") : NULL;
    IDirect3D9* d3d = create9 ? create9(D3D_SDK_VERSION) : NULL;
    if (d3d) { HookCreateDeviceOf(d3d); d3d->Release(); }
    else Log("[bg] no Direct3D 9: no shots");
    HANDLE t = CreateThread(NULL, 0, InputThread, NULL, 0, NULL);
    if (t) CloseHandle(t);
    gOn = true;
    Log("[bg] background mode on: input.txt in %s", gDir);
    return true;
}

void Tick() {
    if (!gOn) return;
    HWND fg = oGetForegroundWindow();
    if (Ours(fg)) {
        Log("[bg] a game window took the foreground: giving it back and ending the game");
        if (gUserWnd && IsWindow(gUserWnd)) oSetForegroundWindow(gUserWnd);
        TerminateProcess(GetCurrentProcess(), 2023);
    }
    if (fg) gUserWnd = fg;
    if (!gWnd) {
        HWND best = NULL;
        EnumWindows(FindMain, (LPARAM)&best);
        if (best) TakeWindow(best);
    }
    TakeInput();
    static DWORD last = GetTickCount();
    if (GetTickCount() - last >= 30000) {
        last = GetTickCount();
        Log("[bg] presents in the last 30 s: device %ld, swap chain %ld", InterlockedExchange(&gPresents, 0),
            InterlockedExchange(&gChainPresents, 0));
    }
}

}  // namespace ts3bg
