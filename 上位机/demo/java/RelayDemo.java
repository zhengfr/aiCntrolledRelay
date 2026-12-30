import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;

/**
 * Java 8+ 示例：通过 HTTP API 使用设备（单文件，免第三方依赖）。
 *
 * 先启动上位机：python app.py  或  python -m usbrelay serve
 *
 * 编译运行：
 *     javac -encoding UTF-8 RelayDemo.java
 *     java RelayDemo                       # 默认 http://127.0.0.1:8765
 *     java RelayDemo http://127.0.0.1:8765
 *
 * 注：为免依赖，这里用极简字符串方式取 JSON 字段；
 *     实际工程建议用 Jackson / Gson / Hutool。
 */
public class RelayDemo {

    static String base;

    public static void main(String[] args) throws Exception {
        base = (args.length > 0 ? args[0] : "http://127.0.0.1:8765").replaceAll("/+$", "");

        // 1. 健康检查 + 设备信息
        String health = call("GET", "/api/health", null);
        System.out.println("API 版本: " + J.str(health, "api_version"));

        String device = call("GET", "/api/device", null);
        if (!J.bool(device, "connected")) {
            throw new RuntimeException("设备未连接: " + J.str(device, "error"));
        }
        System.out.println("设备：" + J.str(device, "product")
                + "  序列号=" + J.str(device, "serial")
                + "  模式=" + J.str(device, "mode")
                + "  固件=" + J.str(device, "firmware"));

        // 2. 读取 8 路通道
        String channels = call("GET", "/api/channels", null);
        for (String ch : J.objects(channels, "channels")) {
            System.out.printf("  通道%d %s(%s) %s%s%n",
                    J.num(ch, "channel"), J.str(ch, "net"), J.str(ch, "pin"),
                    J.bool(ch, "state") ? "导通" : "断开",
                    J.bool(ch, "active") ? " 定时中" : "");
        }

        // 3. 单路通断
        call("POST", "/api/channels/1/on", null);
        Thread.sleep(400);
        call("POST", "/api/channels/1/off", null);
        System.out.println("通道1 导通 400ms 后已断开");

        // 4. 脉冲
        call("POST", "/api/channels/2/pulse", "{\"on_ms\":300}");
        System.out.println("通道2 已发出 300ms 脉冲");

        // 5. 定时循环
        call("PUT", "/api/channels/3/schedule",
                "{\"on_ms\":500,\"off_ms\":500,\"repeat\":2,\"start_on\":true}");
        System.out.println("通道3 定时启动，等待 2 秒…");
        Thread.sleep(2000);
        call("DELETE", "/api/channels/3/schedule", null);

        // 6. 全开 / 全关
        call("POST", "/api/all", "{\"state\":\"on\"}");
        Thread.sleep(300);
        call("POST", "/api/all", "{\"state\":\"off\"}");
        System.out.println("全部通道已复位");

        // 7. AIN 引脚
        String ain = call("GET", "/api/ain", null);
        System.out.println("AIN " + J.num(ain, "count") + " 路 / "
                + J.num(ain, "adc_bits") + " 位 / 参考 " + J.num(ain, "vref_mv") + "mV");
        for (String p : J.objects(ain, "pins")) {
            System.out.printf("  %s(%s) 模式=%s 电平=%d %dmV%n",
                    J.str(p, "net"), J.str(p, "pin"), J.str(p, "mode"),
                    J.num(p, "level"), J.num(p, "mv"));
        }

        // 8. 电压表
        String volt = call("GET", "/api/ain/volt?mask=255&samples=8", null);
        for (String v : J.objects(volt, "values")) {
            System.out.printf("  电压表 %s: %dmV (%d~%dmV, 纹波 %dmV)%n",
                    J.str(v, "net"), J.num(v, "avg_mv"),
                    J.num(v, "min_mv"), J.num(v, "max_mv"), J.num(v, "ripple_mv"));
        }

        // 9. 逻辑分析仪
        String logic = call("POST", "/api/logic/capture", "{\"rate_hz\":1000,\"length\":64}");
        System.out.println("逻辑分析仪 " + J.num(logic, "count") + " 点 @ "
                + J.num(logic, "rate_hz") + "Hz");

        // 10. 串口
        call("POST", "/api/uart/config", "{\"baud\":115200}");
        call("POST", "/api/uart/tx", "{\"text\":\"Hello from Java\"}");
        System.out.println("串口收到: " + J.str(call("GET", "/api/uart/rx?max=56", null), "rx"));

        System.out.println("\n完成，接口文档: " + base + "/docs");
    }

    static String call(String method, String path, String body) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(base + path).openConnection();
        conn.setRequestMethod(method);
        conn.setConnectTimeout(5000);
        conn.setReadTimeout(20000);
        if (body != null) {
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json");
            OutputStream os = conn.getOutputStream();
            try {
                os.write(body.getBytes("UTF-8"));
            } finally {
                os.close();
            }
        }
        int code = conn.getResponseCode();
        InputStream is = code >= 300 ? conn.getErrorStream() : conn.getInputStream();
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        if (is != null) {
            byte[] buf = new byte[4096];
            int n;
            while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
            is.close();
        }
        String text = new String(bos.toByteArray(), "UTF-8");
        conn.disconnect();
        if (code >= 300) {
            throw new RuntimeException(method + " " + path + " -> " + code + " " + text);
        }
        return text;
    }

    /** 极简 JSON 取值工具（仅用于演示） */
    static final class J {
        static int find(String json, String key) {
            return json == null ? -1 : json.indexOf("\"" + key + "\":");
        }

        static String raw(String json, String key) {
            int i = find(json, key);
            if (i < 0) return "";
            i += key.length() + 3;
            int j = i;
            while (j < json.length() && json.charAt(j) != ','
                    && json.charAt(j) != '}' && json.charAt(j) != ']') {
                j++;
            }
            return json.substring(i, j).trim();
        }

        static String str(String json, String key) {
            return raw(json, key).replace("\"", "");
        }

        static long num(String json, String key) {
            String v = raw(json, key).replace("\"", "");
            if (v.length() == 0 || v.equals("true") || v.equals("false")) return 0;
            return (long) Double.parseDouble(v);
        }

        static boolean bool(String json, String key) {
            return raw(json, key).equals("true");
        }

        /** 取出 key 对应数组里的每个对象文本 */
        static List<String> objects(String json, String key) {
            List<String> out = new ArrayList<String>();
            int i = find(json, key);
            if (i < 0) return out;
            int start = json.indexOf('[', i);
            int end = json.lastIndexOf(']');
            if (start < 0 || end <= start) return out;
            String arr = json.substring(start + 1, end);
            int depth = 0, from = -1;
            boolean inStr = false;
            for (int k = 0; k < arr.length(); k++) {
                char c = arr.charAt(k);
                if (c == '"') inStr = !inStr;
                if (inStr) continue;
                if (c == '{') {
                    if (depth == 0) from = k;
                    depth++;
                } else if (c == '}') {
                    depth--;
                    if (depth == 0 && from >= 0) out.add(arr.substring(from, k + 1));
                }
            }
            return out;
        }
    }
}
