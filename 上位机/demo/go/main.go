// Go 示例：通过 HTTP API 使用设备（仅标准库）
//
// 先启动上位机：python app.py  或  python -m usbrelay serve
// 运行：
//     go run main.go                        # 默认 http://127.0.0.1:8765
//     go run main.go http://127.0.0.1:8765
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"time"
)

var (
	base   = "http://127.0.0.1:8765"
	client = &http.Client{Timeout: 20 * time.Second}
)

type Channel struct {
	Channel      int    `json:"channel"`
	Port         string `json:"port"`
	Net          string `json:"net"`
	Pin          string `json:"pin"`
	State        bool   `json:"state"`
	Active       bool   `json:"active"`
	OnMs         int    `json:"on_ms"`
	OffMs        int    `json:"off_ms"`
	PhaseLeftMs  int    `json:"phase_left_ms"`
}

type DeviceInfo struct {
	Firmware string `json:"firmware"`
	Channels int    `json:"channels"`
	UptimeS  int    `json:"uptime_s"`
}

type AinInfo struct {
	Count   int `json:"count"`
	AdcBits int `json:"adc_bits"`
	VrefMv  int `json:"vref_mv"`
}

type AinPin struct {
	Net     string `json:"net"`
	Pin     string `json:"pin"`
	Mode    string `json:"mode"`
	Level   int    `json:"level"`
	Raw     int    `json:"raw"`
	Mv      int    `json:"mv"`
	Voltage float64 `json:"voltage"`
}

type VoltStat struct {
	Net     string `json:"net"`
	AvgMv   int    `json:"avg_mv"`
	MinMv   int    `json:"min_mv"`
	MaxMv   int    `json:"max_mv"`
	Ripple  int    `json:"ripple_mv"`
}

type LogicCapture struct {
	RateHz      int     `json:"rate_hz"`
	Count       int     `json:"count"`
	DurationMs  float64 `json:"duration_ms"`
	RisingEdges []int   `json:"rising_edges"`
}

// call 发起一次请求，把应答 JSON 解析到 out（传 nil 表示不关心应答内容）
func call(method, path string, body any, out any) error {
	var reader io.Reader
	if body != nil {
		raw, err := json.Marshal(body)
		if err != nil {
			return err
		}
		reader = bytes.NewReader(raw)
	}
	req, err := http.NewRequest(method, base+path, reader)
	if err != nil {
		return err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(resp.Body)
	if resp.StatusCode >= 300 {
		return fmt.Errorf("%s %s -> %d %s", method, path, resp.StatusCode, string(data))
	}
	if out != nil {
		return json.Unmarshal(data, out)
	}
	return nil
}

func main() {
	if len(os.Args) > 1 {
		base = strings.TrimRight(os.Args[1], "/")
	}

	// 1. 健康检查 + 设备信息
	var health struct {
		ApiVersion string `json:"api_version"`
	}
	if err := call("GET", "/api/health", nil, &health); err != nil {
		fmt.Println("连接失败:", err)
		return
	}
	fmt.Println("API 版本:", health.ApiVersion)

	var dev struct {
		Device struct {
			Connected bool       `json:"connected"`
			Product   string     `json:"product"`
			Serial    string     `json:"serial"`
			Mode      string     `json:"mode"`
			Error     string     `json:"error"`
			Info      DeviceInfo `json:"info"`
		} `json:"device"`
	}
	if err := call("GET", "/api/device", nil, &dev); err != nil {
		fmt.Println("读取设备失败:", err)
		return
	}
	if !dev.Device.Connected {
		fmt.Println("设备未连接:", dev.Device.Error)
		return
	}
	fmt.Printf("设备：%s  序列号=%s  模式=%s  固件=%s\n",
		dev.Device.Product, dev.Device.Serial, dev.Device.Mode, dev.Device.Info.Firmware)

	// 2. 读取 8 路通道
	var chResp struct {
		Channels []Channel `json:"channels"`
	}
	call("GET", "/api/channels", nil, &chResp)
	for _, c := range chResp.Channels {
		fmt.Printf("  通道%d %s(%s) %s%s\n", c.Channel, c.Net, c.Pin,
			map[bool]string{true: "导通", false: "断开"}[c.State],
			map[bool]string{true: " 定时中", false: ""}[c.Active])
	}

	// 3. 单路通断
	call("POST", "/api/channels/1/on", nil, nil)
	time.Sleep(400 * time.Millisecond)
	call("POST", "/api/channels/1/off", nil, nil)
	fmt.Println("通道1 导通 400ms 后已断开")

	// 4. 脉冲
	call("POST", "/api/channels/2/pulse", map[string]int{"on_ms": 300}, nil)
	fmt.Println("通道2 已发出 300ms 脉冲")

	// 5. 定时循环
	call("PUT", "/api/channels/3/schedule", map[string]any{
		"on_ms": 500, "off_ms": 500, "repeat": 2, "start_on": true,
	}, nil)
	fmt.Println("通道3 定时启动，等待 2 秒…")
	time.Sleep(2 * time.Second)
	call("DELETE", "/api/channels/3/schedule", nil, nil)

	// 6. 全开 / 全关
	call("POST", "/api/all", map[string]string{"state": "on"}, nil)
	time.Sleep(300 * time.Millisecond)
	call("POST", "/api/all", map[string]string{"state": "off"}, nil)
	fmt.Println("全部通道已复位")

	// 7. AIN 引脚
	var ain struct {
		Info AinInfo  `json:"info"`
		Pins []AinPin `json:"pins"`
	}
	call("GET", "/api/ain", nil, &ain)
	fmt.Printf("AIN %d 路 / %d 位 / 参考 %dmV\n",
		ain.Info.Count, ain.Info.AdcBits, ain.Info.VrefMv)
	for _, p := range ain.Pins {
		fmt.Printf("  %s(%s) 模式=%s 电平=%d %dmV\n", p.Net, p.Pin, p.Mode, p.Level, p.Mv)
	}

	// 8. 电压表
	var volt struct {
		Values []VoltStat `json:"values"`
	}
	call("GET", "/api/ain/volt?mask=255&samples=8", nil, &volt)
	for _, v := range volt.Values {
		fmt.Printf("  电压表 %s: %dmV (%d~%dmV, 纹波 %dmV)\n",
			v.Net, v.AvgMv, v.MinMv, v.MaxMv, v.Ripple)
	}

	// 9. 逻辑分析仪
	var logic LogicCapture
	call("POST", "/api/logic/capture", map[string]int{"rate_hz": 1000, "length": 64}, &logic)
	fmt.Printf("逻辑分析仪 %d 点 @ %dHz，上升沿=%v\n",
		logic.Count, logic.RateHz, logic.RisingEdges)

	// 10. 串口
	call("POST", "/api/uart/config", map[string]int{"baud": 115200}, nil)
	call("POST", "/api/uart/tx", map[string]string{"text": "Hello from Go"}, nil)
	var uartRx struct {
		Rx string `json:"rx"`
	}
	call("GET", "/api/uart/rx?max=56", nil, &uartRx)
	fmt.Println("串口收到:", uartRx.Rx)

	fmt.Println("\n完成，接口文档:", base+"/docs")
}
