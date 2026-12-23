// Windows Core Audio session state and Bluetooth audio telemetry. No PCM capture.
#define NOMINMAX
#include <windows.h>
#include <evntrace.h>
#include <evntcons.h>
#include <tdh.h>
#include <mmdeviceapi.h>
#include <audiopolicy.h>
#include <wrl/client.h>
#include <string>
#include <vector>
#include <thread>
#include <memory>
#include <cstdint>
#include <cwctype>
#include <algorithm>

using Microsoft::WRL::ComPtr;
using std::wstring;
#define EXPORT extern "C" __declspec(dllexport)

namespace {
// The Core Audio endpoint store links the stereo device to its hands-free
// render endpoint. That endpoint and its microphone share the same instance.
constexpr GUID endpointKey{0xb3f8fa53,0x0004,0x438e,{0x90,0x03,0x51,0xa4,0x6e,0x13,0x9b,0xfc}};

wstring property(IMMDevice* device, DWORD key) {
    ComPtr<IPropertyStore> store;
    if (FAILED(device->OpenPropertyStore(STGM_READ, &store))) return {};
    PROPVARIANT value{};
    if (FAILED(store->GetValue({endpointKey, key}, &value))) return {};
    wstring text;
    if (value.vt == VT_LPWSTR && value.pwszVal) text = value.pwszVal;
    PropVariantClear(&value);
    return text;
}

bool active(IMMDevice* device) {
    ComPtr<IAudioSessionManager2> manager;
    if (FAILED(device->Activate(__uuidof(IAudioSessionManager2), CLSCTX_ALL, nullptr,
                                reinterpret_cast<void**>(manager.GetAddressOf())))) return false;
    ComPtr<IAudioSessionEnumerator> list;
    if (FAILED(manager->GetSessionEnumerator(&list))) return false;
    int count = 0;
    list->GetCount(&count);
    for (int i = 0; i < count; ++i) {
        ComPtr<IAudioSessionControl> session;
        AudioSessionState state{};
        if (SUCCEEDED(list->GetSession(i, &session)) &&
            SUCCEEDED(session->GetState(&state)) && state == AudioSessionStateActive) return true;
    }
    return false;
}

wstring deviceId(IMMDevice* endpoint) {
    LPWSTR raw = nullptr;
    if (!endpoint || FAILED(endpoint->GetId(&raw))) return {};
    wstring id(raw);
    CoTaskMemFree(raw);
    return id;
}

int probe(uint64_t address) {
    ComPtr<IMMDeviceEnumerator> devices;
    if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                                IID_PPV_ARGS(&devices)))) return 0;
    ComPtr<IMMDeviceCollection> endpoints;
    if (FAILED(devices->EnumAudioEndpoints(eAll, DEVICE_STATE_ACTIVE, &endpoints))) return 0;
    UINT count = 0;
    endpoints->GetCount(&count);
    wchar_t target[13];
    swprintf_s(target, L"%012llX", address);
    for (UINT i = 0; i < count; ++i) {
        ComPtr<IMMDevice> output;
        if (FAILED(endpoints->Item(i, &output))) continue;
        auto instance = property(output.Get(), 2);
        std::transform(instance.begin(), instance.end(), instance.begin(), towupper);
        if (instance.find(L"BTHENUM\\{0000110B-") == wstring::npos ||
            instance.find(target) == wstring::npos) continue;
        int status = 1;
        ComPtr<IMMDevice> preferred;
        if (SUCCEEDED(devices->GetDefaultAudioEndpoint(eRender, eMultimedia, &preferred)) &&
            deviceId(output.Get()) == deviceId(preferred.Get())) status |= 2;
        if (active(output.Get())) status |= 4;
        auto peerId = property(output.Get(), 41);
        ComPtr<IMMDevice> peer;
        if (!peerId.empty() && SUCCEEDED(devices->GetDevice(peerId.c_str(), &peer))) {
            auto voice = property(peer.Get(), 2);
            if (voice.find(L"BTHHFENUM") == wstring::npos) return status;
            for (UINT j = 0; j < count; ++j) {
                ComPtr<IMMDevice> endpoint;
                if (SUCCEEDED(endpoints->Item(j, &endpoint)) &&
                    property(endpoint.Get(), 2) == voice && active(endpoint.Get())) return status | 8;
            }
        }
        return status;
    }
    return 0;
}

constexpr GUID providers[] = {
    {0x8776ad1e,0x5022,0x4451,{0xa5,0x66,0xf4,0x7e,0x70,0x8b,0x90,0x75}},
    {0xddb6da39,0x08a7,0x4579,{0x8d,0x0c,0x68,0x01,0x11,0x46,0xe2,0x05}}
};

using Report = void (__stdcall *)(uint64_t address, uint64_t timestamp, int kind,
                                  int codec, unsigned vendor, unsigned vendorCodec);

bool number(EVENT_RECORD* event, const wchar_t* name, uint64_t& result) {
    PROPERTY_DATA_DESCRIPTOR field{};
    field.PropertyName = reinterpret_cast<ULONGLONG>(name);
    field.ArrayIndex = ULONG_MAX;
    ULONG size = 0;
    if (TdhGetPropertySize(event, 0, nullptr, 1, &field, &size) != ERROR_SUCCESS ||
        !size || size > sizeof(result)) return false;
    result = 0;
    return TdhGetProperty(event, 0, nullptr, 1, &field, size,
                          reinterpret_cast<BYTE*>(&result)) == ERROR_SUCCESS;
}

void WINAPI consume(EVENT_RECORD* event) noexcept {
    if (event->EventHeader.ProviderId != providers[0] &&
        event->EventHeader.ProviderId != providers[1]) return;
    // TraceLogging uses event names in the extended metadata, not stable IDs.
    alignas(TRACE_EVENT_INFO) BYTE storage[16384];
    ULONG size = sizeof(storage);
    auto info = reinterpret_cast<TRACE_EVENT_INFO*>(storage);
    if (TdhGetEventInformation(event, 0, nullptr, info, &size) != ERROR_SUCCESS) return;
    auto matches = [&](ULONG offset, const wchar_t* name) {
        if (!offset || offset >= size) return false;
        auto start = reinterpret_cast<const wchar_t*>(storage + offset);
        auto length = wcslen(name);
        return (size-offset)/sizeof(wchar_t) > length && !wcsncmp(start,name,length)
            && (start[length] == 0 || start[length] == '/');
    };
    auto named = [&](const wchar_t* name) {
        return matches(info->EventNameOffset, name) || matches(info->TaskNameOffset, name);
    };
    const int kind = named(L"AvdtpSetConfigInfo") ? 1 : named(L"A2dpStreamingStart") ? 2 :
                     named(L"A2dpStreaming") ? 3 : 0;
    if (!kind) return;
    uint64_t address{}, direction{}, codec{}, vendor{}, vendorCodec{}, result{};
    if (!number(event, kind == 1 ? L"BTDeviceAddressRemote" : L"BTDeviceAddress", address)) return;
    if (kind == 1) {
        if (!number(event, L"ResultCode", result) || result != 0) return;
    } else if (!number(event, L"A2dpIsSink", direction) || direction) return;
    if (kind != 2) {
        if (!number(event, L"A2dpStandardCodecId", codec) || codec > 255) return;
        if (codec == 255 && (!number(event,L"A2dpVendorId",vendor) ||
                             !number(event,L"A2dpVendorCodecId",vendorCodec))) return;
    }
    auto report = reinterpret_cast<Report>(event->UserContext);
    report(address, event->EventHeader.TimeStamp.QuadPart, kind, static_cast<int>(codec),
           static_cast<unsigned>(vendor), static_cast<unsigned>(vendorCodec));
}

struct TraceSession {
    struct {
        EVENT_TRACE_PROPERTIES props;
        wchar_t name[128];
    } buffer{};
    TRACEHANDLE session{};
    TRACEHANDLE reader = INVALID_PROCESSTRACE_HANDLE;
    std::thread consumer;

    ~TraceSession() {
        if (session) ControlTraceW(session, nullptr, &buffer.props, EVENT_TRACE_CONTROL_STOP);
        if (reader != INVALID_PROCESSTRACE_HANDLE) CloseTrace(reader);
        if (consumer.joinable()) consumer.join();
    }
    ULONG start(Report callback) {
        wchar_t name[96];
        swprintf_s(name, L"VivoPopup-Audio-%lu", GetCurrentProcessId());
        auto& p = buffer.props;
        p.Wnode.BufferSize = sizeof(buffer);
        p.Wnode.Flags = WNODE_FLAG_TRACED_GUID;
        p.Wnode.ClientContext = 2;
        p.LogFileMode = EVENT_TRACE_REAL_TIME_MODE;
        p.LoggerNameOffset = sizeof(EVENT_TRACE_PROPERTIES);
        p.FlushTimer = 1;
        p.BufferSize = 16;
        p.MinimumBuffers = 2;
        p.MaximumBuffers = 8;
        ULONG error = StartTraceW(&session, name, &p);
        if (error) { session = 0; return error; }
        EVENT_TRACE_LOGFILEW log{};
        log.LoggerName = name;
        log.ProcessTraceMode = PROCESS_TRACE_MODE_REAL_TIME | PROCESS_TRACE_MODE_EVENT_RECORD;
        log.EventRecordCallback = consume;
        log.Context = reinterpret_cast<void*>(callback);
        reader = OpenTraceW(&log);
        if (reader == INVALID_PROCESSTRACE_HANDLE) return GetLastError();
        bool enabled = false;
        for (auto& id : providers) {
            error = EnableTraceEx2(session, &id, EVENT_CONTROL_CODE_ENABLE_PROVIDER,
                                   TRACE_LEVEL_VERBOSE, 0, 0, 1000, nullptr);
            if (error == ERROR_SUCCESS) enabled = true;
        }
        if (!enabled) return error;
        consumer = std::thread([this] { ProcessTrace(&reader, 1, nullptr, nullptr); });
        return ERROR_SUCCESS;
    }
};
}

EXPORT ULONG start_trace(Report callback, void** handle) noexcept {
    try {
        auto trace = std::make_unique<TraceSession>();
        auto status = trace->start(callback);
        if (status == ERROR_SUCCESS) *handle = trace.release();
        return status;
    } catch (...) { return ERROR_NOT_ENOUGH_MEMORY; }
}

EXPORT void stop_trace(void* handle) noexcept {
    delete static_cast<TraceSession*>(handle);
}

EXPORT int audio_status(uint64_t address) noexcept {
    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr) && hr != RPC_E_CHANGED_MODE) return 0;
    int status = 0;
    try { status = probe(address); } catch (...) {}
    if (SUCCEEDED(hr)) CoUninitialize();
    return status;
}
