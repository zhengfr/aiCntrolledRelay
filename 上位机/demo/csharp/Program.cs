// C# / .NET 6+ 示例：通过 HTTP API 使用设备
//
// 先启动上位机：python app.py  或  python -m usbrelay serve
// 运行（本目录下）：
//     dotnet run                # 默认 http://127.0.0.1:8765
//     dotnet run http://127.0.0.1:8765
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;

const string DefaultBase = "http://127.0.0.1:8765";
string baseUrl = (args.Length > 0 ? args[0] : DefaultBase).TrimEnd('/');

using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(20) };

JsonElement Call(HttpMethod method, string path, object? payload = null)
{
    var req = new HttpRequestMessage(method, baseUrl + path);
    if (payload is not null)
    {
        req.Content = new StringContent(JsonSerializer.Serialize(payload),
                                        Encoding.UTF8, "application/json");
    }
    using var resp = http.Send(req);
    string text = resp.Content.ReadAsStringAsync().GetAwaiter().GetResult();
    if (!resp.IsSuccessStatusCode)
        throw new Exception($"{method} {path} -> {(int)resp.StatusCode} {text}");
    return JsonDocument.Parse(text).RootElement.Clone();
}

// 1. 健康检查 + 设备信息
Console.WriteLine("API 版本: " + Call(HttpMethod.Get, "/api/health").GetProperty("api_version"));

var device = Call(HttpMethod.Get, "/api/device").GetProperty("device");
if (!device.GetProperty("connected").GetBoolean())
    throw new Exception("设备未连接: " + device.GetProperty("error").GetString());

var devInfo = device.GetProperty("info");
Console.WriteLine($"设备：{device.GetProperty("product")}  序列号={device.GetProperty("serial")}  " +
                  $"模式={device.GetProperty("mode")}  固件={devInfo.GetProperty("firmware")}");

// 2. 读取 8 路状态
foreach (var ch in Call(HttpMethod.Get, "/api/channels").GetProperty("channels").EnumerateArray())
{
    bool on = ch.GetProperty("state").GetBoolean();
    bool active = ch.GetProperty("active").GetBoolean();
    Console.WriteLine($"  通道{ch.GetProperty("channel")} {ch.GetProperty("net")}" +
                      $"({ch.GetProperty("pin")}) {(on ? "导通" : "断开")}{(active ? " 定时中" : "")}");
}

// 3. 单路通断
Call(HttpMethod.Post, "/api/channels/1/on");
Thread.Sleep(400);
Call(HttpMethod.Post, "/api/channels/1/off");
Console.WriteLine("通道1 导通 400ms 后已断开");

// 4. 脉冲：导通 300ms 自动断开
Call(HttpMethod.Post, "/api/channels/2/pulse", new { on_ms = 300 });
Console.WriteLine("通道2 已发出 300ms 脉冲");

// 5. 定时循环（500ms 通 / 500ms 断，2 次）
Call(HttpMethod.Put, "/api/channels/3/schedule",
     new { on_ms = 500, off_ms = 500, repeat = 2, start_on = true });
Console.WriteLine("通道3 定时启动，等待 2 秒…");
Thread.Sleep(2000);
Call(HttpMethod.Delete, "/api/channels/3/schedule");

// 6. 全开 / 全关
Call(HttpMethod.Post, "/api/all", new { state = "on" });
Thread.Sleep(300);
Call(HttpMethod.Post, "/api/all", new { state = "off" });
Console.WriteLine("全部通道已复位");

// 7. AIN 引脚状态
var ain = Call(HttpMethod.Get, "/api/ain");
var ainInfo = ain.GetProperty("info");
Console.WriteLine($"AIN {ainInfo.GetProperty("count")} 路 / " +
                  $"{ainInfo.GetProperty("adc_bits")} 位 / 参考 {ainInfo.GetProperty("vref_mv")}mV");
foreach (var p in ain.GetProperty("pins").EnumerateArray())
{
    Console.WriteLine($"  {p.GetProperty("net")}({p.GetProperty("pin")}) " +
                      $"模式={p.GetProperty("mode")} 电平={p.GetProperty("level")} " +
                      $"{p.GetProperty("mv")}mV");
}

// 8. 电压表（min/max/avg/纹波）
foreach (var v in Call(HttpMethod.Get, "/api/ain/volt?mask=255&samples=8")
                        .GetProperty("values").EnumerateArray())
{
    Console.WriteLine($"  电压表 {v.GetProperty("net")}: {v.GetProperty("avg_mv")}mV " +
                      $"({v.GetProperty("min_mv")}~{v.GetProperty("max_mv")}mV, " +
                      $"纹波 {v.GetProperty("ripple_mv")}mV)");
}

// 9. 逻辑分析仪：1kHz 采 64 点
var logic = Call(HttpMethod.Post, "/api/logic/capture", new { rate_hz = 1000, length = 64 });
Console.WriteLine($"逻辑分析仪 {logic.GetProperty("count")} 点 @ " +
                  $"{logic.GetProperty("rate_hz")}Hz，上升沿=" +
                  string.Join(",", logic.GetProperty("rising_edges").EnumerateArray()));

// 10. 串口
Call(HttpMethod.Post, "/api/uart/config", new { baud = 115200 });
Call(HttpMethod.Post, "/api/uart/tx", new { text = "Hello from C#" });
Console.WriteLine("串口收到: " + Call(HttpMethod.Get, "/api/uart/rx?max=56").GetProperty("rx"));

Console.WriteLine($"\n完成，接口文档: {baseUrl}/docs");
