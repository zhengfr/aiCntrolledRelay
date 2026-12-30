/**
 * C / libcurl 示例：通过 HTTP API 使用设备
 *
 * 先启动上位机：python app.py  或  python -m usbrelay serve
 *
 * 编译：
 *   Linux / MSYS2 / MinGW:  gcc relay_demo.c -o relay_demo -lcurl
 *   macOS:                  cc relay_demo.c -o relay_demo -lcurl
 *   Windows + MSVC:         先装 curl for Windows，再
 *                           cl relay_demo.c /I<curl目录>\include <curl目录>\lib\libcurl.lib
 *
 * 运行：./relay_demo [http://127.0.0.1:8765]
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <curl/curl.h>

#ifdef _WIN32
#include <windows.h>
#define SLEEP_MS(ms) Sleep(ms)
#else
#include <unistd.h>
#define SLEEP_MS(ms) usleep((ms) * 1000)
#endif

static char g_base[256] = "http://127.0.0.1:8765";

/* ---------- 简易缓冲区 ---------- */

typedef struct {
    char  *data;
    size_t len;
} buf_t;

static size_t on_write(void *ptr, size_t size, size_t nmemb, void *user)
{
    size_t n = size * nmemb;
    buf_t *b = (buf_t *)user;
    char *p = realloc(b->data, b->len + n + 1);
    if (!p) return 0;
    b->data = p;
    memcpy(b->data + b->len, ptr, n);
    b->len += n;
    b->data[b->len] = '\0';
    return n;
}

/* 发起请求，返回 malloc 的应答字符串（调用方 free），失败返回 NULL */
static char *http_call(const char *method, const char *path, const char *json)
{
    CURL *curl = curl_easy_init();
    buf_t resp = {0};
    char url[512];
    struct curl_slist *headers = NULL;
    long code = 0;

    if (!curl) return NULL;
    snprintf(url, sizeof(url), "%s%s", g_base, path);

    curl_easy_setopt(curl, CURLOPT_URL, url);
    curl_easy_setopt(curl, CURLOPT_CUSTOMREQUEST, method);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, on_write);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &resp);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 20L);

    if (json) {
        headers = curl_slist_append(headers, "Content-Type: application/json");
        curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
        curl_easy_setopt(curl, CURLOPT_POSTFIELDS, json);
    }

    if (curl_easy_perform(curl) != CURLE_OK) {
        free(resp.data);
        resp.data = NULL;
    } else {
        curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
        if (code >= 300) {
            fprintf(stderr, "%s %s -> %ld %s\n", method, path, code,
                    resp.data ? resp.data : "");
            free(resp.data);
            resp.data = NULL;
        }
    }

    curl_slist_free_all(headers);
    curl_easy_cleanup(curl);
    return resp.data;
}

/* ---------- 极简 JSON 取值（仅演示用） ---------- */

static long json_int(const char *s, const char *key)
{
    char pat[64];
    const char *p;
    snprintf(pat, sizeof(pat), "\"%s\":", key);
    p = s ? strstr(s, pat) : NULL;
    return p ? strtol(p + strlen(pat), NULL, 10) : -1;
}

static int json_bool(const char *s, const char *key)
{
    char pat[64];
    const char *p;
    snprintf(pat, sizeof(pat), "\"%s\":", key);
    p = s ? strstr(s, pat) : NULL;
    return p && strncmp(p + strlen(pat), "true", 4) == 0;
}

static void json_str(const char *s, const char *key, char *out, size_t n)
{
    char pat[64];
    const char *p, *q;
    size_t k;
    out[0] = '\0';
    snprintf(pat, sizeof(pat), "\"%s\":\"", key);
    p = s ? strstr(s, pat) : NULL;
    if (!p) return;
    p += strlen(pat);
    q = strchr(p, '"');
    if (!q) return;
    k = (size_t)(q - p);
    if (k >= n) k = n - 1;
    memcpy(out, p, k);
    out[k] = '\0';
}

/* 遍历数组里的对象：把每个 {...} 复制出来回调 */
static void json_foreach_object(const char *s, const char *key,
                                void (*fn)(const char *obj))
{
    char pat[64];
    const char *p, *start;
    int depth = 0, in_str = 0;
    snprintf(pat, sizeof(pat), "\"%s\":[", key);
    p = s ? strstr(s, pat) : NULL;
    if (!p) return;
    p += strlen(pat);
    start = NULL;
    for (; *p; p++) {
        if (*p == '"') in_str = !in_str;
        if (in_str) continue;
        if (*p == '{') {
            if (depth == 0) start = p;
            depth++;
        } else if (*p == '}') {
            depth--;
            if (depth == 0 && start) {
                size_t len = (size_t)(p - start) + 1;
                char *obj = malloc(len + 1);
                if (obj) {
                    memcpy(obj, start, len);
                    obj[len] = '\0';
                    fn(obj);
                    free(obj);
                }
                start = NULL;
            }
        } else if (*p == ']' && depth == 0) {
            break;
        }
    }
}

/* ---------- 业务示例 ---------- */

static void print_channel(const char *obj)
{
    char net[32], pin[32];
    json_str(obj, "net", net, sizeof(net));
    json_str(obj, "pin", pin, sizeof(pin));
    printf("  通道%ld %s(%s) %s%s\n",
           json_int(obj, "channel"), net, pin,
           json_bool(obj, "state") ? "导通" : "断开",
           json_bool(obj, "active") ? " 定时中" : "");
}

static void print_pin(const char *obj)
{
    char net[32], pin[32], mode[16];
    json_str(obj, "net", net, sizeof(net));
    json_str(obj, "pin", pin, sizeof(pin));
    json_str(obj, "mode", mode, sizeof(mode));
    printf("  %s(%s) 模式=%s 电平=%ld %ldmV\n",
           net, pin, mode, json_int(obj, "level"), json_int(obj, "mv"));
}

static void print_volt(const char *obj)
{
    char net[32];
    json_str(obj, "net", net, sizeof(net));
    printf("  电压表 %s: %ldmV (%ld~%ldmV, 纹波 %ldmV)\n", net,
           json_int(obj, "avg_mv"), json_int(obj, "min_mv"),
           json_int(obj, "max_mv"), json_int(obj, "ripple_mv"));
}

int main(int argc, char **argv)
{
    char *r;
    char fw[32];

    if (argc > 1) snprintf(g_base, sizeof(g_base), "%s", argv[1]);
    curl_global_init(CURL_GLOBAL_DEFAULT);

    /* 1. 健康检查 + 设备信息 */
    r = http_call("GET", "/api/health", NULL);
    if (!r) {
        fprintf(stderr, "无法连接 %s（请先启动上位机）\n", g_base);
        return 1;
    }
    free(r);

    r = http_call("GET", "/api/device", NULL);
    if (!r) return 1;
    if (!json_bool(r, "connected")) {
        printf("设备未连接\n");
        free(r);
        return 1;
    }
    json_str(r, "firmware", fw, sizeof(fw));
    printf("设备已连接，固件 %s\n", fw);
    free(r);

    /* 2. 通道状态 */
    r = http_call("GET", "/api/channels", NULL);
    if (r) {
        json_foreach_object(r, "channels", print_channel);
        free(r);
    }

    /* 3. 单路通断 */
    free(http_call("POST", "/api/channels/1/on", NULL));
    SLEEP_MS(400);
    free(http_call("POST", "/api/channels/1/off", NULL));
    printf("通道1 导通 400ms 后已断开\n");

    /* 4. 脉冲：导通 300ms 自动断开 */
    free(http_call("POST", "/api/channels/2/pulse", "{\"on_ms\":300}"));
    printf("通道2 已发出 300ms 脉冲\n");

    /* 5. 定时循环 500/500ms x2 */
    free(http_call("PUT", "/api/channels/3/schedule",
                   "{\"on_ms\":500,\"off_ms\":500,\"repeat\":2,\"start_on\":true}"));
    printf("通道3 定时启动，等待 2 秒…\n");
    SLEEP_MS(2000);
    free(http_call("DELETE", "/api/channels/3/schedule", NULL));

    /* 6. 全开 / 全关 */
    free(http_call("POST", "/api/all", "{\"state\":\"on\"}"));
    SLEEP_MS(300);
    free(http_call("POST", "/api/all", "{\"state\":\"off\"}"));
    printf("全部通道已复位\n");

    /* 7. AIN 引脚 */
    r = http_call("GET", "/api/ain", NULL);
    if (r) {
        json_foreach_object(r, "pins", print_pin);
        free(r);
    }

    /* 8. 电压表 */
    r = http_call("GET", "/api/ain/volt?mask=255&samples=8", NULL);
    if (r) {
        json_foreach_object(r, "values", print_volt);
        free(r);
    }

    /* 9. 逻辑分析仪 */
    free(http_call("POST", "/api/logic/capture", "{\"rate_hz\":1000,\"length\":64}"));
    printf("逻辑分析仪已完成 64 点采集\n");

    /* 10. 串口 */
    free(http_call("POST", "/api/uart/config", "{\"baud\":115200}"));
    free(http_call("POST", "/api/uart/tx", "{\"text\":\"Hello from C\"}"));
    r = http_call("GET", "/api/uart/rx?max=56", NULL);
    if (r) {
        char rx[128];
        json_str(r, "rx", rx, sizeof(rx));
        printf("串口收到: %s\n", rx[0] ? rx : "（空）");
        free(r);
    }

    printf("\n完成，接口文档: %s/docs\n", g_base);
    curl_global_cleanup();
    return 0;
}
