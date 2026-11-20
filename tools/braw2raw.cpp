// braw2raw: a tiny command line decoder for Blackmagic RAW, built on Blackmagic's own free SDK (BlackmagicRawAPI.framework).
// 2T5 DIT player (2026-11-08). Built on demand by dit/decoders.py; the SDK itself is NOT part of this repository.
//
//   braw2raw info   CLIP [LIBDIR]                         -> one JSON object on stdout
//   braw2raw frames CLIP START COUNT SCALE [LIBDIR]       -> COUNT raw RGBA8 frames on stdout, in order (SCALE: full|half|quarter|eighth)
//
// The picture is decoded by the SDK and put through Blackmagic's own RAW-to-Rec.709 path: gamut Rec.709 + gamma Rec.709 when the clip offers them,
// else gamma "Blackmagic Design Video" (the SDK default look for a clip with no sidecar look is left untouched when neither exists).
// Audio is not handled here: the .braw container carries plain PCM that ffmpeg reads itself.
// Build: clang++ -std=c++17 -O2 -I<SDK>/Include braw2raw.cpp <SDK>/Include/BlackmagicRawAPIDispatch.cpp -framework CoreFoundation -o braw2raw
#include "BlackmagicRawAPI.h"
#include <CoreFoundation/CoreFoundation.h>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

static std::string str(CFStringRef s)
{
    if (!s) return "";
    char buf[512];
    if (CFStringGetCString(s, buf, sizeof buf, kCFStringEncodingUTF8)) return buf;
    return "";
}

static std::string jesc(const std::string& in)
{
    std::string o;
    for (char c : in) { if (c == '"' || c == '\\') { o += '\\'; o += c; } else if ((unsigned char)c < 32) o += ' '; else o += c; }
    return o;
}

static CFStringRef mk(const char* s) { return CFStringCreateWithCString(NULL, s, kCFStringEncodingUTF8); }

struct Shared
{
    std::vector<std::vector<unsigned char>> out;
    std::vector<int> ok;
    IBlackmagicRawClipProcessingAttributes* attrs = nullptr;
    BlackmagicRawResolutionScale scale = blackmagicRawResolutionScaleFull;
    std::atomic<int> failed{0};
};
static Shared S;

class Cb : public IBlackmagicRawCallback
{
public:
    virtual void ReadComplete(IBlackmagicRawJob* readJob, HRESULT result, IBlackmagicRawFrame* frame)
    {
        void* ud = nullptr;
        readJob->GetUserData(&ud);
        IBlackmagicRawJob* job = nullptr;
        if (result == S_OK) result = frame->SetResourceFormat(blackmagicRawResourceFormatRGBAU8);
        if (result == S_OK) result = frame->SetResolutionScale(S.scale);
        if (result == S_OK) result = frame->CreateJobDecodeAndProcessFrame(S.attrs, nullptr, &job);
        if (result == S_OK) result = job->SetUserData(ud);
        if (result == S_OK) result = job->Submit();
        if (result != S_OK) { if (job) job->Release(); S.failed++; }
        readJob->Release();
    }
    virtual void ProcessComplete(IBlackmagicRawJob* job, HRESULT result, IBlackmagicRawProcessedImage* img)
    {
        void* ud = nullptr;
        job->GetUserData(&ud);
        size_t idx = (size_t)(uintptr_t)ud - 1;
        if (result == S_OK && img)
        {
            uint32_t n = 0; void* res = nullptr;
            img->GetResourceSizeBytes(&n);
            img->GetResource(&res);
            if (res && n && idx < S.out.size()) { S.out[idx].assign((unsigned char*)res, (unsigned char*)res + n); S.ok[idx] = 1; }
            else S.failed++;
        }
        else S.failed++;
        job->Release();
    }
    virtual void DecodeComplete(IBlackmagicRawJob*, HRESULT) {}
    virtual void TrimProgress(IBlackmagicRawJob*, float) {}
#ifdef DIT_BRAW6   // SDK 6.0 added the audio read callback to the interface (a pure virtual); we never read audio through the SDK
    virtual void ReadAudioComplete(IBlackmagicRawJob*, HRESULT, IBlackmagicRawAudioBuffer*) {}
#endif
    virtual void TrimComplete(IBlackmagicRawJob*, HRESULT) {}
    virtual void SidecarMetadataParseWarning(IBlackmagicRawClip*, CFStringRef, uint32_t, CFStringRef) {}
    virtual void SidecarMetadataParseError(IBlackmagicRawClip*, CFStringRef, uint32_t, CFStringRef) {}
    virtual void PreparePipelineComplete(void*, HRESULT) {}
    virtual HRESULT STDMETHODCALLTYPE QueryInterface(REFIID, LPVOID*) { return E_NOTIMPL; }
    virtual ULONG STDMETHODCALLTYPE AddRef(void) { return 0; }
    virtual ULONG STDMETHODCALLTYPE Release(void) { return 0; }
};

static std::vector<std::string> listOf(IBlackmagicRawClipProcessingAttributes* a, BlackmagicRawClipProcessingAttribute attr)
{
    std::vector<std::string> v;
    uint32_t n = 0; bool ro = false;
    if (a->GetClipAttributeList(attr, nullptr, &n, &ro) != S_OK || n == 0 || n > 4096) return v;
    // the library fills a SafeArray the caller creates (string elements)
    SafeArrayBound b; b.lLbound = 0; b.cElements = n;
    SafeArray* sa = SafeArrayCreate(blackmagicRawVariantTypeString, 1, &b);
    if (!sa) return v;
    Variant arr; VariantInit(&arr);
    arr.vt = blackmagicRawVariantTypeSafeArray;
    arr.parray = sa;
    if (a->GetClipAttributeList(attr, &arr, &n, &ro) == S_OK && arr.parray)
    {
        void* data = nullptr;
        if (SafeArrayAccessData(arr.parray, &data) == S_OK && data)
        {
            CFStringRef* items = (CFStringRef*)data;
            for (uint32_t i = 0; i < n; i++) if (items[i]) v.push_back(str(items[i]));
            SafeArrayUnaccessData(arr.parray);
        }
    }
    SafeArrayDestroy(arr.parray ? arr.parray : sa);
    return v;
}

static bool has(const std::vector<std::string>& v, const char* s) { for (auto& x : v) if (x == s) return true; return false; }

static void setStr(IBlackmagicRawClipProcessingAttributes* a, BlackmagicRawClipProcessingAttribute attr, const char* s)
{
    Variant v; VariantInit(&v);
    v.vt = blackmagicRawVariantTypeString;
    v.bstrVal = mk(s);
    a->SetClipAttribute(attr, &v);
    CFRelease(v.bstrVal);
}

static std::string curStr(IBlackmagicRawClipProcessingAttributes* a, BlackmagicRawClipProcessingAttribute attr)
{
    Variant v; VariantInit(&v);
    std::string r;
    if (a->GetClipAttribute(attr, &v) == S_OK && v.vt == blackmagicRawVariantTypeString) r = str(v.bstrVal);
    VariantClear(&v);
    return r;
}

static std::string rec709Pick(IBlackmagicRawClipProcessingAttributes* a)
{
    // returns what was chosen, for the info output
    // The attribute lists are not always readable, so each candidate is tried and kept only when the library takes it (read back).
    std::string out;
    const char* gamuts[] = {"Rec.709"};
    const char* gammas[] = {"Rec.709", "Blackmagic Design Video"};
    for (const char* g : gamuts)
    {
        setStr(a, blackmagicRawClipProcessingAttributeGamut, g);
        if (curStr(a, blackmagicRawClipProcessingAttributeGamut) == g) { out += std::string("gamut=") + g; break; }
    }
    for (const char* g : gammas)
    {
        setStr(a, blackmagicRawClipProcessingAttributeGamma, g);
        if (curStr(a, blackmagicRawClipProcessingAttributeGamma) == g) { out += std::string(" gamma=") + g; break; }
    }
    return out;
}

static BlackmagicRawResolutionScale scaleOf(const std::string& s)
{
    if (s == "half") return blackmagicRawResolutionScaleHalf;
    if (s == "quarter") return blackmagicRawResolutionScaleQuarter;
    if (s == "eighth") return blackmagicRawResolutionScaleEighth;
    return blackmagicRawResolutionScaleFull;
}

int main(int argc, char** argv)
{
    if (argc < 3) { fprintf(stderr, "usage: braw2raw info CLIP [LIBDIR] | frames CLIP START COUNT SCALE [LIBDIR]\n"); return 1; }
    std::string mode = argv[1], clipPath = argv[2];
    std::string lib = getenv("BRAW_LIB") ? getenv("BRAW_LIB") : "";
    if (mode == "info" && argc > 3) lib = argv[3];
    if (mode == "frames" && argc > 6) lib = argv[6];
    if (lib.empty()) { fprintf(stderr, "no library directory (BRAW_LIB or last argument)\n"); return 1; }

    CFStringRef cflib = mk(lib.c_str());
    IBlackmagicRawFactory* factory = CreateBlackmagicRawFactoryInstanceFromPath(cflib);
    CFRelease(cflib);
    if (!factory) { fprintf(stderr, "cannot load BlackmagicRawAPI from %s\n", lib.c_str()); return 2; }
    IBlackmagicRaw* codec = nullptr;
    if (factory->CreateCodec(&codec) != S_OK) { fprintf(stderr, "cannot create codec\n"); return 2; }
    Cb cb;
    codec->SetCallback(&cb);
    CFStringRef cfclip = mk(clipPath.c_str());
    IBlackmagicRawClip* clip = nullptr;
    HRESULT r = codec->OpenClip(cfclip, &clip);
    CFRelease(cfclip);
    if (r != S_OK || !clip) { fprintf(stderr, "cannot open clip (0x%x)\n", (unsigned)r); return 3; }

    uint32_t w = 0, h = 0; float fps = 0; uint64_t frames = 0;
    clip->GetWidth(&w); clip->GetHeight(&h); clip->GetFrameRate(&fps); clip->GetFrameCount(&frames);
    clip->CloneClipProcessingAttributes(&S.attrs);
    // BRAW_LOOK=film: keep the camera's own log (Blackmagic Design Film) so a show / viewing LUT can be applied after; default is the SDK's Rec.709
    bool film = getenv("BRAW_LOOK") && std::string(getenv("BRAW_LOOK")) == "film";
    if (film && S.attrs)
    {
        setStr(S.attrs, blackmagicRawClipProcessingAttributeGamut, "Blackmagic Design");
        setStr(S.attrs, blackmagicRawClipProcessingAttributeGamma, "Blackmagic Design Film");
    }
    std::string picked = film ? "film" : (S.attrs ? rec709Pick(S.attrs) : "");

    if (mode == "info")
    {
        CFStringRef tc = nullptr, cam = nullptr;
        clip->GetTimecodeForFrame(0, &tc);
        clip->GetCameraType(&cam);
        bool sidecar = false; clip->GetSidecarFileAttached(&sidecar);
        printf("{\"width\":%u,\"height\":%u,\"fps\":%.5f,\"frames\":%llu,\"timecode\":\"%s\",\"camera_type\":\"%s\",\"sidecar\":%s,\"look\":\"%s\"",
               w, h, fps, (unsigned long long)frames, jesc(str(tc)).c_str(), jesc(str(cam)).c_str(), sidecar ? "true" : "false", jesc(picked).c_str());
        IBlackmagicRawClipResolutions* res = nullptr;
        if (clip->QueryInterface(IID_IBlackmagicRawClipResolutions, (LPVOID*)&res) == S_OK && res)
        {
            printf(",\"scales\":{");
            const char* nm[] = {"full", "half", "quarter", "eighth"};
            for (int i = 0; i < 4; i++)
            {
                uint32_t sw = 0, sh = 0;
                res->GetClosestResolutionForScale(scaleOf(nm[i]), &sw, &sh);
                printf("%s\"%s\":[%u,%u]", i ? "," : "", nm[i], sw, sh);
            }
            printf("}");
            res->Release();
        }
        if (S.attrs)
        {
            Variant gen; VariantInit(&gen);
            unsigned csgn = S.attrs->GetClipAttribute(blackmagicRawClipProcessingAttributeColorScienceGen, &gen) == S_OK ? gen.uiVal : 0;
            printf(",\"gen\":%u,\"gamma\":\"%s\",\"gamut\":\"%s\"", csgn, jesc(curStr(S.attrs, blackmagicRawClipProcessingAttributeGamma)).c_str(), jesc(curStr(S.attrs, blackmagicRawClipProcessingAttributeGamut)).c_str());
            uint32_t n1 = 0; bool ro1 = false;
            HRESULT hr = S.attrs->GetClipAttributeList(blackmagicRawClipProcessingAttributeGamma, nullptr, &n1, &ro1);
            printf(",\"gamma_list_hr\":%u,\"gamma_list_n\":%u", (unsigned)hr, n1);
            auto g = listOf(S.attrs, blackmagicRawClipProcessingAttributeGamma);
            auto m = listOf(S.attrs, blackmagicRawClipProcessingAttributeGamut);
            printf(",\"gammas\":[");
            for (size_t i = 0; i < g.size(); i++) printf("%s\"%s\"", i ? "," : "", jesc(g[i]).c_str());
            printf("],\"gamuts\":[");
            for (size_t i = 0; i < m.size(); i++) printf("%s\"%s\"", i ? "," : "", jesc(m[i]).c_str());
            printf("]");
        }
        printf("}\n");
        return 0;
    }

    if (mode == "frames")
    {
        if (argc < 6) { fprintf(stderr, "frames needs START COUNT SCALE\n"); return 1; }
        unsigned long long start = strtoull(argv[3], nullptr, 10), count = strtoull(argv[4], nullptr, 10);
        S.scale = scaleOf(argv[5]);
        if (start >= frames) { fprintf(stderr, "frame %llu is past the end (%llu frames)\n", start, (unsigned long long)frames); return 4; }
        if (start + count > frames) count = frames - start;
        const unsigned long long WIN = 4;
        for (unsigned long long base = 0; base < count; base += WIN)
        {
            unsigned long long n = (count - base < WIN) ? count - base : WIN;
            S.out.assign(n, {}); S.ok.assign(n, 0); S.failed = 0;
            for (unsigned long long i = 0; i < n; i++)
            {
                IBlackmagicRawJob* job = nullptr;
                if (clip->CreateJobReadFrame(start + base + i, &job) != S_OK) { fprintf(stderr, "read job failed\n"); return 5; }
                job->SetUserData((void*)(uintptr_t)(i + 1));
                if (job->Submit() != S_OK) { fprintf(stderr, "submit failed\n"); job->Release(); return 5; }
            }
            codec->FlushJobs();
            for (unsigned long long i = 0; i < n; i++)
            {
                if (!S.ok[i]) { fprintf(stderr, "frame %llu failed to decode\n", start + base + i); return 6; }
                if (fwrite(S.out[i].data(), 1, S.out[i].size(), stdout) != S.out[i].size()) return 7;   // reader went away
            }
            fflush(stdout);
        }
        return 0;
    }
    fprintf(stderr, "unknown mode %s\n", mode.c_str());
    return 1;
}
