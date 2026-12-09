// Native Windows WebView2 host. Backend children are owned by a kill-on-close job.
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define NOMINMAX
#include <windows.h>
#include <winhttp.h>
#include <shlobj.h>
#include <shobjidl.h>
#include <shellapi.h>
#include <string>
#include <vector>
#include <cctype>
#include <cstdlib>
#include "WebView2.h"

static HWND windowHandle = nullptr;
static HANDLE childJob = nullptr, outputPipe = nullptr, readerThread = nullptr, singleton = nullptr;
static PROCESS_INFORMATION backend = {};
static ICoreWebView2Controller* controller = nullptr;
static ICoreWebView2* view = nullptr;
static std::wstring root, dataDirectory, baseURL;
static INTERNET_PORT port = 0;
static volatile LONG closing = 0;
static const UINT READY = WM_APP + 1, BACKEND_EXIT = WM_APP + 2;

static std::wstring utf16(const std::string& text) {
    int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(), (int)text.size(), nullptr, 0);
    if (!count) return L"";
    std::wstring out(count, L'\0');
    MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(), (int)text.size(), &out[0], count);
    return out;
}

static std::wstring quote(const std::wstring& value) {
    std::wstring out = L"\"";
    for (wchar_t c : value) {
        if (c == L'\\' || c == L'"') out += L'\\';
        if (c < 32 || c == 0x2028 || c == 0x2029) {
            wchar_t escape[8];
            swprintf(escape, 8, L"\\u%04x", (unsigned)c);
            out += escape;
        } else out += c;
    }
    return out + L"\"";
}

static std::wstring argument(const std::wstring& value) {
    std::wstring out = L"\"";
    size_t slashes = 0;
    for (wchar_t c : value) {
        if (c == L'\\') { ++slashes; continue; }
        out.append(c == L'"' ? slashes * 2 + 1 : slashes, L'\\');
        slashes = 0;
        out += c;
    }
    out.append(slashes * 2, L'\\');
    return out + L"\"";
}

static void fail(const std::wstring& message) {
    if (!InterlockedCompareExchange(&closing, 0, 0)) {
        MessageBoxW(windowHandle, message.c_str(), L"Offline AI", MB_OK | MB_ICONERROR);
        PostMessageW(windowHandle, WM_CLOSE, 0, 0);
    }
}

static bool localURL(const std::wstring& uri) {
    return !baseURL.empty() && (uri == baseURL || uri.rfind(baseURL + L"/", 0) == 0);
}

static std::string request(const wchar_t* method, const wchar_t* path, const std::string& token = "") {
    std::string result;
    if (!port) return result;
    HINTERNET session = WinHttpOpen(L"OfflineAI/1.2", WINHTTP_ACCESS_TYPE_NO_PROXY, nullptr, nullptr, 0);
    if (!session) return result;
    WinHttpSetTimeouts(session, 2000, 2000, 2000, 3000);
    HINTERNET connection = WinHttpConnect(session, L"127.0.0.1", port, 0);
    HINTERNET call = connection ? WinHttpOpenRequest(connection, method, path, nullptr, nullptr, nullptr, 0) : nullptr;
    bool post = wcscmp(method, L"POST") == 0;
    std::wstring headers = L"Content-Type: application/json\r\n";
    if (!token.empty()) headers += L"X-Local-Token: " + utf16(token) + L"\r\n";
    if (call && WinHttpSendRequest(call, headers.c_str(), (DWORD)-1,
            post ? (LPVOID)"{}" : nullptr, post ? 2 : 0, post ? 2 : 0, 0) &&
            WinHttpReceiveResponse(call, nullptr)) {
        DWORD status = 0, size = sizeof(status);
        WinHttpQueryHeaders(call, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, nullptr, &status, &size, nullptr);
        if (status == 200) {
            char buffer[4096];
            DWORD read = 0;
            while (result.size() < 65536 && WinHttpReadData(call, buffer, sizeof(buffer), &read) && read)
                result.append(buffer, read);
        }
    }
    if (call) WinHttpCloseHandle(call);
    if (connection) WinHttpCloseHandle(connection);
    WinHttpCloseHandle(session);
    return result;
}

static std::string tokenFromBootstrap(const std::string& json) {
    size_t at = json.find("\"token\"");
    if (at == std::string::npos) return "";
    at = json.find(':', at);
    at = json.find('"', at + 1);
    if (at == std::string::npos) return "";
    size_t end = json.find('"', at + 1);
    if (end == std::string::npos || end - at > 128) return "";
    std::string value = json.substr(at + 1, end - at - 1);
    for (char c : value)
        if (!(isalnum((unsigned char)c) || c == '-' || c == '_')) return "";
    return value;
}

#define CALLBACK_BASE(interfaceType, iidText) \
    ULONG refs = 1; \
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override { \
        if (!out) return E_POINTER; *out = nullptr; \
        IID own; CLSIDFromString(iidText, &own); \
        if (IsEqualIID(iid, IID_IUnknown) || IsEqualIID(iid, own)) { \
            *out = static_cast<interfaceType*>(this); AddRef(); return S_OK; \
        } return E_NOINTERFACE; \
    } \
    ULONG STDMETHODCALLTYPE AddRef() override { return InterlockedIncrement((LONG*)&refs); } \
    ULONG STDMETHODCALLTYPE Release() override { ULONG n = InterlockedDecrement((LONG*)&refs); if (!n) delete this; return n; }

class Navigation : public ICoreWebView2NavigationStartingEventHandler {
public:
    CALLBACK_BASE(ICoreWebView2NavigationStartingEventHandler, L"{9adbe429-f36d-432b-9ddc-f8881fbd76e3}")
    HRESULT STDMETHODCALLTYPE Invoke(ICoreWebView2*, ICoreWebView2NavigationStartingEventArgs* args) override {
        LPWSTR raw = nullptr;
        args->get_Uri(&raw);
        std::wstring uri = raw ? raw : L"";
        CoTaskMemFree(raw);
        if (!localURL(uri) && uri != L"about:blank" && uri.rfind(L"blob:" + baseURL + L"/", 0) != 0) {
            args->put_Cancel(TRUE);
            BOOL user = FALSE; args->get_IsUserInitiated(&user);
            if (user && (uri.rfind(L"https://", 0) == 0 || uri.rfind(L"http://", 0) == 0))
                ShellExecuteW(windowHandle, L"open", uri.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
        }
        return S_OK;
    }
};

class NewWindow : public ICoreWebView2NewWindowRequestedEventHandler {
public:
    CALLBACK_BASE(ICoreWebView2NewWindowRequestedEventHandler, L"{d4c185fe-c81c-4989-97af-2d3fa7ab5651}")
    HRESULT STDMETHODCALLTYPE Invoke(ICoreWebView2*, ICoreWebView2NewWindowRequestedEventArgs* args) override {
        LPWSTR raw = nullptr; BOOL user = FALSE;
        args->get_Uri(&raw); args->get_IsUserInitiated(&user); args->put_Handled(TRUE);
        std::wstring uri = raw ? raw : L"";
        CoTaskMemFree(raw);
        if (user && (uri.rfind(L"https://", 0) == 0 || uri.rfind(L"http://", 0) == 0))
            ShellExecuteW(windowHandle, L"open", uri.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
        return S_OK;
    }
};

class Permission : public ICoreWebView2PermissionRequestedEventHandler {
public:
    CALLBACK_BASE(ICoreWebView2PermissionRequestedEventHandler, L"{15e1c6a3-c72a-4df3-91d7-d097fbec6bfd}")
    HRESULT STDMETHODCALLTYPE Invoke(ICoreWebView2*, ICoreWebView2PermissionRequestedEventArgs* args) override {
        LPWSTR raw = nullptr; BOOL user = FALSE;
        COREWEBVIEW2_PERMISSION_KIND kind;
        args->get_Uri(&raw); args->get_IsUserInitiated(&user); args->get_PermissionKind(&kind);
        bool local = localURL(raw ? raw : L"");
        CoTaskMemFree(raw);
        auto state = COREWEBVIEW2_PERMISSION_STATE_DENY;
        if (local && user && kind == COREWEBVIEW2_PERMISSION_KIND_MICROPHONE) {
            if (MessageBoxW(windowHandle, L"Allow microphone input for local dictation? Audio is processed on this computer.",
                            L"Offline AI", MB_YESNO | MB_ICONQUESTION) == IDYES)
                state = COREWEBVIEW2_PERMISSION_STATE_ALLOW;
        } else if (local && kind == COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ) {
            state = COREWEBVIEW2_PERMISSION_STATE_DEFAULT;
        }
        args->put_State(state);
        return S_OK;
    }
};

static std::wstring choosePath(bool folder) {
    IFileOpenDialog* dialog = nullptr;
    if (FAILED(CoCreateInstance(CLSID_FileOpenDialog, nullptr, CLSCTX_INPROC_SERVER,
                               IID_IFileOpenDialog, (void**)&dialog))) return L"";
    DWORD options = 0;
    dialog->GetOptions(&options);
    dialog->SetOptions(options | FOS_FORCEFILESYSTEM | (folder ? FOS_PICKFOLDERS : FOS_FILEMUSTEXIST));
    std::wstring result;
    if (SUCCEEDED(dialog->Show(windowHandle))) {
        IShellItem* item = nullptr;
        if (SUCCEEDED(dialog->GetResult(&item))) {
            LPWSTR path = nullptr;
            if (SUCCEEDED(item->GetDisplayName(SIGDN_FILESYSPATH, &path))) {
                result = path;
                CoTaskMemFree(path);
            }
            item->Release();
        }
    }
    dialog->Release();
    return result;
}

class WebMessage : public ICoreWebView2WebMessageReceivedEventHandler {
public:
    CALLBACK_BASE(ICoreWebView2WebMessageReceivedEventHandler, L"{57213f19-00e6-49fa-8e07-898ea01ecbd2}")
    HRESULT STDMETHODCALLTYPE Invoke(ICoreWebView2* sender, ICoreWebView2WebMessageReceivedEventArgs* args) override {
        LPWSTR origin = nullptr, raw = nullptr;
        args->get_Source(&origin);
        bool allowed = localURL(origin ? origin : L"");
        CoTaskMemFree(origin);
        if (!allowed || FAILED(args->TryGetWebMessageAsString(&raw))) return S_OK;
        std::wstring text = raw ? raw : L"";
        CoTaskMemFree(raw);
        // Wire format contains only a numeric request ID and one fixed action name.
        size_t separator = text.find(L':');
        if (separator == std::wstring::npos || separator > 8) return S_OK;
        std::wstring id = text.substr(0, separator);
        for (wchar_t c : id) if (c < L'0' || c > L'9') return S_OK;
        if (id.empty()) return S_OK;
        std::wstring action = text.substr(separator + 1), path;
        if (action == L"choose_file" || action == L"choose_folder") path = choosePath(action == L"choose_folder");
        else return S_OK;
        std::wstring script = L"window.__offlineResolve(" + id + L"," + quote(path) + L")";
        sender->ExecuteScript(script.c_str(), nullptr);
        return S_OK;
    }
};

class ScriptReady : public ICoreWebView2AddScriptToExecuteOnDocumentCreatedCompletedHandler {
public:
    CALLBACK_BASE(ICoreWebView2AddScriptToExecuteOnDocumentCreatedCompletedHandler, L"{b99369f3-9b11-47b5-bc6f-8e7895fcea17}")
    HRESULT STDMETHODCALLTYPE Invoke(HRESULT result, LPCWSTR) override {
        if (FAILED(result)) fail(L"Could not initialize the desktop bridge.");
        else if (!closing && view) view->Navigate(baseURL.c_str());
        return S_OK;
    }
};

class ControllerReady : public ICoreWebView2CreateCoreWebView2ControllerCompletedHandler {
public:
    CALLBACK_BASE(ICoreWebView2CreateCoreWebView2ControllerCompletedHandler, L"{6c4819f3-c9b7-4260-8127-c9f5bde7f68c}")
    HRESULT STDMETHODCALLTYPE Invoke(HRESULT result, ICoreWebView2Controller* created) override {
        if (FAILED(result) || !created) { fail(L"Could not create the app window."); return S_OK; }
        if (closing) return S_OK;
        controller = created; controller->AddRef();
        controller->get_CoreWebView2(&view);
        if (!view) { fail(L"WebView2 could not initialize."); return S_OK; }
        RECT bounds; GetClientRect(windowHandle, &bounds); controller->put_Bounds(bounds);
        ICoreWebView2Settings* settings = nullptr;
        if (SUCCEEDED(view->get_Settings(&settings))) {
            settings->put_IsStatusBarEnabled(FALSE);
            settings->put_AreDevToolsEnabled(FALSE);
            settings->Release();
        }
        EventRegistrationToken token;
        auto navigation = new Navigation();
        HRESULT a = view->add_NavigationStarting(navigation, &token); navigation->Release();
        auto newWindow = new NewWindow();
        HRESULT b = view->add_NewWindowRequested(newWindow, &token); newWindow->Release();
        auto permission = new Permission();
        HRESULT c = view->add_PermissionRequested(permission, &token); permission->Release();
        auto message = new WebMessage();
        HRESULT d = view->add_WebMessageReceived(message, &token); message->Release();
        if (FAILED(a) || FAILED(b) || FAILED(c) || FAILED(d)) { fail(L"Could not install the app's navigation controls."); return S_OK; }
        const wchar_t* script = LR"JS((() => {
          const waiting = new Map(); let next = 0;
          window.__offlineResolve = (id, value) => { const done=waiting.get(id); if(done){waiting.delete(id);done(value);} };
          window.offlineAIDesktop = Object.freeze({ nativeVoice:false,
            postMessage:({action})=>new Promise((resolve,reject)=>{
              if(!['choose_file','choose_folder'].includes(action)){reject(new Error('Unknown native action'));return;}
              const id=++next; waiting.set(id,resolve); chrome.webview.postMessage(id+':'+action);
            }) });
        })();)JS";
        auto ready = new ScriptReady();
        result = view->AddScriptToExecuteOnDocumentCreated(script, ready); ready->Release();
        if (FAILED(result)) fail(L"Could not initialize desktop controls.");
        return S_OK;
    }
};

class EnvironmentReady : public ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler {
public:
    CALLBACK_BASE(ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler, L"{4e8a3389-c9d8-4bd2-b6b5-124fee6cc14d}")
    HRESULT STDMETHODCALLTYPE Invoke(HRESULT result, ICoreWebView2Environment* environment) override {
        if (FAILED(result) || !environment) {
            fail(L"Microsoft Edge WebView2 Runtime is required. Run the offline WebView2 installer in the prerequisites folder, then reopen Offline AI.");
            return S_OK;
        }
        if (!closing) {
            auto ready = new ControllerReady();
            result = environment->CreateCoreWebView2Controller(windowHandle, ready);
            ready->Release();
            if (FAILED(result)) fail(L"Could not initialize the Windows web view.");
        }
        return S_OK;
    }
};

static DWORD WINAPI readBackend(LPVOID) {
    char chunk[4096]; DWORD count = 0;
    std::string buffer; bool ready = false;
    while (ReadFile(outputPipe, chunk, sizeof(chunk), &count, nullptr) && count) {
        if (closing) break;
        buffer.append(chunk, count);
        size_t end;
        while ((end = buffer.find('\n')) != std::string::npos) {
            std::string line = buffer.substr(0, end);
            buffer.erase(0, end + 1);
            const std::string prefix = "Offline AI: http://127.0.0.1:";
            if (!ready && line.rfind(prefix, 0) == 0) {
                std::string digits = line.substr(prefix.size());
                if (!digits.empty() && digits.back() == '\r') digits.pop_back();
                bool valid = !digits.empty() && digits.size() <= 5;
                for (char c : digits) valid = valid && c >= '0' && c <= '9';
                int value = valid ? atoi(digits.c_str()) : 0;
                if (value > 0 && value <= 65535) {
                    ready = true;
                    PostMessageW(windowHandle, READY, value, 0);
                }
            }
        }
        if (buffer.size() > 16000) buffer.erase(0, buffer.size() - 16000);
    }
    if (!closing) PostMessageW(windowHandle, BACKEND_EXIT, 0, 0);
    return 0;
}

static bool startBackend() {
    std::wstring python = root + L"\\python\\python.exe";
    wchar_t value[16] = L"0";
    DWORD count = GetEnvironmentVariableW(L"OFFLINE_AI_PORT", value, 16);
    if (count >= 16) return false;
    if (!count) wcscpy(value, L"0");
    for (wchar_t* at = value; *at; ++at) if (*at < L'0' || *at > L'9') return false;
    if (wcstoul(value, nullptr, 10) > 65535) return false;
    std::wstring command = argument(python) + L" -I -X utf8 -B " + argument(root + L"\\app\\app.py") +
        L" --port " + value + L" --desktop-owned --load-model --data-dir " + argument(dataDirectory);
    SetEnvironmentVariableW(L"OFFLINE_AI_BUNDLE_ROOT", root.c_str());
    SECURITY_ATTRIBUTES security = {sizeof(security), nullptr, TRUE};
    HANDLE writePipe = nullptr;
    if (!CreatePipe(&outputPipe, &writePipe, &security, 0)) return false;
    SetHandleInformation(outputPipe, HANDLE_FLAG_INHERIT, 0);
    HANDLE log = CreateFileW((dataDirectory + L"\\desktop.log").c_str(), GENERIC_WRITE,
                            FILE_SHARE_READ, &security, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    HANDLE input = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                              &security, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    STARTUPINFOW startup = {}; startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESTDHANDLES;
    startup.hStdOutput = writePipe; startup.hStdError = log; startup.hStdInput = input;
    bool started = CreateProcessW(python.c_str(), &command[0], nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW | CREATE_SUSPENDED, nullptr, root.c_str(), &startup, &backend);
    CloseHandle(writePipe);
    if (log != INVALID_HANDLE_VALUE) CloseHandle(log);
    if (input != INVALID_HANDLE_VALUE) CloseHandle(input);
    if (!started) return false;
    if (!AssignProcessToJobObject(childJob, backend.hProcess)) {
        TerminateProcess(backend.hProcess, 1);
        return false;
    }
    ResumeThread(backend.hThread);
    CloseHandle(backend.hThread); backend.hThread = nullptr;
    readerThread = CreateThread(nullptr, 0, readBackend, nullptr, 0, nullptr);
    return readerThread != nullptr;
}

static void shutdownBackend() {
    if (backend.hProcess && WaitForSingleObject(backend.hProcess, 0) == WAIT_TIMEOUT) {
        std::string token = tokenFromBootstrap(request(L"GET", L"/api/bootstrap"));
        if (!token.empty()) request(L"POST", L"/api/shutdown", token);
        WaitForSingleObject(backend.hProcess, 20000);
    }
    if (childJob) { CloseHandle(childJob); childJob = nullptr; }
    if (backend.hProcess) { WaitForSingleObject(backend.hProcess, 4000); CloseHandle(backend.hProcess); backend.hProcess = nullptr; }
    if (readerThread) { WaitForSingleObject(readerThread, 4000); CloseHandle(readerThread); readerThread = nullptr; }
    if (outputPipe) { CloseHandle(outputPipe); outputPipe = nullptr; }
}

static LRESULT CALLBACK windowProcedure(HWND window, UINT message, WPARAM wParam, LPARAM lParam) {
    if (message == WM_SIZE && controller) {
        RECT bounds; GetClientRect(window, &bounds); controller->put_Bounds(bounds); return 0;
    }
    if (message == WM_GETMINMAXINFO) {
        auto info = reinterpret_cast<MINMAXINFO*>(lParam);
        UINT dpi = GetDpiForWindow(window);
        info->ptMinTrackSize = {MulDiv(460, dpi, 96), MulDiv(600, dpi, 96)}; return 0;
    }
    if (message == WM_DPICHANGED) {
        RECT* bounds = reinterpret_cast<RECT*>(lParam);
        SetWindowPos(window, nullptr, bounds->left, bounds->top,
                     bounds->right - bounds->left, bounds->bottom - bounds->top, SWP_NOZORDER | SWP_NOACTIVATE);
        return 0;
    }
    if (message == READY) {
        port = (INTERNET_PORT)wParam;
        baseURL = L"http://127.0.0.1:" + std::to_wstring(port);
        HMODULE loader = LoadLibraryExW((root + L"\\WebView2Loader.dll").c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        using CreateEnvironment = HRESULT(STDAPICALLTYPE*)(PCWSTR, PCWSTR, ICoreWebView2EnvironmentOptions*, ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler*);
        auto create = loader ? reinterpret_cast<CreateEnvironment>(GetProcAddress(loader, "CreateCoreWebView2EnvironmentWithOptions")) : nullptr;
        if (!create) { fail(L"WebView2Loader.dll is missing. Extract the entire portable ZIP before opening the app."); return 0; }
        auto ready = new EnvironmentReady();
        HRESULT result = create(nullptr, (dataDirectory + L"\\WebView").c_str(), nullptr, ready);
        ready->Release();
        if (FAILED(result)) fail(L"Run the offline WebView2 installer in the prerequisites folder, then reopen Offline AI.");
        return 0;
    }
    if (message == BACKEND_EXIT) {
        fail(L"The local backend stopped. See desktop.log and runtime.log in:\n" + dataDirectory);
        return 0;
    }
    if (message == WM_PAINT) {
        PAINTSTRUCT paint; HDC dc = BeginPaint(window, &paint);
        RECT bounds; GetClientRect(window, &bounds);
        FillRect(dc, &bounds, (HBRUSH)GetStockObject(WHITE_BRUSH));
        SetBkMode(dc, TRANSPARENT);
        DrawTextW(dc, L"Starting Offline AI...", -1, &bounds, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
        EndPaint(window, &paint); return 0;
    }
    if (message == WM_CLOSE) {
        if (InterlockedExchange(&closing, 1)) return 0;
        if (controller) { controller->Close(); controller->Release(); controller = nullptr; }
        if (view) { view->Release(); view = nullptr; }
        ShowWindow(window, SW_HIDE);
        shutdownBackend();
        DestroyWindow(window); return 0;
    }
    if (message == WM_DESTROY) { PostQuitMessage(0); return 0; }
    return DefWindowProcW(window, message, wParam, lParam);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int show) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (FAILED(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED))) return 1;
    wchar_t path[32768];
    DWORD length = GetModuleFileNameW(nullptr, path, 32768);
    if (!length || length >= 32768) return 1;
    root = std::wstring(path, length);
    root = root.substr(0, root.find_last_of(L"\\/"));
    HMODULE cppRuntime = LoadLibraryExW(L"msvcp140.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!cppRuntime) {
        MessageBoxW(nullptr, L"Install the Microsoft C++ Runtime first using prerequisites\\vc_redist.x64.exe from this folder, then reopen Offline AI.",
                    L"Offline AI", MB_OK | MB_ICONINFORMATION);
        return 1;
    }
    FreeLibrary(cppRuntime);
    DWORD custom = GetEnvironmentVariableW(L"OFFLINE_AI_DATA_DIR", path, 32768);
    if (custom && custom < 32768) dataDirectory = path;
    else {
        PWSTR local = nullptr;
        if (FAILED(SHGetKnownFolderPath(FOLDERID_LocalAppData, 0, nullptr, &local))) return 1;
        dataDirectory = std::wstring(local) + L"\\Offline AI";
        CoTaskMemFree(local);
    }
    SHCreateDirectoryExW(nullptr, dataDirectory.c_str(), nullptr);
    unsigned long long hash = 1469598103934665603ULL;
    for (wchar_t c : dataDirectory) hash = (hash ^ c) * 1099511628211ULL;
    std::wstring mutexName = L"Local\\OfflineAI." + std::to_wstring(hash);
    singleton = CreateMutexW(nullptr, FALSE, mutexName.c_str());
    if (!singleton || GetLastError() == ERROR_ALREADY_EXISTS) {
        HWND previous = FindWindowW(L"OfflineAI.Window", nullptr);
        if (previous) { ShowWindow(previous, SW_RESTORE); SetForegroundWindow(previous); }
        return 0;
    }
    childJob = CreateJobObjectW(nullptr, nullptr);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!childJob || !SetInformationJobObject(childJob, JobObjectExtendedLimitInformation, &limits, sizeof(limits))) return 1;
    WNDCLASSW cls = {};
    cls.lpfnWndProc = windowProcedure; cls.hInstance = instance;
    cls.lpszClassName = L"OfflineAI.Window"; cls.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    cls.hIcon = LoadIconW(instance, MAKEINTRESOURCEW(1));
    RegisterClassW(&cls);
    windowHandle = CreateWindowExW(0, cls.lpszClassName, L"Offline AI", WS_OVERLAPPEDWINDOW,
                                  CW_USEDEFAULT, CW_USEDEFAULT, 1180, 850, nullptr, nullptr, instance, nullptr);
    if (!windowHandle) return 1;
    ShowWindow(windowHandle, show); UpdateWindow(windowHandle);
    if (!startBackend()) fail(L"Cannot start the bundled Python backend. Extract all files from the ZIP and try again.");
    MSG message;
    while (GetMessageW(&message, nullptr, 0, 0) > 0) {
        TranslateMessage(&message); DispatchMessageW(&message);
    }
    shutdownBackend();
    if (singleton) CloseHandle(singleton);
    CoUninitialize();
    return 0;
}
