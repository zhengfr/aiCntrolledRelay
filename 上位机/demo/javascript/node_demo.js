#!/usr/bin/env node
/**
 * Node.js（18+，零依赖，使用内置 fetch）通过 HTTP API 使用设备。
 *
 * 先启动上位机：python app.py  或  python -m usbrelay serve
 * 运行：node node_demo.js [http://127.0.0.1:8765]
 */
const BASE = (process.argv[2] || 'http://127.0.0.1:8765').replace(/\/$/, '');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function call(method, path, payload) {
  const res = await fetch(BASE + path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(`${method} ${path} -> ${res.status} ${JSON.stringify(data)}`);
  return data;
}

async function main() {
  // 1. 健康检查 + 设备信息
  const health = await call('GET', '/api/health');
  console.log('API 版本:', health.api_version);

  const { device } = await call('GET', '/api/device');
  if (!device.connected) throw new Error('设备未连接: ' + device.error);
  console.log(`设备：${device.product} 序列号=${device.serial} 模式=${device.mode} 固件=${device.info.firmware}`);

  // 2. 读取通道状态
  const { channels } = await call('GET', '/api/channels');
  channels.forEach((c) =>
    console.log(`  通道${c.channel} ${c.net}(${c.pin}) ${c.state ? '导通' : '断开'}${c.active ? ' 定时中' : ''}`),
  );

  // 3. 单路通断
  await call('POST', '/api/channels/1/on');
  await sleep(400);
  await call('POST', '/api/channels/1/off');
  console.log('通道1 导通 400ms 后已断开');

  // 4. 脉冲：导通 300ms 自动断开
  console.log('通道2 脉冲:', await call('POST', '/api/channels/2/pulse', { on_ms: 300 }));

  // 5. 定时循环，2 秒后停止
  await call('PUT', '/api/channels/3/schedule', { on_ms: 500, off_ms: 500, repeat: 2, start_on: true });
  console.log('通道3 定时启动（500/500ms x2），等待 2s…');
  await sleep(2000);
  await call('DELETE', '/api/channels/3/schedule');

  // 6. 全开 / 全关
  await call('POST', '/api/all', { state: 'on' });
  await sleep(300);
  await call('POST', '/api/all', { state: 'off' });
  console.log('全部通道已复位');

  // 7. AIN 引脚状态 + 电压表
  const ain = await call('GET', '/api/ain');
  console.log(`AIN ${ain.info.count} 路 / ${ain.info.adc_bits} 位 / 参考 ${ain.info.vref_mv}mV`);
  ain.pins.forEach((p) => console.log(`  ${p.net}(${p.pin}) 模式=${p.mode} 电平=${p.level} ${p.mv}mV`));

  const volt = await call('GET', '/api/ain/volt?mask=255&samples=8');
  volt.values.forEach((v) =>
    console.log(`  电压表 ${v.net}: ${v.avg_mv}mV (${v.min_mv}~${v.max_mv}mV, 纹波 ${v.ripple_mv}mV)`),
  );

  // 8. 逻辑分析仪
  const logic = await call('POST', '/api/logic/capture', { rate_hz: 1000, length: 64 });
  console.log(`逻辑分析仪 ${logic.count} 点 @ ${logic.rate_hz}Hz, 上升沿=${JSON.stringify(logic.rising_edges)}`);

  // 9. 串口
  await call('POST', '/api/uart/config', { baud: 115200 });
  await call('POST', '/api/uart/tx', { text: 'Hello from Node.js' });
  const rx = await call('GET', '/api/uart/rx?max=56');
  console.log('串口收到:', rx.rx || '（空）');

  console.log('\n完成，接口文档:', BASE + '/docs');
}

main().catch((err) => {
  console.error('执行失败:', err.message);
  process.exit(1);
});
